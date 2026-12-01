"""Feed outages must not be reported as successful paper sessions."""

import io
import signal
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from inverse_fragility.forensics import analyze_audit_log
from inverse_fragility.hyperliquid_paper import PaperSession, StopRequest
from inverse_fragility.sidecar import SidecarEngine
from tests.test_fault_injection import _FakeClock, _ScriptedClient, _paper_config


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

    def delay_approval(self, seconds):
        original_handle = self.engine.handle

        def delayed_handle(route, payload, **kwargs):
            result = original_handle(route, payload, **kwargs)
            if route == "/evaluate":
                self.clock.sleep(seconds)
            return result

        return patch.object(self.engine, "handle", side_effect=delayed_handle)

    def test_existing_zero_fee_position_cannot_be_reset_by_new_session(self):
        session = self.make_session(fee_bps=0.0)
        session.pending_action = {
            "kind": "entry", "side": "long", "decision_mid": 100.0, "decision_ts": 1000.0,
        }
        session._tick(io.StringIO())
        self.assertIsNotNone(session.broker.position)
        self.assertTrue(self.engine.core.positions)
        self.assertEqual(session.broker.cash, self.engine.core.sleeves["A"].equity)
        state = self.engine.core.dump_state()
        audit = self.engine.audit_path.read_bytes()
        with self.assertRaisesRegex(ValueError, "fresh, dedicated flat core"):
            self.make_session(fee_bps=0.0)
        self.assertEqual(self.engine.core.dump_state(), state)
        self.assertEqual(self.engine.audit_path.read_bytes(), audit)
        self.assertTrue(self.engine.core.positions)

    def test_flat_prior_session_cannot_be_silently_reused(self):
        self.make_session()
        state = self.engine.core.dump_state()
        audit = self.engine.audit_path.read_bytes()
        with self.assertRaisesRegex(ValueError, "fresh, dedicated flat core"):
            self.make_session()
        self.assertEqual(self.engine.core.dump_state(), state)
        self.assertEqual(self.engine.audit_path.read_bytes(), audit)

    def test_concurrent_constructors_cannot_share_core(self):
        def construct(_index):
            try:
                self.make_session()
                return "accepted"
            except ValueError as exc:
                self.assertIn("fresh, dedicated flat core", str(exc))
                return "rejected"

        with ThreadPoolExecutor(max_workers=8) as executor:
            outcomes = list(executor.map(construct, range(8)))
        self.assertEqual(outcomes.count("accepted"), 1)
        self.assertEqual(outcomes.count("rejected"), 7)
        self.assertEqual(len(self.engine.core.close_streams), 1)

    def test_incompatible_starting_equity_fails_without_mutation(self):
        state = self.engine.core.dump_state()
        audit = self.engine.audit_path.read_bytes()
        with self.assertRaisesRegex(ValueError, "fresh, dedicated flat core"):
            self.make_session(equity=9000.0)
        self.assertEqual(self.engine.core.dump_state(), state)
        self.assertEqual(self.engine.audit_path.read_bytes(), audit)

    def test_existing_unequal_snapshot_fails_even_within_reconciliation_tolerance(self):
        self.assertEqual(self.engine.handle("/snapshot", {
            "total_equity": 9900.0, "positions": [],
        }, now=1000.0)[0], 200)
        self.assertFalse(self.engine.core.recon_mismatch)
        state = self.engine.core.dump_state()
        audit = self.engine.audit_path.read_bytes()
        with self.assertRaisesRegex(ValueError, "fresh, dedicated flat core"):
            self.make_session()
        self.assertEqual(self.engine.core.dump_state(), state)
        self.assertEqual(self.engine.audit_path.read_bytes(), audit)

    def test_existing_tick_evidence_is_never_overwritten(self):
        ticks = self.root / "ticks.jsonl"
        ticks.write_bytes(b"preserve existing evidence\n")
        state = self.engine.core.dump_state()
        audit = self.engine.audit_path.read_bytes()
        with self.assertRaises(FileExistsError):
            self.make_session()
        self.assertEqual(ticks.read_bytes(), b"preserve existing evidence\n")
        self.assertEqual(self.engine.core.dump_state(), state)
        self.assertEqual(self.engine.audit_path.read_bytes(), audit)

    def test_tick_file_created_after_construction_cannot_be_truncated(self):
        session = self.make_session()
        ticks = self.root / "ticks.jsonl"
        ticks.write_bytes(b"preserve concurrent evidence\n")
        with self.assertRaises(FileExistsError):
            session.run()
        self.assertEqual(ticks.read_bytes(), b"preserve concurrent evidence\n")

    def test_running_same_session_twice_preserves_evidence(self):
        session = self.make_session(duration=1.0)
        session.run()
        self.assertIsNone(session.error)
        ticks = self.root / "ticks.jsonl"
        evidence = ticks.read_bytes()
        with self.assertRaises(FileExistsError):
            session.run()
        self.assertEqual(ticks.read_bytes(), evidence)

    def test_lost_zero_fee_entry_response_halts_even_without_cash_gap(self):
        session = self.make_session(fee_bps=0.0, duration=1.0)
        session.pending_action = {
            "kind": "entry", "side": "long", "decision_mid": 100.0, "decision_ts": 1000.0,
        }
        actual_handle = self.engine.handle

        def lose_response(route, payload, **kwargs):
            result = actual_handle(route, payload, **kwargs)
            if route == "/fill" and not payload.get("is_close"):
                raise ConnectionError("entry committed but response lost")
            return result

        with patch.object(self.engine, "handle", side_effect=lose_response):
            session.run()
        self.assertIn("PAPER_ENTRY_FILL_AMBIGUOUS", session.error)
        self.assertTrue(self.engine.core.fault_halted)
        self.assertIsNone(session.broker.position)
        self.assertEqual(session.broker.cash, self.engine.core.sleeves["A"].equity)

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

    def test_entry_does_not_use_book_aged_during_approval(self):
        session = self.make_session(duration=20.0)
        session.pending_action = {
            "kind": "entry", "side": "long", "decision_mid": 100.0,
            "decision_ts": 1000.0,
        }
        with self.delay_approval(6.0):
            session.run()
        self.assertIn("PAPER_BOOK_STALE_BEFORE_FILL", session.error)
        self.assertIsNone(session.broker.position)
        self.assertEqual(self.engine.core.in_flight, {})
        self.assertTrue(self.engine.core.fault_halted)
        self.assertEqual(analyze_audit_log(self.engine.audit_path).fault_halts, 1)

    def test_entry_does_not_use_context_aged_during_approval(self):
        session = self.make_session(duration=20.0, book_freshness_sec=30.0,
                                    context_stale_sec=2.0)
        session.pending_action = {
            "kind": "entry", "side": "long", "decision_mid": 100.0,
            "decision_ts": 1000.0,
        }
        with self.delay_approval(3.0):
            session.run()
        self.assertIsNone(session.error)
        self.assertTrue(any(tick.get("reason") == "PAPER_CONTEXT_STALE_BEFORE_FILL" for tick in session.ticks))
        self.assertGreater(len(session.ticks), 1)
        self.assertIsNone(session.broker.position)
        self.assertEqual(self.engine.core.in_flight, {})
        self.assertFalse(self.engine.core.fault_halted)

    def test_entry_does_not_cross_a_funding_boundary_during_approval(self):
        self.clock.now = 3599.9
        session = self.make_session(duration=20.0)
        session.pending_action = {
            "kind": "entry", "side": "long", "decision_mid": 100.0,
            "decision_ts": self.clock(),
        }
        with self.delay_approval(0.2):
            session.run()
        self.assertIsNone(session.error)
        self.assertTrue(any(tick.get("reason") == "PAPER_FUNDING_BOUNDARY_BEFORE_FILL" for tick in session.ticks))
        self.assertGreater(len(session.ticks), 1)
        self.assertIsNone(session.broker.position)
        self.assertEqual(self.engine.core.in_flight, {})
        self.assertFalse(self.engine.core.fault_halted)

    def test_entry_signal_is_rechecked_after_approval(self):
        session = self.make_session(duration=20.0)
        session.pending_action = {
            "kind": "entry", "side": "long", "decision_mid": 100.0,
            "decision_ts": 1000.0,
        }
        with self.delay_approval(2.0):
            session.run()
        self.assertIsNone(session.error)
        self.assertTrue(any(tick.get("reason") == "PAPER_SIGNAL_STALE_BEFORE_FILL" for tick in session.ticks))
        self.assertGreater(len(session.ticks), 1)
        self.assertIsNone(session.broker.position)
        self.assertEqual(self.engine.core.in_flight, {})
        self.assertFalse(self.engine.core.fault_halted)

    def test_entry_rechecks_feed_gap_after_approval(self):
        session = self.make_session(duration=20.0, max_feed_gap_sec=1.0,
                                    stale_action_sec=10.0, book_freshness_sec=30.0)
        session.pending_action = {"kind": "entry", "side": "long",
                                  "decision_mid": 100.0, "decision_ts": 1000.0}
        with self.delay_approval(1.0):
            session.run()
        self.assertIn("PAPER_FEED_GAP_BEFORE_FILL", session.error)
        self.assertIsNone(session.broker.position)
        self.assertEqual(self.engine.core.in_flight, {})
        self.assertTrue(self.engine.core.fault_halted)

    def test_stale_book_cancellation_failure_preserves_reservation(self):
        session = self.make_session(duration=20.0)
        session.pending_action = {"kind": "entry", "side": "long",
                                  "decision_mid": 100.0, "decision_ts": 1000.0}
        original = self.engine.handle

        def delayed(route, payload, **kwargs):
            if route == "/cancel":
                return 500, {"error": "injected"}
            result = original(route, payload, **kwargs)
            if route == "/evaluate":
                self.clock.sleep(6.0)
            return result

        with patch.object(self.engine, "handle", side_effect=delayed):
            session.run()
        self.assertIn("cancellation rejected", session.error)
        self.assertIsNone(session.broker.position)
        self.assertEqual(len(self.engine.core.in_flight), 1)

    def test_book_at_freshness_boundary_remains_usable(self):
        session = self.make_session(stale_action_sec=10.0)
        session.pending_action = {"kind": "entry", "side": "long",
                                  "decision_mid": 100.0, "decision_ts": 1000.0}
        with self.delay_approval(5.0):
            session._tick(io.StringIO())
        self.assertIsNotNone(session.broker.position)
        self.assertEqual(self.engine.core.in_flight, {})
        self.assertFalse(self.engine.core.fault_halted)

    def test_exit_does_not_use_book_aged_during_approval(self):
        session = self.make_session(duration=20.0)
        session.pending_action = {
            "kind": "entry", "side": "long", "decision_mid": 100.0,
            "decision_ts": 1000.0,
        }
        session._tick(io.StringIO())
        quantity = session.broker.position.qty
        session.pending_action = {
            "kind": "exit", "exit_reason": "TEST", "decision_mid": 100.0,
            "decision_ts": 1000.0,
        }
        with self.delay_approval(6.0):
            session.run()
        self.assertIn("PAPER_BOOK_STALE_BEFORE_FILL", session.error)
        self.assertEqual(session.broker.position.qty, quantity)
        self.assertEqual(session.trades, [])
        self.assertTrue(self.engine.core.fault_halted)

    def test_shutdown_retries_after_book_ages_during_approval(self):
        session = self.make_session(max_feed_gap_sec=3.0)
        session.pending_action = {
            "kind": "entry", "side": "long", "decision_mid": 100.0,
            "decision_ts": 1000.0,
        }
        session._tick(io.StringIO())
        original_handle = self.engine.handle
        evaluations = []

        def delay_first_approval(route, payload, **kwargs):
            result = original_handle(route, payload, **kwargs)
            if route == "/evaluate":
                evaluations.append(route)
                if len(evaluations) == 1:
                    self.clock.sleep(6.0)
            return result

        with patch.object(self.engine, "handle", side_effect=delay_first_approval):
            session._close_at_end(io.StringIO())
        self.assertEqual(len(evaluations), 2)
        self.assertIn("PAPER_BOOK_STALE_BEFORE_FILL", session.ticks[-2]["error"])
        self.assertIsNone(session.broker.position)
        self.assertEqual(len(session.trades), 1)
        self.assertFalse(self.engine.core.fault_halted)
        self.assertIsNone(session.error)


if __name__ == "__main__":
    unittest.main()
