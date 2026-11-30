"""Feed outages must not be reported as successful paper sessions."""

import io
import signal
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from forensics import analyze_audit_log
from hyperliquid_paper import PaperSession, StopRequest
from sidecar import SidecarEngine
from test_fault_injection import _FakeClock, _ScriptedClient, _paper_config


class FeedHealthTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.clock = _FakeClock(1000.0)
        self.engine = SidecarEngine(
            self.root / "state.json", self.root / "audit.jsonl", clock=self.clock,
        )
        self.addCleanup(self.engine.close)
        self.assertEqual(self.engine.handle("/register_sleeve", {
            "strategy_id": "A", "equity": 10000.0,
        }, now=999.0)[0], 200)
        self.client = _ScriptedClient(self.clock, [100.0])

    def make_session(self, **settings):
        return PaperSession(
            self.engine, self.client, _paper_config(self.temporary.name, **settings),
            self.root / "ticks.jsonl", clock=self.clock, sleep=self.clock.sleep,
        )

    def test_outage_at_shutdown_fails_even_when_flat(self):
        session = self.make_session(duration=3.0)
        with patch.object(self.client, "fetch_book", side_effect=ConnectionError("offline")):
            session.run()
        self.assertIn("PAPER_FEED_DEGRADED_AT_SHUTDOWN", session.error)
        self.assertEqual(session.feed_rejected_ticks, 3)
        self.assertTrue(session.feed_degraded)
        self.assertIsNone(session.broker.position)
        self.assertTrue(self.engine.core.fault_halted)
        self.assertEqual(analyze_audit_log(self.engine.audit_path).fault_halts, 1)

    def test_gap_threshold_is_inclusive_and_fault_is_durable(self):
        session = self.make_session(duration=20.0, max_feed_gap_sec=3.0)
        with patch.object(self.client, "fetch_book", side_effect=ConnectionError("offline")):
            session.run()
        self.assertIn("PAPER_FEED_GAP_EXCEEDED", session.error)
        self.assertEqual(self.clock.now, 1003.0)
        self.assertEqual(session.feed_rejected_ticks, 3)
        self.engine.close()
        recovered = SidecarEngine(
            self.root / "state.json", self.root / "audit.jsonl", clock=self.clock,
        )
        self.addCleanup(recovered.close)
        self.assertTrue(recovered.core.fault_halted)
        self.assertIsNone(recovered.startup_integrity_halt)

    def test_transient_outage_recovers_only_after_accepted_book(self):
        self.client.fail_at = {1001.0, 1002.0}
        session = self.make_session(duration=4.0)
        session.run()
        self.assertIsNone(session.error)
        self.assertEqual(session.feed_rejected_ticks, 2)
        self.assertFalse(session.feed_degraded)
        self.assertIsNone(session.feed_last_error)
        self.assertFalse(self.engine.core.fault_halted)
        self.assertEqual(self.engine.core.last_snapshot_ts, 1003.0)

    def test_slow_successful_request_cannot_hide_a_gap(self):
        original_fetch = self.client.fetch_book

        def delayed_fetch(coin):
            self.clock.sleep(3.0)
            return original_fetch(coin)

        session = self.make_session(duration=10.0, max_feed_gap_sec=3.0)
        with patch.object(self.client, "fetch_book", side_effect=delayed_fetch):
            session.run()
        self.assertIn("PAPER_FEED_GAP_EXCEEDED", session.error)
        self.assertIsNone(self.engine.core.last_snapshot_ts)
        self.assertEqual(session.ticks, [])
        self.assertTrue(session.feed_degraded)
        self.assertEqual(session.feed_last_error, "PAPER_FEED_GAP_EXCEEDED")
        self.assertTrue(self.engine.core.fault_halted)

    def test_gap_with_exposure_preserves_position_and_does_not_fabricate_exit(self):
        session = self.make_session(duration=20.0, max_feed_gap_sec=3.0)
        session.pending_action = {
            "kind": "entry", "side": "long", "decision_mid": 100.0,
            "decision_ts": 1000.0,
        }
        session._tick(io.StringIO())
        quantity = session.broker.position.qty
        with patch.object(self.client, "fetch_book", side_effect=ConnectionError("offline")):
            session.run()
        self.assertIn("PAPER_FEED_GAP_EXCEEDED", session.error)
        self.assertEqual(session.broker.position.qty, quantity)
        self.assertEqual(session.trades, [])
        self.assertTrue(self.engine.core.fault_halted)

    def test_shutdown_close_does_not_erase_feed_failure(self):
        session = self.make_session(duration=2.0)
        session.pending_action = {
            "kind": "entry", "side": "long", "decision_mid": 100.0,
            "decision_ts": 1000.0,
        }
        session._tick(io.StringIO())
        original_fetch = self.client.fetch_book
        calls = []

        def temporary_outage(coin):
            calls.append(coin)
            if len(calls) <= 2:
                raise ConnectionError("offline")
            return original_fetch(coin)

        with patch.object(self.client, "fetch_book", side_effect=temporary_outage):
            session.run()
        self.assertIn("PAPER_FEED_DEGRADED_AT_SHUTDOWN", session.error)
        self.assertIsNone(session.broker.position)
        self.assertEqual(len(session.trades), 1)
        self.assertTrue(self.engine.core.fault_halted)

    def test_invalid_books_do_not_recover_or_renew_lease(self):
        session = self.make_session(max_feed_gap_sec=5.0, book_freshness_sec=0.5)
        output = io.StringIO()
        session._tick(output)
        valid_book = self.client.fetch_book("BTC")
        for seconds, exchange_time in ((1, 1_001_001), (2, 1_000_001), (3, 999_999)):
            self.clock.now = 1000.0 + seconds
            invalid = replace(valid_book, received_at=self.clock(), exchange_time_ms=exchange_time)
            with patch.object(self.client, "fetch_book", return_value=invalid):
                session._tick(output)
            self.assertTrue(session.feed_degraded)
            self.assertEqual(self.engine.core.last_snapshot_ts, 1000.0)
        self.assertEqual(session.feed_rejected_ticks, 3)

    def test_failed_fault_persistence_is_not_reported_as_success(self):
        session = self.make_session(duration=2.0)
        with patch.object(self.client, "fetch_book", side_effect=ConnectionError("offline")), \
             patch.object(self.engine, "mark_fault", return_value=(500, {"error": "disk"})):
            session.run()
        self.assertIn("feed fault could not be recorded", session.error)
        self.assertFalse(self.engine.core.fault_halted)

    def test_stop_discards_unsubmitted_pending_entry(self):
        session = self.make_session(duration=20.0)
        session.pending_action = {
            "kind": "entry", "side": "long", "decision_mid": 100.0,
            "decision_ts": 1000.0,
        }
        session.stop_request = StopRequest()
        session.stop_request.handle(signal.SIGTERM, None)
        session.run()
        self.assertIsNone(session.pending_action)
        self.assertIsNone(session.broker.position)
        self.assertEqual(self.engine.core.in_flight, {})
        self.assertEqual(session.ticks, [])
        self.assertIsNone(session.error)

    def test_stop_during_book_fetch_skips_pending_entry(self):
        session = self.make_session(duration=20.0)
        session.pending_action = {
            "kind": "entry", "side": "long", "decision_mid": 100.0,
            "decision_ts": 1000.0,
        }
        session.stop_request = StopRequest()
        original_fetch = self.client.fetch_book

        def stop_during_fetch(coin):
            book = original_fetch(coin)
            session.stop_request.handle(signal.SIGTERM, None)
            return book

        with patch.object(self.client, "fetch_book", side_effect=stop_during_fetch):
            session.run()
        self.assertIsNone(session.error)
        self.assertIsNone(session.broker.position)
        self.assertEqual(session.ticks[0]["action"]["reason"], "STOP_REQUESTED")
        self.assertEqual(self.engine.core.in_flight, {})

    def test_stop_after_approval_cancels_reservation(self):
        session = self.make_session(duration=20.0)
        session.pending_action = {
            "kind": "entry", "side": "long", "decision_mid": 100.0,
            "decision_ts": 1000.0,
        }
        session.stop_request = StopRequest()
        original_handle = self.engine.handle

        def stop_after_approval(route, payload, **kwargs):
            result = original_handle(route, payload, **kwargs)
            if route == "/evaluate":
                session.stop_request.handle(signal.SIGTERM, None)
            return result

        with patch.object(self.engine, "handle", side_effect=stop_after_approval):
            session.run()
        self.assertIsNone(session.error)
        self.assertIsNone(session.broker.position)
        self.assertEqual(session.ticks[0]["action"]["action"], "CANCELLED")
        self.assertEqual(self.engine.core.in_flight, {})
        self.assertTrue(analyze_audit_log(self.engine.audit_path).chain_valid)

    def test_failed_stop_cancellation_preserves_reservation_and_fails_session(self):
        session = self.make_session(duration=20.0)
        session.pending_action = {
            "kind": "entry", "side": "long", "decision_mid": 100.0,
            "decision_ts": 1000.0,
        }
        session.stop_request = StopRequest()
        original_handle = self.engine.handle

        def fail_cancel(route, payload, **kwargs):
            if route == "/cancel":
                return 500, {"error": "injected"}
            result = original_handle(route, payload, **kwargs)
            if route == "/evaluate":
                session.stop_request.handle(signal.SIGTERM, None)
            return result

        with patch.object(self.engine, "handle", side_effect=fail_cancel):
            session.run()
        self.assertIn("stop cancellation rejected", session.error)
        self.assertIsNone(session.broker.position)
        self.assertEqual(len(self.engine.core.in_flight), 1)


if __name__ == "__main__":
    unittest.main()
