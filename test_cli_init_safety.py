"""Regression tests for create-only CLI state initialization."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cli
from risk_core import Position, RiskCore
from sidecar import SidecarEngine


CLI = Path(__file__).resolve().parent / "cli.py"


class CliInitSafetyTests(unittest.TestCase):
    def command(self, state):
        return [sys.executable, str(CLI), "init", "--state", str(state),
                "--sleeve", "A:10000", "--now", "1000"]

    def run_init(self, state):
        return subprocess.run(self.command(state), capture_output=True, text=True)

    def test_existing_halted_state_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            core = RiskCore()
            core.register_sleeve("A", 10000.0)
            core.start_canary("A", 1000.0)
            core.mark_fault("operator reconciliation required")
            original = core.dump_state().encode()
            state.write_bytes(original)

            result = self.run_init(state)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("state already exists", result.stderr)
            self.assertEqual(state.read_bytes(), original)
            restored = RiskCore.load_state(state.read_text())
            self.assertTrue(restored.fault_halted)
            self.assertTrue(restored.sleeves["A"].in_canary)
            self.assertEqual(set(Path(tmp).iterdir()), {state, state.with_name(state.name + ".lock")})

    def test_new_state_can_be_initialized(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "nested" / "state.json"
            result = self.run_init(state)
            self.assertEqual(result.returncode, 0, result.stderr)
            restored = RiskCore.load_state(state.read_text())
            self.assertEqual(restored.sleeves["A"].equity, 10000.0)
            self.assertEqual(set(state.parent.iterdir()), {state, state.with_name(state.name + ".lock")})

    def test_cli_entry_reservation_survives_process_exit(self):
        with tempfile.TemporaryDirectory() as temporary:
            state = Path(temporary) / "state.json"
            initialized = self.run_init(state)
            self.assertEqual(initialized.returncode, 0, initialized.stderr)
            snapshot = json.dumps({"total_equity": 10000.0, "positions": []})
            intent = json.dumps({
                "strategy_id": "A", "asset": "BTC", "venue": "venue",
                "collateral": "USDC", "side": "long", "desired_notional": 3000.0,
            })

            def evaluate(timestamp):
                result = subprocess.run(
                    [sys.executable, str(CLI), "eval", "--state", str(state), "--now", timestamp,
                     "--snapshot", snapshot, "--intent", intent],
                    capture_output=True, text=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                return json.loads(result.stdout)

            approved = evaluate("1001")
            self.assertEqual(approved["action"], "ALLOW")
            self.assertIn(approved["order_id"], json.loads(state.read_text())["in_flight"])
            rejected = evaluate("1002")
            self.assertEqual(rejected["reason"], "STRUCTURAL_BULKHEAD_FULL")
            self.assertIn(approved["order_id"], json.loads(state.read_text())["in_flight"])

    def test_cli_rejects_duplicate_snapshot_keys_without_mutating_state(self):
        with tempfile.TemporaryDirectory() as temporary:
            state = Path(temporary) / "state.json"
            initialized = self.run_init(state)
            self.assertEqual(initialized.returncode, 0, initialized.stderr)
            before = state.read_bytes()
            result = subprocess.run(
                [sys.executable, str(CLI), "eval", "--state", str(state), "--now", "1001",
                 "--snapshot", '{"total_equity":10000,"total_equity":20000,"positions":[]}',
                 "--intent", json.dumps({"strategy_id": "A", "asset": "BTC", "venue": "venue",
                                          "collateral": "USDC", "side": "long", "desired_notional": 1})],
                capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn("duplicate JSON object key", result.stderr)
            self.assertEqual(state.read_bytes(), before)

    def test_cli_rejects_omitted_positions_without_erasing_exposure(self):
        with tempfile.TemporaryDirectory() as temporary:
            state = Path(temporary) / "state.json"
            core = RiskCore()
            core.register_sleeve("A", 10000.0)
            core.on_snapshot(1000.0, 10000.0, [
                Position("A", "BTC", "venue", "USDC", "long", 3000.0)
            ], sleeve_unrealized_pnl={"A": 0.0})
            state.write_text(core.dump_state())
            before = state.read_bytes()
            intent = {"strategy_id": "A", "asset": "BTC", "venue": "venue",
                      "collateral": "USDC", "side": "long", "desired_notional": 3000.0}
            result = subprocess.run(
                [sys.executable, str(CLI), "eval", "--state", str(state), "--now", "1001",
                 "--snapshot", '{"total_equity":10000}', "--intent", json.dumps(intent)],
                capture_output=True, text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("snapshot.positions is required", result.stderr)
            self.assertEqual(state.read_bytes(), before)
            restored = RiskCore.load_state(state.read_text())
            self.assertEqual(len(restored.positions), 1)
            self.assertEqual(restored.positions[0].notional, 3000.0)

    def test_cli_snapshots_retain_stress_unless_explicitly_updated(self):
        with tempfile.TemporaryDirectory() as temporary:
            state = Path(temporary) / "state.json"
            initialized = self.run_init(state)
            self.assertEqual(initialized.returncode, 0, initialized.stderr)
            intent = {"strategy_id": "A", "asset": "BTC", "venue": "venue",
                      "collateral": "USDC", "side": "long", "desired_notional": 1.0,
                      "reduce_only": True}
            for timestamp, changes, expected in (
                ("1001", {"market_stress_mult": 2.0}, 2.0),
                ("1002", {}, 2.0),
                ("1003", {"market_stress_mult": 1.0}, 1.0),
            ):
                snapshot = {"total_equity": 10000.0, "positions": [], **changes}
                result = subprocess.run(
                    [sys.executable, str(CLI), "eval", "--state", str(state), "--now", timestamp,
                     "--snapshot", json.dumps(snapshot), "--intent", json.dumps(intent)],
                    capture_output=True, text=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(state.read_text())["market_stress_mult"], expected)
            snapshot = {"total_equity": 10000.0, "positions": [], "market_stress_mult": None}
            result = subprocess.run(
                [sys.executable, str(CLI), "eval", "--state", str(state), "--now", "1004",
                 "--snapshot", json.dumps(snapshot), "--intent", json.dumps(intent)],
                capture_output=True, text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(json.loads(state.read_text())["market_stress_mult"], 1.0)
            self.assertTrue(json.loads(state.read_text())["fault_halted"])

    def test_existing_sidecar_state_and_audit_are_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            state, audit = Path(tmp) / "state.json", Path(tmp) / "audit.jsonl"
            engine = SidecarEngine(state, audit, clock=lambda: 1000.0)
            engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 10000.0}, now=1000.0)
            engine.handle("/snapshot", {"total_equity": 10000.0, "positions": []}, now=1000.0)
            _, decision = engine.handle("/evaluate", {"intent": {
                "strategy_id": "A", "asset": "BTC", "venue": "venue", "collateral": "USDC",
                "side": "long", "desired_notional": 1000.0,
            }}, now=1000.0)
            engine.mark_fault("operator reconciliation required", now=1000.0)
            original_state, original_audit = state.read_bytes(), audit.read_bytes()

            result = self.run_init(state)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(state.read_bytes(), original_state)
            self.assertEqual(audit.read_bytes(), original_audit)
            engine.close()
            restarted = SidecarEngine(state, audit, clock=lambda: 1000.0)
            self.assertIsNone(restarted.startup_integrity_halt)
            self.assertTrue(restarted.core.fault_halted)
            self.assertIn(decision["order_id"], restarted.core.in_flight)
            restarted.close()

    def test_malformed_file_and_symlinks_are_not_replaced(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            malformed = root / "malformed.json"
            malformed.write_text("not JSON")
            self.assertNotEqual(self.run_init(malformed).returncode, 0)
            self.assertEqual(malformed.read_text(), "not JSON")

            for name, target in (("live", malformed), ("dangling", root / "missing.json")):
                with self.subTest(name=name):
                    link = root / name
                    link.symlink_to(target)
                    self.assertNotEqual(self.run_init(link).returncode, 0)
                    self.assertTrue(link.is_symlink())
                    self.assertEqual(os.readlink(link), str(target))
            self.assertFalse((root / "missing.json").exists())
            self.assertEqual(malformed.read_text(), "not JSON")
            self.assertEqual({path.name for path in root.iterdir()}, {"malformed.json", "malformed.json.lock", "missing.json.lock", "live", "dangling"})

            directory = root / "existing-directory"
            directory.mkdir()
            self.assertNotEqual(self.run_init(directory).returncode, 0)
            self.assertTrue(directory.is_dir())

    def test_concurrent_initializers_publish_exactly_one_complete_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            processes = [subprocess.Popen(self.command(state), stdout=subprocess.PIPE,
                                          stderr=subprocess.PIPE, text=True) for _ in range(4)]
            outputs = [process.communicate(timeout=15) for process in processes]
            self.assertEqual(sorted(process.returncode for process in processes), [0, 2, 2, 2], outputs)
            self.assertEqual(json.loads(state.read_text())["sleeves"]["A"]["equity"], 10000.0)
            self.assertEqual(set(Path(tmp).iterdir()), {state, state.with_name(state.name + ".lock")})

    def test_publish_failure_removes_temporary_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            with patch("cli.os.link", side_effect=OSError("link failed")):
                with self.assertRaisesRegex(OSError, "link failed"):
                    cli._atomic_write(state, "{}", create_only=True)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_directory_sync_failure_keeps_published_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            original_fsync = os.fsync
            calls = []

            def fail_directory_sync(fd):
                calls.append(fd)
                if len(calls) == 2:
                    raise OSError("directory sync failed")
                original_fsync(fd)

            with patch("cli.os.fsync", side_effect=fail_directory_sync):
                with self.assertRaisesRegex(OSError, "directory sync failed"):
                    cli._atomic_write(state, '{"complete": true}', create_only=True)
            self.assertEqual(json.loads(state.read_text()), {"complete": True})
            self.assertEqual(list(Path(tmp).iterdir()), [state])


if __name__ == "__main__":
    unittest.main()
