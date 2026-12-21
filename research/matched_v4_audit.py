"""Independent block, depth, timing and all-block coverage checks for V4."""

import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

from research import matched_v3, matched_v4
from research.archive import canonical, provenance
from research.matched_audit import audit_block, check_means
from research.matched_v2_audit import _check_timing


def _check_summary(summary: dict, rows: list[dict], records: dict[int, dict],
                   differences: dict[int, list[Decimal]]) -> None:
    if summary["first_hour"] != rows[0]["hour"] or summary["slots"] != len(records):
        raise ValueError("matched V4 summary bounds mismatch")
    exclusions = Counter(row["excluded"] for row in rows if row["delta_bps"] is None)
    if canonical(summary["exclusions"]) != canonical(exclusions):
        raise ValueError("matched V4 exclusion mismatch")
    check_means(summary, differences)
    _check_timing(summary["timing"], list(records.values()), ("spot", "perp", "funding"))


def reconcile(directory: Path, spec: dict, report: dict) -> None:
    records = matched_v3.read_slots(directory, matched_v4.schedule(spec))
    rows = report["rows"]
    if len(rows) != 216 or len(report["blocks"]) != 12 or report["scheduled_hours"] != 72:
        raise ValueError("matched V4 schedule incomplete")
    first = (spec["launch"] // 60000 + 16) // 60 * 3600000 + 3600000
    seen: set[int] = set()
    overall: dict[int, list[Decimal]] = {1: [], 10: [], 30: []}
    passing = 0
    for index, block in enumerate(report["blocks"]):
        start = first + index * 6 * 3600000
        pairs = rows[18 * index:18 * (index + 1)]
        targets, differences = audit_block(directory, start, pairs)
        overlap = {start - 15 * 60000} if index else set()
        if targets & seen != overlap or not targets.issubset(records):
            raise ValueError("matched V4 shared endpoint mismatch")
        seen.update(targets)
        _check_summary(block, pairs, {target: records[target] for target in targets}, differences)
        passes = len(differences[10]) >= 5
        if block["feasible"] is not passes:
            raise ValueError("matched V4 block decision mismatch")
        passing += passes
        for duration, values in differences.items():
            overall[duration].extend(values)
    files = {path.name for path in directory.glob("slot-*.json")}
    if len(seen) != 721 or files != {f"slot-{target}.json" for target in seen}:
        raise ValueError("unexpected matched V4 slot set")
    _check_summary(report, rows, records, overall)
    if report["passing_blocks"] != passing or report["feasible"] is not (passing == 12):
        raise ValueError("matched V4 all-block decision mismatch")


def check_matched_v4(directory: Path, spec: dict) -> dict:
    origin = json.loads((directory / "provenance.json").read_bytes())
    if origin["source_sha256"] != provenance()["source_sha256"]:
        raise ValueError("matched V4 source mismatch: use the frozen source tree")
    report = json.loads((directory / "matched.json").read_bytes())
    if canonical(report) != canonical(matched_v4.analyze(directory, spec)):
        raise ValueError("matched V4 report mismatch")
    reconcile(directory, spec, report)
    return {"status": "verified matched V4 windows",
            **{key: value for key, value in report.items() if key != "rows"}}
