"""Pruning and streaming must preserve the original diagnostic results."""

import hashlib
import tempfile
import threading
import unittest
from collections import deque
from pathlib import Path
from unittest.mock import patch

from inverse_fragility.hyperliquid_paper import _DiskSequence, _append_momentum_history, _tamper_test, momentum_bps
from inverse_fragility.sidecar import SidecarEngine


class PaperMemoryTests(unittest.TestCase):
    def test_disk_store_can_close_from_another_thread(self):
        sequence = _DiskSequence()
        sequence.append({"value": 1})
        errors = []

        def close_store():
            try:
                sequence.close()
            except Exception as exc:
                errors.append(exc)

        worker = threading.Thread(target=close_store)
        worker.start()
        worker.join()
        self.assertEqual(errors, [])

    def test_pruned_history_matches_complete_history_with_gaps_and_ties(self):
        full = []
        retained = deque()
        timestamp = 0.0
        lookback = 10.0
        for index in range(5000):
            timestamp += (0.0, 0.25, 1.0, 20.0)[index % 4]
            mid = 100.0 + (index % 100) / 10.0
            full.append((timestamp, mid))
            _append_momentum_history(retained, timestamp, mid, lookback)
            self.assertEqual(momentum_bps(retained, lookback), momentum_bps(full, lookback))
            self.assertLessEqual(len(retained), 5)

    def test_pruned_history_retains_latest_pre_window_anchor(self):
        retained = deque()
        for timestamp in (0.0, 5.0, 10.0, 15.0, 40.0):
            _append_momentum_history(retained, timestamp, 100.0 + timestamp, 10.0)
        self.assertEqual(list(retained), [(15.0, 115.0), (40.0, 140.0)])
        self.assertEqual(momentum_bps(retained, 10.0), momentum_bps(
            [(0.0, 100.0), (5.0, 105.0), (10.0, 110.0), (15.0, 115.0), (40.0, 140.0)],
            10.0,
        ))

    def test_tamper_copy_streams_and_leaves_original_unchanged(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            audit = root / "audit.jsonl"
            with SidecarEngine(root / "state.json", audit, clock=lambda: 1000.0) as engine:
                self.assertEqual(engine.handle("/register_sleeve", {
                    "strategy_id": "A", "equity": 10000.0,
                }, now=1000.0)[0], 200)
                with patch.object(Path, "read_text", side_effect=AssertionError("unbounded read")):
                    result = _tamper_test(audit)
                self.assertEqual(result["method"], "appended_unhashed_fill")
                self.assertTrue(result["detected"])
                self.assertEqual(engine.handle("/fill", {
                    "strategy_id": "A", "realized_pnl": -1.0, "raw_return": 0.0,
                    "is_close": False, "counts_for_canary": False,
                    "cashflow_producer": "test", "cashflow_sequence": 1,
                }, now=1000.0)[0], 200)
            digest = hashlib.sha256(audit.read_bytes()).hexdigest()
            with patch.object(Path, "read_text", side_effect=AssertionError("unbounded read")):
                result = _tamper_test(audit)
            self.assertEqual(result["method"], "modified_fill")
            self.assertTrue(result["detected"])
            self.assertEqual(result["tamper_line"], 2)
            self.assertEqual(hashlib.sha256(audit.read_bytes()).hexdigest(), digest)


if __name__ == "__main__":
    unittest.main()
