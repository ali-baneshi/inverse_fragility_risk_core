"""Scheduled read-only matched V2 observations with request-stage timings."""

import argparse
import http.client
import json
import statistics
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from research import matched
from research.archive import canonical, digest, experiment, verify, write
from research.boundaries import now_ms
from research.fetch_public_data import _Client
from research.observe import collect, spot_symbol

STUDY = "matched_timing_v2"
PROTOCOL = "60c0384a72f033d56319c1a999c2a221217c560ecaba7a0b46bfcc24d6309726"
STAGES = ("spot", "perp", "context", "funding")
REQUEST_ERRORS = (OSError, http.client.HTTPException, RuntimeError, ValueError)


def specification(launch: int) -> dict:
    if digest(Path(__file__).with_name("MATCHED_PROTOCOL_V2.md").read_bytes()) != PROTOCOL:
        raise ValueError("matched V2 protocol changed")
    return {**matched.specification(launch), "study": STUDY, "v2_protocol_sha256": PROTOCOL}


def schedule(spec: dict) -> list[int]:
    if canonical(spec) != canonical(specification(spec["launch"])):
        raise ValueError("matched V2 specification mismatch")
    return matched.schedule(matched.specification(spec["launch"]))


class _TimedClient(_Client):
    def __init__(self) -> None:
        super().__init__(retries=0)
        self.trace: list[dict] = []

    def post(self, payload: dict) -> Any:
        stage = STAGES[len(self.trace)]
        entry = {"stage": stage}
        start = time.monotonic_ns()
        try:
            return super().post(payload)
        except REQUEST_ERRORS as error:
            entry["error"] = type(error).__name__
            raise
        finally:
            self.trace.append({**entry, "elapsed_ns": time.monotonic_ns() - start})


def validate_trace(record: dict) -> None:
    trace, elapsed = record["trace"], record["elapsed_ns"]
    if record.get("error") == "missed_slot":
        if trace != [] or elapsed is not None or "sample" in record:
            raise ValueError("invalid missed slot trace")
        return
    failed = "error" in record
    if (not isinstance(trace, list) or not 1 <= len(trace) <= len(STAGES)
            or type(elapsed) is not int or elapsed < 0 or failed == ("sample" in record)
            or not failed and len(trace) != len(STAGES)):
        raise ValueError("invalid capture trace")
    total = 0
    for index, entry in enumerate(trace):
        duration = entry["elapsed_ns"]
        if entry["stage"] != STAGES[index] or type(duration) is not int or duration < 0:
            raise ValueError("invalid request timing")
        if failed and index == len(trace) - 1:
            if not isinstance(entry.get("error"), str) or not entry["error"] or entry["error"] != record["error"]:
                raise ValueError("inconsistent request error")
        elif "error" in entry:
            raise ValueError("unexpected request error")
        total += duration
    if total > elapsed:
        raise ValueError("request times exceed capture duration")


def validate_slot(target: int, record: dict) -> None:
    started = record["started"]
    if (type(started) is not int or started < target
            or (started - target > 5000) != (record.get("error") == "missed_slot")):
        raise ValueError("inconsistent matched V2 slot start")
    validate_trace(record)
    if "sample" in record and (not isinstance(record["sample"], dict) or set(record["sample"]) != set(STAGES)):
        raise ValueError("incomplete matched V2 response set")


def capture_slot(target: int, symbol: str) -> dict:
    """Record one already-due target. Scheduling and persistence belong to the runner."""
    started = now_ms()
    if started < target:
        raise ValueError("slot is not due")
    if started - target > 5000:
        return {"started": started, "error": "missed_slot", "trace": [], "elapsed_ns": None}
    client = _TimedClient()
    record: dict = {"started": started, "trace": client.trace}
    start = time.monotonic_ns()
    try:
        record["sample"] = collect(client, symbol)
    except REQUEST_ERRORS as error:
        record["error"] = type(error).__name__
    finally:
        record["elapsed_ns"] = time.monotonic_ns() - start
        client._close()
    validate_trace(record)
    return record


def _stats(values: list[int]) -> dict:
    return {"count": len(values), "median_ns": statistics.median(values) if values else None,
            "max_ns": max(values, default=None)}


def timing_summary(records: list[dict]) -> dict:
    stages = {}
    for stage in STAGES:
        calls = [entry for record in records for entry in record["trace"] if entry["stage"] == stage]
        stages[stage] = {
            "attempted": len(calls),
            "successful": _stats([entry["elapsed_ns"] for entry in calls if "error" not in entry]),
            "failed": _stats([entry["elapsed_ns"] for entry in calls if "error" in entry]),
            "errors": dict(Counter(entry["error"] for entry in calls if "error" in entry)),
        }
    return {"stages": stages, "missed_slots": sum(not record["trace"] for record in records),
            "complete": _stats([record["elapsed_ns"] for record in records if "sample" in record]),
            "interrupted": _stats([record["elapsed_ns"] for record in records
                                   if record["trace"] and "error" in record])}


def analyze(directory: Path, spec: dict) -> dict:
    records = []
    for target in schedule(spec):
        record = json.loads((directory / f"slot-{target}.json").read_bytes())
        validate_slot(target, record)
        records.append(record)
    report = matched.analyze(directory, matched.specification(spec["launch"]))
    return {**report, "timing": timing_summary(records)}


def capture(directory: Path) -> None:
    spec = specification(now_ms())
    with experiment(directory, spec):
        client = _Client(retries=0)
        try:
            metadata = client.post({"type": "spotMeta"})
        finally:
            client._close()
        write(directory / "metadata.json", metadata)
        symbol = spot_symbol(metadata)
        for target in schedule(spec):
            while (remaining := target - now_ms()) > 0:
                time.sleep(min(remaining / 1000, 30))
            record = capture_slot(target, symbol)
            validate_slot(target, record)
            write(directory / f"slot-{target}.json", record)
        write(directory / "matched.json", analyze(directory, spec))


def progress(directory: Path) -> dict:
    spec = json.loads((directory / "specification.json").read_bytes())
    targets = schedule(spec)
    if (directory / "status.json").exists():
        from research.matched_v2_audit import check_matched_v2

        verify(directory)
        return check_matched_v2(directory, spec)
    if (directory / "failed.json").exists():
        return {"status": "failed", "error": json.loads((directory / "failed.json").read_bytes())["error"]}
    pending = [target for target in targets if not (directory / f"slot-{target}.json").is_file()]
    return {"status": "incomplete", "recorded_unverified": len(targets) - len(pending),
            "scheduled": len(targets), "next_missing_utc": datetime.fromtimestamp(
                pending[0] / 1000, timezone.utc).isoformat() if pending else None}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--status", type=Path, help="inspect a V2 archive offline")
    mode.add_argument("--out-dir", type=Path, help="fresh V2 directory for authorized collection")
    parser.add_argument("--allow-live", action="store_true", help="enable public network requests for --out-dir")
    args = parser.parse_args()
    if args.allow_live != (args.out_dir is not None):
        parser.error("--allow-live and --out-dir must be used together")
    if args.status is not None:
        print(json.dumps(progress(args.status), indent=2))
    else:
        capture(args.out_dir)
