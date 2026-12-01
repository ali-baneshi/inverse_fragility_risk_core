"""Regressions for financial edge cases discovered in the production audit."""

import json
import math
import tempfile
import unittest
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

from inverse_fragility.risk_core import Position, RiskConfig, RiskCore, TradeIntent
from inverse_fragility.sidecar import SidecarEngine

def _fixture_fill(core, *args, **kwargs):
    if kwargs.get("is_close", True):
        if "fixture" not in core.close_streams:
            core.register_close_producer("fixture", "test fixture")
        sequence = core.close_streams["fixture"]["sequence"] + 1
        kwargs.update(close_producer="fixture", close_sequence=sequence,
                      execution_id=f"fill-{sequence}")
    return core.on_fill(*args, **kwargs)


class FinancialBoundaryTests(unittest.TestCase):
    def test_omitted_stress_retains_previous_and_invalid_stress_faults(self):
        core = RiskCore()
        core.register_sleeve("A", 10000.0)
        core.on_snapshot(1000.0, 10000.0, [])
        self.assertEqual(core.market_stress_mult, 1.0)
        core.on_snapshot(1001.0, 10000.0, [], market_stress_mult=2.0)
        restored = RiskCore.load_state(core.dump_state())
        restored.on_snapshot(1002.0, 10000.0, [])
        self.assertEqual(restored.market_stress_mult, 2.0)
        unstressed = RiskCore.load_state(core.dump_state())
        unstressed.on_snapshot(1002.0, 10000.0, [], market_stress_mult=1.0)
        intent = TradeIntent("A", "BTC", "venue", "USDC", "long", 8000.0)
        self.assertLess(restored.evaluate(intent, 1002.0).approved_notional,
                        unstressed.evaluate(intent, 1002.0).approved_notional)
        restored.on_snapshot(1003.0, 10000.0, [], market_stress_mult=1.0)
        self.assertEqual(restored.market_stress_mult, 1.0)
        for value in (None, float("nan"), float("inf"), True):
            with self.subTest(value=value):
                candidate = RiskCore.load_state(core.dump_state())
                with self.assertRaises(ValueError):
                    candidate.on_snapshot(1002.0, 10000.0, [], market_stress_mult=value)
                self.assertEqual(candidate.market_stress_mult, 2.0)
                self.assertTrue(candidate.fault_halted)

    def test_modern_state_requires_stress_legacy_fallback_is_explicit(self):
        core = RiskCore()
        core.register_sleeve("A", 10000.0)
        core.on_snapshot(1000.0, 10000.0, [], market_stress_mult=2.0)
        state = json.loads(core.dump_state())
        for value in (None, True, float("inf"), 0.5):
            with self.subTest(value=value):
                candidate = dict(state, market_stress_mult=value)
                with self.assertRaises(ValueError):
                    RiskCore.load_state(json.dumps(candidate))
        del state["market_stress_mult"]
        with self.assertRaises(ValueError):
            RiskCore.load_state(json.dumps(state))
        state["schema_version"] = 7
        restored = RiskCore.load_state(json.dumps(state))
        self.assertEqual(restored.market_stress_mult, 1.0)
        self.assertTrue(restored.unverified_capital_history)
        self.assertTrue(restored.fault_halted)

    def test_v8_checkpoint_requires_every_emitted_top_level_and_nested_field(self):
        core = RiskCore()
        core.register_sleeve("A", 10000.0)
        core.on_snapshot(1000.0, 10000.0, [
            Position("A", "BTC", "venue", "USDC", "long", 100.0)
        ], {"BTC": 0.04}, {"A": 0.0}, market_stress_mult=2.0)
        decision = core.evaluate(TradeIntent("A", "BTC", "venue", "USDC", "long", 100.0), 1001.0)
        self.assertIsNotNone(decision.order_id)
        core.request_config_update(replace(core.cfg, max_s_struct=0.4), 1001.0)
        state = json.loads(core.dump_state())
        RiskCore.load_state(json.dumps(state))
        for key in state:
            with self.subTest(section="top-level", key=key):
                candidate = deepcopy(state)
                del candidate[key]
                with self.assertRaises(ValueError):
                    RiskCore.load_state(json.dumps(candidate))
        paths = (("cfg",), ("pending_cfg",), ("sleeves", "A"), ("vols", "BTC"),
                 ("positions", 0), ("in_flight", decision.order_id))
        for path in paths:
            section = state
            for component in path:
                section = section[component]
            for key in section:
                with self.subTest(section=path, key=key):
                    candidate = deepcopy(state)
                    target = candidate
                    for component in path:
                        target = target[component]
                    del target[key]
                    with self.assertRaises(ValueError):
                        RiskCore.load_state(json.dumps(candidate))

        empty = json.loads(RiskCore().dump_state())
        self.assertIsNone(empty["confirmed_total_equity"])
        self.assertIsNone(empty["pending_cfg"])
        self.assertIsNone(empty["clock_high_water"])
        self.assertIsNone(empty["fault_reason"])
        RiskCore.load_state(json.dumps(empty))
        for version in range(1, 8):
            legacy = deepcopy(state)
            legacy["schema_version"] = version
            del legacy["cfg"]["max_s_struct"]
            restored = RiskCore.load_state(json.dumps(legacy))
            self.assertEqual(restored.cfg.max_s_struct, RiskConfig().max_s_struct)
            self.assertTrue(restored.unverified_capital_history)
            self.assertTrue(restored.fault_halted)

    def test_price_capacity_floating_roundoff_does_not_violate_floor(self):
        config = RiskConfig(vol_floor=0.07, min_s_price=11.0, max_s_struct=1.0)
        core = RiskCore(config)
        core.register_sleeve("A", 1657.3095000000003)
        core.on_snapshot(1000.0, 1657.3095000000003, [], {"BTC": 0.07})
        decision = core.evaluate(
            TradeIntent("A", "BTC", "venue", "USDC", "long", 860.94), 1001.0
        )
        self.assertEqual((decision.action, decision.reason),
                         ("REJECT", "PRICE_SURVIVAL_ROUNDING"))
        self.assertEqual(core.in_flight, {})

    def test_unrepresentable_timelock_deadlines_reject_without_mutation(self):
        for timestamp, delay in ((1e308, 1e308), (1e20, 1.0)):
            with self.subTest(timestamp=timestamp, delay=delay):
                config = RiskConfig(lease_ttl_sec=1e308, config_timelock_sec=delay)
                core = RiskCore(config)
                core.register_sleeve("A", 10000.0)
                core.on_snapshot(timestamp, 10000.0, [])
                before = core.dump_state()
                with self.assertRaisesRegex(ValueError, "timelock deadline"):
                    core.request_config_update(replace(config, max_s_struct=0.4), timestamp)
                self.assertEqual(core.dump_state(), before)
                self.assertIsNone(core.pending_cfg)

    def test_sidecar_audits_unrepresentable_timelock_rejection(self):
        config = RiskConfig(lease_ttl_sec=1e308, config_timelock_sec=1e308)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state, audit = root / "state.json", root / "audit.jsonl"
            with SidecarEngine(state, audit, config=config, clock=lambda: 1e308) as engine:
                self.assertEqual(engine.handle("/register_sleeve", {
                    "strategy_id": "A", "equity": 10000.0,
                }, now=1e308)[0], 200)
                self.assertEqual(engine.handle("/snapshot", {
                    "total_equity": 10000.0, "positions": [],
                }, now=1e308)[0], 200)
                code, payload = engine.handle("/config", {
                    "updates": {"max_s_struct": 0.4},
                }, now=1e308)
                self.assertEqual(code, 400, payload)
                self.assertEqual(engine.core.cfg, config)
                self.assertIsNone(engine.core.pending_cfg)
            with SidecarEngine(state, audit, clock=lambda: 1e308) as restored:
                self.assertIsNone(restored.startup_integrity_halt)
                self.assertEqual(restored.core.cfg, config)
                self.assertIsNone(restored.core.pending_cfg)
            events = [json.loads(line) for line in audit.read_text().splitlines()]
            self.assertEqual(events[-1]["event"], "config_rejected")

    def test_fractional_timelock_never_rounds_down_the_wait_or_status(self):
        config = RiskConfig(config_timelock_sec=0.3)
        core = RiskCore(config)
        core.register_sleeve("A", 10000.0)
        now = 1000.1
        core.on_snapshot(now, 10000.0, [])
        status = core.request_config_update(replace(config, max_s_struct=0.4), now)
        self.assertGreaterEqual(core.pending_cfg_activates_at - now, config.config_timelock_sec)
        self.assertEqual(status, f"TIMELOCKED_UNTIL_{math.ceil(core.pending_cfg_activates_at)}")
        just_before = math.nextafter(core.pending_cfg_activates_at, -math.inf)
        core.on_snapshot(just_before, 10000.0, [])
        self.assertEqual(core.cfg, config)
        core.on_snapshot(core.pending_cfg_activates_at, 10000.0, [])
        self.assertEqual(core.cfg.max_s_struct, 0.4)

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
                _fixture_fill(core, None, "A", raw_return * 1000.0, raw_return, 1001.0)
                self.assertEqual(core.sleeves["A"].equity, 10000.0 + raw_return * 1000.0)
                self.assertEqual(core.sleeves["A"].canary_cum_ret, 0.0)
                self.assertEqual(core.sleeves["A"].canary_trades, 0)
                self.assertFalse(core.fault_halted)

    def test_single_position_rejects_opposite_sign_release(self):
        position = Position("A", "BTC", "venue", "USDC", "long", 1000.0)
        core = self.core_with_mark([position], 10.0)
        with self.assertRaises(ValueError):
            _fixture_fill(core, None, "A", -5.0, -0.005, 1001.0,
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
        _fixture_fill(core, None, "A", -5.0, -0.005, 1001.0,
                     released_unrealized_pnl=-5.0, position_id="loss")
        self.assertEqual(core.sleeves["A"].unrealized_pnl, 15.0)
        self.assertFalse(core.fault_halted)

    def test_insolvency_preserves_realized_loss_and_halts_across_restart(self):
        position = Position("A", "BTC", "venue", "USDC", "short", 10000.0)
        core = self.core_with_mark([position], 0.0)
        _fixture_fill(core, None, "A", -15000.0, -1.5, 1001.0)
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
        _fixture_fill(core, None, "A", -15000.0, -1.5, 1001.0)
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
                self.assertEqual(engine.handle("/register_close_producer", {
                    "producer": "fixture", "reason": "test fixture",
                }, now=999.0)[0], 200)
                self.assertEqual(engine.handle("/snapshot", {
                    "total_equity": 10000.0,
                    "positions": [{"strategy_id": "A", "asset": "BTC", "venue": "venue",
                                   "collateral": "USDC", "side": "short", "notional": 10000.0}],
                    "sleeve_unrealized_pnl": {"A": 0.0}}, now=1000.0)[0], 200)
                code, _ = engine.handle("/fill", {
                    "strategy_id": "A", "realized_pnl": -15000.0,
                    "raw_return": -1.5, "close_producer": "fixture",
                    "close_sequence": 1, "execution_id": "fill-1"}, now=1001.0)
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
