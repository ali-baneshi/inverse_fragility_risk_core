import json
import random
import unittest
from dataclasses import replace

from inverse_fragility.market_stress import CryptoMarketTelemetry, compute_crypto_stress_mult
from inverse_fragility.risk_core import Position, RiskConfig, RiskCore, TradeIntent


class CoreReleaseRegressionTests(unittest.TestCase):
    def core(self):
        core = RiskCore()
        core.register_sleeve("A", 10000.0)
        core.register_close_producer("closer", "test")
        return core

    def test_closes_reconcile_tolerated_leg_rounding(self):
        core = self.core()
        legs = [Position("A", "BTC", "v", "USD", "long", 10.0,
                         position_id="a", unrealized_pnl=0.1),
                Position("A", "BTC", "v", "USD", "long", 10.0,
                         position_id="b", unrealized_pnl=0.2)]
        core.on_snapshot(1, 10000.3, legs, sleeve_unrealized_pnl={"A": 0.3})
        for index, (identity, mark) in enumerate((("a", 0.1), ("b", 0.2)), 1):
            core.on_fill(None, "A", 0, 0, index + 1, released_unrealized_pnl=mark,
                         position_id=identity, close_producer="closer", close_sequence=index,
                         execution_id=f"close-{index}")
        self.assertEqual(core.sleeves["A"].unrealized_pnl, 0)
        self.assertFalse(core.fault_halted)
        self.assertAlmostEqual(core.confirmed_total_equity, 10000.0)

    def test_close_accepts_representational_release_overshoot(self):
        core = self.core()
        leg = Position("A", "BTC", "v", "USD", "long", 10.0,
                       position_id="a", unrealized_pnl=0.3)
        core.on_snapshot(1, 10000.3, [leg], sleeve_unrealized_pnl={"A": 0.3})
        core.on_fill(None, "A", 0, 0, 2, released_unrealized_pnl=0.1 + 0.2,
                     position_id="a", close_producer="closer", close_sequence=1,
                     execution_id="close-1")
        self.assertFalse(core.fault_halted)
        self.assertEqual(core.sleeves["A"].unrealized_pnl, 0)

    def test_synthetic_entry_does_not_block_identified_close(self):
        core = self.core()
        leg = Position("A", "BTC", "v", "USD", "long", 10.0,
                       position_id="old", unrealized_pnl=1.0)
        core.on_snapshot(1, 10001, [leg], sleeve_unrealized_pnl={"A": 1.0})
        decision = core.evaluate(TradeIntent("A", "btc", "v", "USD", "long", 100.0), 2)
        core.on_fill(decision.order_id, "A", 0, 0, 2, asset="BTC", side="long",
                     is_close=False, counts_for_canary=False, filled_notional=100)
        core = RiskCore.load_state(core.dump_state())
        self.assertTrue(core.positions[-1].synthetic_entry)
        core.on_snapshot(3, 10001, [leg], sleeve_unrealized_pnl={"A": 1.0})
        decision = core.evaluate(TradeIntent("A", "btc", "v", "USD", "long", 100.0), 4)
        core.on_fill(decision.order_id, "A", 0, 0, 4, asset="BTC", side="long",
                     is_close=False, counts_for_canary=False, filled_notional=100)
        core.on_fill(None, "A", 0, 0, 5, asset="btc", side="short", position_id="old",
                     released_unrealized_pnl=1.0, close_producer="closer", close_sequence=1,
                     execution_id="close-1")
        self.assertEqual(len(core.positions), 1)
        self.assertEqual(core.sleeves["A"].unrealized_pnl, 0)

    def test_underwater_deposit_and_withdrawal_round_trip(self):
        core = self.core()
        core.sleeves["A"].floor = 12000.0
        core.on_snapshot(1, 10000, [])
        core.record_capital_flow("A", 10000, False, "bank", 1, 2)
        self.assertGreater(core.sleeves["A"].equity, core.sleeves["A"].floor)
        core = RiskCore.load_state(core.dump_state())
        core.record_capital_flow("A", -10000, False, "bank", 2, 3)
        self.assertEqual(core.sleeves["A"].equity, 10000)
        self.assertAlmostEqual(core.sleeves["A"].floor, 12000)

    def test_zero_equity_deposit_does_not_reset_existing_floor(self):
        core = self.core()
        core.sleeves["A"].equity = 0
        core.sleeves["A"].floor = 12000
        core.on_snapshot(1, 0, [])
        core.record_capital_flow("A", 1000, False, "bank", 1, 2)
        self.assertEqual(core.sleeves["A"].floor, 12000)
        core.record_capital_flow("A", -1000, False, "bank", 2, 3)
        self.assertEqual(core.sleeves["A"].floor, 12000)

    def test_recovery_credit_survives_partial_withdrawal_and_checkpoint(self):
        core = self.core()
        core.sleeves["A"].floor = 12000
        core.on_snapshot(1, 10000, [])
        core.record_capital_flow("A", 10000, False, "bank", 1, 2)
        core.record_capital_flow("A", -4000, False, "bank", 2, 3)
        core = RiskCore.load_state(core.dump_state())
        core.record_capital_flow("A", -6000, False, "bank", 3, 4)
        self.assertAlmostEqual(core.sleeves["A"].floor, 12000)
        self.assertEqual(core.sleeves["A"].recovery_deposit, 0)

    def test_legacy_v8_state_loads_without_new_fields(self):
        core = self.core()
        state = json.loads(core.dump_state())
        state["schema_version"] = 8
        for sleeve in state["sleeves"].values():
            for key in ("recovery_deposit", "recovery_floor_added", "recovery_floor_anchor"):
                del sleeve[key]
        restored = RiskCore.load_state(json.dumps(state))
        self.assertEqual(restored.sleeves["A"].recovery_deposit, 0)

    def test_checkpoint_rejects_impossible_recovery_credit(self):
        core = self.core()
        state = json.loads(core.dump_state())
        state["sleeves"]["A"]["recovery_deposit"] = 1
        state["sleeves"]["A"]["recovery_floor_added"] = 2
        with self.assertRaises(ValueError):
            RiskCore.load_state(json.dumps(state))

    def test_capital_flow_round_trips_cannot_reduce_underwater_floor(self):
        generator = random.Random(42)
        for mark in (0.0, -30.0):
            for _ in range(1000):
                core = self.core()
                sleeve = core.sleeves["A"]
                sleeve.equity = 100.0
                sleeve.floor = 120.0
                sleeve.unrealized_pnl = mark
                for _ in range(12):
                    flow = generator.uniform(-min(max(0, sleeve.equity + mark), 60), 60)
                    core._record_capital_flow("A", flow)
                core._record_capital_flow("A", 100.0 - sleeve.equity)
                self.assertGreaterEqual(sleeve.floor + 1e-7, 120.0)

    def test_recovery_tracks_deposits_after_intervening_profit(self):
        core = RiskCore()
        core.register_sleeve("A", 100)
        core.sleeves["A"].floor = 120
        core.on_snapshot(1, 100, [])
        core.record_capital_flow("A", 25, False, "bank", 1, 2)
        core.on_fill(None, "A", 30, 0, 3, is_close=False, counts_for_canary=False,
                     cashflow_producer="funding", cashflow_sequence=1)
        core.record_capital_flow("A", 25, False, "bank", 2, 4)
        core.record_capital_flow("A", -50, False, "bank", 3, 5)
        self.assertEqual(core.sleeves["A"].equity, 130)
        self.assertGreaterEqual(core.sleeves["A"].floor, 120)

    def test_withdrawal_redeposit_restores_floor_after_intervening_loss(self):
        core = RiskCore()
        core.register_sleeve("A", 100)
        core.sleeves["A"].floor = 120
        core.on_snapshot(1, 100, [])
        core.on_fill(None, "A", 30, 0, 2, is_close=False, counts_for_canary=False,
                     cashflow_producer="funding", cashflow_sequence=1)
        core.record_capital_flow("A", -50, False, "bank", 1, 3)
        core.on_fill(None, "A", -30, 0, 4, is_close=False, counts_for_canary=False,
                     cashflow_producer="funding", cashflow_sequence=2)
        core = RiskCore.load_state(core.dump_state())
        core.record_capital_flow("A", 50, False, "bank", 2, 5)
        self.assertEqual(core.sleeves["A"].equity, 100)
        self.assertAlmostEqual(core.sleeves["A"].floor, 120)

    def test_healthy_deposit_withdrawal_restores_floor_after_loss(self):
        core = RiskCore()
        core.register_sleeve("A", 100)
        core.sleeves["A"].floor = 120
        core.on_snapshot(1, 100, [])
        core.on_fill(None, "A", 30, 0, 2, is_close=False, counts_for_canary=False,
                     cashflow_producer="funding", cashflow_sequence=1)
        core.record_capital_flow("A", 25, False, "bank", 1, 3)
        core.on_fill(None, "A", -10, 0, 4, is_close=False, counts_for_canary=False,
                     cashflow_producer="funding", cashflow_sequence=2)
        core = RiskCore.load_state(core.dump_state())
        core.record_capital_flow("A", -25, False, "bank", 2, 5)
        self.assertEqual(core.sleeves["A"].equity, 120)
        self.assertAlmostEqual(core.sleeves["A"].floor, 120)

    def test_vault_withdrawal_and_redeposit_restore_floor_after_pnl(self):
        core = RiskCore()
        core.register_sleeve("A", 100)
        core.on_snapshot(1, 100, [])
        core.on_fill(None, "A", 40, 0, 2, is_close=False, counts_for_canary=False,
                     cashflow_producer="funding", cashflow_sequence=1)
        core.record_capital_flow("A", -20, True, "bank", 1, 3)
        core.on_fill(None, "A", -30, 0, 4, is_close=False, counts_for_canary=False,
                     cashflow_producer="funding", cashflow_sequence=2)
        core = RiskCore.load_state(core.dump_state())
        core.record_capital_flow("A", 20, False, "bank", 2, 5)
        self.assertAlmostEqual(core.sleeves["A"].floor, 80)
        self.assertEqual(core.sleeves["A"].vault_swept_total, 20)

    def test_full_withdrawal_redeposit_preserves_floor(self):
        core = RiskCore()
        core.register_sleeve("A", 100)
        core.on_snapshot(1, 100, [])
        core.record_capital_flow("A", -100, False, "bank", 1, 2)
        core = RiskCore.load_state(core.dump_state())
        core.record_capital_flow("A", 100, False, "bank", 2, 3)
        self.assertAlmostEqual(core.sleeves["A"].floor, 80)

    def test_reservation_limit_preserves_existing_orders_and_allows_exit(self):
        core = RiskCore(RiskConfig(max_in_flight_reservations=1))
        core.register_sleeve("A", 10000)
        core.on_snapshot(1, 10000, [])
        intent = TradeIntent("A", "BTC", "v", "USD", "long", 100)
        first = core.evaluate(intent, 2)
        self.assertIsNotNone(first.order_id)
        self.assertEqual(core.evaluate(intent, 2).reason, "IN_FLIGHT_RESERVATION_LIMIT")
        self.assertIn(first.order_id, core.in_flight)
        self.assertEqual(
            core.evaluate(replace(intent, reduce_only=True), 2).reason,
            "REDUCE_ONLY_NO_MATCHING_POSITION",
        )
        self.assertTrue(core.request_config_update(
            replace(core.cfg, max_in_flight_reservations=2), 2).startswith("TIMELOCKED_"))
        core.on_cancel(first.order_id)
        self.assertIsNotNone(core.evaluate(intent, 2).order_id)

    def test_cashflow_retry_precedes_clock_check(self):
        core = self.core()
        core.on_snapshot(1, 10000, [])
        kwargs = dict(is_close=False, counts_for_canary=False,
                      cashflow_producer="funding", cashflow_sequence=1)
        core.on_fill(None, "A", 1, 0, 2, **kwargs)
        core.on_snapshot(3, 10001, [])
        self.assertFalse(core.on_fill(None, "A", 1, 0, 2, **kwargs))
        self.assertFalse(core.fault_halted)

    def test_pending_config_does_not_activate_on_drift_or_fault(self):
        core = self.core()
        core.on_snapshot(1, 10000, [])
        core.request_config_update(replace(core.cfg, min_s_price=5, config_timelock_sec=1), 1)
        core.on_snapshot(86402, 20000, [])
        self.assertEqual(core.cfg.min_s_price, 10)
        self.assertTrue(core.recon_mismatch)
        core.mark_fault("test")
        core.on_snapshot(86403, 10000, [])
        self.assertEqual(core.cfg.min_s_price, 10)
        core.acknowledge_fault("test")
        core.on_snapshot(86404, 10000, [])
        self.assertEqual(core.cfg.min_s_price, 5)

    def test_canary_breach_buffer_respects_unlock_floor(self):
        core = RiskCore(RiskConfig(canary_floor_ratio=0.999))
        self.assertLess(core._floor_breach_buffer(10000), 10)

    def test_stress_bound_and_overflow(self):
        telemetry = CryptoMarketTelemetry(4, 2, 10, 0)
        self.assertLessEqual(compute_crypto_stress_mult(telemetry, 1.0006), 1.0006)
        with self.assertRaises(ValueError):
            compute_crypto_stress_mult(replace(telemetry, oi_to_spot_ratio=10**1000))


if __name__ == "__main__":
    unittest.main()
