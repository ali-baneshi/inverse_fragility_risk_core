"""Volatility seeding must not silently consume malformed daily history."""

import copy
import unittest

from inverse_fragility.hyperliquid_paper import HyperliquidPublicClient


DAY_MS = 86_400_000


class CandleIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.now_ms = 2000 * DAY_MS + 12_000
        self.candles = [
            {"t": day * DAY_MS, "T": (day + 1) * DAY_MS - 1,
             "s": "BTC", "i": "1d", "c": str(100 + day / 1000)}
            for day in range(1965, 2001)
        ]
        self.client = HyperliquidPublicClient(clock=lambda: self.now_ms / 1000)
        self.client._post = lambda payload: (copy.deepcopy(self.candles), 1.0)

    def test_valid_unordered_history_is_sorted_and_current_day_is_excluded(self):
        self.candles.reverse()
        closed, _ = self.client.fetch_daily_candles("BTC", days=35)
        self.assertEqual(len(closed), 35)
        self.assertEqual(closed[-1]["T"], 2000 * DAY_MS - 1)
        self.assertTrue(all(first["t"] < second["t"] for first, second in zip(closed, closed[1:])))

    def test_midnight_clock_skew_accepts_unambiguous_closed_history(self):
        for offset_ms, newest_day in ((-2_000, 2000), (2_000, 1998), (2_000, 1999)):
            with self.subTest(offset_ms=offset_ms, newest_day=newest_day):
                self.now_ms = 2000 * DAY_MS + offset_ms
                self.candles = [
                    {"t": day * DAY_MS, "T": (day + 1) * DAY_MS - 1,
                     "s": "BTC", "i": "1d", "c": str(100 + day / 1000)}
                    for day in range(1965, newest_day + 1)
                ]
                closed, _ = self.client.fetch_daily_candles("BTC", days=30)
                self.assertEqual(len(closed), 30)
                self.assertEqual(closed[-1]["t"], 1998 * DAY_MS)
                self.assertTrue(all(candle["T"] < self.now_ms for candle in closed))

    def test_gap_duplicate_and_missing_most_recent_day_fail_closed(self):
        for mutation in ("gap", "duplicate", "stale"):
            with self.subTest(mutation=mutation):
                original = copy.deepcopy(self.candles)
                if mutation == "gap":
                    del self.candles[10]
                elif mutation == "duplicate":
                    self.candles.append(copy.deepcopy(self.candles[10]))
                else:
                    del self.candles[-2]
                with self.assertRaises(ValueError):
                    self.client.fetch_daily_candles("BTC", days=30)
                self.candles = original

    def test_invalid_identity_timestamp_and_close_fail_closed(self):
        changes = ({"s": "ETH"}, {"i": "1h"}, {"T": 0}, {"t": True},
                   {"c": "NaN"}, {"c": "0"}, {"c": True})
        for change in changes:
            with self.subTest(change=change):
                original = copy.deepcopy(self.candles)
                self.candles[10].update(change)
                with self.assertRaises(ValueError):
                    self.client.fetch_daily_candles("BTC", days=30)
                self.candles = original

    def test_future_day_and_malformed_member_fail_closed(self):
        for extra in (None, {"t": 2001 * DAY_MS, "T": 2002 * DAY_MS - 1,
                             "s": "BTC", "i": "1d", "c": "100"}):
            with self.subTest(extra=extra):
                self.candles.append(extra)
                with self.assertRaises(ValueError):
                    self.client.fetch_daily_candles("BTC", days=30)
                self.candles.pop()

    def test_fewer_than_thirty_closed_days_fail(self):
        self.candles = self.candles[-30:]
        with self.assertRaises(ValueError):
            self.client.fetch_daily_candles("BTC", days=30)


if __name__ == "__main__":
    unittest.main()
