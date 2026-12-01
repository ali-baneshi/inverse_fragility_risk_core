"""Audit hash integrity must not be confused with complete numeric metrics."""

import hashlib
import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from inverse_fragility.forensics import analyze_audit_log
from inverse_fragility.sidecar import SidecarEngine


def write_events(path, events):
    previous = "0" * 64
    with path.open("w", encoding="utf-8") as stream:
        for event in events:
            body = {**event, "prev_hash": previous}
            raw = json.dumps(body, sort_keys=True, ensure_ascii=False, allow_nan=False)
            previous = hashlib.sha256(raw.encode()).hexdigest()
            stream.write(json.dumps({**body, "hash": previous}, sort_keys=True,
                                    ensure_ascii=False, allow_nan=False) + "\n")


class ForensicsMetricTests(unittest.TestCase):
    def run_commands(self, path, expected, phrase):
        for command in (["-m", "inverse_fragility.forensics"], ["-m", "inverse_fragility.cli", "forensics"]):
            with self.subTest(command=command):
                result = subprocess.run([sys.executable, *command, str(path)],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
                self.assertIn(phrase, result.stdout)
                self.assertNotIn("Traceback", result.stderr)

    def test_empty_is_not_verified_but_genesis_is_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audit = root / "audit.jsonl"
            audit.touch()
            self.assertTrue(analyze_audit_log(audit).chain_valid)
            self.run_commands(audit, 2, "EMPTY")
            with SidecarEngine(root / "state.json", audit) as engine:
                status, _ = engine.handle("/register_sleeve", {"strategy_id": "A", "equity": 1000})
                self.assertEqual(status, 200)
            self.run_commands(audit, 0, "VERIFIED")

    def test_bad_numeric_fields_and_overflow_are_incomplete_not_tampered(self):
        malformed = (
            [{"event": "fill", "realized_pnl": value}]
            for value in (10**400, "bad", True, None)
        )
        cases = list(malformed) + [
            [{"event": "fill", "realized_pnl": 1e308}] * 2,
            [{"event": "evaluate", "intent": {"desired_notional": 1e308},
              "decision": {"action": "ALLOW", "approved_notional": 1e308}}] * 2,
            [{"event": "evaluate", "intent": {"desired_notional": 1e-308},
              "decision": {"action": "ALLOW", "approved_notional": 1e308}}],
            [{"event": "evaluate", "intent": {"desired_notional": 100},
              "decision": {"action": "ALLOW", "approved_notional": "bad"}}],
            [{"event": "evaluate", "intent": {"desired_notional": 1},
              "decision": {"action": "ALLOW", "approved_notional": 2}}],
        ] + [[{"event": "evaluate", "intent": {"desired_notional": 100},
               "decision": {"action": action, "approved_notional": amount}}]
             for action, amount in (("REJECT", 1), ("ALLOW", 0), ("BOGUS", 1))] + [
            [{"event": "evaluate", "intent": {"desired_notional": value},
               "decision": {"action": "ALLOW", "approved_notional": 0}}]
             for value in (0, -1, True)]
        with tempfile.TemporaryDirectory() as tmp:
            audit = Path(tmp) / "audit.jsonl"
            for events in cases:
                with self.subTest(events=events):
                    write_events(audit, events)
                    report = analyze_audit_log(audit)
                    self.assertTrue(report.chain_valid)
                    self.assertGreater(report.numeric_errors, 0)
                    self.assertTrue(math.isfinite(report.realized_pnl_total))
                    self.assertTrue(math.isfinite(report.risk_shaved_pct))
                    self.run_commands(audit, 1, "INCOMPLETE")

    def test_valid_metrics_and_unhashed_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            audit = Path(tmp) / "audit.jsonl"
            write_events(audit, [
                {"event": "evaluate", "intent": {"desired_notional": 100},
                 "decision": {"action": "RESIZE", "approved_notional": 80}},
                {"event": "fill", "realized_pnl": -2.5},
            ])
            report = analyze_audit_log(audit)
            self.assertEqual(report.numeric_errors, 0)
            self.assertEqual(report.risk_shaved_pct, 20.0)
            self.assertEqual(report.realized_pnl_total, -2.5)
            self.run_commands(audit, 0, "VERIFIED")
            write_events(audit, [{"event": "evaluate", "intent": {"desired_notional": 2000},
                                  "decision": {"action": "RESIZE", "approved_notional": 1999}}])
            report = analyze_audit_log(audit)
            self.assertEqual(report.risk_shaved_pct, 0.1)
            self.assertEqual(report.sizing_shaved_pct, 0.1)
            audit.write_text('{"event":"fill","realized_pnl":4}\n', encoding="utf-8")
            self.run_commands(audit, 1, "TAMPERED")


if __name__ == "__main__":
    unittest.main()
