"""Economic-equity regressions for realized losses and offsetting marks."""

import json
import math
import random
import unittest

from inverse_fragility.risk_core import Position, RiskCore, TradeIntent

def _fixture_fill(core, *args, **kwargs):
    if kwargs.get("is_close", True):
        if "fixture" not in core.close_streams:
            core.register_close_producer("fixture", "test fixture")
        sequence = core.close_streams["fixture"]["sequence"] + 1
        kwargs.update(close_producer="fixture", close_sequence=sequence,
                      execution_id=f"fill-{sequence}")
    return core.on_fill(*args, **kwargs)


def _fixture_capital(core, strategy_id, amount, is_vault_sweep=False):
    sequence = core.capital_flow_streams.get("fixture", {}).get("sequence", 0) + 1
    return core.record_capital_flow(strategy_id, amount, is_vault_sweep, "fixture", sequence,
                                    core.clock_high_water or 0.0)


class EconomicAccountingTests(unittest.TestCase):
    def test_offsetting_open_leg_prevents_false_insolvency(self):
        core = RiskCore()
        core.register_sleeve("A", 10000.0)
        positions = [
            Position("A", "BTC", "venue", "USDC", "long", 16000.0,
                     position_id="losing-leg", unrealized_pnl=-15000.0),
            Position("A", "ETH", "venue", "USDC", "short", 36000.0,
                     position_id="winning-leg", unrealized_pnl=35000.0),
        ]
        core.on_snapshot(1000.0, 30000.0, positions,
                         sleeve_unrealized_pnl={"A": 20000.0})
        _fixture_fill(core, None, "A", -15000.0, -0.9375, 1001.0,
                     released_unrealized_pnl=-15000.0, position_id="losing-leg")

        sleeve = core.sleeves["A"]
        self.assertEqual(sleeve.equity, -5000.0)
        self.assertEqual(sleeve.unrealized_pnl, 35000.0)
        self.assertEqual(core.confirmed_total_equity, 30000.0)
        self.assertFalse(core.fault_halted)

        _fixture_fill(core, None, "A", 35000.0, 35000.0 / 36000.0, 1002.0,
                     released_unrealized_pnl=35000.0, position_id="winning-leg")
        self.assertEqual(sleeve.equity, 30000.0)
        self.assertEqual(sleeve.unrealized_pnl, 0.0)
        self.assertEqual(core.confirmed_total_equity, 30000.0)
        self.assertFalse(core.fault_halted)

    def test_insolvent_cash_is_not_clipped_and_round_trips(self):
        core = RiskCore()
        core.register_sleeve("A", 10000.0)
        position = Position("A", "BTC", "venue", "USDC", "short", 10000.0)
        core.on_snapshot(1000.0, 10000.0, [position], sleeve_unrealized_pnl={"A": 0.0})
        _fixture_fill(core, None, "A", -15000.0, -1.5, 1001.0)
        self.assertEqual(core.sleeves["A"].equity, -5000.0)
        self.assertEqual(core.confirmed_total_equity, -5000.0)
        self.assertEqual(core.total_equity, 0.0)
        self.assertTrue(core.fault_halted)

        restored = RiskCore.load_state(core.dump_state())
        self.assertEqual(restored.sleeves["A"].equity, -5000.0)
        self.assertTrue(restored.sleeves["A"].insolvency_unresolved)
        with self.assertRaises(ValueError):
            restored.acknowledge_fault("unsettled loss")

    def test_credits_after_insolvency_do_not_erase_debt(self):
        core = RiskCore()
        core.register_sleeve("A", 10000.0)
        positions = [
            Position("A", "BTC", "venue", "USDC", "short", 10000.0,
                     position_id="loss", unrealized_pnl=0.0),
            Position("A", "ETH", "venue", "USDC", "long", 10000.0,
                     position_id="gain", unrealized_pnl=0.0),
        ]
        core.on_snapshot(1000.0, 10000.0, positions, sleeve_unrealized_pnl={"A": 0.0})
        _fixture_fill(core, None, "A", -15000.0, -1.5, 1001.0,
                     position_id="loss", released_unrealized_pnl=0.0)
        _fixture_fill(core, None, "A", 2000.0, 0.2, 1002.0,
                     position_id="gain", released_unrealized_pnl=0.0)
        self.assertEqual(core.sleeves["A"].equity, -3000.0)
        self.assertEqual(core.confirmed_total_equity, -3000.0)
        self.assertTrue(core.fault_halted)

    def test_clipped_version_three_insolvency_is_not_migrated(self):
        core = RiskCore()
        core.register_sleeve("A", 10000.0)
        state = json.loads(core.dump_state())
        state["schema_version"] = 3
        state["sleeves"]["A"]["equity"] = 0.0
        state["sleeves"]["A"]["insolvency_unresolved"] = True
        state["fault_halted"] = True
        state["fault_reason"] = "unresolved insolvency"
        with self.assertRaises(ValueError):
            RiskCore.load_state(json.dumps(state))

    def test_positive_legacy_equity_remains_untrusted_after_restart(self):
        core = RiskCore()
        core.register_sleeve("A", 10000.0)
        for version in (1, 2, 3):
            with self.subTest(version=version):
                state = json.loads(core.dump_state())
                state["schema_version"] = version
                state["sleeves"]["A"]["equity"] = 2500.0
                restored = RiskCore.load_state(json.dumps(state))
                self.assertTrue(restored.fault_halted)
                self.assertTrue(restored.unverified_legacy_equity)
                with self.assertRaises(ValueError):
                    restored.acknowledge_fault("approve unverified equity")
                restarted = RiskCore.load_state(restored.dump_state())
                self.assertTrue(restarted.unverified_legacy_equity)
                self.assertTrue(restarted.fault_halted)
                with self.assertRaises(ValueError):
                    restarted.acknowledge_fault("approve unverified equity")

    def test_capital_flow_does_not_overflow_proportional_state(self):
        core = RiskCore()
        core.register_sleeve("A", 5e-324)
        before = core.dump_state()
        with self.assertRaises(ValueError):
            _fixture_capital(core, "A", 1.0)
        expected = json.loads(before)
        expected.update(fault_halted=True, fault_reason="INVALID_CAPITAL_FLOW", recon_mismatch=True)
        self.assertEqual(json.loads(core.dump_state()), expected)

    def test_aggregate_equity_overflow_never_mutates_financial_state(self):
        core = RiskCore()
        core.register_sleeve("A", 1e308)
        before = core.dump_state()
        with self.assertRaises(ValueError):
            core.register_sleeve("B", 1e308)
        self.assertEqual(core.dump_state(), before)

        for transition in ("fill", "capital_flow"):
            with self.subTest(transition=transition):
                core = RiskCore()
                core.register_sleeve("A", 5e307)
                core.register_sleeve("B", 5e307)
                if transition == "fill":
                    with self.assertRaises(ValueError):
                        _fixture_fill(core, None, "A", 1e308, 1.0, 1000.0)
                    self.assertTrue(core.fault_halted)
                else:
                    before = core.dump_state()
                    with self.assertRaises(ValueError):
                        _fixture_capital(core, "A", 1e308)
                    expected = json.loads(before)
                    expected.update(fault_halted=True, fault_reason="INVALID_CAPITAL_FLOW", recon_mismatch=True)
                    self.assertEqual(json.loads(core.dump_state()), expected)
                self.assertEqual(core.sleeves["A"].equity, 5e307)

    def test_negative_marked_equity_on_snapshot_halts(self):
        core = RiskCore()
        core.register_sleeve("A", 10000.0)
        core.register_sleeve("B", 5000.0)
        position = Position("A", "BTC", "venue", "USDC", "long", 10000.0)
        core.on_snapshot(1000.0, 3000.0, [position],
                         sleeve_unrealized_pnl={"A": -12000.0})
        self.assertEqual(core.confirmed_total_equity, 3000.0)
        self.assertEqual(core.total_equity, 3000.0)
        self.assertTrue(core.fault_halted)
        self.assertTrue(core.sleeves["A"].insolvency_unresolved)
        with self.assertRaises(ValueError):
            core.acknowledge_fault("unsettled loss")

    def test_canary_compounding_does_not_overflow_checkpoint(self):
        core = RiskCore()
        core.register_sleeve("A", 10000.0)
        position = Position("A", "BTC", "venue", "USDC", "long", 1e-308)
        core.on_snapshot(1000.0, 10000.0, [position], sleeve_unrealized_pnl={"A": 0.0})
        core.start_canary("A", 1000.0)
        _fixture_fill(core, None, "A", 1.0, 1e308, 1001.0)
        core.on_snapshot(1002.0, 10001.0, [position], sleeve_unrealized_pnl={"A": 0.0})
        _fixture_fill(core, None, "A", 1.0, 1e308, 1002.0)
        self.assertTrue(math.isfinite(core.sleeves["A"].canary_cum_ret))
        self.assertTrue(core.sleeves["A"].in_canary)
        restored = RiskCore.load_state(core.dump_state())
        self.assertEqual(restored.sleeves["A"].canary_trades, 2)

    def test_canary_cannot_enter_at_the_survival_floor(self):
        core = RiskCore()
        core.register_sleeve("A", 10000.0)
        position = Position("A", "BTC", "venue", "USDC", "long", 10000.0)
        core.on_snapshot(1000.0, 10000.0, [position], sleeve_unrealized_pnl={"A": 0.0})
        _fixture_fill(core, None, "A", -2000.0, -0.2, 1001.0)
        decision = core.evaluate(
            TradeIntent("A", "BTC", "venue", "USDC", "long", 1000.0), 1002.0
        )
        self.assertTrue(core.sleeves["A"].in_canary)
        self.assertEqual(decision.action, "REJECT")
        self.assertEqual(decision.reason, "PRICE_SURVIVAL_EXHAUSTED")
        self.assertIsNone(decision.order_id)

    def test_canary_entry_obeys_price_survival_limit(self):
        core = RiskCore()
        core.register_sleeve("A", 10000.0)
        position = Position("A", "BTC", "venue", "USDC", "long", 10000.0)
        core.on_snapshot(1000.0, 10000.0, [position], sleeve_unrealized_pnl={"A": 0.0})
        _fixture_fill(core, None, "A", -1900.0, -0.19, 1001.0)
        decision = core.evaluate(
            TradeIntent("A", "BTC", "venue", "USDC", "long", 1000.0), 1002.0
        )
        self.assertEqual(decision.action, "CANARY")
        self.assertLessEqual(decision.approved_notional, 100.0 / (10.0 * 0.03))
        self.assertGreaterEqual(decision.s_price, 10.0)

    def test_checkpoint_rejects_unflagged_negative_marked_equity(self):
        core = RiskCore()
        core.register_sleeve("A", 10000.0)
        state = json.loads(core.dump_state())
        state["sleeves"]["A"]["equity"] = -100.0
        with self.assertRaises(ValueError):
            RiskCore.load_state(json.dumps(state))

    def test_withdrawal_into_negative_marked_equity_halts_and_round_trips(self):
        core = RiskCore()
        core.register_sleeve("A", 10000.0)
        position = Position("A", "BTC", "venue", "USDC", "long", 10000.0)
        core.on_snapshot(1000.0, 1000.0, [position],
                         sleeve_unrealized_pnl={"A": -9000.0})
        _fixture_capital(core, "A", -2000.0)
        self.assertEqual(core.sleeves["A"].equity, 8000.0)
        self.assertEqual(core.confirmed_total_equity, -1000.0)
        self.assertTrue(core.fault_halted)
        self.assertTrue(core.sleeves["A"].insolvency_unresolved)
        restored = RiskCore.load_state(core.dump_state())
        self.assertTrue(restored.fault_halted)
        self.assertEqual(restored.confirmed_total_equity, -1000.0)

    def test_sustained_accounting_without_resets(self):
        generator = random.Random(20261130)
        core = RiskCore()
        core.register_sleeve("A", 100000.0)
        expected_equity = 100000.0
        for index in range(1000):
            mark = generator.uniform(-10.0, 10.0)
            position = Position("A", "BTC", "venue", "USDC", "long", 1000.0,
                                position_id=f"leg-{index}", unrealized_pnl=mark)
            timestamp = 1000.0 + index * 3.0
            core.on_snapshot(timestamp, expected_equity + mark, [position],
                             sleeve_unrealized_pnl={"A": mark})
            first_release = mark * 0.4
            _fixture_fill(core, None, "A", first_release - 0.01, 0.0, timestamp + 1.0,
                         counts_for_canary=False, released_unrealized_pnl=first_release,
                         position_id=position.position_id)
            final_release = mark - first_release
            final_pnl = final_release - 0.01
            _fixture_fill(core, None, "A", final_pnl, final_pnl / 1000.0, timestamp + 2.0,
                         released_unrealized_pnl=final_release,
                         position_id=position.position_id)
            expected_equity += mark - 0.02
            self.assertAlmostEqual(core.sleeves["A"].equity, expected_equity, places=7)
            self.assertAlmostEqual(core.confirmed_total_equity, expected_equity, places=7)
            self.assertEqual(core.sleeves["A"].unrealized_pnl, 0.0)
            self.assertFalse(core.fault_halted)
            if index % 100 == 99:
                core = RiskCore.load_state(core.dump_state())


if __name__ == "__main__":
    unittest.main()
