"""Regression checks for uncertain exchange order outcomes."""

import unittest

from adapter_example import ExchangeOrderRejectedError, GuardedExchange, _demo
from risk_core import RiskConfig, RiskCore, TradeIntent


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
    def test_adapter_demo(self):
        _demo()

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
        self.assertEqual(core.evaluate(exit_intent, 1002.0).action, "ALLOW")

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


if __name__ == "__main__":
    unittest.main()
