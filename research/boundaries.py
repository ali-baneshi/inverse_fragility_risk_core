"""Observe both sides of scheduled hourly funding boundaries, without retries."""

import argparse
import http.client
import json
import time
from collections import Counter
from pathlib import Path

from research.archive import experiment, write
from research.fetch_public_data import _Client
from research.observe import HOUR, collect, spot_symbol, summarize

STUDY = "live_boundaries_v1"
OFFSETS = (-30000, 30000)


def now_ms() -> int:
    return time.time_ns() // 1000000


def attempt(target: int, symbol: str) -> dict:
    while (remaining := target - now_ms()) > 0:
        time.sleep(min(remaining / 1000, 30))
    started = now_ms()
    if started - target > 5000:
        return {"started": started, "error": "missed_slot"}
    client = _Client(retries=0)
    try:
        return {"started": started, "sample": collect(client, symbol)}
    except (OSError, http.client.HTTPException, RuntimeError, ValueError) as error:
        return {"started": started, "error": type(error).__name__}
    finally:
        client._close()


def evaluate(record: dict, symbol: str, hour: int, offset: int) -> dict:
    target = hour + offset
    started = record["started"]
    if not target <= started <= target + 5000:
        return {"reason": "missed_slot"}
    if "error" in record:
        return {"reason": "request_failed", "error": record["error"]}
    try:
        sample = record["sample"]
        row = summarize(sample, symbol)
        if not started <= sample["spot"]["sent"] <= target + 5000:
            return {"reason": "missed_slot"}
        if any((row[leg]["time"] < hour) != (offset < 0) for leg in ("spot", "perp")):
            return {"reason": "wrong_side"}
        expected = hour - HOUR if offset < 0 else hour
        if row["settlement_time"] // HOUR != expected // HOUR:
            return {"reason": "settlement_not_visible"}
        return {"reason": "accepted", "observation": row}
    except (ValueError, TypeError, KeyError, IndexError, OverflowError) as error:
        return {"reason": "invalid_sample", "detail": str(error)}


def coverage(directory: Path, spec: dict) -> dict:
    first, hours = spec["first_hour"], spec["hours"]
    if first % HOUR or not 1 <= hours <= 24 or spec["offsets"] != list(OFFSETS):
        raise ValueError("invalid schedule")
    symbol = spot_symbol(json.loads((directory / "metadata.json").read_bytes()))
    pairs = []
    reasons: Counter[str] = Counter()
    for index in range(hours):
        hour = first + index * HOUR
        rows = []
        for offset in OFFSETS:
            record = json.loads((directory / f"{hour}_{offset}.json").read_bytes())
            row = evaluate(record, symbol, hour, offset)
            reasons[row["reason"]] += 1
            rows.append(row)
        pairs.append({"hour": hour, "complete": all(row["reason"] == "accepted" for row in rows),
                      "before": rows[0], "after": rows[1]})
    return {"scheduled": hours, "paired": sum(pair["complete"] for pair in pairs),
            "attempts": dict(reasons), "boundaries": pairs}


def check_boundaries(directory: Path, spec: dict) -> dict:
    report = coverage(directory, spec)
    if report != json.loads((directory / "coverage.json").read_bytes()):
        raise ValueError("live coverage mismatch")
    return {"status": "verified boundary records", **{key: value for key, value in report.items()
                                                       if key != "boundaries"}}


def capture(directory: Path, hours: int) -> None:
    if not 1 <= hours <= 24:
        raise ValueError("expected 1–24 hourly boundaries")
    first = ((now_ms() + 60000) // HOUR + 1) * HOUR
    spec = {"study": STUDY, "first_hour": first, "hours": hours, "offsets": list(OFFSETS)}
    with experiment(directory, spec):
        client = _Client(retries=0)
        try:
            metadata = client.post({"type": "spotMeta"})
        finally:
            client._close()
        write(directory / "metadata.json", metadata)
        symbol = spot_symbol(metadata)
        for index in range(hours):
            hour = first + index * HOUR
            for offset in OFFSETS:
                write(directory / f"{hour}_{offset}.json", attempt(hour + offset, symbol))
        write(directory / "coverage.json", coverage(directory, spec))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--hours", type=int, default=2)
    args = parser.parse_args()
    capture(args.out_dir, args.hours)
