"""A paper run must not report success while shutdown exposure remains."""

import io
import signal
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from inverse_fragility.forensics import analyze_audit_log
from inverse_fragility.hyperliquid_paper import PaperSession, StopRequest
from inverse_fragility.sidecar import SidecarEngine
from tests.test_fault_injection import _FakeClock, _paper_config
from tests.test_paper_tick_accounting import DepthClient


class PaperCloseOutcomeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.engine = SidecarEngine(root / "state.json", root / "audit.jsonl")
        self.addCleanup(self.engine.close)
        self.assertEqual(self.engine.handle("/register_sleeve", {
            "strategy_id": "A", "equity": 10000.0,
        }, now=999.0)[0], 200)
        self.clock = _FakeClock(1000.0)
        self.client = DepthClient(self.clock)
        self.session = PaperSession(
            self.engine, self.client,
            _paper_config(self.temporary.name, fee_bps=5.0, duration=0.5),
            root / "ticks.jsonl", clock=self.clock, sleep=self.clock.sleep,
        )
        self.session.pending_action = {
            "kind": "entry", "side": "long", "decision_mid": 100.0,
            "decision_ts": 1000.0,
        }
        self.session._tick(io.StringIO())
        self.initial_quantity = self.session.broker.position.qty

    def test_partial_shutdown_is_reported_as_error_with_remaining_exposure(self):
        self.client.bid_qty = self.initial_quantity * 0.1
        self.session.run()
        self.assertIsNotNone(self.session.error)
        self.assertIn("end_of_run_unclosed_exposure", self.session.error)
        self.assertAlmostEqual(self.session.broker.position.qty, self.initial_quantity * 0.7, places=10)
        self.assertEqual(len(self.session.trades), 0)
        self.assertTrue(self.engine.core.fault_halted)
        self.assertEqual(analyze_audit_log(self.engine.audit_path).fault_halts, 1)
        closes = [tick for tick in self.session.ticks if tick.get("end_of_run")]
        self.assertEqual(len(closes), 3)
        self.assertTrue(all(tick["action"]["partial"] for tick in closes))
        self.assertAlmostEqual(
            self.engine.core.sleeves["A"].unrealized_pnl,
            self.session.broker.mark(self.client.mid)[1], places=10,
        )

    def test_complete_shutdown_after_partial_fill_remains_successful(self):
        self.client.bid_qty = self.initial_quantity * 0.6
        self.session.run()
        self.assertIsNone(self.session.error)
        self.assertIsNone(self.session.broker.position)
        self.assertFalse(self.engine.core.fault_halted)
        self.assertEqual(len(self.session.trades), 1)
        closes = [tick for tick in self.session.ticks if tick.get("end_of_run")]
        self.assertEqual(len(closes), 2)
        self.assertTrue(closes[0]["action"]["partial"])
        self.assertFalse(closes[1]["action"]["partial"])
        self.assertEqual(self.session.trades[0]["exit_fill_count"], 2)
        self.assertEqual(self.session.trades[0]["partial_exit_fill_count"], 1)
        self.assertNotIn("partial_exit_fills", self.session.trades[0])
        self.assertAlmostEqual(
            self.session.broker.cash - 10000.0,
            self.session.trades[0]["net_pnl"], places=7,
        )

    def test_frozen_shutdown_book_cannot_fill_the_same_depth_twice(self):
        self.client.bid_qty = self.initial_quantity * 0.6
        frozen_timestamp = self.session.last_exchange_time_ms
        fetch = self.client.fetch_book
        with patch.object(self.client, "fetch_book", side_effect=lambda coin: replace(
            fetch(coin), exchange_time_ms=frozen_timestamp
        )):
            self.session._close_at_end(io.StringIO())
        self.assertIsNotNone(self.session.broker.position)
        self.assertAlmostEqual(self.session.broker.position.qty, self.initial_quantity * 0.4)
        self.assertIn("BOOK_DEPTH_ALREADY_CONSUMED", self.session.error)
        self.assertTrue(self.engine.core.fault_halted)
        self.assertEqual(self.session.close_sequence, 1)
        self.assertEqual(len(self.session.trades), 0)

    def test_shutdown_retries_after_frozen_book_advances(self):
        self.client.bid_qty = self.initial_quantity * 0.6
        frozen_timestamp = self.session.last_exchange_time_ms
        fetch = self.client.fetch_book
        calls = []

        def fetch_with_advance(coin):
            calls.append(coin)
            book = fetch(coin)
            return replace(book, exchange_time_ms=frozen_timestamp) if len(calls) < 3 else book

        with patch.object(self.client, "fetch_book", side_effect=fetch_with_advance):
            self.session._close_at_end(io.StringIO())
        self.assertEqual(len(calls), 3)
        self.assertIsNone(self.session.error)
        self.assertIsNone(self.session.broker.position)
        self.assertEqual(self.session.close_sequence, 2)
        self.assertAlmostEqual(self.session.broker.cash - 10000.0,
                               self.session.trades[0]["net_pnl"], places=7)

    def test_shutdown_partial_keeps_preexisting_decision_reference(self):
        self.session.pending_action = {
            "kind": "exit", "exit_reason": "TEST", "decision_mid": 100.0,
            "decision_ts": self.clock.now - 11.0,
        }
        self.client.mid = 90.0
        self.client.bid_qty = self.initial_quantity * 0.6
        def next_book(seconds):
            self.clock.sleep(seconds)
            self.client.mid = 89.0
            self.client.bid_qty = 100.0
        self.session.sleep = next_book
        self.session._close_at_end(io.StringIO())
        self.assertIsNone(self.session.error)
        actions = [tick["action"] for tick in self.session.ticks if tick.get("end_of_run")]
        self.assertEqual([action["decision_mid"] for action in actions], [100.0, 100.0])
        self.assertGreater(actions[1]["stale_delay_sec"], actions[0]["stale_delay_sec"])
        self.assertAlmostEqual(actions[1]["outage_gap_bps"], -1100.0)
        self.assertEqual([fill["decision_mid"] for fill in self.session.trades[0]["exit_fills"]], [100.0, 100.0])

    def test_shutdown_initial_reference_survives_partial_retry(self):
        self.session.pending_action = None
        self.client.mid = 90.0
        self.client.bid_qty = self.initial_quantity * 0.6
        def next_book(seconds):
            self.clock.sleep(seconds)
            self.client.mid = 89.0
            self.client.bid_qty = 100.0
        self.session.sleep = next_book
        self.session._close_at_end(io.StringIO())
        self.assertIsNone(self.session.error)
        self.assertEqual([fill["decision_mid"] for fill in self.session.trades[0]["exit_fills"]], [90.0, 90.0])

    def test_shutdown_evidence_failure_halts_without_filling_or_retrying(self):
        with patch.object(self.session, "_record_execution_attempt", side_effect=OSError("disk full")) as record:
            self.session._close_at_end(io.StringIO())
        self.assertEqual(record.call_count, 1)
        self.assertIn("disk full", self.session.error)
        self.assertTrue(self.engine.core.fault_halted)
        self.assertEqual(self.session.broker.position.qty, self.initial_quantity)

    def test_fault_write_failure_is_reported_without_claiming_durable_halt(self):
        self.client.bid_qty = self.initial_quantity * 0.1
        with patch.object(self.engine, "mark_fault", return_value=(500, {"error": "injected"})):
            self.session.run()
        self.assertIn("fault could not be recorded", self.session.error)
        self.assertIsNotNone(self.session.broker.position)
        self.assertFalse(self.engine.core.fault_halted)
        self.assertEqual(analyze_audit_log(self.engine.audit_path).fault_halts, 0)

    def _assert_lost_close_response_stops(self, *, mid, depth_fraction):
        self.client.mid = mid
        self.client.bid_qty = self.initial_quantity * depth_fraction
        actual_handle = self.engine.handle
        closes = []

        def lose_response(route, body, **kwargs):
            result = actual_handle(route, body, **kwargs)
            if route == "/fill" and body.get("is_close"):
                closes.append(body["realized_pnl"])
                raise ConnectionError("injected response loss after commit")
            return result

        with patch.object(self.engine, "handle", side_effect=lose_response):
            self.session._close_at_end(io.StringIO())
        self.assertEqual(len(closes), 1)
        self.assertIn("response loss", self.session.error)
        self.assertTrue(self.engine.core.fault_halted)
        self.assertIsNotNone(self.session.broker.position)
        self.assertNotAlmostEqual(self.session.broker.cash, self.engine.core.sleeves["A"].equity)
        self.assertEqual(len([tick for tick in self.session.ticks if tick.get("end_of_run")]), 1)

    def test_lost_response_after_profitable_close_is_not_retried(self):
        self._assert_lost_close_response_stops(mid=101.0, depth_fraction=2.0)

    def test_lost_response_after_losing_close_is_not_retried(self):
        self._assert_lost_close_response_stops(mid=99.0, depth_fraction=2.0)

    def test_lost_response_after_partial_close_is_not_retried(self):
        self._assert_lost_close_response_stops(mid=101.0, depth_fraction=0.6)

    def test_malformed_committed_close_response_faults_without_retry(self):
        actual_handle = self.engine.handle
        closes = []

        def malformed_response(route, body, **kwargs):
            result = actual_handle(route, body, **kwargs)
            if route == "/fill" and body.get("is_close"):
                closes.append(body)
                return 200, None
            return result

        with patch.object(self.engine, "handle", side_effect=malformed_response):
            self.session._close_at_end(io.StringIO())
        self.assertEqual(len(closes), 1)
        self.assertIn("malformed fill response", self.session.error)
        self.assertTrue(self.engine.core.fault_halted)
        self.assertIsNotNone(self.session.broker.position)

    def test_ambiguous_close_with_fault_write_failure_still_stops(self):
        actual_handle = self.engine.handle
        closes = []

        def lose_response(route, body, **kwargs):
            result = actual_handle(route, body, **kwargs)
            if route == "/fill" and body.get("is_close"):
                closes.append(body)
                raise ConnectionError("lost response")
            return result

        with patch.object(self.engine, "handle", side_effect=lose_response), patch.object(
            self.engine, "mark_fault", return_value=(500, {"error": "disk failure"})
        ):
            self.session._close_at_end(io.StringIO())
        self.assertEqual(len(closes), 1)
        self.assertIn("shutdown fault could not be recorded", self.session.error)
        self.assertFalse(self.engine.core.fault_halted)
        self.assertIsNotNone(self.session.broker.position)

    def test_lost_snapshot_response_stops_without_dispatching_close(self):
        actual_handle = self.engine.handle
        closes = []

        def lose_response(route, body, **kwargs):
            result = actual_handle(route, body, **kwargs)
            if route == "/snapshot":
                raise ConnectionError("lost snapshot response")
            if route == "/fill" and body.get("is_close"):
                closes.append(body)
            return result

        with patch.object(self.engine, "handle", side_effect=lose_response):
            self.session._close_at_end(io.StringIO())
        self.assertEqual(closes, [])
        self.assertIn("lost snapshot response", self.session.error)
        self.assertTrue(self.engine.core.fault_halted)
        self.assertEqual(len([tick for tick in self.session.ticks if tick.get("end_of_run")]), 1)

    def test_small_cash_mismatch_fails_even_below_general_tolerance(self):
        self.session.broker.apply_drift(0.01)
        self.assertFalse(self.engine.core.recon_mismatch)
        with self.assertRaisesRegex(RuntimeError, "PAPER_LEDGER_MISMATCH"):
            self.session._tick(io.StringIO())
        self.assertTrue(self.engine.core.fault_halted)

    def test_finalization_reports_small_cash_mismatch(self):
        self.session.broker.apply_drift(0.01)
        self.session.cfg = replace(self.session.cfg, duration=0.0)
        self.session.run()
        self.assertIn("PAPER_LEDGER_MISMATCH", self.session.error)
        self.assertTrue(self.engine.core.fault_halted)

    def test_shutdown_ledger_mismatch_does_not_retry_or_close(self):
        self.session.broker.apply_drift(0.01)
        self.session._close_at_end(io.StringIO())
        self.assertIn("PAPER_LEDGER_MISMATCH", self.session.error)
        self.assertTrue(self.engine.core.fault_halted)
        self.assertIsNotNone(self.session.broker.position)
        self.assertEqual(len([tick for tick in self.session.ticks if tick.get("end_of_run")]), 1)

    def test_shutdown_does_not_retry_after_concurrent_fault(self):
        def fault_then_fail(coin):
            self.engine.mark_fault("injected fault", now=self.clock())
            raise ConnectionError("book unavailable")

        with patch.object(self.client, "fetch_book", side_effect=fault_then_fail) as fetch:
            self.session._close_at_end(io.StringIO())
        self.assertEqual(fetch.call_count, 1)
        self.assertTrue(self.engine.core.fault_halted)
        self.assertIsNotNone(self.session.broker.position)
        self.assertIn("book unavailable", self.session.error)

    def test_signal_finishes_current_tick_and_closes_exposure(self):
        request = StopRequest()
        self.session.stop_request = request
        self.session.cfg = replace(self.session.cfg, duration=100.0, poll_sec=20.0)

        def stop_during_wait(seconds):
            self.clock.sleep(seconds)
            request.handle(signal.SIGTERM, None)

        self.session.sleep = stop_during_wait
        self.session.run()
        self.assertIsNone(self.session.error)
        self.assertEqual(self.session.stop_signal, signal.SIGTERM)
        self.assertLess(self.session.ended_at - self.session.started_at, 1.0)
        self.assertIsNone(self.session.broker.position)
        self.assertEqual(len(self.session.trades), 1)
        self.assertEqual(self.session.trades[0]["exit_fill_count"], 1)
        self.assertEqual(self.session.trades[0]["partial_exit_fill_count"], 0)
        self.assertTrue(analyze_audit_log(self.engine.audit_path).chain_valid)

    def test_signal_with_insufficient_depth_fails_and_preserves_exposure(self):
        request = StopRequest()
        request.handle(signal.SIGINT, None)
        request.handle(signal.SIGTERM, None)
        self.session.stop_request = request
        self.client.bid_qty = self.initial_quantity * 0.1
        self.session.run()
        self.assertEqual(self.session.stop_signal, signal.SIGINT)
        self.assertIn("end_of_run_unclosed_exposure", self.session.error)
        self.assertIsNotNone(self.session.broker.position)
        self.assertTrue(self.engine.core.fault_halted)
        self.assertEqual(len([tick for tick in self.session.ticks if tick.get("end_of_run")]), 3)


if __name__ == "__main__":
    unittest.main()
