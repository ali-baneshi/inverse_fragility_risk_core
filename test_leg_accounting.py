"""Per-position mark validation for multi-leg sleeves."""

import tempfile
import unittest
from pathlib import Path

from risk_core import Position, RiskCore
from sidecar import SidecarEngine


class LegAccountingTests(unittest.TestCase):
    def marked_core(self):
        core = RiskCore()
        core.register_sleeve("strategy", 10000.0)
        positions = [
            Position("strategy", "BTC", "venue", "USDC", "long", 1000.0,
                     position_id="loss", unrealized_pnl=-100.0),
            Position("strategy", "ETH", "venue", "USDC", "short", 1000.0,
                     position_id="gain", unrealized_pnl=100.0),
        ]
        core.on_snapshot(1000.0, 10000.0, positions,
                         sleeve_unrealized_pnl={"strategy": 0.0})
        return core

    def test_zero_net_mark_allows_valid_identified_leg_release(self):
        core = self.marked_core()
        core.on_fill(None, "strategy", 100.0, 0.1, 1001.0,
                     released_unrealized_pnl=100.0, position_id="gain")
        self.assertEqual(core.sleeves["strategy"].equity, 10100.0)
        self.assertEqual(core.sleeves["strategy"].unrealized_pnl, -100.0)
        self.assertEqual(core.confirmed_total_equity, 10000.0)
        self.assertFalse(core.fault_halted)

    def test_partial_release_cannot_exceed_remaining_leg_mark(self):
        core = self.marked_core()
        core.on_fill(None, "strategy", -60.0, -0.06, 1001.0,
                     counts_for_canary=False, released_unrealized_pnl=-60.0,
                     position_id="loss")
        self.assertEqual(core.sleeves["strategy"].equity, 9940.0)
        self.assertEqual(core.sleeves["strategy"].unrealized_pnl, 60.0)
        with self.assertRaises(ValueError):
            core.on_fill(None, "strategy", -50.0, -0.05, 1002.0,
                         counts_for_canary=False, released_unrealized_pnl=-50.0,
                         position_id="loss")
        self.assertEqual(core.sleeves["strategy"].equity, 9940.0)
        self.assertEqual(core.sleeves["strategy"].unrealized_pnl, 60.0)
        self.assertTrue(core.fault_halted)

    def test_unidentified_or_wrong_sign_release_fails_closed(self):
        for position_id, release in ((None, -10.0), ("missing", -10.0),
                                     ("gain", -10.0)):
            with self.subTest(position_id=position_id):
                core = self.marked_core()
                with self.assertRaises(ValueError):
                    core.on_fill(None, "strategy", -10.0, -0.01, 1001.0,
                                 released_unrealized_pnl=release,
                                 position_id=position_id)
                self.assertEqual(core.sleeves["strategy"].equity, 10000.0)
                self.assertEqual(core.sleeves["strategy"].unrealized_pnl, 0.0)
                self.assertTrue(core.fault_halted)

    def test_mismatched_leg_marks_and_duplicate_ids_reject_snapshot(self):
        for marks in ((-100.0, 99.0), (-100.0, 100.0)):
            core = RiskCore()
            core.register_sleeve("strategy", 10000.0)
            duplicate = marks[1] == 100.0
            positions = [
                Position("strategy", "BTC", "venue", "USDC", "long", 1000.0,
                         position_id="one", unrealized_pnl=marks[0]),
                Position("strategy", "ETH", "venue", "USDC", "short", 1000.0,
                         position_id="one" if duplicate else "two",
                         unrealized_pnl=marks[1]),
            ]
            with self.assertRaises(ValueError):
                core.on_snapshot(1000.0, 10000.0, positions,
                                 sleeve_unrealized_pnl={"strategy": 0.0})
            self.assertTrue(core.fault_halted)
            self.assertEqual(core.sleeves["strategy"].equity, 10000.0)

    def test_one_identified_leg_consumes_mark_even_without_explicit_id(self):
        core = RiskCore()
        core.register_sleeve("strategy", 10000.0)
        position = Position("strategy", "BTC", "venue", "USDC", "long", 1000.0,
                            position_id="only", unrealized_pnl=100.0)
        core.on_snapshot(1000.0, 10100.0, [position],
                         sleeve_unrealized_pnl={"strategy": 100.0})
        core.on_fill(None, "strategy", 60.0, 0.06, 1001.0,
                     counts_for_canary=False, released_unrealized_pnl=60.0)
        with self.assertRaises(ValueError):
            core.on_fill(None, "strategy", 50.0, 0.05, 1002.0,
                         counts_for_canary=False, released_unrealized_pnl=50.0,
                         position_id="only")
        self.assertEqual(core.sleeves["strategy"].equity, 10060.0)
        self.assertEqual(core.sleeves["strategy"].unrealized_pnl, 40.0)

    def test_position_mark_sum_overflow_fails_closed(self):
        core = RiskCore()
        core.register_sleeve("strategy", 10000.0)
        positions = [
            Position("strategy", "BTC", "venue", "USDC", "long", 1000.0,
                     position_id="one", unrealized_pnl=1e308),
            Position("strategy", "ETH", "venue", "USDC", "long", 1000.0,
                     position_id="two", unrealized_pnl=1e308),
        ]
        with self.assertRaises(ValueError):
            core.on_snapshot(1000.0, 10000.0, positions,
                             sleeve_unrealized_pnl={"strategy": 1e308})
        self.assertTrue(core.fault_halted)

    def test_completed_unidentified_close_releases_full_single_mark(self):
        core = RiskCore()
        core.register_sleeve("strategy", 10000.0)
        position = Position("strategy", "BTC", "venue", "USDC", "long", 1000.0)
        core.on_snapshot(1000.0, 10100.0, [position],
                         sleeve_unrealized_pnl={"strategy": 100.0})
        with self.assertRaises(ValueError):
            core.on_fill(None, "strategy", 0.0, 0.0, 1001.0,
                         released_unrealized_pnl=0.0)
        self.assertEqual(core.sleeves["strategy"].equity, 10000.0)
        self.assertEqual(core.sleeves["strategy"].unrealized_pnl, 100.0)
        self.assertTrue(core.fault_halted)

    def test_snapshot_rejects_overflowing_marked_equity_before_mutation(self):
        core = RiskCore()
        core.register_sleeve("strategy", 1e308)
        position = Position("strategy", "BTC", "venue", "USDC", "long", 1000.0,
                            position_id="one", unrealized_pnl=1e308)
        with self.assertRaises(ValueError):
            core.on_snapshot(1000.0, 1e308, [position],
                             sleeve_unrealized_pnl={"strategy": 1e308})
        self.assertIsNone(core.last_snapshot_ts)
        self.assertEqual(core.positions, [])
        self.assertEqual(core.sleeves["strategy"].unrealized_pnl, 0.0)
        self.assertTrue(core.fault_halted)

    def test_sidecar_routes_identified_leg_release(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with SidecarEngine(root / "state.json", root / "audit.jsonl") as engine:
                code, payload = engine.handle("/register_sleeve", {
                    "strategy_id": "strategy", "equity": 10000.0,
                }, now=999.0)
                self.assertEqual(code, 200, payload)
                positions = [
                    {"strategy_id": "strategy", "asset": asset, "venue": "venue",
                     "collateral": "USDC", "side": side, "notional": 1000.0,
                     "position_id": identity, "unrealized_pnl": mark}
                    for asset, side, identity, mark in (
                        ("BTC", "long", "loss", -100.0),
                        ("ETH", "short", "gain", 100.0),
                    )
                ]
                code, payload = engine.handle("/snapshot", {
                    "total_equity": 10000.0, "positions": positions,
                    "sleeve_unrealized_pnl": {"strategy": 0.0},
                }, now=1000.0)
                self.assertEqual(code, 200, payload)
                code, payload = engine.handle("/fill", {
                    "strategy_id": "strategy", "position_id": "gain",
                    "realized_pnl": 100.0, "raw_return": 0.1,
                    "released_unrealized_pnl": 100.0,
                }, now=1001.0)
                self.assertEqual(code, 200, payload)
                self.assertEqual(engine.core.sleeves["strategy"].equity, 10100.0)
                self.assertEqual(engine.core.sleeves["strategy"].unrealized_pnl, -100.0)
                self.assertFalse(engine.core.fault_halted)


if __name__ == "__main__":
    unittest.main()
