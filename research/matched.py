"""Prospective matched funding and non-settlement windows."""

import argparse
import json
import statistics
from datetime import datetime, timezone
from pathlib import Path

from research.archive import digest, experiment, verify, write
from research.boundaries import attempt, evaluate, now_ms
from research.boundary_depth import FEE_BPS, round_trip
from research.fetch_public_data import _Client
from research.matched_audit import reconcile
from research.observe import HOUR, spot_symbol

STUDY = "matched_timing_v1"
PROTOCOL = "b9a2ba4639169ce00b60235f5121bc28b8f54db2b6bca4485864222b85dd671a"
MINUTE = 60000
DURATIONS = (1, 10, 30)
QUANTITY = 0.01


def specification(launch: int) -> dict:
    if type(launch) is not int or launch <= 0:
        raise ValueError("invalid launch timestamp")
    if digest(Path(__file__).with_name("MATCHED_PROTOCOL.md").read_bytes()) != PROTOCOL or FEE_BPS != 5:
        raise ValueError("protocol or fee assumption changed")
    return {"study": STUDY, "protocol_sha256": PROTOCOL, "launch": launch,
            "first_hour": ((launch + 16 * MINUTE) // HOUR + 1) * HOUR, "hours": 6,
            "minutes": list(DURATIONS), "quantity": QUANTITY, "fee_bps": FEE_BPS}


def endpoints(hour: int, duration: int) -> list[int]:
    half = duration * MINUTE // 2
    return [center + offset for center in (hour, hour + HOUR // 2) for offset in (-half, half)]


def schedule(spec: dict) -> list[int]:
    if spec != specification(spec["launch"]):
        raise ValueError("matched specification mismatch")
    return sorted({target for index in range(spec["hours"]) for duration in DURATIONS
                   for target in endpoints(spec["first_hour"] + index * HOUR, duration)})


def compare(hour: int, duration: int, records: dict[int, dict], symbol: str, *, include_context: bool = True) -> dict:
    targets = endpoints(hour, duration)
    attempts = [evaluate(records[target], symbol, hour, target - hour, include_context=include_context)
                for target in targets]
    row: dict = {"hour": hour, "minutes": duration, "targets": targets, "delta_bps": None,
                 "reasons": [result["reason"] for result in attempts]}
    if any(reason != "accepted" for reason in row["reasons"]):
        return {**row, "excluded": "invalid_endpoint"}
    entry, exit_row, control_entry, control_exit = [result["observation"] for result in attempts]
    payments = {(obs["settlement_time"], obs["settled_rate"]) for obs in (exit_row, control_entry, control_exit)}
    if len(payments) != 1:
        return {**row, "excluded": "inconsistent_settlement"}
    stamp, rate = payments.pop()
    row.update(settlement_time=stamp, settled_rate=rate)
    center = hour + HOUR // 2
    for leg in ("spot", "perp"):
        if not (entry[leg]["time"] < stamp < exit_row[leg]["time"]
                and stamp < control_entry[leg]["time"] < center < control_exit[leg]["time"]):
            return {**row, "excluded": "wrong_event_timing"}
    samples = [records[target]["sample"] for target in targets]
    event = round_trip(samples[0], samples[1], QUANTITY)
    control = round_trip(samples[2], samples[3], QUANTITY)
    row.update(event=event, control=control)
    if event["insufficient_depth"] or control["insufficient_depth"]:
        return {**row, "excluded": "insufficient_depth"}
    row["delta_bps"] = event["net_before_funding_bps"] - control["net_before_funding_bps"]
    return row


def analyze(directory: Path, spec: dict) -> dict:
    targets = schedule(spec)
    symbol = spot_symbol(json.loads((directory / "metadata.json").read_bytes()))
    records = {target: json.loads((directory / f"slot-{target}.json").read_bytes()) for target in targets}
    return comparisons(spec, records, symbol, include_context=True)


def comparisons(spec: dict, records: dict[int, dict], symbol: str, *, include_context: bool) -> dict:
    rows = [compare(spec["first_hour"] + index * HOUR, duration, records, symbol, include_context=include_context)
            for index in range(spec["hours"]) for duration in DURATIONS]
    summary = duration_summary(rows)
    return {"slots": len(records), "scheduled_hours": spec["hours"], "by_minutes": summary,
            "feasible": summary["10"]["pairs"] >= 5, "rows": rows}


def duration_summary(rows: list[dict]) -> dict:
    summary: dict[str, dict] = {}
    for duration in DURATIONS:
        values = [row["delta_bps"] for row in rows if row["minutes"] == duration and row["delta_bps"] is not None]
        summary[str(duration)] = {"pairs": len(values), "mean_delta_bps": statistics.fmean(values) if values else None}
    return summary


def check_matched(directory: Path, spec: dict) -> dict:
    report = analyze(directory, spec)
    if report != json.loads((directory / "matched.json").read_bytes()):
        raise ValueError("matched report mismatch")
    reconcile(directory, spec, report)
    return {"status": "verified matched windows", **{key: value for key, value in report.items() if key != "rows"}}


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
            write(directory / f"slot-{target}.json", attempt(target, symbol))
        write(directory / "matched.json", analyze(directory, spec))


def progress(directory: Path) -> dict:
    spec = json.loads((directory / "specification.json").read_bytes())
    if (directory / "status.json").exists():
        verify(directory)
        return check_matched(directory, spec)
    if (directory / "failed.json").exists():
        return json.loads((directory / "failed.json").read_bytes())
    targets = schedule(spec)
    pending = [target for target in targets if not (directory / f"slot-{target}.json").is_file()]
    return {"status": "incomplete", "recorded_unverified": len(targets) - len(pending),
            "scheduled": len(targets), "next_missing_utc": datetime.fromtimestamp(
                pending[0] / 1000, timezone.utc).isoformat() if pending else None}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out-dir", type=Path)
    mode.add_argument("--status", type=Path)
    args = parser.parse_args()
    if args.status is not None:
        print(json.dumps(progress(args.status), indent=2))
    else:
        capture(args.out_dir)
