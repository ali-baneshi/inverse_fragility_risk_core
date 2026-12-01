"""Simulated quantities must honor the observed instrument size precision."""

import io
import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from inverse_fragility.hyperliquid_paper import (
    HyperliquidPublicClient, PaperBroker, PaperFill, PaperPosition, PaperSession, _apply_entry,
    _apply_exit, _quantize_paper_fill, _snapshot, simulate_market_fill, simulate_market_fill_by_qty,
)
from inverse_fragility.sidecar import SidecarEngine
from tests.test_fault_injection import _FakeClock, _book, _paper_config
from tests.test_paper_tick_accounting import DepthClient


class PaperSizePrecisionTests(unittest.TestCase):
    def test_multilevel_full_lot_is_not_lost_to_float_accumulation(self):
        levels = ((100.0, 0.01096), (102.0, 0.03079))
        for original in (simulate_market_fill_by_qty(levels, "long", 0.03079),
                         simulate_market_fill(levels, "long", 3.11866)):
            with self.subTest(original=original):
                rounded = _quantize_paper_fill(levels, original, 5)
                self.assertEqual(rounded.qty, 0.03079)
                self.assertFalse(rounded.partial)
                self.assertEqual(rounded.levels_consumed, 2)
                self.assertAlmostEqual(rounded.notional, 3.11866)

    def test_insufficient_depth_and_budget_never_round_up(self):
        levels = ((100.0, 0.01096), (102.0, 0.0198299))
        original = simulate_market_fill_by_qty(levels, "short", 0.03079)
        rounded = _quantize_paper_fill(levels, original, 5)
        self.assertTrue(rounded.partial)
        self.assertEqual(rounded.qty, 0.03078)
        self.assertLessEqual(Decimal(str(rounded.qty)),
                             sum(Decimal(str(size)) for _, size in levels))
        budget = 3.0789999999999997
        levels = ((100.0, 1.0),)
        rounded = _quantize_paper_fill(levels, simulate_market_fill(levels, "long", budget), 5)
        self.assertEqual(rounded.qty, 0.03078)
        self.assertLessEqual(Decimal(str(rounded.qty)) * Decimal("100"), Decimal(str(budget)))

    def test_unrepresentable_quantized_quantity_fails_closed(self):
        exact = Decimal("9007199254740992.1")
        original = PaperFill("long", 1.0, float(exact), float(exact), True, False, 1, exact)
        with self.assertRaisesRegex(ValueError, "cannot be represented safely"):
            _quantize_paper_fill(((1.0, 1e17),), original, 1)

    def test_unrepresentable_partial_exit_remainder_faults_before_fill(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with SidecarEngine(root / "state.json", root / "audit.jsonl") as engine:
                engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=999.0)
                engine.handle("/register_close_producer", {"producer": "paper", "reason": "test"}, now=999.0)
                position = PaperPosition(
                    side="long", qty=1e12, initial_qty=1e12, entry_price=1e-9,
                    initial_notional=1000.0, initial_fee=0.0, entry_mid=1e-9,
                    entry_ts=999.0, entry_slippage_bps=0.0, size_decimals=5,
                )
                broker = PaperBroker(cash=10000.0, position=position)
                book = _book(1000.0, 1.1e-9, 1.2e-9,
                             ((1.1e-9, 0.00001),), ((1.2e-9, 1e12),))
                _snapshot(engine, broker, book, "BTC", "A", 1.0, 1.0, 1000.0)
                core_equity = engine.core.sleeves["A"].equity
                core_mark = engine.core.sleeves["A"].unrealized_pnl
                with self.assertRaisesRegex(RuntimeError, "PAPER_EXIT_REMAINDER_UNREPRESENTABLE"):
                    _apply_exit(engine, broker, book, book.mid, "BTC", "A", 0.0005,
                                "TEST", 1.0, close_producer="paper", close_sequence=1,
                                execution_id="exit-1")
                self.assertTrue(engine.core.fault_halted)
                self.assertEqual(engine.core.fault_reason, "PAPER_EXIT_REMAINDER_UNREPRESENTABLE")
                self.assertEqual(engine.core.close_streams["paper"]["sequence"], 0)
                self.assertEqual(engine.core.sleeves["A"].equity, core_equity)
                self.assertEqual(engine.core.sleeves["A"].unrealized_pnl, core_mark)
                self.assertEqual(broker.cash, 10000.0)
                self.assertIs(broker.position, position)
                self.assertEqual(position.qty, 1e12)
                self.assertEqual(position.exit_fills, 0)
            with SidecarEngine(root / "state.json", root / "audit.jsonl") as restored:
                self.assertTrue(restored.core.fault_halted)
                self.assertEqual(restored.core.fault_reason, "PAPER_EXIT_REMAINDER_UNREPRESENTABLE")
                self.assertEqual(restored.core.close_streams["paper"]["sequence"], 0)

    def test_tiny_close_cashflow_faults_before_any_close(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with SidecarEngine(root / "state.json", root / "audit.jsonl") as engine:
                engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=999.0)
                engine.handle("/register_close_producer", {"producer": "paper", "reason": "test"}, now=999.0)
                engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []}, now=1000.0)
                code, decision = engine.handle("/evaluate", {"intent": {
                    "strategy_id": "A", "asset": "BTC", "venue": "venue", "collateral": "USDC",
                    "side": "long", "desired_notional": 100.0,
                }}, now=1001.0)
                self.assertEqual(code, 200)
                broker = PaperBroker(cash=10000.0)
                entry = _book(1001.0, 0.99e-7, 1e-7, ((0.99e-7, 1e-8),), ((1e-7, 1e-8),))
                position = _apply_entry(engine, broker, entry, decision, "long", 1e-7,
                                        "BTC", "A", 0.0, 1.0, 8)
                self.assertEqual(position.initial_notional, 1e-15)
                book = _book(1002.0, 0.9e-7, 0.91e-7, ((0.9e-7, 1e-8),), ((0.91e-7, 1.0),))
                _snapshot(engine, broker, book, "BTC", "A", 1.0, 1.0, 1002.0)
                with self.assertRaisesRegex(RuntimeError, "PAPER_CASHFLOW_UNREPRESENTABLE"):
                    _apply_exit(engine, broker, book, book.mid, "BTC", "A", 0.0, "TEST", 1.0,
                                close_producer="paper", close_sequence=1, execution_id="exit-1")
                self.assertTrue(engine.core.fault_halted)
                self.assertEqual(engine.core.close_streams["paper"]["sequence"], 0)
                self.assertIs(broker.position, position)
                self.assertEqual(broker.cash, 10000.0)

    def test_tiny_entry_fee_faults_before_booking(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with SidecarEngine(root / "state.json", root / "audit.jsonl") as engine:
                engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=999.0)
                engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []}, now=1000.0)
                code, decision = engine.handle("/evaluate", {"intent": {
                    "strategy_id": "A", "asset": "BTC", "venue": "venue", "collateral": "USDC",
                    "side": "long", "desired_notional": 100.0,
                }}, now=1001.0)
                self.assertEqual(code, 200)
                broker = PaperBroker(cash=10000.0)
                book = _book(1001.0, 0.99e-7, 1e-7, ((0.99e-7, 1e-8),), ((1e-7, 1e-8),))
                with self.assertRaisesRegex(RuntimeError, "PAPER_CASHFLOW_UNREPRESENTABLE"):
                    _apply_entry(engine, broker, book, decision, "long", 1e-7,
                                 "BTC", "A", 0.0005, 1.0, 8)
                self.assertTrue(engine.core.fault_halted)
                self.assertIsNone(broker.position)
                self.assertNotIn(decision["order_id"], engine.core.in_flight)
                self.assertEqual(broker.cash, 10000.0)
                self.assertEqual(engine.core.sleeves["A"].equity, 10000.0)

    def test_tiny_representable_trade_keeps_true_return_and_prices(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with SidecarEngine(root / "state.json", root / "audit.jsonl") as engine:
                engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 1e-15}, now=999.0)
                engine.handle("/register_close_producer", {"producer": "paper", "reason": "test"}, now=999.0)
                position = PaperPosition(side="long", qty=1e-8, initial_qty=1e-8, entry_price=1e-7,
                                         initial_notional=1e-15, initial_fee=0.0, entry_mid=1e-7,
                                         entry_ts=999.0, entry_slippage_bps=0.0, size_decimals=8)
                broker = PaperBroker(cash=1e-15, position=position)
                book = _book(1000.0, 0.9e-7, 0.91e-7, ((0.9e-7, 1e-8),), ((0.91e-7, 1.0),))
                _snapshot(engine, broker, book, "BTC", "A", 1.0, 1.0, 1000.0)
                remaining, trade, _ = _apply_exit(
                    engine, broker, book, book.mid, "BTC", "A", 0.0, "TEST", 1.0,
                    close_producer="paper", close_sequence=1, execution_id="exit-1",
                )
                self.assertIsNone(remaining)
                self.assertAlmostEqual(trade["return_pct"], -10.0)
                self.assertEqual(trade["entry_notional"], 1e-15)
                self.assertEqual(trade["exit_vwap"], 0.9e-7)
                self.assertLess(trade["net_pnl"], 0.0)
                self.assertEqual(broker.cash, 1e-15 + trade["net_pnl"])

    def test_invalid_return_denominator_faults_before_close(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with SidecarEngine(root / "state.json", root / "audit.jsonl") as engine:
                engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=999.0)
                engine.handle("/register_close_producer", {"producer": "paper", "reason": "test"}, now=999.0)
                position = PaperPosition(side="long", qty=1.0, initial_qty=1.0, entry_price=100.0,
                                         initial_notional=0.0, initial_fee=0.0, entry_mid=100.0,
                                         entry_ts=999.0, entry_slippage_bps=0.0, size_decimals=0)
                broker = PaperBroker(cash=10000.0, position=position)
                book = _book(1000.0, 101.0, 102.0, ((101.0, 1.0),), ((102.0, 1.0),))
                _snapshot(engine, broker, book, "BTC", "A", 1.0, 1.0, 1000.0)
                with self.assertRaisesRegex(RuntimeError, "PAPER_RETURN_UNREPRESENTABLE"):
                    _apply_exit(engine, broker, book, book.mid, "BTC", "A", 0.0, "TEST", 1.0,
                                close_producer="paper", close_sequence=1, execution_id="exit-1")
                self.assertTrue(engine.core.fault_halted)
                self.assertEqual(engine.core.close_streams["paper"]["sequence"], 0)
                self.assertIs(broker.position, position)
                self.assertEqual(broker.cash, 10000.0)

    def test_entry_rounds_down_then_reprices_across_book(self):
        levels = ((59600.0, 0.02), (59601.0, 1.0))
        original = simulate_market_fill(levels, "long", 3000.0)
        rounded = _quantize_paper_fill(levels, original, 5)
        self.assertEqual(rounded.qty, 0.05033)
        self.assertEqual(rounded.levels_consumed, 2)
        self.assertAlmostEqual(rounded.notional, 0.02 * 59600.0 + 0.03033 * 59601.0)
        self.assertLessEqual(rounded.notional, 3000.0)
        self.assertLess(rounded.notional, 3000.0)
        self.assertFalse(rounded.partial)

    def test_thin_depth_and_subminimum_lot_remain_unfilled(self):
        levels = ((100.0, 0.000019),)
        original = simulate_market_fill_by_qty(levels, "short", 0.00005)
        rounded = _quantize_paper_fill(levels, original, 5)
        self.assertEqual(rounded.qty, 0.00001)
        self.assertTrue(rounded.partial)
        self.assertEqual(rounded.notional, 0.001)
        no_lot = simulate_market_fill_by_qty(((100.0, 0.000009),), "short", 0.00005)
        self.assertFalse(_quantize_paper_fill(((100.0, 0.000009),), no_lot, 5).filled)

    def test_invalid_or_missing_instrument_precision_is_rejected(self):
        client = HyperliquidPublicClient(clock=lambda: 1000.0)
        self.addCleanup(client.close)
        context = {"markPx": "100", "midPx": "100", "funding": "0",
                   "openInterest": "1", "dayNtlVlm": "1000"}
        for value in (None, True, -1, 9, 1.5, "5"):
            with self.subTest(value=value):
                meta = {"name": "BTC"}
                if value is not None:
                    meta["szDecimals"] = value
                with patch.object(client, "_post", return_value=([{"universe": [meta]}, [context]], 1.0)):
                    with self.assertRaisesRegex(ValueError, "szDecimals"):
                        client.fetch_context("BTC")
        with patch.object(client, "_post", return_value=(
            [{"universe": [{"name": "BTC", "szDecimals": 5}]}, [context]], 1.0
        )):
            self.assertEqual(client.fetch_context("BTC").size_decimals, 5)

    def test_unfillable_entry_cancels_reservation_and_reports_cancel_failure(self):
        for fail_cancel in (False, True):
            with self.subTest(fail_cancel=fail_cancel), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                with SidecarEngine(root / "state.json", root / "audit.jsonl") as engine:
                    engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=999.0)
                    engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []}, now=1000.0)
                    code, decision = engine.handle("/evaluate", {"intent": {
                        "strategy_id": "A", "asset": "BTC", "venue": "venue",
                        "collateral": "USDC", "side": "long", "desired_notional": 0.05,
                    }}, now=1001.0)
                    self.assertEqual(code, 200)
                    self.assertIsNotNone(decision["order_id"])
                    book = _book(1001.0, 59600.0, 59601.0,
                                 ((59600.0, 1.0),), ((59601.0, 1.0),))
                    broker = PaperBroker(cash=10000.0)
                    handle = engine.handle

                    def maybe_fail(route, body, **kwargs):
                        if fail_cancel and route == "/cancel":
                            return 500, {"error": "disk"}
                        return handle(route, body, **kwargs)

                    with patch.object(engine, "handle", side_effect=maybe_fail):
                        if fail_cancel:
                            with self.assertRaisesRegex(RuntimeError, "cancellation rejected"):
                                _apply_entry(engine, broker, book, decision, "long", book.mid,
                                             "BTC", "A", 0.0005, 1.0, 5)
                        else:
                            self.assertIsNone(_apply_entry(engine, broker, book, decision, "long",
                                                          book.mid, "BTC", "A", 0.0005, 1.0, 5))
                    self.assertEqual(decision["order_id"] in engine.core.in_flight, fail_cancel)
                    self.assertIsNone(broker.position)
                    self.assertEqual(broker.cash, 10000.0)

    def test_partial_exit_and_remaining_position_stay_lot_aligned(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            clock = _FakeClock(1000.0)
            client = DepthClient(clock)
            with SidecarEngine(root / "state.json", root / "audit.jsonl", clock=clock) as engine:
                engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=999.0)
                session = PaperSession(engine, client, _paper_config(temporary), root / "ticks.jsonl",
                                       clock=clock, sleep=clock.sleep)
                session.pending_action = {"kind": "entry", "side": "long", "decision_mid": 100.0,
                                          "decision_ts": 1000.0}
                session._tick(io.StringIO())
                quantity = session.broker.position.qty
                self.assertEqual(Decimal(str(quantity)) % Decimal("0.00001"), 0)
                client.bid_qty = quantity * 0.3333
                clock.now += 1.0
                session.pending_action = {"kind": "exit", "exit_reason": "TEST", "decision_mid": 100.0,
                                          "decision_ts": clock.now}
                session._tick(io.StringIO())
                action = session.ticks[-1]["action"]
                self.assertTrue(action["partial"])
                self.assertEqual(Decimal(str(action["filled_qty"])) % Decimal("0.00001"), 0)
                self.assertEqual(Decimal(str(session.broker.position.qty)) % Decimal("0.00001"), 0)
                client.bid_qty = 100.0
                clock.now += 1.0
                session._tick(io.StringIO())
                self.assertIsNone(session.broker.position)
                self.assertEqual(len(session.trades), 1)
                self.assertEqual(session.trades[0]["size_decimals"], 5)
                self.assertTrue(all(Decimal(str(item["filled_qty"])) % Decimal("0.00001") == 0
                                    for item in session.trades[0]["exit_fills"]))
                self.assertAlmostEqual(session.broker.cash - 10000.0,
                                       session.trades[0]["net_pnl"], places=7)

    def test_precision_change_with_exposure_halts_without_exit(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            clock = _FakeClock(1000.0)
            client = DepthClient(clock)
            with SidecarEngine(root / "state.json", root / "audit.jsonl", clock=clock) as engine:
                engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=999.0)
                session = PaperSession(engine, client, _paper_config(temporary), root / "ticks.jsonl",
                                       clock=clock, sleep=clock.sleep)
                session.pending_action = {"kind": "entry", "side": "long", "decision_mid": 100.0,
                                          "decision_ts": 1000.0}
                session._tick(io.StringIO())
                quantity = session.broker.position.qty
                clock.now += 1.0
                context = replace(client.fetch_context("BTC"), size_decimals=4)
                session.last_context = None
                with patch.object(client, "fetch_context", return_value=context):
                    with self.assertRaisesRegex(RuntimeError, "PAPER_SIZE_PRECISION_CHANGED"):
                        session._tick(io.StringIO())
                self.assertTrue(engine.core.fault_halted)
                self.assertEqual(session.broker.position.qty, quantity)
                self.assertEqual(session.trades, [])


if __name__ == "__main__":
    unittest.main()
