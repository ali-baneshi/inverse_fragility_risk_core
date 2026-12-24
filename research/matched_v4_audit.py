"""Independent block, depth, timing and all-block coverage checks for V4."""

import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

from research import matched, matched_v3, matched_v4
from research.archive import canonical, provenance
from research.matched_audit import audit_block, check_means
from research.matched_v2_audit import _check_timing


def _check_summary(summary: dict, rows: list[dict], records: dict[int, dict],
                   differences: dict[int, list[Decimal]], label: str) -> None:
    if summary["first_hour"] != rows[0]["hour"] or summary["slots"] != len(records):
        raise ValueError(f"{label} summary bounds mismatch")
    exclusions = Counter(row["excluded"] for row in rows if row["delta_bps"] is None)
    if canonical(summary["exclusions"]) != canonical(exclusions):
        raise ValueError(f"{label} exclusion mismatch")
    check_means(summary, differences)
    _check_timing(summary["timing"], list(records.values()), ("spot", "perp", "funding"))


def _reconcile(directory: Path, spec: dict, report: dict, protocol, schedule_fn,
               blocks: int, block_hours: int, min_pairs: int, expected_targets: int,
               label: str) -> None:
    records = matched_v3.read_slots(directory, schedule_fn(spec))
    rows = report["rows"]
    rows_per_block = block_hours * len(matched.DURATIONS)
    if (len(rows) != rows_per_block * blocks or len(report["blocks"]) != blocks
            or report["scheduled_hours"] != blocks * block_hours):
        raise ValueError(f"{label} schedule incomplete")
    first = (spec["launch"] // 60000 + 16) // 60 * 3600000 + 3600000
    seen: set[int] = set()
    overall: dict[int, list[Decimal]] = {1: [], 10: [], 30: []}
    passing = 0
    for index, block in enumerate(report["blocks"]):
        start = first + index * block_hours * 3600000
        pairs = rows[rows_per_block * index:rows_per_block * (index + 1)]
        targets, differences = audit_block(directory, start, pairs)
        overlap = {start - 15 * 60000} if index else set()
        if targets & seen != overlap or not targets.issubset(records):
            raise ValueError(f"{label} shared endpoint mismatch")
        seen.update(targets)
        _check_summary(block, pairs, {target: records[target] for target in targets}, differences, label)
        passes = len(differences[10]) >= min_pairs
        if block["feasible"] is not passes:
            raise ValueError(f"{label} block decision mismatch")
        passing += passes
        for duration, values in differences.items():
            overall[duration].extend(values)
    files = {path.name for path in directory.glob("slot-*.json")}
    if len(seen) != expected_targets or files != {f"slot-{target}.json" for target in seen}:
        raise ValueError(f"unexpected {label} slot set")
    _check_summary(report, rows, records, overall, label)
    if report["passing_blocks"] != passing or report["feasible"] is not (passing == blocks):
        raise ValueError(f"{label} all-block decision mismatch")


def reconcile(directory: Path, spec: dict, report: dict) -> None:
    _reconcile(directory, spec, report, matched_v4, matched_v4.schedule,
               matched_v4.BLOCKS, matched_v4.BLOCK_HOURS, matched_v4.MIN_PAIRS, 721,
               "matched V4")


def _check_matched(directory: Path, spec: dict, protocol, schedule_fn, blocks: int,
                   block_hours: int, min_pairs: int, expected_targets: int,
                   label: str) -> dict:
    origin = json.loads((directory / "provenance.json").read_bytes())
    if origin["source_sha256"] != provenance()["source_sha256"]:
        raise ValueError(f"{label} source mismatch: use the frozen source tree")
    report = json.loads((directory / "matched.json").read_bytes())
    if canonical(report) != canonical(protocol.analyze(directory, spec)):
        raise ValueError(f"{label} report mismatch")
    _reconcile(directory, spec, report, protocol, schedule_fn, blocks, block_hours,
                min_pairs, expected_targets, label)
    return {"status": f"verified {label} windows",
            **{key: value for key, value in report.items() if key != "rows"}}


def check_matched_v4(directory: Path, spec: dict) -> dict:
    return _check_matched(directory, spec, matched_v4, matched_v4.schedule,
                          matched_v4.BLOCKS, matched_v4.BLOCK_HOURS, matched_v4.MIN_PAIRS,
                          721, "matched V4")
