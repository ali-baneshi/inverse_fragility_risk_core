"""Repository hygiene & doc-drift gate (offline, fast).

Fails if the tree regresses toward bloat or drift:

- any tracked file larger than 250 KB,
- any tracked raw run log (``ticks.jsonl`` / ``audit.jsonl``) or ``__pycache__``,
- any home-directory absolute path inside tracked JSON/Markdown,
- tracked working-tree size at or above 1 MB,
- the verification-suite count quoted in docs/05 drifting from ``run_all.py``.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MAX_FILE_BYTES = 250 * 1024
MAX_TOTAL_BYTES = 1_000_000
# Built dynamically so this file does not itself contain the needles it bans.
_ABS_MARKERS = ("/" + "home/", "/" + "Users/")


def _tracked_files() -> list[Path]:
    res = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True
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
        total += size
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
        problems.append(f"tracked working-tree size {total} bytes >= 1 MB")

    import run_all

    expected = run_all.SUITE_COUNT
    guide = (ROOT / "docs" / "05_API_CLI_AND_OPERATIONS_GUIDE.md").read_text(encoding="utf-8")
    if f"{expected} verification suites" not in guide:
        problems.append(
            f"docs/05 does not state the actual suite count ({expected} verification suites)"
        )

    if problems:
        for problem in problems:
            print(f"[HYGIENE] {problem}")
        raise SystemExit(1)
    print(f"HYGIENE PASSED (tracked size {total} bytes across {len(files)} files)")


if __name__ == "__main__":
    run_hygiene_tests()
