"""Regression checks for uncertain exchange order outcomes."""

import unittest

from examples.adapter_example import ExchangeOrderRejectedError, GuardedExchange, _demo
from inverse_fragility.risk_core import RiskConfig, RiskCore, TradeIntent


class UncertainExchange:
    def __init__(self, error, executes=True):
        self.error = error
        self.executes = executes
        self.executed_notional = 0.0

    def fetch_total_equity(self):
        return 10000.0

    def fetch_positions(self):
        return []

    def create_order(self, asset, side, qty, expected_price, reduce_only):
        if self.executes:
            self.executed_notional += qty * expected_price
        raise self.error


class AdapterOrderFailureTests(unittest.TestCase):
    def test_close_without_durable_identity_mapping_rejects_before_dispatch(self):
        core, exchange, guarded = self.make_guarded(TimeoutError("must not dispatch"), executes=False)
        with self.assertRaisesRegex(ValueError, "durable execution identity mapping"):
            guarded.create_order("BTC", "short", 100.0, 100.0, reduce_only=True, now=1001.0)
        self.assertEqual(exchange.executed_notional, 0.0)
        self.assertFalse(core.fault_halted)

    def test_adapter_demo(self):
        _demo()

    def test_repeated_execution_after_dispatch_requires_reconciliation(self):
        core, exchange, guarded = self.make_guarded(TimeoutError(), executes=False)
        core.register_close_producer("venue", "test stable execution identity")
        guarded.close_producer = "venue"
        guarded.close_sequence_for_execution = lambda execution_id: 1
        exchange.fetch_positions = lambda: [{"asset": "BTC", "side": "long",
                                              "notional": 1000.0, "unrealized_pnl": 0.0}]
        guarded.sync_snapshot(now=1001.0)
        exchange.create_order = lambda asset, side, qty, expected_price, reduce_only: {
            "status": "filled", "asset": asset, "side": side, "filled_qty": qty,
            "fill_price": expected_price, "realized_pnl": 0.0, "raw_return": 0.0,
            "released_unrealized_pnl": 0.0, "execution_id": "venue-fill-1",
        }
        guarded.create_order("BTC", "short", 100.0, 100.0, reduce_only=True,
                             is_final_close=False, now=1002.0)
        with self.assertRaisesRegex(RuntimeError, "reconciliation"):
            guarded.create_order("BTC", "short", 100.0, 100.0, reduce_only=True,
                                 is_final_close=False, now=1003.0)
        self.assertTrue(core.fault_halted)
        self.assertEqual(core.close_streams["venue"]["sequence"], 1)

    def make_guarded(self, error, executes=True):
        core = RiskCore(RiskConfig(min_s_price=10.0, max_s_struct=0.30, vol_floor=0.04))
        core.register_sleeve("A", 10000.0)
        exchange = UncertainExchange(error, executes=executes)
        guarded = GuardedExchange(exchange, core, "A", "venue", "USDC")
        guarded.sync_snapshot({"BTC": 0.04}, now=1000.0)
        return core, exchange, guarded

    def test_unknown_exception_after_execution_halts_and_preserves_reservation(self):
        error = RuntimeError("HTTP 503 after order was accepted")
        core, exchange, guarded = self.make_guarded(error)

        with self.assertRaises(RuntimeError) as raised:
            guarded.create_order("BTC", "long", 3000.0, 100.0, now=1001.0)
        self.assertIs(raised.exception, error)
        self.assertEqual(exchange.executed_notional, 3000.0)
        self.assertEqual(sum(position.notional for position in core.in_flight.values()), 3000.0)
        self.assertTrue(core.fault_halted)
        entry = TradeIntent("A", "BTC", "venue", "USDC", "long", 3000.0)
        self.assertEqual(core.evaluate(entry, 1002.0).reason, "FAULT_HALT_OPERATOR_RESET_REQUIRED")
        exit_intent = TradeIntent("A", "BTC", "venue", "USDC", "short", 100.0, reduce_only=True)
        self.assertEqual(
            core.evaluate(exit_intent, 1002.0).reason,
            "REDUCE_ONLY_NO_MATCHING_POSITION",
        )

    def test_transport_errors_remain_halted_until_reconciliation(self):
        for error_type in (TimeoutError, ConnectionError):
            with self.subTest(error_type=error_type):
                error = error_type("submission outcome unknown")
                core, exchange, guarded = self.make_guarded(error, executes=False)
                with self.assertRaises(error_type) as raised:
                    guarded.create_order("BTC", "long", 1000.0, 100.0, now=1001.0)
                self.assertIs(raised.exception, error)
                self.assertTrue(core.fault_halted)
                self.assertEqual(len(core.in_flight), 1)
                self.assertEqual(exchange.executed_notional, 0.0)
                order_id = next(iter(core.in_flight))
                core.on_cancel(order_id)
                core.acknowledge_fault("exchange confirms order did not execute")
                guarded.sync_snapshot({"BTC": 0.04}, now=1002.0)
                intent = TradeIntent("A", "BTC", "venue", "USDC", "long", 1000.0)
                self.assertEqual(core.evaluate(intent, 1003.0).action, "ALLOW")

    def test_explicit_rejection_releases_reservation(self):
        error = ExchangeOrderRejectedError("order refused before execution")
        core, exchange, guarded = self.make_guarded(error, executes=False)
        with self.assertRaises(ExchangeOrderRejectedError) as raised:
            guarded.create_order("BTC", "long", 1000.0, 100.0, now=1001.0)
        self.assertIs(raised.exception, error)
        self.assertFalse(core.in_flight)
        self.assertFalse(core.fault_halted)
        self.assertEqual(exchange.executed_notional, 0.0)
        intent = TradeIntent("A", "BTC", "venue", "USDC", "long", 1000.0)
        self.assertEqual(core.evaluate(intent, 1002.0).action, "ALLOW")

    def test_missing_or_invalid_mark_halts_without_replacing_snapshot(self):
        for mark in (None, float("nan"), float("inf"), True, "-199"):
            with self.subTest(mark=mark):
                core, exchange, guarded = self.make_guarded(TimeoutError())
                position = {"asset": "BTC", "side": "long", "notional": 100.0}
                if mark is not None:
                    position["unrealized_pnl"] = mark
                exchange.fetch_positions = lambda: [position]
                with self.assertRaises((KeyError, ValueError)):
                    guarded.sync_snapshot(now=1001.0)
                self.assertTrue(core.fault_halted)
                self.assertEqual(core.last_snapshot_ts, 1000.0)
                self.assertEqual(core.positions, [])
                intent = TradeIntent("A", "BTC", "venue", "USDC", "long", 1000.0)
                self.assertEqual(core.evaluate(intent, 1002.0).reason,
                                 "FAULT_HALT_OPERATOR_RESET_REQUIRED")

    def test_loss_mark_is_used_instead_of_zero(self):
        core, exchange, guarded = self.make_guarded(TimeoutError())
        exchange.fetch_total_equity = lambda: 9801.0
        exchange.fetch_positions = lambda: [{
            "asset": "BTC", "side": "long", "notional": 100.0,
            "unrealized_pnl": -199.0,
        }]
        guarded.sync_snapshot(now=1001.0)
        self.assertEqual(core.sleeves["A"].unrealized_pnl, -199.0)
        self.assertFalse(core.fault_halted)

    def test_incomplete_or_unconfirmed_fill_preserves_reservation_and_halts(self):
        cases = (
            ("status", "open"), ("status", None), ("filled_qty", None),
            ("filled_qty", 0.5), ("filled_qty", float("nan")), ("filled_qty", True),
            ("asset", "ETH"), ("side", "short"), ("realized_pnl", None),
            ("raw_return", None), ("fill_price", float("inf")),
        )
        for field, value in cases:
            with self.subTest(field=field, value=value):
                core, exchange, guarded = self.make_guarded(TimeoutError())

                def create_order(asset, side, qty, expected_price, reduce_only):
                    fill = {"status": "filled", "asset": asset, "side": side,
                            "filled_qty": qty, "fill_price": expected_price,
                            "realized_pnl": 0.0, "raw_return": 0.0}
                    if value is None:
                        del fill[field]
                    elif field == "filled_qty" and value == 0.5:
                        fill[field] = qty * value
                    else:
                        fill[field] = value
                    return fill

                exchange.create_order = create_order
                with self.assertRaisesRegex(RuntimeError, "reconciliation"):
                    guarded.create_order("BTC", "long", 1000.0, 100.0, now=1001.0)
                self.assertTrue(core.fault_halted)
                self.assertEqual(len(core.in_flight), 1)
                self.assertEqual(core.positions, [])
                self.assertEqual(core.sleeves["A"].equity, 10000.0)


if __name__ == "__main__":
    unittest.main()
