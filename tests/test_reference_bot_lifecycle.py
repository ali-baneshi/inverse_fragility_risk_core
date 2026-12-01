"""The reference simulation releases its state ownership on every exit."""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from inverse_fragility.file_ownership import acquire_file_ownership
from examples.reference_bot import run_reference_bot
from inverse_fragility.sidecar import SidecarEngine


class ReferenceBotLifecycleTests(unittest.TestCase):
    def test_completed_run_closes_engine_and_releases_audit_lock(self):
        with tempfile.TemporaryDirectory() as temporary:
            audit = Path(temporary) / "audit.jsonl"
            with contextlib.redirect_stdout(io.StringIO()):
                engine = run_reference_bot(audit_out=audit)
            self.assertIn("trend_convex", engine.core.sleeves)
            self.assertEqual(engine.handle("/health", {}),
                             (503, {"error": "sidecar engine is closed"}))
            with acquire_file_ownership([audit]):
                self.assertTrue(audit.exists())

    def test_exception_also_releases_audit_lock(self):
        with tempfile.TemporaryDirectory() as temporary:
            audit = Path(temporary) / "audit.jsonl"
            with patch.object(SidecarEngine, "handle", side_effect=RuntimeError("injected")):
                with self.assertRaisesRegex(RuntimeError, "injected"):
                    run_reference_bot(audit_out=audit)
            with acquire_file_ownership([audit]):
                self.assertFalse(audit.exists())

    def test_close_identities_are_sequenced_and_duplicates_fail_closed(self):
        calls = []
        original = SidecarEngine.handle

        def observe(engine, route, body, **kwargs):
            if route == "/fill" and body.get("is_close"):
                calls.append(dict(body))
            return original(engine, route, body, **kwargs)

        with patch.object(SidecarEngine, "handle", new=observe), contextlib.redirect_stdout(io.StringIO()):
            run_reference_bot()
        self.assertTrue(calls)
        self.assertEqual([call["close_sequence"] for call in calls], list(range(1, len(calls) + 1)))
        self.assertEqual(len({call["execution_id"] for call in calls}), len(calls))
        self.assertEqual({call["close_producer"] for call in calls}, {"reference-close"})

        def duplicate(engine, route, body, **kwargs):
            if route == "/fill" and body.get("is_close"):
                return 200, {"ok": True, "duplicate": True}
            return original(engine, route, body, **kwargs)

        with patch.object(SidecarEngine, "handle", new=duplicate), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, "ambiguous"):
                run_reference_bot()


if __name__ == "__main__":
    unittest.main()
