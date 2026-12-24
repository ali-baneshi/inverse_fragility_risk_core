import json
import argparse
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from inverse_fragility.forensics import analyze_audit_log
from inverse_fragility.hyperliquid_paper import run_paper_session
from research.strategy_research import _fresh_engine
from inverse_fragility.risk_core import RiskCore
from inverse_fragility.sidecar import SidecarEngine


class SidecarOwnershipTests(unittest.TestCase):
    def test_second_engine_cannot_approve_against_same_state(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "state.json"
            audit = Path(directory) / "audit.jsonl"
            engine = SidecarEngine(state, audit, clock=lambda: 100.0)
            self.addCleanup(getattr(engine, "close", lambda: None))
            self.assertEqual(engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000}, now=100)[0], 200)
            self.assertEqual(engine.handle("/snapshot", {"total_equity": 10000, "positions": []}, now=100)[0], 200)
            with self.assertRaisesRegex(RuntimeError, "locked"):
                SidecarEngine(state, audit, clock=lambda: 100.0)
            intent = {"strategy_id": "A", "asset": "BTC", "venue": "x", "collateral": "USDC", "side": "long", "desired_notional": 3000}
            code, decision = engine.handle("/evaluate", {"intent": intent}, now=101)
            self.assertEqual((code, decision["approved_notional"]), (200, 3000))
            self.assertEqual(len(json.loads(state.read_text())["in_flight"]), 1)
            self.assertTrue(analyze_audit_log(audit).chain_valid)

    def test_state_and_audit_are_independently_owned(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state, audit = root / "state.json", root / "audit.jsonl"
            with SidecarEngine(state, audit):
                for other_state, other_audit in (
                    (state, root / "other.jsonl"),
                    (root / "other.json", audit),
                    (root / "." / "state.json", None),
                ):
                    with self.subTest(state=other_state, audit=other_audit):
                        with self.assertRaisesRegex(RuntimeError, "locked"):
                            SidecarEngine(other_state, other_audit)
                with SidecarEngine(root / "independent.json", root / "other.jsonl"):
                    pass
            with SidecarEngine(state, audit) as restarted:
                self.assertIsNone(restarted.startup_integrity_halt)

    def test_initialization_failure_releases_all_locks(self):
        with tempfile.TemporaryDirectory() as directory:
            state, audit = Path(directory) / "state.json", Path(directory) / "audit.jsonl"
            state.write_text("invalid json")
            with self.assertRaises(ValueError):
                SidecarEngine(state, audit)
            state.unlink()
            with SidecarEngine(state, audit) as engine:
                self.assertEqual(engine.handle("/health", {})[0], 200)
            self.assertEqual(engine.handle("/health", {})[0], 503)
            self.assertEqual(engine.mark_fault("test")[0], 503)
            self.assertEqual(engine.reject_malformed("/fill", "test")[0], 503)
            engine.close()

    def test_symlink_alias_keeps_target_and_ownership_consistent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state, alias, audit = root / "state.json", root / "alias.json", root / "audit.jsonl"
            state.write_text(RiskCore().dump_state())
            alias.symlink_to(state)
            with SidecarEngine(alias, audit) as engine:
                engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000})
                self.assertTrue(alias.is_symlink())
                self.assertEqual(json.loads(state.read_text())["sleeves"]["A"]["equity"], 10000)
                with self.assertRaisesRegex(RuntimeError, "locked"):
                    SidecarEngine(state, audit)

    def test_symlinked_ownership_lock_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / "state.json"
            lock_target = root / "unrelated.lock"
            lock_target.write_text("untouched", encoding="utf-8")
            (root / "state.json.lock").symlink_to(lock_target)
            with self.assertRaisesRegex(RuntimeError, "symbolic link"):
                SidecarEngine(state)
            self.assertEqual(lock_target.read_text(encoding="utf-8"), "untouched")

    def test_cli_cannot_initialize_or_evaluate_while_engine_owns_state(self):
        with tempfile.TemporaryDirectory() as directory:
            state, audit = Path(directory) / "state.json", Path(directory) / "audit.jsonl"
            cli = ["-m", "inverse_fragility.cli"]
            with SidecarEngine(state, audit, clock=lambda: 100.0) as engine:
                init = subprocess.run([sys.executable, *cli, "init", "--state", str(state),
                                       "--sleeve", "A:10000"], capture_output=True, text=True)
                self.assertNotEqual(init.returncode, 0)
                self.assertIn("locked", init.stderr)
                self.assertFalse(state.exists())
                engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000}, now=100)
                original = state.read_bytes()
                intent = json.dumps({"strategy_id": "A", "asset": "BTC", "venue": "x",
                                     "collateral": "USDC", "side": "long", "desired_notional": 3000})
                result = subprocess.run([sys.executable, *cli, "eval", "--state", str(state),
                                         "--intent", intent, "--now", "100"], capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("locked", result.stderr)
                self.assertEqual(state.read_bytes(), original)

    def test_process_termination_releases_ownership(self):
        with tempfile.TemporaryDirectory() as directory:
            state, audit = Path(directory) / "state.json", Path(directory) / "audit.jsonl"
            program = (
                "from pathlib import Path; from inverse_fragility.sidecar import SidecarEngine; import sys; "
                "engine = SidecarEngine(Path(sys.argv[1]), Path(sys.argv[2])); "
                "print('ready', flush=True); sys.stdin.read()"
            )
            process = subprocess.Popen([sys.executable, "-u", "-c", program, str(state), str(audit)],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            try:
                self.assertEqual(process.stdout.readline().strip(), "ready")
                with self.assertRaisesRegex(RuntimeError, "locked"):
                    SidecarEngine(state, audit)
                process.kill()
                process.wait(timeout=10)
                with SidecarEngine(state, audit) as engine:
                    self.assertEqual(engine.handle("/health", {})[0], 200)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=10)
                process.stdin.close()
                process.stdout.close()

    def test_cleanup_does_not_remove_owned_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state, audit = root / "state.json", root / "audit.jsonl"
            with SidecarEngine(state, audit) as engine:
                engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000})
                before = state.read_bytes(), audit.read_bytes()
                with self.assertRaisesRegex(RuntimeError, "locked"):
                    run_paper_session(argparse.Namespace(out_dir=str(root), clean=True))
                self.assertEqual((state.read_bytes(), audit.read_bytes()), before)

            state, audit = root / "path_a_test_state.json", root / "path_a_test_audit.jsonl"
            with SidecarEngine(state, audit) as engine:
                engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000})
                before = state.read_bytes(), audit.read_bytes()
                with self.assertRaisesRegex(RuntimeError, "locked"):
                    _fresh_engine(root, "test")
                self.assertEqual((state.read_bytes(), audit.read_bytes()), before)


if __name__ == "__main__":
    unittest.main()
