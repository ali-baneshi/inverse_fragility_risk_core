"""Regression checks for opening-fill exposure accounting."""

import json
import tempfile
import unittest
from pathlib import Path

from examples.adapter_example import GuardedExchange
from inverse_fragility.forensics import analyze_audit_log
from inverse_fragility.risk_core import RiskConfig, RiskCore, TradeIntent
from inverse_fragility.sidecar import SidecarEngine


class FilledNotionalTests(unittest.TestCase):
    def make_core(self, config=None):
        core = RiskCore(config or RiskConfig())
        core.register_sleeve("A", 10000.0)
        core.on_snapshot(1000.0, 10000.0, [])
        return core

    def test_adapter_accounts_for_execution_notional(self):
        class Exchange:
            def create_order(self, asset, side, qty, expected_price, reduce_only):
                return {"status": "filled", "asset": asset, "side": side, "filled_qty": qty,
                        "fill_price": 200.0, "realized_pnl": 0.0, "raw_return": 0.0}

        core = RiskCore(RiskConfig())
        core.register_sleeve("A", 10000.0)
        core.on_snapshot(1000.0, 10000.0, [])
        guarded = GuardedExchange(Exchange(), core, "A", "venue", "USDC")

        first = guarded.create_order("BTC", "short", 1000.0, 100.0, now=1000.0)
        self.assertEqual(first["decision"].approved_notional, 1000.0)
        self.assertEqual(core.positions[0].notional, 2000.0)
        second = guarded.create_order("BTC", "short", 2000.0, 200.0, now=1000.0)
        self.assertEqual(second["decision"].approved_notional, 1000.0)
        self.assertEqual(sum(position.notional for position in core.positions), 3000.0)

    def test_opening_fill_uses_greater_of_reservation_and_execution(self):
        for side in ("long", "short"):
            for actual, recorded in ((500.0, 1000.0), (1500.0, 1500.0)):
                with self.subTest(side=side, actual=actual):
                    core = self.make_core()
                    intent = TradeIntent("A", "BTC", "venue", "USDC", side, 1000.0)
                    decision = core.evaluate(intent, 1000.0)
                    core.on_fill(decision.order_id, "A", 0.0, 0.0, 1000.0,
                                 is_close=False, counts_for_canary=False,
                                 filled_notional=actual)
                    self.assertEqual(core.positions[0].notional, recorded)
                    self.assertFalse(core.in_flight)

    def test_price_survival_capacity_uses_filled_notional(self):
        core = self.make_core(RiskConfig(max_s_struct=1.0, vol_floor=0.04))
        intent = TradeIntent("A", "BTC", "venue", "USDC", "long", 1000.0)
        first = core.evaluate(intent, 1000.0)
        core.on_fill(first.order_id, "A", 0.0, 0.0, 1000.0,
                     is_close=False, counts_for_canary=False, filled_notional=2000.0)
        second = core.evaluate(TradeIntent("A", "BTC", "venue", "USDC", "long", 4000.0), 1000.0)
        self.assertEqual(second.action, "RESIZE")
        self.assertEqual(second.approved_notional, 2000.0)
        self.assertEqual(second.reason, "CAPPED_BY_S_PRICE")

    def test_fill_over_structural_limit_blocks_entries_but_not_exits(self):
        core = self.make_core()
        intent = TradeIntent("A", "BTC", "venue", "USDC", "long", 1000.0)
        decision = core.evaluate(intent, 1000.0)
        core.on_fill(decision.order_id, "A", 0.0, 0.0, 1000.0,
                     is_close=False, counts_for_canary=False, filled_notional=3500.0)
        self.assertEqual(core.evaluate(intent, 1000.0).reason, "STRUCTURAL_BULKHEAD_FULL")
        exit_intent = TradeIntent("A", "BTC", "venue", "USDC", "short", 100.0, reduce_only=True)
        self.assertEqual(core.evaluate(exit_intent, 1000.0).action, "ALLOW")

    def test_invalid_opening_notional_halts_without_settling(self):
        for value in (None, 0.0, -1.0, float("nan"), float("inf"), True, "1000"):
            with self.subTest(value=value):
                core = self.make_core()
                decision = core.evaluate(TradeIntent("A", "BTC", "venue", "USDC", "long", 1000.0), 1000.0)
                with self.assertRaises(ValueError):
                    core.on_fill(decision.order_id, "A", -1.0, 0.0, 1000.0,
                                 is_close=False, counts_for_canary=False, filled_notional=value)
                self.assertTrue(core.fault_halted)
                self.assertIn(decision.order_id, core.in_flight)
                self.assertEqual(core.sleeves["A"].equity, 10000.0)
                self.assertFalse(core.positions)

    def test_sidecar_persists_and_audits_fill_and_allows_funding(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path, audit_path = Path(tmp) / "state.json", Path(tmp) / "audit.jsonl"
            engine = SidecarEngine(state_path, audit_path, clock=lambda: 1000.0)
            engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)
            engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []}, now=1000.0)
            _, decision = engine.handle("/evaluate", {"intent": {
                "strategy_id": "A", "asset": "BTC", "venue": "venue", "collateral": "USDC",
                "side": "short", "desired_notional": 1000.0,
            }}, now=1000.0)
            code, _ = engine.handle("/fill", {
                "order_id": decision["order_id"], "strategy_id": "A", "realized_pnl": 0.0,
                "raw_return": 0.0, "is_close": False, "counts_for_canary": False,
                "filled_notional": 2000.0,
            }, now=1000.0)
            self.assertEqual(code, 200)
            self.assertEqual(engine.core.positions[0].notional, 2000.0)
            record = json.loads(audit_path.read_text().splitlines()[-1])
            self.assertEqual(record["filled_notional"], 2000.0)
            self.assertTrue(analyze_audit_log(audit_path).chain_valid)
            code, _ = engine.handle("/fill", {
                "strategy_id": "A", "realized_pnl": 1.0, "raw_return": 0.0,
                "is_close": False, "counts_for_canary": False,
                "cashflow_producer": "test-funding", "cashflow_sequence": 1,
            }, now=1000.0)
            self.assertEqual(code, 200)
            self.assertEqual(engine.core.sleeves["A"].equity, 10001.0)
            engine.close()

    def test_missing_sidecar_notional_persists_fault_and_reservation(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path, audit_path = Path(tmp) / "state.json", Path(tmp) / "audit.jsonl"
            engine = SidecarEngine(state_path, audit_path, clock=lambda: 1000.0)
            engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)
            engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []}, now=1000.0)
            _, decision = engine.handle("/evaluate", {"intent": {
                "strategy_id": "A", "asset": "BTC", "venue": "venue", "collateral": "USDC",
                "side": "long", "desired_notional": 1000.0,
            }}, now=1000.0)
            code, _ = engine.handle("/fill", {
                "order_id": decision["order_id"], "strategy_id": "A", "realized_pnl": -1.0,
                "raw_return": 0.0, "is_close": False, "counts_for_canary": False,
            }, now=1000.0)
            self.assertEqual(code, 400)
            engine.close()
            restarted = SidecarEngine(state_path, audit_path, clock=lambda: 1000.0)
            self.assertTrue(restarted.core.fault_halted)
            self.assertIn(decision["order_id"], restarted.core.in_flight)
            self.assertEqual(restarted.core.sleeves["A"].equity, 10000.0)
            restarted.close()


if __name__ == "__main__":
    unittest.main()
