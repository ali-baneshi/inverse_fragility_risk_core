"""Paper ticks must report the account after each real simulated fill."""

import io
import tempfile
import unittest
from pathlib import Path

from hyperliquid_paper import PaperSession
from sidecar import SidecarEngine
from test_fault_injection import _FakeClock, _ScriptedClient, _book, _paper_config


class DepthClient(_ScriptedClient):
    def __init__(self, clock):
        super().__init__(clock, [100.0])
        self.mid = 100.0
        self.bid_qty = 100.0

    def fetch_book(self, coin):
        return _book(
            self.clock(), self.mid - 0.05, self.mid + 0.05,
            ((self.mid - 0.05, self.bid_qty),), ((self.mid + 0.05, 100.0),),
        )


class PaperTickAccountingTests(unittest.TestCase):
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
            _paper_config(self.temporary.name, fee_bps=5.0, lookback_sec=1000.0),
            root / "ticks.jsonl", clock=self.clock, sleep=self.clock.sleep,
        )
        self.output = io.StringIO()
        self.session.pending_action = {
            "kind": "entry", "side": "long", "decision_mid": 100.0,
            "decision_ts": 1000.0,
        }

    def assert_tick_matches_account(self):
        tick = self.session.ticks[-1]
        notional, unrealized = self.session.broker.mark(self.client.mid)
        self.assertAlmostEqual(tick["broker_cash"], self.session.broker.cash, places=7)
        self.assertAlmostEqual(tick["unrealized_pnl"], unrealized, places=7)
        self.assertAlmostEqual(tick["confirmed_equity"], self.session.broker.cash + unrealized, places=7)
        self.assertAlmostEqual(self.session.equity_curve[-1], self.session.broker.cash + unrealized, places=7)
        sleeve = self.engine.core.sleeves["A"]
        self.assertAlmostEqual(sleeve.unrealized_pnl, unrealized, places=7)
        self.assertEqual(bool(self.engine.core.positions), bool(notional))

    def test_entry_tick_reports_post_fill_fee_and_mark(self):
        self.session._tick(self.output)
        self.assertIsNotNone(self.session.broker.position)
        self.assertEqual(self.session.ticks[-1]["action"]["kind"], "entry")
        self.assert_tick_matches_account()

    def test_partial_and_complete_exit_ticks_report_post_fill_account(self):
        self.session._tick(self.output)
        quantity = self.session.broker.position.qty
        self.clock.now += 1.0
        self.client.mid = 101.0
        self.client.bid_qty = quantity / 2.0
        self.session.pending_action = {
            "kind": "exit", "exit_reason": "TEST", "decision_mid": 101.0,
            "decision_ts": self.clock.now,
        }
        self.session._tick(self.output)
        self.assertTrue(self.session.ticks[-1]["action"]["partial"])
        self.assert_tick_matches_account()

        self.clock.now += 1.0
        self.client.bid_qty = 100.0
        self.session._tick(self.output)
        self.assertIsNone(self.session.broker.position)
        self.assertFalse(self.session.ticks[-1]["action"]["partial"])
        self.assert_tick_matches_account()
        self.assertEqual(len(self.session.trades), 1)
        trade = self.session.trades[0]
        self.assertAlmostEqual(
            self.session.broker.cash - 10000.0, trade["net_pnl"], places=7,
        )


if __name__ == "__main__":
    unittest.main()
