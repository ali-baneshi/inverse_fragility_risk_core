"""Regression checks for completed-trade PnL and Canary accounting."""

import json
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path

from examples.adapter_example import GuardedExchange, _MockExchange
from inverse_fragility.forensics import analyze_audit_log
from tests.test_hardening import _apply_test_exit, _open_short, _paper_book, _paper_engine


class CompletedTradeTests(unittest.TestCase):
    def test_invalid_aggregate_fails_closed_without_changing_ledger(self):
        for aggregate, raw_return, is_close, counts_for_canary in (
            (-1.0, 0.01, True, True),
            (0.0, 0.01, True, True),
            (1.0, 0.0, True, True),
            (float("nan"), 0.01, True, True),
            (True, 0.01, True, True),
            (1.0, 0.0, False, False),
            (1.0, 0.0, True, False),
        ):
            with self.subTest(aggregate=aggregate, is_close=is_close), tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
                engine, _ = _paper_engine(tmp, resources)
                engine.core.register_close_producer("test-close", "synthetic test")
                before = engine.core.sleeves["A"].equity
                code, _ = engine.handle(
                    "/fill",
                    {"strategy_id": "A", "realized_pnl": 1.0, "raw_return": raw_return,
                     "is_close": is_close, "counts_for_canary": counts_for_canary,
                     "released_unrealized_pnl": 0.0 if is_close else None,
                     **({"close_producer": "test-close", "close_sequence": 1,
                         "execution_id": "synthetic-1"} if is_close else {}),
                     "trade_realized_pnl": aggregate},
                    now=1001.0,
                )
                self.assertEqual(code, 400)
                self.assertEqual(engine.core.sleeves["A"].equity, before)
                self.assertTrue(engine.core.fault_halted)

    def test_missing_aggregate_keeps_legacy_sign_guard(self):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
            engine, _ = _paper_engine(tmp, resources)
            engine.core.register_close_producer("test-close", "synthetic test")
            code, _ = engine.handle(
                "/fill",
                {"strategy_id": "A", "realized_pnl": -1.0, "raw_return": 0.01,
                 "close_producer": "test-close", "close_sequence": 1, "execution_id": "synthetic-1"},
                now=1001.0,
            )
            self.assertEqual(code, 400)
            self.assertTrue(engine.core.fault_halted)

    def test_adapter_forwards_completed_trade_pnl(self):
        class Exchange(_MockExchange):
            def create_order(self, asset, side, qty, expected_price, reduce_only):
                return {"status": "filled", "asset": asset, "side": side, "filled_qty": qty,
                        "fill_price": expected_price, "realized_pnl": -1.0,
                        "raw_return": 0.01, "trade_realized_pnl": 2.0,
                        "released_unrealized_pnl": 0.0, "execution_id": "synthetic-1"}

        with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
            engine, _ = _paper_engine(tmp, resources)
            engine.core.register_close_producer("test-exchange", "synthetic test")
            self.assertEqual(engine.handle("/snapshot", {
                "total_equity": 10000.0,
                "positions": [{"strategy_id": "A", "asset": "BTC", "venue": "venue",
                               "collateral": "USDC", "side": "long", "notional": 100.0}],
                "sleeve_unrealized_pnl": {"A": 0.0},
            }, now=1000.0)[0], 200)
            guarded = GuardedExchange(Exchange(equity=10000.0), engine.core, "A", "venue", "USDC",
                                      close_producer="test-exchange", close_sequence_for_execution=lambda execution_id: 1)
            guarded.create_order("BTC", "short", 100.0, 100.0, reduce_only=True, now=1001.0)
            self.assertEqual(engine.core.sleeves["A"].equity, 9999.0)
            self.assertFalse(engine.core.fault_halted)

    def test_partial_exits_use_whole_trade_result(self):
        for first_price, final_price, expected_positive in (
            (95.0, 101.0, True),
            (105.0, 99.0, False),
        ):
            with self.subTest(first_price=first_price), tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
                engine, broker = _paper_engine(tmp, resources)
                entry = _paper_book(1001.0, 100.0, 100.1, ((100.0, 10.0),), ((100.1, 10.0),))
                _open_short(engine, broker, entry)
                engine.core.start_canary("A", 1001.0)
                first = _paper_book(1002.0, first_price - 0.1, first_price,
                                    ((first_price - 0.1, 10.0),), ((first_price, 3.0),))
                remaining, trade, _ = _apply_test_exit(
                    engine, broker, first, first.mid, "BTC", "A", 0.0005, "TEST", 1.0
                )
                self.assertIsNotNone(remaining)
                self.assertIsNone(trade)
                self.assertEqual(engine.core.sleeves["A"].canary_trades, 0)
                final = _paper_book(1003.0, final_price - 0.1, final_price,
                                    ((final_price - 0.1, 10.0),), ((final_price, 10.0),))
                remaining, trade, _ = _apply_test_exit(
                    engine, broker, final, final.mid, "BTC", "A", 0.0005, "TEST", 1.0
                )
                self.assertIsNone(remaining)
                self.assertEqual(trade["net_pnl"] > 0, expected_positive)
                self.assertFalse(engine.core.fault_halted)
                self.assertAlmostEqual(broker.cash, engine.core.sleeves["A"].equity)
                self.assertEqual(engine.core.sleeves["A"].canary_trades, int(expected_positive))
                records = [json.loads(line) for line in (Path(tmp) / "audit.jsonl").read_text().splitlines()]
                close_fills = [record for record in records if record["event"] == "fill" and record["is_close"]]
                self.assertEqual([record["counts_for_canary"] for record in close_fills], [False, True])
                final_fill = close_fills[-1]
                self.assertNotEqual(final_fill["realized_pnl"] > 0, expected_positive)
                self.assertAlmostEqual(final_fill["trade_realized_pnl"], trade["net_pnl"])
                self.assertTrue(analyze_audit_log(Path(tmp) / "audit.jsonl").chain_valid)

    def test_entry_fee_can_make_whole_trade_a_loss(self):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
            engine, broker = _paper_engine(tmp, resources)
            entry = _paper_book(1001.0, 100.0, 100.1, ((100.0, 10.0),), ((100.1, 10.0),))
            _open_short(engine, broker, entry)
            final = _paper_book(1002.0, 99.90, 99.95, ((99.90, 10.0),), ((99.95, 10.0),))
            remaining, trade, _ = _apply_test_exit(
                engine, broker, final, final.mid, "BTC", "A", 0.0005, "TEST", 1.0
            )
            self.assertIsNone(remaining)
            self.assertLess(trade["net_pnl"], 0.0)
            self.assertAlmostEqual(broker.cash, engine.core.sleeves["A"].equity)
            self.assertFalse(engine.core.fault_halted)


if __name__ == "__main__":
    unittest.main()
