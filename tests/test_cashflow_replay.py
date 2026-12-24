"""Sequenced cashflows must not be applied twice or silently reordered."""

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from inverse_fragility.forensics import analyze_audit_log
from inverse_fragility.risk_core import RiskCore
from inverse_fragility.sidecar import SidecarEngine


class CashflowReplayTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.now = 1000.0
        self.engine = self.open_engine()
        self.assertEqual(self.engine.handle("/register_sleeve", {
            "strategy_id": "A", "equity": 10000.0,
        }, now=self.now)[0], 200)

    def open_engine(self):
        engine = SidecarEngine(
            self.root / "state.json", self.root / "audit.jsonl", clock=lambda: self.now,
        )
        self.addCleanup(engine.close)
        return engine

    def fill(self, **changes):
        body = {
            "strategy_id": "A", "realized_pnl": -3.0, "raw_return": 0.0,
            "is_close": False, "counts_for_canary": False,
            "cashflow_producer": "funding-A", "cashflow_sequence": 1,
        }
        body.update(changes)
        self.now += 1.0
        return self.engine.handle("/fill", body, now=self.now)

    def test_latest_retry_is_idempotent_and_audit_does_not_double_count(self):
        self.assertEqual(self.fill(), (200, {"ok": True}))
        self.assertEqual(self.fill(), (200, {"ok": True, "duplicate": True}))
        self.assertEqual(self.fill(cashflow_sequence=2, realized_pnl=1.0)[0], 200)
        sleeve = self.engine.core.sleeves["A"]
        self.assertEqual(sleeve.equity, 9998.0)
        self.assertEqual(sleeve.cumulative_realized_pnl, -2.0)
        records = [json.loads(line) for line in self.engine.audit_path.read_text().splitlines()]
        self.assertEqual(sum(record["event"] == "fill" for record in records), 2)
        self.assertEqual(sum(record["event"] == "fill_duplicate" for record in records), 1)
        report = analyze_audit_log(self.engine.audit_path)
        self.assertTrue(report.chain_valid)
        self.assertEqual(report.realized_pnl_total, -2.0)

    def test_latest_retry_remains_idempotent_after_restart(self):
        self.assertEqual(self.fill()[0], 200)
        self.engine.close()
        self.engine = self.open_engine()
        self.assertIsNone(self.engine.startup_integrity_halt)
        self.assertEqual(self.fill(), (200, {"ok": True, "duplicate": True}))
        self.assertEqual(self.engine.core.sleeves["A"].equity, 9997.0)
        self.assertFalse(self.engine.core.fault_halted)

    def test_concurrent_identical_retries_apply_once(self):
        body = {
            "strategy_id": "A", "realized_pnl": -3.0, "raw_return": 0.0,
            "is_close": False, "counts_for_canary": False,
            "cashflow_producer": "funding-A", "cashflow_sequence": 1,
        }
        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(
                lambda _: self.engine.handle("/fill", body, now=1001.0), range(16)
            ))
        self.assertEqual(sum(result == (200, {"ok": True}) for result in results), 1)
        self.assertEqual(sum(result == (200, {"ok": True, "duplicate": True})
                             for result in results), 15)
        self.assertEqual(self.engine.core.sleeves["A"].equity, 9997.0)
        report = analyze_audit_log(self.engine.audit_path)
        self.assertTrue(report.chain_valid)
        self.assertEqual(report.realized_pnl_total, -3.0)

    def test_conflicting_old_and_gapped_sequences_halt_without_booking(self):
        self.assertEqual(self.fill()[0], 200)
        self.assertEqual(self.fill(cashflow_sequence=2, realized_pnl=1.0)[0], 200)
        state = self.engine.core.dump_state()
        for changes in (
            {"cashflow_sequence": 2, "realized_pnl": 2.0},
            {"cashflow_sequence": 1},
            {"cashflow_sequence": 4},
        ):
            with self.subTest(changes=changes):
                core = RiskCore.load_state(state)
                args = {
                    "order_id": None, "strategy_id": "A", "realized_pnl": -3.0,
                    "raw_return": 0.0, "timestamp": self.now + 1.0, "is_close": False,
                    "counts_for_canary": False, "cashflow_producer": "funding-A",
                    "cashflow_sequence": 1,
                }
                args.update(changes)
                with self.assertRaises(ValueError):
                    core.on_fill(**args)
                self.assertTrue(core.fault_halted)
                self.assertEqual(core.sleeves["A"].equity, 9998.0)
                self.assertEqual(core.cashflow_streams["funding-A"]["sequence"], 2)

    def test_invalid_or_unidentified_cashflows_fail_closed(self):
        original = self.engine.core.dump_state()
        for changes in (
            {"cashflow_producer": None}, {"cashflow_producer": " bad"},
            {"cashflow_producer": "a" * 129}, {"cashflow_producer": "💵"},
            {"cashflow_sequence": None}, {"cashflow_sequence": True},
            {"cashflow_sequence": 0}, {"cashflow_sequence": 2},
            {"cashflow_sequence": 2**63}, {"raw_return": 0.01},
            {"asset": "BTC"}, {"side": "long"},
        ):
            with self.subTest(changes=changes):
                core = RiskCore.load_state(original)
                args = {
                    "order_id": None, "strategy_id": "A", "realized_pnl": -3.0,
                    "raw_return": 0.0, "timestamp": 1001.0, "is_close": False,
                    "counts_for_canary": False, "cashflow_producer": "funding-A",
                    "cashflow_sequence": 1,
                }
                args.update(changes)
                with self.assertRaises(ValueError):
                    core.on_fill(**args)
                self.assertTrue(core.fault_halted)
                self.assertEqual(core.sleeves["A"].equity, 10000.0)
                self.assertEqual(core.cashflow_streams, {})

    def test_rejected_cashflow_persists_fault_and_preserves_stream(self):
        self.assertEqual(self.fill()[0], 200)
        code, payload = self.fill(cashflow_sequence=3)
        self.assertEqual(code, 400, payload)
        self.engine.close()
        self.engine = self.open_engine()
        self.assertTrue(self.engine.core.fault_halted)
        self.assertEqual(self.engine.core.sleeves["A"].equity, 9997.0)
        self.assertEqual(self.engine.core.cashflow_streams["funding-A"]["sequence"], 1)

    def test_failed_checkpoint_does_not_claim_committed_cashflow(self):
        with patch.object(self.engine, "_persist_atomic", side_effect=OSError("disk full")):
            code, _ = self.fill()
        self.assertEqual(code, 500)
        self.assertTrue(self.engine.core.fault_halted)
        self.assertEqual(self.engine.core.sleeves["A"].equity, 10000.0)
        self.assertEqual(self.engine.core.cashflow_streams, {})
        self.engine.close()
        self.engine = self.open_engine()
        self.assertEqual(self.engine.startup_integrity_halt, "AUDIT_STATE_COMMIT_INCOMPLETE")

    def test_independent_producers_and_limit(self):
        self.assertEqual(self.fill()[0], 200)
        self.assertEqual(self.fill(cashflow_producer="funding-B", realized_pnl=2.0)[0], 200)
        self.assertEqual(self.engine.core.sleeves["A"].equity, 9999.0)
        core = RiskCore.load_state(self.engine.core.dump_state())
        for index in range(126):
            core.on_fill(None, "A", 0.0, 0.0, self.now + index + 1.0,
                         is_close=False, counts_for_canary=False,
                         cashflow_producer=f"extra-{index}", cashflow_sequence=1)
        with self.assertRaisesRegex(ValueError, "producer limit"):
            core.on_fill(None, "A", 0.0, 0.0, self.now + 127.0,
                         is_close=False, counts_for_canary=False,
                         cashflow_producer="one-too-many", cashflow_sequence=1)
        self.assertEqual(len(core.cashflow_streams), 128)
        self.assertTrue(core.fault_halted)

    def test_checkpoint_requires_valid_stream_and_legacy_has_no_history(self):
        self.assertEqual(self.fill()[0], 200)
        saved = json.loads(self.engine.core.dump_state())
        bad_states = []
        missing = deepcopy(saved)
        del missing["cashflow_streams"]
        bad_states.append(missing)
        for key, value in (("sequence", True), ("sequence", 0),
                           ("strategy_id", "missing"), ("realized_pnl", "1")):
            bad = deepcopy(saved)
            bad["cashflow_streams"]["funding-A"][key] = value
            bad_states.append(bad)
        for bad in bad_states:
            with self.subTest(bad=bad["cashflow_streams"] if "cashflow_streams" in bad else None):
                with self.assertRaises(ValueError):
                    RiskCore.load_state(json.dumps(bad))
        legacy = deepcopy(saved)
        legacy["schema_version"] = 5
        del legacy["cashflow_streams"]
        restored = RiskCore.load_state(json.dumps(legacy))
        self.assertEqual(restored.cashflow_streams, {})
        self.assertEqual(restored.sleeves["A"].equity, 9997.0)


if __name__ == "__main__":
    unittest.main()
