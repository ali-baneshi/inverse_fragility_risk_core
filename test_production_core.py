"""Regressions for financial edge cases discovered in the production audit."""

import json
import tempfile
import unittest
from pathlib import Path

from risk_core import Position, RiskConfig, RiskCore, TradeIntent
from sidecar import SidecarEngine


class FinancialBoundaryTests(unittest.TestCase):
    def test_hedged_dollar_volatility_overflow_rejects_new_risk(self):
        for alpha in (0.0, 0.25, 1.0):
            with self.subTest(alpha=alpha):
                core = RiskCore(RiskConfig(hedge_alpha=alpha))
                core.register_sleeve("A", 10000.0)
                positions = [
                    Position("A", "BTC", "venue", "USDC", "long", 100.0),
                    Position("A", "ETH", "venue", "USDC", "short", 100.0),
                ]
                core.on_snapshot(1000.0, 10000.0, positions,
                                 sleeve_unrealized_pnl={"A": 0.0}, market_stress_mult=1e308)
                decision = core.evaluate(
                    TradeIntent("A", "BTC", "venue", "USDC", "long", 1000.0), 1001.0
                )
                self.assertEqual(decision.action, "REJECT")
                self.assertEqual(decision.reason, "NON_FINITE_PRICE_RISK")
                self.assertEqual(core.in_flight, {})
                self.assertEqual(core.positions, positions)

    def test_nonfinite_or_underflowed_effective_volatility_rejects_new_risk(self):
        for floor, stress, observed, horizon in (
            (0.03, 1e308, 1e308, 1.0),
            (5e-324, 1.0, 0.0, 1e-4),
        ):
            with self.subTest(floor=floor, stress=stress, horizon=horizon):
                core = RiskCore(RiskConfig(vol_floor=floor))
                core.register_sleeve("A", 10000.0)
                core.on_snapshot(1000.0, 10000.0, [], {"BTC": observed},
                                 market_stress_mult=stress)
                decision = core.evaluate(
                    TradeIntent("A", "BTC", "venue", "USDC", "long", 1000.0,
                                horizon_days=horizon), 1001.0
                )
                self.assertEqual(decision.action, "REJECT")
                self.assertEqual(decision.reason, "NON_FINITE_PRICE_RISK")
                self.assertEqual(core.in_flight, {})

    def test_underflowed_existing_dollar_volatility_rejects_new_risk(self):
        core = RiskCore()
        core.register_sleeve("A", 10000.0)
        position = Position("A", "BTC", "venue", "USDC", "long", 5e-324)
        core.on_snapshot(1000.0, 10000.0, [position],
                         sleeve_unrealized_pnl={"A": 0.0})
        decision = core.evaluate(
            TradeIntent("A", "BTC", "venue", "USDC", "long", 1000.0), 1001.0
        )
        self.assertEqual((decision.action, decision.reason), ("REJECT", "NON_FINITE_PRICE_RISK"))
        self.assertEqual(core.in_flight, {})

    def test_sidecar_audits_arithmetic_rejection_without_reserving(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state, audit = root / "state.json", root / "audit.jsonl"
            with SidecarEngine(state, audit, config=RiskConfig(hedge_alpha=0.0),
                               clock=lambda: 1001.0) as engine:
                self.assertEqual(engine.handle("/register_sleeve", {
                    "strategy_id": "A", "equity": 10000.0,
                }, now=999.0)[0], 200)
                positions = [
                    {"strategy_id": "A", "asset": asset, "venue": "venue",
                     "collateral": "USDC", "side": side, "notional": 100.0}
                    for asset, side in (("BTC", "long"), ("ETH", "short"))
                ]
                self.assertEqual(engine.handle("/snapshot", {
                    "total_equity": 10000.0, "positions": positions,
                    "sleeve_unrealized_pnl": {"A": 0.0}, "market_stress_mult": 1e308,
                }, now=1000.0)[0], 200)
                code, decision = engine.handle("/evaluate", {"intent": {
                    "strategy_id": "A", "asset": "BTC", "venue": "venue",
                    "collateral": "USDC", "side": "long", "desired_notional": 1000.0,
                }}, now=1001.0)
                self.assertEqual(code, 200)
                self.assertEqual((decision["action"], decision["reason"]),
                                 ("REJECT", "NON_FINITE_PRICE_RISK"))
                self.assertEqual(engine.core.in_flight, {})
            with SidecarEngine(state, audit, clock=lambda: 1002.0) as restored:
                self.assertIsNone(restored.startup_integrity_halt)
                self.assertEqual(restored.core.in_flight, {})
                self.assertEqual(len(restored.core.positions), 2)
            records = [json.loads(line) for line in audit.read_text().splitlines()]
            self.assertEqual(records[-1]["decision"]["action"], "REJECT")
            self.assertEqual(records[-1]["decision"]["reason"], "NON_FINITE_PRICE_RISK")

    def test_subcent_structural_capacity_never_rounds_up(self):
        config = RiskConfig(max_s_struct=0.0000009999999995)
        core = RiskCore(config)
        core.register_sleeve("A", 10000.0)
        core.on_snapshot(1000.0, 10000.0, [], {"BTC": 0.04})
        decision = core.evaluate(TradeIntent("A", "BTC", "venue", "USD", "long", 1.0), 1001.0)
        self.assertEqual(decision.action, "REJECT")
        self.assertEqual(decision.reason, "BELOW_MINIMUM_NOTIONAL")
        self.assertFalse(core.in_flight)

    def test_cent_scaling_overflow_rejects_without_reservation(self):
        core = RiskCore()
        core.register_sleeve("A", 1e307)
        core.on_snapshot(1000.0, 1e307, [], {"BTC": 0.04})
        decision = core.evaluate(TradeIntent("A", "BTC", "venue", "USD", "long", 1e307), 1001.0)
        self.assertEqual(decision.action, "REJECT")
        self.assertEqual(decision.reason, "NOTIONAL_ROUNDING_OVERFLOW")
        self.assertFalse(core.in_flight)

    def core_with_mark(self, positions, mark):
        core = RiskCore()
        core.register_sleeve("A", 10000.0)
        core.on_snapshot(1000.0, 10000.0 + mark, positions,
                         sleeve_unrealized_pnl={"A": mark})
        return core

    def test_short_return_at_and_below_negative_one_is_valid(self):
        for raw_return in (-1.0, -1.5):
            with self.subTest(raw_return=raw_return):
                position = Position("A", "BTC", "venue", "USDC", "short", 1000.0)
                core = self.core_with_mark([position], 0.0)
                core.start_canary("A", 1000.0)
                core.on_fill(None, "A", raw_return * 1000.0, raw_return, 1001.0)
                self.assertEqual(core.sleeves["A"].equity, 10000.0 + raw_return * 1000.0)
                self.assertEqual(core.sleeves["A"].canary_cum_ret, 0.0)
                self.assertEqual(core.sleeves["A"].canary_trades, 0)
                self.assertFalse(core.fault_halted)

    def test_single_position_rejects_opposite_sign_release(self):
        position = Position("A", "BTC", "venue", "USDC", "long", 1000.0)
        core = self.core_with_mark([position], 10.0)
        with self.assertRaises(ValueError):
            core.on_fill(None, "A", -5.0, -0.005, 1001.0,
                         released_unrealized_pnl=-5.0)
        self.assertEqual(core.sleeves["A"].equity, 10000.0)
        self.assertEqual(core.sleeves["A"].unrealized_pnl, 10.0)
        self.assertTrue(core.fault_halted)

    def test_multi_position_can_release_negative_leg_from_positive_mark(self):
        positions = [
            Position("A", "BTC", "venue", "USDC", "long", 1000.0,
                     position_id="loss", unrealized_pnl=-5.0),
            Position("A", "ETH", "venue", "USDC", "long", 1000.0,
                     position_id="gain", unrealized_pnl=15.0),
        ]
        core = self.core_with_mark(positions, 10.0)
        core.on_fill(None, "A", -5.0, -0.005, 1001.0,
                     released_unrealized_pnl=-5.0, position_id="loss")
        self.assertEqual(core.sleeves["A"].unrealized_pnl, 15.0)
        self.assertFalse(core.fault_halted)

    def test_insolvency_preserves_realized_loss_and_halts_across_restart(self):
        position = Position("A", "BTC", "venue", "USDC", "short", 10000.0)
        core = self.core_with_mark([position], 0.0)
        core.on_fill(None, "A", -15000.0, -1.5, 1001.0)
        self.assertEqual(core.sleeves["A"].equity, -5000.0)
        self.assertEqual(core.sleeves["A"].cumulative_realized_pnl, -15000.0)
        self.assertTrue(core.fault_halted)
        restored = RiskCore.load_state(core.dump_state())
        self.assertEqual(restored.sleeves["A"].cumulative_realized_pnl, -15000.0)
        self.assertTrue(restored.fault_halted)
        with self.assertRaises(ValueError):
            restored.acknowledge_fault("attempted recovery without settlement")
        self.assertTrue(restored.fault_halted)

    def test_legacy_state_defaults_realized_history_to_zero(self):
        core = self.core_with_mark([], 0.0)
        state = json.loads(core.dump_state())
        state["schema_version"] = 2
        del state["sleeves"]["A"]["cumulative_realized_pnl"]
        del state["sleeves"]["A"]["insolvency_unresolved"]
        restored = RiskCore.load_state(json.dumps(state))
        self.assertEqual(restored.sleeves["A"].cumulative_realized_pnl, 0.0)

    def test_unhalted_insolvency_checkpoint_is_rejected(self):
        position = Position("A", "BTC", "venue", "USDC", "short", 10000.0)
        core = self.core_with_mark([position], 0.0)
        core.on_fill(None, "A", -15000.0, -1.5, 1001.0)
        state = json.loads(core.dump_state())
        state["fault_halted"] = False
        with self.assertRaises(ValueError):
            RiskCore.load_state(json.dumps(state))

    def test_current_checkpoint_requires_financial_state(self):
        core = self.core_with_mark([], 0.0)
        for key in ("cumulative_realized_pnl", "insolvency_unresolved"):
            with self.subTest(key=key):
                state = json.loads(core.dump_state())
                del state["sleeves"]["A"][key]
                with self.assertRaises(ValueError):
                    RiskCore.load_state(json.dumps(state))

    def test_sidecar_persists_insolvency_and_rejects_acknowledgement(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            audit = Path(tmp) / "audit.jsonl"
            engine = SidecarEngine(state, audit)
            try:
                self.assertEqual(engine.handle("/register_sleeve", {
                    "strategy_id": "A", "equity": 10000.0}, now=999.0)[0], 200)
                self.assertEqual(engine.handle("/snapshot", {
                    "total_equity": 10000.0,
                    "positions": [{"strategy_id": "A", "asset": "BTC", "venue": "venue",
                                   "collateral": "USDC", "side": "short", "notional": 10000.0}],
                    "sleeve_unrealized_pnl": {"A": 0.0}}, now=1000.0)[0], 200)
                code, _ = engine.handle("/fill", {
                    "strategy_id": "A", "realized_pnl": -15000.0,
                    "raw_return": -1.5}, now=1001.0)
                self.assertEqual(code, 200)
            finally:
                engine.close()
            engine = SidecarEngine(state, audit)
            try:
                self.assertEqual(engine.core.sleeves["A"].cumulative_realized_pnl, -15000.0)
                self.assertTrue(engine.core.fault_halted)
                code, _ = engine.handle("/acknowledge_fault", {"reason": "test"}, now=1002.0)
                self.assertEqual(code, 400)
                self.assertTrue(engine.core.fault_halted)
            finally:
                engine.close()


if __name__ == "__main__":
    unittest.main()
