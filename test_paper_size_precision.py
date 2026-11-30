"""Simulated quantities must honor the observed instrument size precision."""

import io
import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from hyperliquid_paper import (
    HyperliquidPublicClient, PaperBroker, PaperFill, PaperSession, _apply_entry, _quantize_paper_fill,
    simulate_market_fill, simulate_market_fill_by_qty,
)
from sidecar import SidecarEngine
from test_fault_injection import _FakeClock, _book, _paper_config
from test_paper_tick_accounting import DepthClient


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

    def test_entry_rounds_down_then_reprices_across_book(self):
        levels = ((59600.0, 0.02), (59601.0, 1.0))
        original = simulate_market_fill(levels, "long", 3000.0)
        rounded = _quantize_paper_fill(levels, original, 5)
        self.assertEqual(rounded.qty, 0.05033)
        self.assertEqual(rounded.levels_consumed, 2)
        self.assertAlmostEqual(rounded.notional, 0.02 * 59600.0 + 0.03033 * 59601.0)
        self.assertLessEqual(rounded.notional, 3000.0)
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
