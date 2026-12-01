"""Missing funding evidence must not become a fabricated settlement."""

import io
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from inverse_fragility.forensics import analyze_audit_log
from inverse_fragility.hyperliquid_paper import PaperSession
from inverse_fragility.sidecar import SidecarEngine
from tests.test_fault_injection import _FakeClock, _book, _paper_config
from tests.test_paper_tick_accounting import DepthClient


class FundingClient(DepthClient):
    def __init__(self, clock):
        super().__init__(clock)
        self.fail_context = False

    def fetch_context(self, coin):
        if self.fail_context:
            raise ConnectionError("scripted context outage")
        return super().fetch_context(coin)


class PaperFundingGuardTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.audit = root / "audit.jsonl"
        self.engine = SidecarEngine(root / "state.json", self.audit)
        self.addCleanup(self.engine.close)
        self.assertEqual(self.engine.handle("/register_sleeve", {
            "strategy_id": "A", "equity": 10000.0,
        }, now=3598.0)[0], 200)
        self.clock = _FakeClock(3599.0)
        self.client = FundingClient(self.clock)
        self.session = PaperSession(
            self.engine, self.client,
            _paper_config(self.temporary.name, context_stale_sec=60.0),
            root / "ticks.jsonl", clock=self.clock, sleep=self.clock.sleep,
        )
        self.session.pending_action = {
            "kind": "entry", "side": "long", "decision_mid": 100.0,
            "decision_ts": 3599.0,
        }
        self.session._tick(io.StringIO())
        self.assertIsNotNone(self.session.broker.position)
        self.assertEqual(self.session.last_funding_hour, 0)

    def boundary_book(self, timestamp):
        return _book(timestamp, 99.95, 100.05, ((99.95, 100.0),), ((100.05, 100.0),))

    def assert_funding_failure(self, timestamp, reason):
        cash_before = self.session.broker.cash
        core_before = self.engine.core.sleeves["A"].equity
        self.clock.now = timestamp
        with self.assertRaisesRegex(RuntimeError, reason):
            self.session._apply_hourly_funding(self.boundary_book(timestamp))
        self.assertEqual(self.session.last_funding_hour, 0)
        self.assertEqual(self.session.broker.cash, cash_before)
        self.assertEqual(self.engine.core.sleeves["A"].equity, core_before)
        self.assertEqual(self.session.funding_fills, 0)
        self.assertTrue(self.engine.core.fault_halted)
        self.assertEqual(analyze_audit_log(self.audit).fault_halts, 1)

    def test_stale_context_does_not_book_funding_or_advance_cursor(self):
        self.session.last_context = replace(self.session.last_context, received_at=999.0)
        self.assert_funding_failure(3600.0, "FUNDING_CONTEXT_STALE")

    def test_missing_context_does_not_book_funding_or_advance_cursor(self):
        self.session.last_context = None
        self.assert_funding_failure(3600.0, "FUNDING_CONTEXT_UNAVAILABLE")

    def test_future_context_does_not_book_funding_or_advance_cursor(self):
        self.session.last_context = replace(self.session.last_context, received_at=3601.0)
        self.assert_funding_failure(3600.0, "FUNDING_CONTEXT_FUTURE")

    def test_multiple_hour_gap_is_not_silently_skipped(self):
        self.session.last_context = replace(self.session.last_context, received_at=7201.0)
        self.assert_funding_failure(7201.0, "FUNDING_CONTEXT_GAP")

    def test_invalid_context_time_is_not_booked(self):
        self.session.last_context = replace(self.session.last_context, received_at=float("nan"))
        self.assert_funding_failure(3600.0, "FUNDING_CONTEXT_INVALID")

    def test_invalid_rate_is_not_booked(self):
        self.session.last_context = replace(self.session.last_context, funding_hourly=float("inf"))
        self.assert_funding_failure(3600.0, "FUNDING_RATE_INVALID")

    def test_unrepresentable_estimated_funding_is_not_booked(self):
        self.session.last_context = replace(
            self.session.last_context, received_at=3599.0, funding_hourly=1e-25,
        )
        self.assert_funding_failure(3600.0, "PAPER_CASHFLOW_UNREPRESENTABLE")

    def test_overflowing_estimated_funding_faults_and_survives_restart(self):
        self.session.last_context = replace(
            self.session.last_context, received_at=3599.0, funding_hourly=1e308,
        )
        self.assert_funding_failure(3600.0, "PAPER_CASHFLOW_UNREPRESENTABLE")
        self.assertEqual(self.engine.core.fault_reason, "PAPER_CASHFLOW_UNREPRESENTABLE")
        state_path = self.engine.state_path
        self.engine.close()
        with SidecarEngine(state_path, self.audit, clock=lambda: 3600.0) as restarted:
            self.assertTrue(restarted.core.fault_halted)
            self.assertEqual(restarted.core.fault_reason, "PAPER_CASHFLOW_UNREPRESENTABLE")
            self.assertNotIn("paper-funding", restarted.core.cashflow_streams)

    def test_negative_overflowing_estimated_funding_is_not_booked(self):
        self.session.last_context = replace(
            self.session.last_context, received_at=3599.0, funding_hourly=-1e308,
        )
        self.assert_funding_failure(3600.0, "PAPER_CASHFLOW_UNREPRESENTABLE")

    def test_strict_mode_halts_without_estimated_settlement(self):
        self.session.cfg = replace(self.session.cfg, allow_estimated_funding=False)
        self.session.last_context = replace(
            self.session.last_context, received_at=3599.0, funding_hourly=-0.0002,
        )
        self.assert_funding_failure(3600.0, "FUNDING_SETTLEMENT_UNRESOLVED")
        self.assertIsNotNone(self.session.broker.position)

    def test_strict_mode_advances_an_unexposed_hour(self):
        self.session.cfg = replace(self.session.cfg, allow_estimated_funding=False)
        self.session.broker.position = None
        self.assertEqual(self.session._apply_hourly_funding(self.boundary_book(3600.0)), 0.0)
        self.assertEqual(self.session.last_funding_hour, 1)
        self.assertFalse(self.engine.core.fault_halted)

    def test_context_outage_at_boundary_stops_session_with_open_position(self):
        self.clock.now = 3600.0
        self.session.last_context = replace(self.session.last_context, received_at=999.0)
        self.session.last_context_at = 999.0
        self.client.fail_context = True
        self.session.run()
        self.assertIn("FUNDING_CONTEXT_STALE", self.session.error)
        self.assertIsNotNone(self.session.broker.position)
        self.assertEqual(self.session.last_funding_hour, 0)
        self.assertEqual(self.session.funding_fills, 0)
        self.assertTrue(self.engine.core.fault_halted)
        self.assertEqual(analyze_audit_log(self.audit).fault_halts, 1)

    def test_fresh_context_at_boundary_is_accepted(self):
        self.session.last_context = replace(
            self.session.last_context, received_at=3540.0, funding_hourly=0.0002,
        )
        self.clock.now = 3600.0
        amount = self.session._apply_hourly_funding(self.boundary_book(3600.0))
        expected = -self.session.broker.position.qty * 100.0 * 0.0002
        self.assertAlmostEqual(amount, expected, places=12)
        self.assertEqual(self.session.last_funding_hour, 1)
        self.assertAlmostEqual(self.session.broker.funding_total, expected, places=12)
        self.assertFalse(self.engine.core.fault_halted)

    def test_error_response_after_committed_funding_faults_without_broker_booking(self):
        self.session.last_context = replace(
            self.session.last_context, received_at=3599.0, funding_hourly=0.0002,
        )
        self.clock.now = 3600.0
        cash_before = self.session.broker.cash
        core_before = self.engine.core.sleeves["A"].equity
        actual_handle = self.engine.handle

        def fail_after_commit(route, payload, **kwargs):
            result = actual_handle(route, payload, **kwargs)
            if route == "/fill" and payload.get("cashflow_producer"):
                self.assertEqual(result[0], 200)
                return 500, {"error": "injected post-commit failure"}
            return result

        with patch.object(self.engine, "handle", side_effect=fail_after_commit):
            with self.assertRaisesRegex(RuntimeError, "PAPER_FUNDING_FILL_AMBIGUOUS.*funding fill rejected"):
                self.session._apply_hourly_funding(self.boundary_book(3600.0))
        self.assertTrue(self.engine.core.fault_halted)
        self.assertEqual(self.session.broker.cash, cash_before)
        self.assertNotEqual(self.engine.core.sleeves["A"].equity, core_before)
        self.assertEqual(self.session.funding_fills, 0)
        self.assertEqual(self.session.last_funding_hour, 0)

    def test_replayed_funding_never_books_broker_twice(self):
        self.session.last_context = replace(
            self.session.last_context, received_at=3599.0, funding_hourly=0.0002,
        )
        self.clock.now = 3600.0
        quantity = self.session.broker.position.qty
        amount = -quantity * 100.0 * 0.0002
        code, payload = self.engine.handle("/fill", {
            "strategy_id": "A", "realized_pnl": amount, "raw_return": 0.0,
            "is_close": False, "counts_for_canary": False,
            "cashflow_producer": "paper-funding", "cashflow_sequence": 1,
        }, now=3600.0)
        self.assertEqual(code, 200, payload)
        cash_before = self.session.broker.cash
        with self.assertRaisesRegex(RuntimeError, "PAPER_FUNDING_REPLAY_AMBIGUOUS"):
            self.session._apply_hourly_funding(self.boundary_book(3600.0))
        self.assertEqual(self.session.broker.cash, cash_before)
        self.assertEqual(self.session.last_funding_hour, 0)
        self.assertEqual(self.session.funding_fills, 0)
        self.assertTrue(self.engine.core.fault_halted)

    def test_malformed_funding_response_faults_after_committed_cashflow(self):
        self.session.last_context = replace(
            self.session.last_context, received_at=3599.0, funding_hourly=0.0002,
        )
        self.clock.now = 3600.0
        actual_handle = self.engine.handle

        def malformed_response(route, body, **kwargs):
            result = actual_handle(route, body, **kwargs)
            return (200, None) if route == "/fill" else result

        cash_before = self.session.broker.cash
        with patch.object(self.engine, "handle", side_effect=malformed_response):
            with self.assertRaisesRegex(RuntimeError, "PAPER_FUNDING_FILL_AMBIGUOUS"):
                self.session._apply_hourly_funding(self.boundary_book(3600.0))
        self.assertTrue(self.engine.core.fault_halted)
        self.assertEqual(self.session.broker.cash, cash_before)
        self.assertNotEqual(self.engine.core.sleeves["A"].equity, cash_before)
        self.assertEqual(self.session.last_funding_hour, 0)


if __name__ == "__main__":
    unittest.main()
