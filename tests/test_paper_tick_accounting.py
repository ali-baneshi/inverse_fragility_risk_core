"""Paper ticks must report the account after each real simulated fill."""

import io
import json
import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal, ROUND_DOWN
from pathlib import Path
from unittest.mock import patch

from inverse_fragility.hyperliquid_paper import PaperSession
from inverse_fragility.sidecar import SidecarEngine
from tests.test_fault_injection import _FakeClock, _ScriptedClient, _book, _paper_config


class DepthClient(_ScriptedClient):
    def __init__(self, clock):
        super().__init__(clock, [100.0])
        self.mid = 100.0
        self.bid_qty = 100.0

    def fetch_book(self, coin):
        return _book(
            self.clock(), self.mid - 0.05, self.mid + 0.05,
            ((self.mid - 0.05, self.bid_qty),), ((self.mid + 0.05, 100.0),),
        )


class PaperTickAccountingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.engine = SidecarEngine(root / "state.json", root / "audit.jsonl")
        self.addCleanup(self.engine.close)
        self.assertEqual(self.engine.handle("/register_sleeve", {
            "strategy_id": "A", "equity": 10000.0,
        }, now=999.0)[0], 200)
        self.clock = _FakeClock(1000.0)
        self.client = DepthClient(self.clock)
        self.session = PaperSession(
            self.engine, self.client,
            _paper_config(self.temporary.name, fee_bps=5.0, lookback_sec=1000.0),
            root / "ticks.jsonl", clock=self.clock, sleep=self.clock.sleep,
        )
        self.output = io.StringIO()
        self.session.pending_action = {
            "kind": "entry", "side": "long", "decision_mid": 100.0,
            "decision_ts": 1000.0,
        }

    def assert_tick_matches_account(self):
        tick = self.session.ticks[-1]
        notional, unrealized = self.session.broker.mark(self.client.mid)
        self.assertAlmostEqual(tick["broker_cash"], self.session.broker.cash, places=7)
        self.assertAlmostEqual(tick["unrealized_pnl"], unrealized, places=7)
        self.assertAlmostEqual(tick["confirmed_equity"], self.session.broker.cash + unrealized, places=7)
        self.assertAlmostEqual(self.session.equity_curve[-1], self.session.broker.cash + unrealized, places=7)
        sleeve = self.engine.core.sleeves["A"]
        self.assertAlmostEqual(sleeve.unrealized_pnl, unrealized, places=7)
        self.assertEqual(bool(self.engine.core.positions), bool(notional))

    def test_entry_tick_reports_post_fill_fee_and_mark(self):
        self.session._tick(self.output)
        self.assertIsNotNone(self.session.broker.position)
        self.assertEqual(self.session.ticks[-1]["action"]["kind"], "entry")
        self.assert_tick_matches_account()

    def test_partial_and_complete_exit_ticks_report_post_fill_account(self):
        self.session._tick(self.output)
        quantity = self.session.broker.position.qty
        self.clock.now += 1.0
        self.client.mid = 101.0
        self.client.bid_qty = quantity / 2.0
        self.session.pending_action = {
            "kind": "exit", "exit_reason": "TEST", "decision_mid": 101.0,
            "decision_ts": self.clock.now,
        }
        self.session._tick(self.output)
        self.assertTrue(self.session.ticks[-1]["action"]["partial"])
        self.assert_tick_matches_account()

        self.clock.now += 1.0
        self.client.bid_qty = 100.0
        self.session._tick(self.output)
        self.assertIsNone(self.session.broker.position)
        self.assertFalse(self.session.ticks[-1]["action"]["partial"])
        self.assert_tick_matches_account()
        self.assertEqual(len(self.session.trades), 1)
        trade = self.session.trades[0]
        self.assertAlmostEqual(
            self.session.broker.cash - 10000.0, trade["net_pnl"], places=7,
        )

    def test_partial_exit_waits_for_new_book_before_reusing_depth(self):
        self.session._tick(self.output)
        quantity = self.session.broker.position.qty
        self.client.bid_qty = quantity * 0.6
        self.session.pending_action = {
            "kind": "exit", "exit_reason": "TEST", "decision_mid": 100.0,
            "decision_ts": self.clock.now,
        }
        frozen_timestamp = self.session.last_exchange_time_ms
        fetch = self.client.fetch_book
        with patch.object(self.client, "fetch_book", side_effect=lambda coin: replace(
            fetch(coin), exchange_time_ms=frozen_timestamp
        )):
            self.clock.now += 1.0
            self.session._tick(self.output)
            remaining = self.session.broker.position.qty
            cash = self.session.broker.cash
            self.assertTrue(self.session.ticks[-1]["action"]["partial"])
            self.clock.now += 1.0
            self.session._tick(self.output)
            self.assertEqual(self.session.broker.position.qty, remaining)
            self.assertEqual(self.session.broker.cash, cash)
            self.assertEqual(self.session.ticks[-1]["action"]["reason"], "BOOK_DEPTH_ALREADY_CONSUMED")
            self.assertEqual(self.session.pending_action["kind"], "exit")
        self.clock.now += 1.0
        self.session._tick(self.output)
        self.assertIsNone(self.session.broker.position)
        self.assertEqual(len(self.session.trades), 1)
        self.assertAlmostEqual(self.session.broker.cash - 10000.0,
                               self.session.trades[0]["net_pnl"], places=7)

    def test_entry_waits_if_its_side_was_consumed_by_a_close(self):
        self.session._tick(self.output)
        frozen_timestamp = self.session.last_exchange_time_ms
        fetch = self.client.fetch_book
        with patch.object(self.client, "fetch_book", side_effect=lambda coin: replace(
            fetch(coin), exchange_time_ms=frozen_timestamp
        )):
            self.clock.now += 1.0
            self.session.pending_action = {
                "kind": "exit", "exit_reason": "TEST", "decision_mid": 100.0,
                "decision_ts": self.clock.now,
            }
            self.session._tick(self.output)
            self.assertIsNone(self.session.broker.position)
            self.clock.now += 1.0
            self.session.pending_action = {
                "kind": "entry", "side": "short", "decision_mid": 100.0,
                "decision_ts": self.clock.now,
            }
            self.session._tick(self.output)
            self.assertIsNone(self.session.broker.position)
            self.assertEqual(self.engine.core.in_flight, {})
            self.assertEqual(self.session.ticks[-1]["action"]["reason"], "BOOK_DEPTH_ALREADY_CONSUMED")
            self.assertEqual(self.session.pending_action["kind"], "entry")
        self.clock.now += 1.0
        self.session._tick(self.output)
        self.assertEqual(self.session.broker.position.side, "short")

    def test_partial_and_unfilled_retries_keep_original_exit_reference(self):
        self.session._tick(self.output)
        quantity = self.session.broker.position.qty
        self.session.pending_action = {
            "kind": "exit", "exit_reason": "TEST", "decision_mid": 100.0,
            "decision_ts": self.clock.now,
        }
        self.clock.now += 1
        self.client.mid = 90.0
        self.client.bid_qty = quantity * 0.5
        self.session._tick(self.output)
        self.assertTrue(self.session.ticks[-1]["action"]["partial"])
        self.clock.now += 1
        self.client.bid_qty = 0.00000001
        self.session._tick(self.output)
        self.assertEqual(self.session.pending_action["decision_mid"], 100.0)
        self.clock.now += 11
        self.client.mid = 89.0
        self.client.bid_qty = 100.0
        self.session._tick(self.output)
        action = self.session.ticks[-1]["action"]
        self.assertEqual(action["decision_mid"], 100.0)
        self.assertGreater(action["stale_delay_sec"], 10.0)
        self.assertAlmostEqual(action["outage_gap_bps"], -1100.0)
        trade = self.session.trades[-1]
        self.assertEqual([fill["decision_mid"] for fill in trade["exit_fills"]], [100.0, 100.0])
        weighted = sum(fill["filled_qty"] * fill["exit_slippage_bps"] for fill in trade["exit_fills"])
        self.assertAlmostEqual(trade["exit_slippage_bps"], weighted / quantity, places=5)

    def test_execution_evidence_reconstructs_multilevel_fill(self):
        book = _book(self.clock(), 99.95, 100.05, ((99.95, 100.0),),
                     ((100.05, 0.5), (101.0, 100.0)))
        with patch.object(self.client, "fetch_book", return_value=book):
            self.session._tick(self.output)
        evidence = json.loads((Path(self.temporary.name) / "execution.jsonl").read_text())
        action = self.session.ticks[-1]["action"]
        self.assertEqual(action["execution_attempt_id"], evidence["attempt_id"])
        self.assertEqual(evidence["levels"], [[100.05, 0.5], [101.0, 100.0]])
        remaining = evidence["target"]
        unrounded = 0.0
        for price, size in evidence["levels"]:
            consumed = min(remaining, price * size)
            unrounded += consumed / price
            remaining -= consumed
        step = Decimal(1).scaleb(-evidence["size_decimals"])
        quantity = float(Decimal(str(unrounded)).quantize(step, rounding=ROUND_DOWN))
        first = min(quantity, evidence["levels"][0][1])
        notional = first * 100.05 + (quantity - first) * 101.0
        self.assertAlmostEqual(action["filled_qty"], quantity)
        self.assertAlmostEqual(action["filled_notional"], notional)
        self.assertEqual(action["levels_consumed"], 2)

    def test_evidence_write_failure_halts_before_entry_fill(self):
        with patch.object(self.session, "_record_execution_attempt", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                self.session._tick(self.output)
        self.assertIsNone(self.session.broker.position)
        self.assertTrue(self.engine.core.fault_halted)
        self.assertEqual(self.engine.core.in_flight, {})

    def test_evidence_failure_reports_ambiguous_reservation_cancellation(self):
        handle = self.engine.handle
        def lose_cancel(route, body, **kwargs):
            result = handle(route, body, **kwargs)
            if route == "/cancel":
                raise ConnectionError("lost response")
            return result
        with patch.object(self.session, "_record_execution_attempt", side_effect=OSError("disk full")), \
             patch.object(self.engine, "handle", side_effect=lose_cancel):
            with self.assertRaisesRegex(RuntimeError, "cancellation ambiguous"):
                self.session._tick(self.output)
        self.assertTrue(self.engine.core.fault_halted)
        self.assertIsNone(self.session.broker.position)

    def test_failed_execution_keeps_predispatch_depth_evidence(self):
        with patch.object(self.session, "_require_execution_data", side_effect=RuntimeError("stale")):
            with self.assertRaisesRegex(RuntimeError, "stale"):
                self.session._tick(self.output)
        evidence = json.loads((Path(self.temporary.name) / "execution.jsonl").read_text())
        self.assertEqual(evidence["levels"], [[100.05, 100.0]])
        self.assertIsNone(self.session.broker.position)

    def test_oversized_depth_halts_before_fill_instead_of_truncating_evidence(self):
        levels = tuple((100.05 + index, 1.0) for index in range(101))
        book = _book(self.clock(), 99.95, 100.05, ((99.95, 100.0),), levels)
        with patch.object(self.client, "fetch_book", return_value=book):
            with self.assertRaisesRegex(ValueError, "evidence limit"):
                self.session._tick(self.output)
        self.assertIsNone(self.session.broker.position)
        self.assertTrue(self.engine.core.fault_halted)


if __name__ == "__main__":
    unittest.main()
