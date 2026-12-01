"""Verification runner must surface subprocess diagnostics."""

import contextlib
import io
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

from run_all import _run_script, main


class VerificationRunnerTests(unittest.TestCase):
    def test_assertion_suites_refuse_optimized_python(self):
        entries = (
            ("run_all.py", "run_all", "main"),
            (None, "run_all", "_check_sidecar_hash_chain"),
            ("demo_scenarios.py", "demo_scenarios", "run_demos"),
            ("test_invariants.py", "test_invariants", "run_invariant_fuzzer"),
            ("test_hardening.py", "test_hardening", "run_hardening_tests"),
            ("test_fault_injection.py", "test_fault_injection", "run_fault_injection_drills"),
            ("research/test_research.py", "research.test_research", "run_research_tests"),
            ("adapter_example.py", "adapter_example", "_demo"),
        )
        for script, module, function in entries:
            for environment in (False, True):
                with self.subTest(module=module, function=function, environment=environment):
                    env = os.environ.copy()
                    env.pop("PYTHONOPTIMIZE", None)
                    flags = [] if environment else ["-O"]
                    if environment:
                        env["PYTHONOPTIMIZE"] = "1"
                    command = [sys.executable, *flags]
                    command += [script] if script else ["-c", f"import {module}; {module}.{function}()"]
                    result = subprocess.run(command, env=env, capture_output=True, text=True)
                    self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn("disable optimization", result.stderr)
                    self.assertNotIn("PASSED", result.stdout)
                    self.assertNotIn("[PASS]", result.stdout)

    def test_runner_includes_feed_and_http_boundary_regressions(self):
        with patch("run_all._run_script") as run_script, patch(
            "run_all._check_sidecar_hash_chain"
        ), contextlib.redirect_stdout(io.StringIO()):
            main()
        unittest_commands = [
            call.args[0] for call in run_script.call_args_list
            if call.args[0][1:3] == ["-m", "unittest"]
        ]
        self.assertEqual(len(unittest_commands), 1)
        self.assertIn("test_paper_book_integrity", unittest_commands[0])
        self.assertIn("test_sidecar_loopback", unittest_commands[0])
        self.assertIn("test_risk_root_validation", unittest_commands[0])
        self.assertIn("test_structural_boundaries", unittest_commands[0])
        self.assertIn("test_capital_flow_replay", unittest_commands[0])

    def test_successful_subprocess_stderr_is_visible(self):
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            _run_script([sys.executable, "-c", "import sys; sys.stderr.write('diagnostic\\n')"],
                        "diagnostic test")
        self.assertIn("[PASS]", output.getvalue())
        self.assertIn("diagnostic", errors.getvalue())
        self.assertIn("[STDERR] diagnostic test", errors.getvalue())

    def test_failed_subprocess_retains_output_and_exit(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), self.assertRaises(SystemExit) as raised:
            _run_script([sys.executable, "-c",
                         "import sys; print('failed output'); sys.stderr.write('failure'); sys.exit(2)"],
                        "failure test")
        self.assertNotEqual(raised.exception.code, 0)
        self.assertIn("[FAIL]", output.getvalue())
        self.assertIn("failed output", output.getvalue())
        self.assertIn("failure", output.getvalue())


if __name__ == "__main__":
    unittest.main()
