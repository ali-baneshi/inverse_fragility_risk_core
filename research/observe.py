"""Bounded read-only observations of UBTC/USDC spot and BTC perpetual markets."""

import argparse
import json
import math
import time
from pathlib import Path

from research.archive import experiment, write
from research.fetch_public_data import _Client

STUDY = "btc_observations_v1"
HOUR = 3600000


def number(value: object, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError("invalid market number")
    result = float(value)
    if not math.isfinite(result) or positive and result <= 0:
        raise ValueError("invalid market number")
    return result


def spot_symbol(metadata: dict) -> str:
    def token(name: str) -> int:
        index, = [row["index"] for row in metadata["tokens"] if row["name"] == name]
        return index

    pair = [token("UBTC"), token("USDC")]
    market, = [row for row in metadata["universe"] if row["tokens"] == pair]
    if market["name"] != f"@{market['index']}":
        raise ValueError("unexpected spot market")
    return market["name"]


def book(record: dict, coin: str) -> dict:
    payload = record["response"]
    stamp = payload["time"]
    if payload["coin"] != coin or type(stamp) is not int or not 0 <= record["received"] - stamp <= 5000:
        raise ValueError("stale, future or mismatched book")
    bids, asks = payload["levels"]
    if not bids or not asks:
        raise ValueError("empty book")
    for side, direction in ((bids, -1), (asks, 1)):
        prices = [number(level["px"], True) for level in side]
        for level in side:
            number(level["sz"], True)
        if any((right - left) * direction <= 0 for left, right in zip(prices, prices[1:])):
            raise ValueError("unordered book")
    bid, ask = float(bids[0]["px"]), float(asks[0]["px"])
    if bid >= ask:
        raise ValueError("crossed book")
    return {"time": stamp, "bid": bid, "ask": ask}


def summarize(sample: dict, symbol: str, *, include_context: bool = True) -> dict:
    spot, perp, funding = (sample[key] for key in ("spot", "perp", "funding"))
    records = (spot, perp, sample["context"], funding) if include_context else (spot, perp, funding)
    times = [record[key] for record in records for key in ("sent", "received")]
    if (any(type(stamp) is not int or stamp <= 0 for stamp in times)
            or times != sorted(times) or times[-1] - times[0] > 10000):
        raise ValueError("invalid capture interval")
    cash, future = book(spot, symbol), book(perp, "BTC")
    skew = abs(cash["time"] - future["time"])
    if skew > 2000:
        raise ValueError("book timestamps too far apart")
    if include_context:
        context = sample["context"]
        meta, contexts = context["response"]
        market, = [row for asset, row in zip(meta["universe"], contexts, strict=True) if asset["name"] == "BTC"]
    history = funding["response"]
    previous = 0
    for row in history:
        stamp = row["time"]
        if (row["coin"] != "BTC" or type(stamp) is not int or stamp <= previous
                or not 0 <= funding["sent"] - stamp <= 2 * HOUR):
            raise ValueError("invalid funding history")
        number(row["fundingRate"])
        previous = stamp
    if not history or funding["sent"] - previous > HOUR + 60000:
        raise ValueError("missing recent settlement")
    result = {"spot": cash, "perp": future, "skew_ms": skew,
              "entry_basis_bps": 10000 * (future["bid"] / cash["ask"] - 1),
              "exit_basis_bps": 10000 * (future["ask"] / cash["bid"] - 1),
              "settlement_time": previous, "settled_rate": number(history[-1]["fundingRate"])}
    if include_context:
        result.update(mark=number(market["markPx"], True), mark_sent=context["sent"],
                      mark_received=context["received"], indicative_rate=number(market["funding"]))
    return result


def check_observations(directory: Path, spec: dict) -> dict:
    symbol = spot_symbol(json.loads((directory / "spot_meta.json").read_bytes()))
    rows: list[dict] = []
    for index in range(spec["count"]):
        sample = json.loads((directory / f"sample-{index:05d}.json").read_bytes())
        row = summarize(sample, symbol)
        if rows and any(row[key]["time"] <= rows[-1][key]["time"] for key in ("spot", "perp")):
            raise ValueError("repeated or regressing book timestamp")
        rows.append(row)
    if not rows or rows != json.loads((directory / "observations.json").read_bytes()):
        raise ValueError("observation summary mismatch")
    return {"status": "verified observations", "count": len(rows), "spot": symbol,
            "max_skew_ms": max(row["skew_ms"] for row in rows)}


def collect(client: _Client, symbol: str, *, include_context: bool = True) -> dict:
    def request(query: dict) -> dict:
        sent = time.time_ns() // 1000000
        if query["type"] == "fundingHistory":
            query.update(startTime=sent - 2 * HOUR, endTime=sent)
        response = client.post(query)
        return {"sent": sent, "received": time.time_ns() // 1000000, "response": response}

    sample = {"spot": request({"type": "l2Book", "coin": symbol}),
              "perp": request({"type": "l2Book", "coin": "BTC"})}
    if include_context:
        sample["context"] = request({"type": "metaAndAssetCtxs"})
    sample["funding"] = request({"type": "fundingHistory", "coin": "BTC"})
    return sample


def capture(directory: Path, count: int, interval: float) -> None:
    if not 1 <= count <= 1000 or not 1 <= interval <= 3600:
        raise ValueError("expected 1–1000 observations and 1–3600 seconds between samples")
    spec = {"study": STUDY, "count": count, "interval": interval}
    client = _Client(retries=0)

    with experiment(directory, spec):
        try:
            metadata = client.post({"type": "spotMeta"})
            write(directory / "spot_meta.json", metadata)
            symbol = spot_symbol(metadata)
            rows = []
            for index in range(count):
                if index:
                    time.sleep(interval)
                sample = collect(client, symbol)
                write(directory / f"sample-{index:05d}.json", sample)
                rows.append(summarize(sample, symbol))
            write(directory / "observations.json", rows)
            check_observations(directory, spec)
        finally:
            client._close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--count", type=int, default=1)
    parser.add_argument("--interval", type=float, default=5)
    args = parser.parse_args()
    capture(args.out_dir, args.count, args.interval)
