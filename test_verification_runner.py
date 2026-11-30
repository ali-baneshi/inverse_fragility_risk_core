"""Verification runner must surface subprocess diagnostics."""

import contextlib
import io
import sys
import unittest

from run_all import _run_script


class VerificationRunnerTests(unittest.TestCase):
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
