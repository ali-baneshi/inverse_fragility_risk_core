"""Fast, deterministic offline check of the Path A research harness.

Verifies the committed dataset manifest, runs the full 5-stage study twice
into temporary directories, and confirms byte-identical deterministic metrics
plus a valid SHA-256 audit chain.
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import fetch_public_data
import strategy_research as research
from forensics import analyze_audit_log


def run_research_tests() -> None:
    manifest = fetch_public_data.verify_snapshot()
    assert len(manifest["datasets"]) == 6
    assert manifest["funding_window"]["common_days"] > 365.0

    digests = []
    for _ in range(2):
        with tempfile.TemporaryDirectory() as tmp:
            metrics = research.run(Path(tmp))
            digests.append(metrics["metrics_sha256"])
            forensics = metrics["stage5_replay"]["forensics"]
            assert forensics["chain_valid"] is True
            assert forensics["recon_halts"] == 0
            assert analyze_audit_log(Path(forensics["audit_path"])).chain_valid is True
            assert metrics["stage3_is"]["trials"] == research.M_TRIALS == 18
            assert len(metrics["stage3_is"]["trend_grid"]) == 9
            assert len(metrics["stage3_is"]["carry_grid"]) == 9
            for key in ("trend_convex", "carry_concave"):
                entry = metrics["stage4_holdout"][key]
                assert entry["selection_basis"] in (
                    "eligible",
                    "diagnostic_is_best_no_eligible_candidate",
                )
                assert "verdict" in entry["xray"]
                assert entry["deployment_decision"] in (
                    "DEPLOY",
                    "BLOCKED_BY_XRAY_PLAN",
                    "BLOCKED_IS_GATES_FAILED",
                    "BLOCKED_INSUFFICIENT_HOLDOUT_SAMPLE",
                )
            dual = metrics["stage5_replay"]["dual_sleeve"]
            assert "trend" in dual and "carry" in dual
            assert metrics["stage2_split"]["is_days"] + metrics["stage2_split"]["oos_days"] == metrics["dataset"]["days"]
    assert digests[0] == digests[1], "deterministic metrics digest changed between runs"
    print(f"PATH A RESEARCH HARNESS PASSED (metrics_sha256={digests[0][:16]}...)")


if __name__ == "__main__":
    run_research_tests()
