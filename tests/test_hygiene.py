"""Repository hygiene & doc-drift gate (offline, fast).

Fails if the tree regresses toward bloat or drift:

- any tracked file larger than 250 KB,
- any tracked raw run log (``ticks.jsonl`` / ``audit.jsonl``) or ``__pycache__``,
- any home-directory absolute path inside tracked JSON/Markdown,
- non-source evidence size at or above the 1.6 MB bloat budget,
- the verification-suite count quoted in docs/05 drifting from ``run_all.py``,
- a structurally inconsistent or path-leaking ``reports/path_a_summary.json``,
- the stale funding contradiction in docs/05.
"""

from __future__ import annotations

import subprocess
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAX_FILE_BYTES = 250 * 1024
# Allows the audited regression and documentation additions with limited
# headroom while retaining the independent per-file and raw-artifact limits.
MAX_TOTAL_BYTES = 1_600_000
# Built dynamically so this file does not itself contain the needles it bans.
_ABS_MARKERS = ("/" + "home/", "/" + "Users/")


def _tracked_files() -> list[Path]:
    res = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT, capture_output=True, text=True, check=True
    )
    return [ROOT / name for name in res.stdout.split("\0") if name]


def run_hygiene_tests() -> None:
    files = _tracked_files()
    problems: list[str] = []
    total = 0
    for path in files:
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        size = path.stat().st_size
        if path.suffix not in {".py", ".sol", ".md"}:
            total += size
        if rel.as_posix().startswith(("research/data/", "research/results/", "research_store/")):
            problems.append(f"raw research data or result: {rel}")
        if size > MAX_FILE_BYTES:
            problems.append(f"tracked file exceeds 250 KB: {rel} ({size} bytes)")
        if path.name in ("ticks.jsonl", "audit.jsonl"):
            problems.append(f"raw run log is tracked: {rel}")
        if "__pycache__" in path.parts:
            problems.append(f"__pycache__ is tracked: {rel}")
        if path.suffix in (".json", ".md"):
            text = path.read_text(encoding="utf-8", errors="ignore")
            if _ABS_MARKERS[0] in text or _ABS_MARKERS[1] in text:
                problems.append(f"absolute local path leaked into {rel}")
    if total >= MAX_TOTAL_BYTES:
        problems.append(f"non-source evidence size {total} bytes >= {MAX_TOTAL_BYTES} bytes")

    import run_all

    expected = run_all.SUITE_COUNT
    guide = (ROOT / "docs" / "05_API_CLI_AND_OPERATIONS_GUIDE.md").read_text(encoding="utf-8")
    if f"{expected} verification suites" not in guide:
        problems.append(
            f"docs/05 does not state the actual suite count ({expected} verification suites)"
        )
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    if f"{expected}-Suite" not in readme:
        problems.append(
            f"README does not state the actual suite count ({expected}-Suite)"
        )

    summary_path = ROOT / "reports" / "live_paper_summary.json"
    if summary_path.exists():
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        metrics = summary.get("metrics", {})
        for key, block in metrics.items():
            if not isinstance(block, dict) or "n" not in block:
                continue
            if block["n"] <= 0:
                continue
            if not (
                block["min"] <= block["median"] <= block["p95"] <= block["max"]
            ):
                problems.append(
                    "reports/live_paper_summary.json has unordered stats: "
                    f"{key} = {block}"
                )

    path_a_path = ROOT / "reports" / "path_a_summary.json"
    if path_a_path.exists():
        path_a = json.loads(path_a_path.read_text(encoding="utf-8"))
        for key in (
            "core_freeze",
            "metrics_sha256",
            "stage2_split",
            "stage3_is",
            "stage4_holdout",
            "stage5_replay",
            "eligible_counts",
        ):
            if key not in path_a:
                problems.append(f"reports/path_a_summary.json is missing {key}")
        stage3 = path_a.get("stage3_is", {})
        for grid_name, count_key in (("trend_grid", "trend"), ("carry_grid", "carry")):
            grid = stage3.get(grid_name)
            if not isinstance(grid, list):
                problems.append(f"reports/path_a_summary.json {grid_name} is not a list")
                continue
            actual = sum(1 for cell in grid if cell.get("eligible") is True)
            reported = path_a.get("eligible_counts", {}).get(count_key)
            if reported != actual:
                problems.append(
                    f"reports/path_a_summary.json eligible_counts.{count_key}={reported} "
                    f"but {grid_name} has {actual} eligible cells"
                )
        if len(path_a.get("metrics_sha256", "")) != 64:
            problems.append("reports/path_a_summary.json metrics_sha256 is not a SHA-256")
        for key, block in path_a.get("stage4_holdout", {}).items():
            if not isinstance(block, dict):
                problems.append(f"reports/path_a_summary.json stage4_holdout.{key} is not an object")
                continue
            if block.get("plan_source") != "in_sample_only":
                problems.append(
                    f"reports/path_a_summary.json stage4_holdout.{key} is not IS-derived"
                )
            if "holdout_xray" not in block or "is_xray" not in block:
                problems.append(
                    f"reports/path_a_summary.json stage4_holdout.{key} lacks diagnostic X-Ray blocks"
                )

    if "but not funding payments" in guide:
        problems.append(
            "docs/05 still claims the paper runner does not model funding payments"
        )
    if "v0.2.4" not in guide:
        problems.append("docs/05 does not identify historical core v0.2.4")
    if "/acknowledge_fault" not in guide:
        problems.append("docs/05 does not document the /acknowledge_fault recovery route")
    if "v0.2.4" not in readme:
        problems.append("README does not identify historical core v0.2.4")
    if "/acknowledge_fault" not in readme:
        problems.append("README does not document the /acknowledge_fault recovery route")
    if "Authorization: Bearer" not in readme or "operator token" not in readme:
        problems.append("README does not document sidecar bearer-token authentication")
    if "risk_roots" not in readme or "root:ASSET" not in readme:
        problems.append("README does not document risk_roots look-through semantics")

    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True, check=True
    )
    junk_markers = (
        "__pycache__",
        ".pyc",
        "ticks.jsonl",
        "audit.jsonl",
        "research/data/",
        "artifacts/",
        "live_run",
        "out/",
        "cache/",
        "run.log",
    )
    for line in status.stdout.splitlines():
        if not line.strip():
            continue
        path = line[3:].strip()
        if any(marker in path for marker in junk_markers):
            problems.append(f"raw artifact or cache leaked into git status: {path}")

    if problems:
        for problem in problems:
            print(f"[HYGIENE] {problem}")
        raise SystemExit(1)
    print(f"HYGIENE PASSED (non-source evidence size {total} bytes across {len(files)} files)")


if __name__ == "__main__":
    run_hygiene_tests()
