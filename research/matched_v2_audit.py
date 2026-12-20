"""Reconcile verified V2 and V3 archives against per-slot traces and matched depth."""

import json
import statistics
from collections import Counter
from pathlib import Path

from research import matched, matched_v2, matched_v3
from research.archive import canonical, provenance
from research.matched_audit import reconcile
from research.observe import spot_symbol


def _check_distribution(summary: dict, values: list[int]) -> None:
    expected = {"count": len(values), "median_ns": statistics.median(values) if values else None,
                "max_ns": max(values, default=None)}
    if canonical(summary) != canonical(expected):
        raise ValueError("matched timing distribution mismatch")


def _check_timing(timing: dict, records: list[dict], stages: tuple[str, ...]) -> None:
    complete = []
    interrupted = []
    missed = 0
    for record in records:
        if record.get("error") == "missed_slot":
            missed += 1
        elif "error" in record:
            interrupted.append(record["elapsed_ns"])
        else:
            complete.append(record["elapsed_ns"])
    if (set(timing) != {"complete", "interrupted", "missed_slots", "stages"}
            or canonical(timing["missed_slots"]) != canonical(missed)
            or set(timing["stages"]) != set(stages)):
        raise ValueError("matched timing coverage mismatch")
    _check_distribution(timing["complete"], complete)
    _check_distribution(timing["interrupted"], interrupted)
    for index, stage in enumerate(stages):
        summary = timing["stages"][stage]
        successful = []
        failed = []
        errors: Counter[str] = Counter()
        for record in records:
            trace = record["trace"]
            if len(trace) <= index:
                continue
            elapsed = trace[index]["elapsed_ns"]
            if "error" in record and index == len(trace) - 1:
                errors[record["error"]] += 1
                failed.append(elapsed)
            else:
                successful.append(elapsed)
        if (set(summary) != {"attempted", "successful", "failed", "errors"}
                or canonical(summary["attempted"]) != canonical(len(successful) + len(failed))
                or canonical(summary["errors"]) != canonical(dict(errors))):
            raise ValueError("matched stage coverage mismatch")
        _check_distribution(summary["successful"], successful)
        _check_distribution(summary["failed"], failed)


def check_matched_v2(directory: Path, spec: dict) -> dict:
    targets = matched_v2.schedule(spec)
    origin = json.loads((directory / "provenance.json").read_bytes())
    if origin["source_sha256"] != provenance()["source_sha256"]:
        raise ValueError("matched V2 source mismatch: use the frozen source tree")
    records = []
    for target in targets:
        record = json.loads((directory / f"slot-{target}.json").read_bytes())
        matched_v2.validate_slot(target, record)
        records.append(record)
    report = json.loads((directory / "matched.json").read_bytes())
    timing = report.pop("timing")
    _check_timing(timing, records, matched_v2.STAGES)
    if canonical(report) != canonical(matched.analyze(directory, matched.specification(spec["launch"]))):
        raise ValueError("matched V2 comparison mismatch")
    reconcile(directory, spec, report)
    return {"status": "verified matched V2 windows", "timing": timing,
            **{key: value for key, value in report.items() if key != "rows"}}


def check_matched_v3(directory: Path, spec: dict) -> dict:
    origin = json.loads((directory / "provenance.json").read_bytes())
    if origin["source_sha256"] != provenance()["source_sha256"]:
        raise ValueError("matched V3 source mismatch: use the frozen source tree")
    records = matched_v3.load_slots(directory, spec)
    report = json.loads((directory / "matched.json").read_bytes())
    timing = report.pop("timing")
    _check_timing(timing, list(records.values()), ("spot", "perp", "funding"))
    symbol = spot_symbol(json.loads((directory / "metadata.json").read_bytes()))
    if canonical(report) != canonical(matched.comparisons(spec, records, symbol, include_context=False)):
        raise ValueError("matched V3 comparison mismatch")
    reconcile(directory, spec, report)
    return {"status": "verified matched V3 windows", "timing": timing,
            **{key: value for key, value in report.items() if key != "rows"}}
