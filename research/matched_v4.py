"""Continuous 72-hour replication of the three-request matched study."""

import json
from collections import Counter
from pathlib import Path

from research import matched, matched_v2, matched_v3
from research.archive import digest, experiment, filesystem_boundary, verify, write
from research.matched_common import incomplete_status as shared_incomplete_status
from research.matched_common import validate_specification
from research.observe import HOUR, spot_symbol

STUDY = "matched_timing_v4"
PROTOCOL = "ed7be6038db5be2d49c076a14b65d2c5a893903a12eec856b9fb8e7072636df8"
BLOCKS = 12
BLOCK_HOURS = 6
MIN_PAIRS = 5


def specification(launch: int) -> dict:
    if digest(Path(__file__).with_name("MATCHED_PROTOCOL_V4.md").read_bytes()) != PROTOCOL:
        raise ValueError("matched V4 protocol changed")
    return {**matched_v3.specification(launch), "study": STUDY, "v4_protocol_sha256": PROTOCOL,
            "hours": BLOCKS * BLOCK_HOURS, "blocks": BLOCKS, "block_hours": BLOCK_HOURS,
            "min_primary_pairs_per_block": MIN_PAIRS}


def _schedule(spec: dict, factory, expected_targets: int, message: str) -> list[int]:
    validate_specification(spec, factory, message)
    targets = {target for index in range(spec["hours"]) for duration in matched.DURATIONS
               for target in matched.endpoints(spec["first_hour"] + index * HOUR, duration)}
    if len(targets) != expected_targets:
        raise ValueError("unexpected matched V4 target count")
    return sorted(targets)


def schedule(spec: dict) -> list[int]:
    return _schedule(spec, specification, 721, "matched V4 specification mismatch")


def _summary(rows: list[dict], records: dict[int, dict]) -> dict:
    targets = sorted({target for row in rows for target in row["targets"]})
    return {"first_hour": rows[0]["hour"], "slots": len(targets),
            "by_minutes": matched.duration_summary(rows),
            "exclusions": dict(Counter(row["excluded"] for row in rows if "excluded" in row)),
            "timing": matched_v2.timing_summary([records[target] for target in targets], matched_v3.STAGES)}


def _analyze(directory: Path, spec: dict, schedule_fn, block_count: int,
             block_hours: int, min_pairs: int) -> dict:
    records = matched_v3.read_slots(directory, schedule_fn(spec))
    symbol = spot_symbol(json.loads((directory / "metadata.json").read_bytes()))
    rows = []
    block_reports = []
    for block in range(block_count):
        first = spec["first_hour"] + block * block_hours * HOUR
        pairs = [matched.compare(first + offset * HOUR, duration, records, symbol, include_context=False)
                 for offset in range(block_hours) for duration in matched.DURATIONS]
        summary = _summary(pairs, records)
        summary["feasible"] = summary["by_minutes"]["10"]["pairs"] >= min_pairs
        block_reports.append(summary)
        rows.extend(pairs)
    passing = sum(block["feasible"] for block in block_reports)
    return {**_summary(rows, records), "scheduled_hours": spec["hours"], "blocks": block_reports,
            "passing_blocks": passing, "feasible": passing == block_count, "rows": rows}


def analyze(directory: Path, spec: dict) -> dict:
    return _analyze(directory, spec, schedule, BLOCKS, BLOCK_HOURS, MIN_PAIRS)


def capture(directory: Path) -> None:
    spec = specification(matched_v2.now_ms())
    with experiment(directory, spec):
        matched_v2.capture_targets(directory, schedule(spec), matched_v3.STAGES)
        write(directory / "matched.json", analyze(directory, spec))


def progress(directory: Path) -> dict:
    boundary = filesystem_boundary(directory)
    if boundary is not None:
        return boundary
    spec = json.loads((directory / "specification.json").read_bytes())
    targets = schedule(spec)
    if (directory / "status.json").exists():
        from research.matched_v4_audit import check_matched_v4

        verify(directory)
        return check_matched_v4(directory, spec)
    return shared_incomplete_status(directory, targets)


if __name__ == "__main__":
    args = matched_v2.arguments(__doc__)
    if args.status is not None:
        print(json.dumps(progress(args.status), indent=2))
    else:
        capture(args.out_dir)
