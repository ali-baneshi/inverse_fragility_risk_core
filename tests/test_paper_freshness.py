"""Stale or future venue timestamps must not renew leases or simulate fills."""

import io
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from inverse_fragility.forensics import analyze_audit_log
from inverse_fragility.hyperliquid_paper import HyperliquidPublicClient, PaperSession
from inverse_fragility.sidecar import SidecarEngine
from tests.test_fault_injection import _FakeClock, _paper_config
from tests.test_paper_tick_accounting import DepthClient


class TimestampClient(DepthClient):
    def __init__(self, clock):
        super().__init__(clock)
        self.offset_ms = 0

    def fetch_book(self, coin):
        book = super().fetch_book(coin)
        return replace(book, exchange_time_ms=book.exchange_time_ms + self.offset_ms)


class PaperFreshnessTests(unittest.TestCase):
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
        self.client = TimestampClient(self.clock)
        self.session = PaperSession(
            self.engine, self.client, _paper_config(self.temporary.name),
            root / "ticks.jsonl", clock=self.clock, sleep=self.clock.sleep,
        )
        self.output = io.StringIO()
        self.session.pending_action = {
            "kind": "entry", "side": "long", "decision_mid": 100.0,
            "decision_ts": 1000.0,
        }

    def test_advancing_old_books_never_refresh_lease_or_fill(self):
        self.client.offset_ms = -600000
        self.session.last_exchange_time_ms = 399000
        for _ in range(2):
            self.session._tick(self.output)
            self.assertEqual(self.session.ticks[-1]["error"], "stale_book_timestamp")
            self.assertIsNone(self.engine.core.last_snapshot_ts)
            self.assertIsNone(self.session.broker.position)
            self.assertEqual(self.session.last_exchange_time_ms, 399000)
            self.clock.now += 1.0
        self.clock.now = 1012.0
        self.client.offset_ms = 0
        self.session._tick(self.output)
        self.assertEqual(self.session.ticks[-1]["action"]["reason"], "STALE_PENDING_ACTION")
        self.assertIsNone(self.session.broker.position)

    def test_future_book_never_refreshes_lease_or_fills(self):
        for offset_ms in (1, 6000):
            with self.subTest(offset_ms=offset_ms):
                self.client.offset_ms = offset_ms
                self.session._tick(self.output)
                self.assertEqual(self.session.ticks[-1]["error"], "future_book_timestamp")
                self.assertEqual(self.session.ticks[-1]["book_latency_ms"], 1.0)
                self.assertEqual(self.session.ticks[-1]["context_latency_ms"], 1.0 if offset_ms == 1 else None)
                self.assertIsNone(self.engine.core.last_snapshot_ts)
                self.assertIsNone(self.session.broker.position)
                self.assertEqual(self.session.last_exchange_time_ms, 0)

    def test_rejected_book_retains_concurrent_context_failure_and_latency(self):
        self.session.pending_action = None
        self.session._tick(self.output)
        self.session.cfg = replace(self.session.cfg, context_sec=1.0)
        self.clock.now = 1010.0
        self.client.offset_ms = -6000
        with patch.object(self.client, "fetch_context", side_effect=ConnectionError("context down")):
            self.session._tick(self.output)
            record = self.session.ticks[-1]
            self.assertEqual(record["error"], "stale_book_timestamp")
            self.assertEqual(record["context_error"], "ConnectionError: context down")
            self.assertEqual(record["book_latency_ms"], 1.0)
            self.assertIsNone(record["context_latency_ms"])
            with patch.object(self.client, "fetch_book", side_effect=ConnectionError("book down")):
                self.session._tick(self.output)
        record = self.session.ticks[-1]
        self.assertIn("book down", record["error"])
        self.assertEqual(record["context_error"], "ConnectionError: context down")
        self.assertIsNone(record["context_latency_ms"])

    def test_freshness_boundary_is_inclusive(self):
        self.client.offset_ms = -5000
        self.session._tick(self.output)
        self.assertNotIn("error", self.session.ticks[-1])
        self.assertIsNotNone(self.session.broker.position)
        self.assertEqual(self.engine.core.last_snapshot_ts, 1000.0)

    def test_rejected_books_never_contaminate_live_spread_history(self):
        client = HyperliquidPublicClient(clock=self.clock, sleep=self.clock.sleep)
        timestamp = [1_000_000]
        def post(payload):
            if payload["type"] == "metaAndAssetCtxs":
                return ([{"universe": [{"name": "BTC", "szDecimals": 5}]}, [{"markPx": "100", "midPx": "100",
                    "funding": "0", "openInterest": "1", "dayNtlVlm": "1000"}]], 1.0)
            return ({"coin": "BTC", "time": timestamp[0], "levels": [[{"px": "99", "sz": "10"}],
                     [{"px": "101", "sz": "10"}]]}, 1.0)
        client._post = post
        self.session.client = client
        self.session.pending_action = None
        self.session._tick(self.output)
        self.assertEqual(len(client.spread_history), 1)
        self.clock.now = 1001.0
        timestamp[0] = 1_001_001
        self.session._tick(self.output)
        self.assertEqual(self.session.ticks[-1]["error"], "future_book_timestamp")
        self.assertEqual(len(client.spread_history), 1)
        self.clock.now = 1010.0
        timestamp[0] = 1_001_000
        self.session._tick(self.output)
        self.assertEqual(self.session.ticks[-1]["error"], "stale_book_timestamp")
        self.assertEqual(len(client.spread_history), 1)
        timestamp[0] = "invalid"
        with self.assertRaises(ValueError):
            client.fetch_book("BTC")
        self.assertEqual(len(client.spread_history), 1)

    def test_end_of_run_does_not_fill_against_advancing_old_books(self):
        self.session._tick(self.output)
        self.assertIsNotNone(self.session.broker.position)
        self.clock.now = 2000.0
        self.client.offset_ms = -600000
        self.session._close_at_end(self.output)
        self.assertIsNotNone(self.session.error)
        self.assertIsNotNone(self.session.broker.position)
        self.assertEqual(self.session.trades, [])
        self.assertEqual(len([tick for tick in self.session.ticks if tick.get("end_of_run")]), 3)
        self.assertTrue(self.engine.core.fault_halted)
        self.assertEqual(analyze_audit_log(self.engine.audit_path).fault_halts, 1)

    def test_end_of_run_does_not_fill_against_future_books(self):
        self.session._tick(self.output)
        self.assertIsNotNone(self.session.broker.position)
        self.clock.now += 1.0
        self.client.offset_ms = 6000
        self.session._close_at_end(self.output)
        self.assertIsNotNone(self.session.error)
        self.assertIsNotNone(self.session.broker.position)
        self.assertEqual(self.session.trades, [])

    def test_end_of_run_does_not_fill_against_frozen_book(self):
        self.session._tick(self.output)
        self.clock.now += 6.0
        self.client.offset_ms = -6000
        self.session._close_at_end(self.output)
        self.assertIn("frozen", self.session.ticks[-3]["error"])
        self.assertIsNotNone(self.session.error)
        self.assertIsNotNone(self.session.broker.position)
        self.assertEqual(self.session.trades, [])


if __name__ == "__main__":
    unittest.main()
