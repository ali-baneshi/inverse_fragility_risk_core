"""Release regressions for paper feed and reservation boundaries."""

import copy
import io
import tempfile
import tracemalloc
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from inverse_fragility.hyperliquid_paper import HyperliquidPublicClient, PaperBroker, PaperSession, _DiskSequence, _apply_entry, _stats
from inverse_fragility.sidecar import SidecarEngine
from tests.test_fault_injection import _FakeClock, _book, _paper_config
from tests.test_paper_tick_accounting import DepthClient


class PaperReleaseRegressions(unittest.TestCase):
    def test_stats_accept_one_pass_iterables(self):
        self.assertEqual(_stats(iter([1.0, 2.0, 3.0, 4.0])), {
            "n": 4, "min": 1.0, "median": 2.5, "p95": 3.85, "max": 4.0, "mean": 2.5,
        })

    def test_stats_interpolation_does_not_overflow_for_finite_samples(self):
        result = _stats([-1e308, 1e308])
        self.assertEqual(result["median"], 0.0)
        self.assertAlmostEqual(result["p95"] / 1e308, 0.9)

    def test_stats_memory_does_not_scale_with_sample_count(self):
        tracemalloc.start()
        try:
            result = _stats(float(index) for index in range(100_000))
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertEqual(result["median"], 49999.5)
        self.assertLess(peak, 2_000_000)

    def test_session_history_is_disk_backed(self):
        records = _DiskSequence()
        self.addCleanup(records.close)
        tracemalloc.start()
        try:
            for index in range(100_000):
                records.append({"seq": index, "value": float(index)})
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 2_000_000)
        self.assertEqual(len(records), 100_000)
        self.assertEqual(records[-1]["seq"], 99_999)

    def test_seed_request_covers_closed_days_at_midday(self):
        day_ms = 86_400_000
        now = (2000 * day_ms + day_ms // 2) / 1000
        candles = [
            {"t": day * day_ms, "T": (day + 1) * day_ms - 1,
             "s": "BTC", "i": "1d", "c": "100"}
            for day in range(1970, 2001)
        ]
        client = HyperliquidPublicClient(clock=lambda: now)
        def post(payload):
            start = payload["req"]["startTime"]
            return [copy.deepcopy(candle) for candle in candles if candle["t"] >= start], 1.0
        client._post = post
        result, _ = client.fetch_daily_candles("BTC", days=30)
        self.assertEqual(len(result), 30)

    def test_seed_request_rejects_fewer_than_requested_closed_days(self):
        day_ms = 86_400_000
        now = (2000 * day_ms + day_ms // 2) / 1000
        candles = [
            {"t": day * day_ms, "T": (day + 1) * day_ms - 1,
             "s": "BTC", "i": "1d", "c": "100"}
            for day in range(1970, 2000)
        ]
        client = HyperliquidPublicClient(clock=lambda: now)
        client._post = lambda payload: (candles, 1.0)
        with self.assertRaises(ValueError):
            client.fetch_daily_candles("BTC", days=31)

    def test_null_context_mid_uses_mark_price(self):
        client = HyperliquidPublicClient(clock=lambda: 1000.0)
        client._post = lambda payload: ([{"universe": [{"name": "BTC", "szDecimals": 5}]},
            [{"markPx": "100", "midPx": None, "funding": "0", "openInterest": "1", "dayNtlVlm": "1000"}]], 1.0)
        self.assertEqual(client.fetch_context("BTC").mid_px, 100.0)

    def test_first_shock_is_detected_before_synthetic_hour_one(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            clock = _FakeClock(1000.0)
            with SidecarEngine(root / "state.json", root / "audit.jsonl", clock=clock) as engine:
                engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=999.0)
                session = PaperSession(engine, DepthClient(clock), _paper_config(temporary), root / "ticks.jsonl", clock=clock, sleep=clock.sleep)
                self.addCleanup(session.close)
                first = _book(1000, 99.95, 100.05, ((99.95, 100.0),), ((100.05, 100.0),))
                shocked = _book(1010, 109.95, 110.05, ((109.95, 100.0),), ((110.05, 100.0),))
                self.assertIsNone(session._observe_market_volatility(first))
                self.assertAlmostEqual(session._observe_market_volatility(shocked), 0.1)
                self.assertEqual(session.last_shock_ts, 1010)

    def test_funding_boundary_uses_exchange_time(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            clock = _FakeClock(3599.0)
            with SidecarEngine(root / "state.json", root / "audit.jsonl", clock=clock) as engine:
                engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=3598.0)
                session = PaperSession(engine, DepthClient(clock), _paper_config(temporary), root / "ticks.jsonl", clock=clock, sleep=clock.sleep)
                first = _book(3599.0, 99.95, 100.05, ((99.95, 100.0),), ((100.05, 100.0),))
                session._apply_hourly_funding(first)
                crossed = replace(first, received_at=3599.5, exchange_time_ms=3600000)
                session._apply_hourly_funding(crossed)
                self.assertEqual(session.last_funding_hour, 1)

    def test_degraded_shutdown_retries_before_latching_fault(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            clock = _FakeClock(1000.0)
            with SidecarEngine(root / "state.json", root / "audit.jsonl", clock=clock) as engine:
                engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=999.0)
                client = DepthClient(clock)
                session = PaperSession(engine, client, _paper_config(temporary, duration=1.0), root / "ticks.jsonl", clock=clock, sleep=clock.sleep)
                session.pending_action = {"kind": "entry", "side": "long", "decision_mid": 100.0, "decision_ts": clock()}
                session._tick(io.StringIO())
                self.assertIsNotNone(session.broker.position)
                fetch_book = client.fetch_book
                calls = []
                def fetch(coin):
                    calls.append(coin)
                    if len(calls) == 1:
                        raise ConnectionError("temporary outage")
                    return fetch_book(coin)
                def degraded_tick(handle):
                    session.feed_degraded = True
                    session.feed_last_error = "temporary outage"
                with patch.object(client, "fetch_book", side_effect=fetch), patch.object(session, "_tick", side_effect=degraded_tick):
                    session.run()
                self.assertEqual(len(calls), 2)
                self.assertIsNone(session.broker.position)
                self.assertTrue(engine.core.fault_halted)
                self.assertIn("PAPER_FEED_DEGRADED_AT_SHUTDOWN", session.error)

    def test_funding_rejects_local_hour_ahead_of_exchange_with_exposure(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            clock = _FakeClock(3599.0)
            with SidecarEngine(root / "state.json", root / "audit.jsonl", clock=clock) as engine:
                engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=3598.0)
                session = PaperSession(engine, DepthClient(clock), _paper_config(temporary), root / "ticks.jsonl", clock=clock, sleep=clock.sleep)
                session.pending_action = {"kind": "entry", "side": "long", "decision_mid": 100.0, "decision_ts": clock()}
                session._tick(io.StringIO())
                self.assertIsNotNone(session.broker.position)
                skewed = _book(3600.1, 99.95, 100.05, ((99.95, 100.0),), ((100.05, 100.0),))
                skewed = replace(skewed, exchange_time_ms=3_599_900)
                clock.now = 3600.1
                with self.assertRaisesRegex(RuntimeError, "FUNDING_BOUNDARY_SKEW"):
                    session._apply_hourly_funding(skewed)
                self.assertEqual(session.last_funding_hour, 0)
                self.assertEqual(session.funding_fills, 0)
                self.assertTrue(engine.core.fault_halted)

    def test_invalid_clock_cancels_entry_without_invalid_timestamp(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            clock = _FakeClock(1000.0)
            with SidecarEngine(root / "state.json", root / "audit.jsonl", clock=clock) as engine:
                engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=999.0)
                session = PaperSession(engine, DepthClient(clock), _paper_config(temporary), root / "ticks.jsonl", clock=clock, sleep=clock.sleep)
                engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []}, now=1000.0)
                _, decision = engine.handle("/evaluate", {"intent": {"strategy_id": "A", "asset": "BTC", "venue": "venue", "collateral": "USDC", "side": "long", "desired_notional": 100.0}}, now=1000.0)
                book = _book(1000.0, 99.95, 100.05, ((99.95, 100.0),), ((100.05, 100.0),))
                session.clock = lambda: float("nan")
                with self.assertRaisesRegex(RuntimeError, "PAPER_CLOCK_INVALID_BEFORE_FILL"):
                    session._require_execution_data(book, order_id=decision["order_id"])
                self.assertNotIn(decision["order_id"], engine.core.in_flight)

    def test_quantization_error_cancels_reservation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with SidecarEngine(root / "state.json", root / "audit.jsonl") as engine:
                engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=999.0)
                engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []}, now=1000.0)
                _, decision = engine.handle("/evaluate", {"intent": {"strategy_id": "A", "asset": "BTC", "venue": "venue", "collateral": "USDC", "side": "long", "desired_notional": 100.0}}, now=1001.0)
                book = _book(1001.0, 99.95, 100.05, ((99.95, 100.0),), ((100.05, 100.0),))
                with patch("inverse_fragility.hyperliquid_paper._quantize_paper_fill", side_effect=ValueError("invalid quantity")):
                    with self.assertRaisesRegex(ValueError, "invalid quantity"):
                        _apply_entry(engine, PaperBroker(cash=10000.0), book, decision, "long", 100.0, "BTC", "A", 0.0, 1.0, 5)
                self.assertNotIn(decision["order_id"], engine.core.in_flight)


if __name__ == "__main__":
    unittest.main()
