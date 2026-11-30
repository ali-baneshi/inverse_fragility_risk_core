"""A paper run must not report success while shutdown exposure remains."""

import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from forensics import analyze_audit_log
from hyperliquid_paper import PaperSession
from sidecar import SidecarEngine
from test_fault_injection import _FakeClock, _paper_config
from test_paper_tick_accounting import DepthClient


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
        self.assertAlmostEqual(
            self.session.broker.cash - 10000.0,
            self.session.trades[0]["net_pnl"], places=7,
        )

    def test_fault_write_failure_is_reported_without_claiming_durable_halt(self):
        self.client.bid_qty = self.initial_quantity * 0.1
        with patch.object(self.engine, "mark_fault", return_value=(500, {"error": "injected"})):
            self.session.run()
        self.assertIn("fault could not be recorded", self.session.error)
        self.assertIsNotNone(self.session.broker.position)
        self.assertFalse(self.engine.core.fault_halted)
        self.assertEqual(analyze_audit_log(self.engine.audit_path).fault_halts, 0)


if __name__ == "__main__":
    unittest.main()
