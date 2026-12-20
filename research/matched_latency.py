"""Report wall-clock request durations and exclusions from a verified matched V1 archive."""

import argparse
import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from research.archive import digest, verify
from research.matched import STUDY, check_matched

STAGES = ("spot", "perp", "context", "funding")


def durations(record: dict) -> dict | None:
    if "error" in record:
        return None
    try:
        sample = record["sample"]
        times = [sample[stage][key] for stage in STAGES for key in ("sent", "received")]
    except (KeyError, TypeError):
        return None
    if any(type(stamp) is not int or stamp <= 0 for stamp in times) or times != sorted(times):
        return None
    elapsed = {stage: sample[stage]["received"] - sample[stage]["sent"] for stage in STAGES}
    return {**elapsed, "span": times[-1] - times[0]}


def analyze(directory: Path) -> dict:
    verify(directory)
    spec = json.loads((directory / "specification.json").read_bytes())
    if spec.get("study") != STUDY:
        raise ValueError("expected a matched V1 archive")
    checked = check_matched(directory, spec)
    rows = json.loads((directory / "matched.json").read_bytes())["rows"]
    reasons: dict[int, set[str]] = defaultdict(set)
    comparisons = []
    for row in rows:
        for target, reason in zip(row["targets"], row["reasons"], strict=True):
            reasons[target].add(reason)
        comparisons.append({key: row[key] for key in
                            ("hour", "minutes", "targets", "reasons", "delta_bps", "excluded") if key in row})

    slots = []
    for target, outcomes in sorted(reasons.items()):
        record = json.loads((directory / f"slot-{target}.json").read_bytes())
        reason = next(iter(outcomes)) if len(outcomes) == 1 else "mixed"
        slots.append({"target": target, "reason": reason, "error": record.get("error"),
                      "duration_ms": durations(record)})

    timed = [slot["duration_ms"] for slot in slots if slot["duration_ms"] is not None]
    summary = {}
    for stage in (*STAGES, "span"):
        values = [elapsed[stage] for elapsed in timed]
        summary[stage] = {"median": statistics.median(values) if values else None,
                          "max": max(values, default=None)}
    return {"source_sha256": digest((directory / "status.json").read_bytes()),
            "scheduled": checked["slots"], "slot_counts": Counter(slot["reason"] for slot in slots),
            "request_errors": Counter(slot["error"] for slot in slots if slot["reason"] == "request_failed"),
            "timed_slots": len(timed), "over_limit": sum(elapsed["span"] > 10000 for elapsed in timed),
            "summary_ms": summary, "by_minutes": checked["by_minutes"], "feasible": checked["feasible"],
            "excluded_pairs": sum("excluded" in row for row in comparisons),
            "slots": slots, "comparisons": comparisons}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    try:
        print(json.dumps(analyze(parser.parse_args().directory), indent=2, allow_nan=False))
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))
