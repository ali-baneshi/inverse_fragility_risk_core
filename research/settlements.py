"""Measure minute-bar coverage around completed BTC funding events."""

import argparse
import json
import time
from collections import Counter
from pathlib import Path

from research.archive import experiment, write
from research.fetch_public_data import _Client
from research.observe import HOUR, number, spot_symbol

STUDY = "settlement_coverage_v1"
MINUTE = 60000


def index_bars(rows: list, symbol: str) -> dict[int, float | None]:
    result = {}
    for bar in rows:
        stamp = bar["t"]
        if (type(stamp) is not int or stamp % MINUTE or stamp in result
                or bar["T"] != stamp + MINUTE - 1 or bar["i"] != "1m" or bar["s"] != symbol):
            raise ValueError("invalid or duplicate minute")
        trades, volume = bar["n"], number(bar["v"])
        if type(trades) is not int or trades < 0 or volume < 0 or bool(trades) != bool(volume):
            raise ValueError("invalid trade activity")
        result[stamp] = number(bar["c"], True) if trades else None
    return result


def coverage(spec: dict, data: dict) -> dict:
    first, count = spec["first_hour"], spec["hours"]
    if type(first) is not int or first % HOUR or type(count) is not int or not 1 <= count <= 72:
        raise ValueError("invalid settlement window")
    symbol = spot_symbol(data["metadata"])
    spot = index_bars(data["spot"], symbol)
    perp = index_bars(data["perp"], "BTC")
    events = {}
    for payment in data["funding"]:
        stamp = payment["time"]
        if type(stamp) is not int or payment["coin"] != "BTC" or not first <= stamp < first + count * HOUR:
            raise ValueError("invalid funding event")
        hour = stamp - stamp % HOUR
        if hour in events:
            raise ValueError("multiple settlements in one hour")
        events[hour] = (stamp, number(payment["fundingRate"]))
    failures: Counter[str] = Counter()
    rows = []
    accepted = 0
    for hour in range(first, first + count * HOUR, HOUR):
        stamp, rate = events.get(hour, (None, None))
        reasons = []
        basis = {}
        if stamp is None:
            reasons.append("missing_settlement")
        elif stamp >= hour + MINUTE:
            reasons.append("late_settlement")
        else:
            for label, minute in (("before", hour - MINUTE), ("after", hour + MINUTE)):
                for leg, prices in (("spot", spot), ("perp", perp)):
                    if minute not in prices:
                        reasons.append(f"{label}_{leg}_missing")
                    elif prices[minute] is None:
                        reasons.append(f"{label}_{leg}_inactive")
                cash, future = spot.get(minute), perp.get(minute)
                if cash is not None and future is not None:
                    basis[label] = 10000 * (future / cash - 1)
        failures.update(reasons)
        accepted += int(not reasons)
        rows.append({"hour": hour, "event": stamp, "rate": rate, "basis_bps": basis, "reasons": reasons})
    return {"expected": count, "settlements": len(events), "accepted": accepted, "rejected": count - accepted,
            "failures": dict(failures), "rows": rows}


def check_settlements(directory: Path, spec: dict) -> dict:
    report = coverage(spec, json.loads((directory / "responses.json").read_bytes()))
    if report != json.loads((directory / "coverage.json").read_bytes()):
        raise ValueError("settlement coverage mismatch")
    return {"status": "verified coverage", **{key: value for key, value in report.items() if key != "rows"}}


def capture(directory: Path, hours: int) -> None:
    if not 1 <= hours <= 72:
        raise ValueError("expected 1–72 hours")
    latest = ((time.time_ns() // 1000000 - 2 * MINUTE) // HOUR) * HOUR
    first = latest - (hours - 1) * HOUR
    spec = {"study": STUDY, "first_hour": first, "hours": hours}
    client = _Client(retries=1)

    def candles(symbol: str) -> list:
        return client.post({"type": "candleSnapshot", "req": {
            "coin": symbol, "interval": "1m", "startTime": first - MINUTE, "endTime": latest + 2 * MINUTE - 1}})

    with experiment(directory, spec):
        try:
            metadata = client.post({"type": "spotMeta"})
            data = {"metadata": metadata, "spot": candles(spot_symbol(metadata)), "perp": candles("BTC"),
                    "funding": client.post({"type": "fundingHistory", "coin": "BTC",
                                            "startTime": first, "endTime": latest + 2 * MINUTE - 1})}
            write(directory / "responses.json", data)
            write(directory / "coverage.json", coverage(spec, data))
        finally:
            client._close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--hours", type=int, default=24)
    args = parser.parse_args()
    capture(args.out_dir, args.hours)
