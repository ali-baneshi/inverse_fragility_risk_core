"""I/O ambiguity must not be hidden by later sidecar transactions."""

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from forensics import analyze_audit_log
from sidecar import SidecarEngine


class SidecarIOIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.state = root / "state.json"
        self.audit = root / "audit.jsonl"
        self.engine = self.open_engine()
        self.assertEqual(self.engine.handle("/register_sleeve", {
            "strategy_id": "A", "equity": 10000.0,
        }, now=1000.0)[0], 200)

    def open_engine(self):
        engine = SidecarEngine(self.state, self.audit, clock=lambda: 1010.0)
        self.addCleanup(engine.close)
        return engine

    def cashflow(self):
        return {
            "strategy_id": "A", "realized_pnl": -3.0, "raw_return": 0.0,
            "is_close": False, "counts_for_canary": False,
            "cashflow_producer": "funding", "cashflow_sequence": 1,
        }

    def assert_integrity_halt_blocks_mutations(self):
        code, health = self.engine.handle("/health", {}, now=1004.0)
        self.assertEqual(code, 200)
        self.assertEqual(health["status"], "halted")
        self.assertFalse(health["risk_gate_ready"])
        self.assertIn("RUNTIME_INTEGRITY_HALT", health["readiness_reasons"])
        self.assertEqual(health["startup_integrity_halt"], "RUNTIME_IO_FAILURE")
        for route, body in (
            ("/acknowledge_fault", {"reason": "attempt to continue"}),
            ("/snapshot", {"total_equity": 10000.0, "positions": []}),
            ("/fill", self.cashflow()),
            ("/cancel", {"order_id": "unknown"}),
        ):
            code, payload = self.engine.handle(route, body, now=1004.0)
            self.assertEqual((code, payload["reason"]), (503, "RUNTIME_IO_FAILURE"))
        self.assertEqual(self.engine.reject_malformed("/snapshot", "bad")[0], 503)
        self.assertEqual(self.engine.mark_fault("other", now=1004.0)[0], 503)

    def test_checkpoint_failure_cannot_be_acknowledged_into_a_clean_restart(self):
        state_before = self.state.read_bytes()
        with patch.object(self.engine, "_persist_atomic", side_effect=OSError("disk full")):
            code, payload = self.engine.handle("/fill", self.cashflow(), now=1001.0)
        self.assertEqual(code, 500, payload)
        self.assertEqual(self.engine.core.sleeves["A"].equity, 10000.0)
        audit_after_failure = self.audit.read_bytes()
        self.assert_integrity_halt_blocks_mutations()
        self.assertEqual(self.audit.read_bytes(), audit_after_failure)
        self.assertEqual(self.state.read_bytes(), state_before)
        report = analyze_audit_log(self.audit)
        self.assertTrue(report.chain_valid)
        self.assertEqual(report.realized_pnl_total, -3.0)
        self.engine.close()
        self.engine = self.open_engine()
        self.assertEqual(self.engine.startup_integrity_halt, "AUDIT_STATE_SPLIT_BRAIN")
        self.assertEqual(self.engine.handle("/acknowledge_fault", {"reason": "retry"}, now=1005.0)[0], 503)

    def test_rejection_checkpoint_failure_also_latches_integrity(self):
        with patch.object(self.engine, "_persist_atomic", side_effect=OSError("disk full")):
            code, payload = self.engine.handle("/snapshot", {
                "total_equity": -1.0, "positions": [],
            }, now=1001.0)
        self.assertEqual(code, 500, payload)
        self.assertTrue(self.engine.core.fault_halted)
        self.assert_integrity_halt_blocks_mutations()
        self.engine.close()
        self.engine = self.open_engine()
        self.assertEqual(self.engine.startup_integrity_halt, "AUDIT_STATE_SPLIT_BRAIN")

    def test_directory_sync_failure_after_audit_append_latches_integrity(self):
        real_fsync = os.fsync
        synced_directories = []

        def fail_directory_sync(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                synced_directories.append(True)
                raise OSError("injected directory sync failure")
            real_fsync(fd)

        with patch("sidecar.os.fsync", side_effect=fail_directory_sync):
            code, payload = self.engine.handle("/fill", self.cashflow(), now=1001.0)
        self.assertEqual(code, 500, payload)
        self.assertEqual(synced_directories, [True])
        self.assert_integrity_halt_blocks_mutations()
        self.assertTrue(analyze_audit_log(self.audit).chain_valid)
        self.engine.close()
        self.engine = self.open_engine()
        self.assertEqual(self.engine.startup_integrity_halt, "AUDIT_STATE_SPLIT_BRAIN")

    def test_successful_commit_syncs_audit_and_checkpoint_directories(self):
        real_fsync = os.fsync
        directories = []

        def track_fsync(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                directories.append(True)
            real_fsync(fd)

        with patch("sidecar.os.fsync", side_effect=track_fsync):
            self.assertEqual(self.engine.handle("/fill", self.cashflow(), now=1001.0)[0], 200)
        self.assertEqual(len(directories), 2)
        self.assertTrue(analyze_audit_log(self.audit).chain_valid)
        self.assertEqual(json.loads(self.state.read_text())["sleeves"]["A"]["equity"], 9997.0)

    def test_error_after_checkpoint_publication_is_an_ambiguous_outcome(self):
        persist = self.engine._persist_atomic

        def fail_after_publication():
            persist()
            raise OSError("injected post-publication failure")

        with patch.object(self.engine, "_persist_atomic", side_effect=fail_after_publication):
            code, payload = self.engine.handle("/fill", self.cashflow(), now=1001.0)
        self.assertEqual(code, 500, payload)
        self.assertEqual(self.engine.core.sleeves["A"].equity, 10000.0)
        self.assert_integrity_halt_blocks_mutations()
        self.engine.close()
        self.engine = self.open_engine()
        self.assertIsNone(self.engine.startup_integrity_halt)
        self.assertEqual(self.engine.core.sleeves["A"].equity, 9997.0)
        self.assertEqual(self.engine.handle("/fill", self.cashflow(), now=1005.0),
                         (200, {"ok": True, "duplicate": True}))


if __name__ == "__main__":
    unittest.main()
