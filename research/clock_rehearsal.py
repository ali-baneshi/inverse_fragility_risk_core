"""Measure Linux host continuity for 24 hours without network requests."""

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from research.archive import (
    canonical,
    experiment,
    failure_record,
    filesystem_boundary,
    provenance,
    verify,
)

STUDY = "clock_rehearsal_v1"
SECOND = 1_000_000_000
INTERVAL = 60 * SECOND
TICKS = 24 * 60
TOLERANCE = 5 * SECOND
SUSPEND_LIMIT = SECOND // 10


def clocks() -> dict:
    return {"boot": time.clock_gettime_ns(time.CLOCK_BOOTTIME),
            "monotonic": time.monotonic_ns(), "wall": time.time_ns()}


def validate(reading: dict) -> None:
    if (not isinstance(reading, dict) or set(reading) != {"boot", "monotonic", "wall"}
            or any(type(value) is not int or value < 0 for value in reading.values())):
        raise ValueError("invalid clock reading")


def specification(start: dict) -> dict:
    validate(start)
    return {"study": STUDY, "start_ns": start, "interval_ns": INTERVAL, "ticks": TICKS,
            "tolerance_ns": TOLERANCE, "suspend_limit_ns": SUSPEND_LIMIT}


def evaluate(start: dict, reading: dict, index: int) -> tuple[int, int, int]:
    validate(reading)
    elapsed = reading["boot"] - start["boot"]
    late = elapsed - index * INTERVAL
    if late < 0:
        raise ValueError("early clock tick")
    wall_error = reading["wall"] - start["wall"] - index * INTERVAL
    suspend = elapsed - (reading["monotonic"] - start["monotonic"])
    return late, abs(wall_error), abs(suspend)


def violation(errors: tuple[int, int, int]) -> str | None:
    late, wall_error, suspend = errors
    if suspend > SUSPEND_LIMIT:
        return "boot_monotonic_divergence"
    if late > TOLERANCE:
        return "late_tick"
    if wall_error > TOLERANCE:
        return "wall_clock_error"
    return None


def capture(directory: Path) -> None:
    start = clocks()
    with experiment(directory, specification(start)), (directory / "ticks.jsonl").open("xb") as stream:
        for index in range(1, TICKS + 1):
            target = start["boot"] + index * INTERVAL
            while (remaining := target - time.clock_gettime_ns(time.CLOCK_BOOTTIME)) > 0:
                time.sleep(remaining / SECOND)
            reading = clocks()
            stream.write(canonical(reading) + b"\n")
            stream.flush()
            if violation(evaluate(start, reading, index)):
                break


def check_clock(directory: Path, spec: dict) -> dict:
    start = spec["start_ns"]
    if canonical(spec) != canonical(specification(start)):
        raise ValueError("clock rehearsal specification mismatch")
    origin = json.loads((directory / "provenance.json").read_bytes())
    if origin["source_sha256"] != provenance()["source_sha256"]:
        raise ValueError("clock rehearsal source mismatch")
    ticks = (directory / "ticks.jsonl").read_bytes().splitlines()
    if not 1 <= len(ticks) <= TICKS:
        raise ValueError("invalid clock tick count")
    maxima = (0, 0, 0)
    reason = None
    for index, line in enumerate(ticks, 1):
        if reason:
            raise ValueError("clock ticks after failure")
        errors = evaluate(start, json.loads(line), index)
        maxima = tuple(map(max, maxima, errors))
        reason = violation(errors)
    if not reason and len(ticks) != TICKS:
        raise ValueError("truncated clock rehearsal")
    return {"status": "verified clock rehearsal", "passed": reason is None, "reason": reason,
            "recorded": len(ticks), "scheduled": TICKS, "max_lateness_ns": maxima[0],
            "max_wall_error_ns": maxima[1], "max_boot_monotonic_divergence_ns": maxima[2]}


def progress(directory: Path) -> dict:
    boundary = filesystem_boundary(directory)
    if boundary is not None:
        return boundary
    spec = json.loads((directory / "specification.json").read_bytes())
    if (directory / "status.json").exists():
        verify(directory)
        return check_clock(directory, spec)
    if (directory / "failed.json").exists():
        return failure_record(directory)
    if canonical(spec) != canonical(specification(spec["start_ns"])):
        raise ValueError("clock rehearsal specification mismatch")
    path = directory / "ticks.jsonl"
    count = path.read_bytes().count(b"\n") if path.exists() else 0
    due = spec["start_ns"]["wall"] + (count + 1) * INTERVAL
    return {"status": "incomplete", "recorded_unverified": count, "scheduled": TICKS,
            "next_due_utc": datetime.fromtimestamp(due / SECOND, timezone.utc).isoformat() if count < TICKS else None,
            "overdue": count < TICKS and time.time_ns() > due + TOLERANCE}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--status", type=Path, help="inspect an existing rehearsal offline")
    mode.add_argument("--out-dir", type=Path, help="start once in a fresh directory")
    args = parser.parse_args()
    if args.out_dir is not None:
        capture(args.out_dir)
    print(json.dumps(progress(args.status or args.out_dir), indent=2))
