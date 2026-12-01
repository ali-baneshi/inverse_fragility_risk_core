"""Closing execution identity is durable and fail-closed."""

import hashlib
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from inverse_fragility.risk_core import Position, RiskCore
from inverse_fragility.sidecar import SidecarEngine


class CloseReplayTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.engine = self.open_engine()
        self.assertEqual(self.engine.handle("/register_sleeve", {
            "strategy_id": "A", "equity": 10000.0,
        }, now=1.0)[0], 200)
        self.assertEqual(self.engine.handle("/register_close_producer", {
            "producer": "venue-A", "reason": "verified venue stream",
        }, now=1.0), (200, {"ok": True}))
        self.assertEqual(self.engine.handle("/snapshot", {
            "total_equity": 10000.0,
            "positions": [{"strategy_id": "A", "asset": "BTC", "venue": "venue",
                           "collateral": "USDC", "side": "long", "notional": 1000.0}],
            "sleeve_unrealized_pnl": {"A": 0.0},
        }, now=2.0)[0], 200)
        self.fill = {
            "strategy_id": "A", "realized_pnl": 50.0, "raw_return": 0.0,
            "asset": "BTC", "side": "short", "is_close": True,
            "counts_for_canary": False, "released_unrealized_pnl": 0.0,
            "close_producer": "venue-A", "close_sequence": 1, "execution_id": "fill-1",
        }

    def open_engine(self):
        engine = SidecarEngine(self.root / "state.json", self.root / "audit.jsonl")
        self.addCleanup(engine.close)
        return engine

    def test_duplicate_partial_and_restart_do_not_credit_twice(self):
        self.assertEqual(self.engine.handle("/fill", self.fill, now=3.0), (200, {"ok": True}))
        self.assertEqual(self.engine.handle("/fill", self.fill, now=2.0),
                         (200, {"ok": True, "duplicate": True}))
        self.engine.close()
        self.engine = self.open_engine()
        self.assertEqual(self.engine.handle("/fill", self.fill, now=3.0),
                         (200, {"ok": True, "duplicate": True}))
        self.assertEqual(self.engine.core.sleeves["A"].equity, 10050.0)
        self.assertFalse(self.engine.core.fault_halted)

    def test_completed_close_can_be_deduplicated_after_position_removed(self):
        fill = {**self.fill, "counts_for_canary": True, "raw_return": 0.05}
        self.assertEqual(self.engine.handle("/fill", fill, now=3.0)[0], 200)
        self.assertEqual(self.engine.core.positions, [])
        self.assertEqual(self.engine.handle("/fill", fill, now=3.0),
                         (200, {"ok": True, "duplicate": True}))
        self.assertEqual(self.engine.core.sleeves["A"].equity, 10050.0)

    def test_asset_case_alias_retry_survives_restart(self):
        fill = {**self.fill, "asset": "btc"}
        self.assertEqual(self.engine.handle("/fill", fill, now=3.0), (200, {"ok": True}))
        self.assertEqual(self.engine.handle("/fill", {**fill, "asset": " BTC "}, now=4.0),
                         (200, {"ok": True, "duplicate": True}))
        self.engine.close()
        self.engine = self.open_engine()
        self.assertEqual(self.engine.handle("/fill", {**fill, "asset": "BTC"}, now=5.0),
                         (200, {"ok": True, "duplicate": True}))
        self.assertEqual(self.engine.core.sleeves["A"].equity, 10050.0)
        self.assertFalse(self.engine.core.fault_halted)

    def test_legacy_raw_asset_digest_keeps_exact_retry(self):
        fill = {**self.fill, "asset": "btc"}
        self.assertEqual(self.engine.handle("/fill", fill, now=3.0), (200, {"ok": True}))
        state = json.loads(self.engine.core.dump_state())
        values = ["A", 50.0, 0.0, None, None, "btc", "short", False,
                  0.0, None, None, "fill-1"]
        legacy_digest = hashlib.sha256(json.dumps(
            values, ensure_ascii=False, allow_nan=False, separators=(",", ":"),
        ).encode("utf-8")).hexdigest()
        state["close_streams"]["venue-A"]["digest"] = legacy_digest
        core = RiskCore.load_state(json.dumps(state))
        self.assertFalse(core.on_fill(**fill, order_id=None, timestamp=3.0))
        self.assertEqual(core.sleeves["A"].equity, 10050.0)
        self.assertFalse(core.fault_halted)
        case_changed = RiskCore.load_state(json.dumps(state))
        with self.assertRaises(ValueError):
            case_changed.on_fill(**{**fill, "asset": "BTC"}, order_id=None, timestamp=3.0)
        self.assertTrue(case_changed.fault_halted)
        self.assertEqual(case_changed.sleeves["A"].equity, 10050.0)
        with self.assertRaises(ValueError):
            core.on_fill(**{**fill, "realized_pnl": 51.0}, order_id=None, timestamp=3.0)
        self.assertTrue(core.fault_halted)
        self.assertEqual(core.sleeves["A"].equity, 10050.0)

    def test_concurrent_duplicate_deliveries_apply_once(self):
        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(
                lambda _: self.engine.handle("/fill", self.fill, now=3.0), range(12)
            ))
        self.assertEqual(results.count((200, {"ok": True})), 1)
        self.assertEqual(results.count((200, {"ok": True, "duplicate": True})), 11)
        self.assertEqual(self.engine.core.sleeves["A"].equity, 10050.0)

    def test_conflict_gap_and_execution_id_reuse_fault(self):
        self.assertEqual(self.engine.handle("/fill", self.fill, now=3.0)[0], 200)
        state = self.engine.core.dump_state()
        for changes in ({"realized_pnl": 51.0}, {"cashflow_producer": "unexpected"}, {"close_sequence": 3},
                        {"close_sequence": 2}, {"close_sequence": 0},
                        {"close_producer": "unregistered"}):
            core = RiskCore.load_state(state)
            arguments = {**self.fill, **changes, "order_id": None, "timestamp": 4.0}
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                core.on_fill(**arguments)
            self.assertTrue(core.fault_halted)
            self.assertEqual(core.sleeves["A"].equity, 10050.0)

    def test_missing_identity_fails_closed(self):
        for name in ("close_producer", "close_sequence", "execution_id"):
            body = dict(self.fill)
            del body[name]
            core = RiskCore.load_state(self.engine.core.dump_state())
            with self.subTest(field=name), self.assertRaises(ValueError):
                core.on_fill(**body, order_id=None, timestamp=3.0)
            self.assertTrue(core.fault_halted)

    def test_checkpoint_failure_rolls_back_fill_and_fences_restart(self):
        with patch.object(self.engine, "_persist_atomic", side_effect=OSError("disk fault")):
            code, _ = self.engine.handle("/fill", self.fill, now=3.0)
        self.assertEqual(code, 500)
        self.assertEqual(self.engine.core.sleeves["A"].equity, 10000.0)
        self.assertEqual(self.engine.core.close_streams["venue-A"]["sequence"], 0)
        self.assertTrue(self.engine.core.fault_halted)
        self.engine.close()
        self.engine = self.open_engine()
        self.assertIsNotNone(self.engine.startup_integrity_halt)
        self.assertEqual(self.engine.handle("/fill", self.fill, now=4.0)[0], 503)

    def test_legacy_history_requires_explicit_cutover_after_snapshot(self):
        legacy = json.loads(self.engine.core.dump_state())
        legacy["schema_version"] = 6
        legacy.pop("close_streams")
        legacy.pop("unverified_close_history")
        core = RiskCore.load_state(json.dumps(legacy))
        self.assertTrue(core.unverified_close_history)
        self.assertTrue(core.fault_halted)
        with self.assertRaises(ValueError):
            core.acknowledge_fault("not enough")
        with self.assertRaises(ValueError):
            core.confirm_close_history("without snapshot", now=3.0)
        core.on_snapshot(timestamp=3.0, confirmed_total_equity=10000.0,
                         positions=[Position("A", "BTC", "venue", "USDC", "long", 1000.0)],
                         sleeve_unrealized_pnl={"A": 0.0})
        with self.assertRaises(ValueError):
            core.confirm_close_history("stale snapshot", now=3.0 + core.cfg.lease_ttl_sec + 1.0)
        core.confirm_close_history("independently reconciled venue executions and positions", now=3.0)
        self.assertFalse(core.unverified_close_history)
        self.assertTrue(core.fault_halted)
        core.confirm_capital_history("independently reconciled legacy capital movements", now=3.0)
        core.acknowledge_fault("reconciliation checked")
        self.assertFalse(core.fault_halted)


if __name__ == "__main__":
    unittest.main()
