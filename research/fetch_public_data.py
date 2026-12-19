"""Fetch a reproducible snapshot of real Hyperliquid public historical data.

Use python -m research.fetch_public_data to publish an immutable snapshot.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import math
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from inverse_fragility.json_utils import reject_duplicate_keys, reject_nonfinite_constant
from research.archive import STORE, canonical, digest

INFO_HOST = "api.hyperliquid.xyz"
INFO_PATH = "/info"
COINS = ("BTC", "ETH", "SOL")
DATA_DIR = Path(__file__).resolve().parent / "data"
FUNDING_PAGE = 500
DAY_MS = 86_400_000
HOUR_MS = 3_600_000
MAX_RESPONSE_BYTES = 10_485_760


class _TransientHTTPError(RuntimeError):
    pass


class _PermanentHTTPError(RuntimeError):
    pass


def _reject_nonfinite(value: str) -> Any:
    raise ValueError(f"non-finite JSON constant is not allowed: {value}")


class _Client:
    """Single reused TLS connection with reconnect and backoff on transient errors."""

    def __init__(self, retries: int = 6) -> None:
        self.retries = retries
        self.conn: Optional[http.client.HTTPSConnection] = None
        self.requests = 0

    def _connection(self) -> http.client.HTTPSConnection:
        if self.conn is None:
            self.conn = http.client.HTTPSConnection(INFO_HOST, timeout=20.0)
        return self.conn

    def _close(self) -> None:
        if self.conn is not None:
            try:
                self.conn.close()
            finally:
                self.conn = None

    def post(self, payload: Dict[str, Any]) -> Any:
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "inverse-fragility-research/1.0",
        }
        last_error: Optional[Exception] = None
        for attempt in range(self.retries + 1):
            try:
                conn = self._connection()
                conn.request("POST", INFO_PATH, body=body, headers=headers)
                response = conn.getresponse()
                raw = response.read(MAX_RESPONSE_BYTES + 1)
                if len(raw) > MAX_RESPONSE_BYTES:
                    raise _PermanentHTTPError(
                        f"response exceeds {MAX_RESPONSE_BYTES} bytes"
                    )
                if response.status == 429 or 500 <= response.status < 600:
                    raise _TransientHTTPError(
                        f"HTTP {response.status}: {raw[:200]!r}"
                    )
                if response.status != 200:
                    raise _PermanentHTTPError(
                        f"HTTP {response.status}: {raw[:200]!r}"
                    )
                self.requests += 1
                return json.loads(
                    raw.decode("utf-8"), parse_constant=_reject_nonfinite
                )
            except _PermanentHTTPError:
                self._close()
                raise
            except (
                OSError,
                http.client.HTTPException,
                _TransientHTTPError,
                json.JSONDecodeError,
                ValueError,
            ) as exc:
                last_error = exc
                self._close()
                if attempt < self.retries:
                    time.sleep(min(10.0, 0.5 * 2**attempt))
                    continue
                raise
        raise RuntimeError(f"request failed: {last_error}")


_CLIENT = _Client()


def _post(payload: Dict[str, Any]) -> Any:
    return _CLIENT.post(payload)


def fetch_daily_candles(coin: str, days: int = 2001) -> List[Dict[str, Any]]:
    now_ms = int(time.time() * 1000)
    data = _post(
        {
            "type": "candleSnapshot",
            "req": {
                "coin": coin,
                "interval": "1d",
                "startTime": now_ms - days * DAY_MS,
                "endTime": now_ms,
            },
        }
    )
    if not isinstance(data, list):
        raise ValueError(f"candleSnapshot({coin}) returned a non-list")
    candles = [
        candle
        for candle in data
        if isinstance(candle, dict) and candle.get("i") == "1d" and int(candle["T"]) < now_ms
    ]
    candles.sort(key=lambda candle: int(candle["t"]))
    return candles


def fetch_funding(coin: str, start_ms: int, end_ms: int) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    cursor = start_ms
    while cursor < end_ms:
        page = _post(
            {"type": "fundingHistory", "coin": coin, "startTime": cursor, "endTime": end_ms}
        )
        if not isinstance(page, list):
            raise ValueError(f"fundingHistory({coin}) returned a non-list")
        if not page:
            break
        records.extend(page)
        last_time = max(int(item["time"]) for item in page)
        if len(page) < FUNDING_PAGE or last_time + 1 <= cursor:
            break
        cursor = last_time + 1
    records.sort(key=lambda item: int(item["time"]))
    deduped: List[Dict[str, Any]] = []
    seen: dict[int, dict[str, Any]] = {}
    for item in records:
        stamp = int(item["time"])
        if stamp in seen:
            if item != seen[stamp]:
                raise ValueError(f"{coin}: conflicting funding timestamp {stamp}")
            continue
        seen[stamp] = item
        deduped.append(item)
    return deduped


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path: Path, payload: Any) -> None:
    content = json.dumps(payload, separators=(",", ":"), allow_nan=False) + "\n"
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            temp_name = handle.name
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    finally:
        if temp_name is not None and os.path.exists(temp_name):
            os.unlink(temp_name)


def _iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000.0, timezone.utc).isoformat()


def validate_candles(coin: str, candles: List[Dict[str, Any]]) -> Dict[str, Any]:
    if len(candles) < 100:
        raise ValueError(f"{coin}: fewer than 100 daily candles")
    previous = 0
    gaps = 0
    for candle in candles:
        open_ms = int(candle["t"])
        close_ms = int(candle["T"])
        if candle.get("s") != coin or candle.get("i") != "1d":
            raise ValueError(f"{coin}: wrong candle asset or interval")
        if open_ms % DAY_MS or close_ms != open_ms + DAY_MS - 1:
            raise ValueError(f"{coin}: invalid UTC candle duration")
        if previous and open_ms - previous != DAY_MS:
            raise ValueError(f"{coin}: missing or duplicate UTC day")
        if open_ms <= previous:
            raise ValueError(f"{coin}: candle timestamps are not strictly increasing")
        if close_ms <= open_ms:
            raise ValueError(f"{coin}: candle close time precedes open time")
        for field in ("o", "c", "h", "l"):
            value = float(candle[field])
            if not math.isfinite(value) or value <= 0.0:
                raise ValueError(f"{coin}: non-positive or non-finite {field}")
        if float(candle["h"]) < float(candle["l"]):
            raise ValueError(f"{coin}: candle high below low")
        if not float(candle["l"]) <= min(float(candle["o"]), float(candle["c"])) <= max(float(candle["o"]), float(candle["c"])) <= float(candle["h"]):
            raise ValueError(f"{coin}: candle open or close outside high/low range")
        volume = float(candle.get("v", 0.0))
        if not math.isfinite(volume) or volume < 0.0:
            raise ValueError(f"{coin}: invalid candle volume")
        previous = open_ms
    zero_volume = sum(1 for candle in candles if float(candle.get("v", 0.0)) <= 0.0)
    return {
        "records": len(candles),
        "first": _iso(int(candles[0]["t"])),
        "last": _iso(int(candles[-1]["t"])),
        "gaps": gaps,
        "zero_volume_days": zero_volume,
        "zero_volume_note": (
            "zero-volume daily candles are pre-Hyperliquid external backfill; "
            "kept for the trend price series, excluded from the carry funding window"
        ),
    }


def validate_funding(coin: str, records: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not records:
        raise ValueError(f"{coin}: no funding records")
    previous = 0
    hours_by_day: Dict[str, set[int]] = {}
    for item in records:
        stamp = int(item["time"])
        if item.get("coin", coin) != coin:
            raise ValueError(f"{coin}: wrong funding asset")
        if stamp <= previous:
            raise ValueError(f"{coin}: funding timestamps are not strictly increasing")
        rate = float(item["fundingRate"])
        if not math.isfinite(rate):
            raise ValueError(f"{coin}: non-finite funding rate")
        if abs(rate) > 0.05:
            raise ValueError(f"{coin}: implausible hourly funding rate {rate}")
        day = _iso(stamp)[:10]
        hour = (stamp % DAY_MS) // HOUR_MS
        hours = hours_by_day.setdefault(day, set())
        if hour in hours:
            raise ValueError(f"{coin}: multiple funding records in UTC hour {day} {hour:02d}")
        hours.add(hour)
        previous = stamp
    complete_days = sum(1 for hours in hours_by_day.values() if len(hours) == 24)
    return {
        "records": len(records),
        "first": _iso(int(records[0]["time"])),
        "last": _iso(int(records[-1]["time"])),
        "days": len(hours_by_day),
        "complete_24h_days": complete_days,
        "partial_days": len(hours_by_day) - complete_days,
    }


def _stage(directory: Path) -> Dict[str, Any]:
    fetched_at = datetime.now(timezone.utc).isoformat()
    datasets: Dict[str, Any] = {}
    integrity: Dict[str, Any] = {}

    funding_start = int(time.time() * 1000) - 2001 * DAY_MS
    funding_end = int(time.time() * 1000)
    for coin in COINS:
        candles = fetch_daily_candles(coin)
        integrity[f"candles_{coin}"] = validate_candles(coin, candles)
        path = directory / f"candles_{coin}_1d.json"
        _write_json(path, candles)
        datasets[path.name] = {
            "kind": "daily_candles",
            "coin": coin,
            "interval": "1d",
            "sha256": _sha256(path),
        }
        print(f"[candles] {coin}: {len(candles)} bars", flush=True)

        funding = fetch_funding(coin, funding_start, funding_end)
        integrity[f"funding_{coin}"] = validate_funding(coin, funding)
        path = directory / f"funding_{coin}.json"
        _write_json(path, funding)
        datasets[path.name] = {
            "kind": "funding_history",
            "coin": coin,
            "sha256": _sha256(path),
        }
        print(f"[funding] {coin}: {len(funding)} records", flush=True)

    common_start = max(integrity[f"funding_{c}"]["first"] for c in COINS)
    common_end = min(integrity[f"funding_{c}"]["last"] for c in COINS)
    manifest = {
        "fetched_at_utc": fetched_at,
        "endpoint": f"https://{INFO_HOST}{INFO_PATH}",
        "access": "public read-only; no keys, no orders",
        "coins": list(COINS),
        "datasets": datasets,
        "integrity": integrity,
        "funding_window": {
            "requested_start": _iso(funding_start),
            "requested_end": _iso(funding_end),
            "common_start": common_start,
            "common_end": common_end,
            "common_days": round(
                (
                    datetime.fromisoformat(common_end) - datetime.fromisoformat(common_start)
                ).total_seconds()
                / 86400.0,
                2,
            ),
        },
    }
    manifest["dataset_id"] = identity(datasets)
    _write_json(directory / "manifest.json", manifest)
    return manifest


def identity(datasets: dict[str, Any]) -> str:
    return digest(canonical({name: meta["sha256"] for name, meta in datasets.items()}))


def fetch_snapshot(store: Path | None = None) -> Dict[str, Any]:
    root = STORE / "datasets" if store is None else store
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".incoming-", dir=root) as temporary:
        staging = Path(temporary) / "snapshot"
        staging.mkdir()
        manifest = _stage(staging)
        read_snapshot(staging)
        destination = root / manifest["dataset_id"]
        if destination.exists():
            raise FileExistsError(destination)
        staging.rename(destination)
    return manifest


def _decode(payload: bytes) -> Any:
    return json.loads(payload, object_pairs_hook=reject_duplicate_keys, parse_constant=reject_nonfinite_constant)


def read_snapshot(directory: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    manifest = _decode((directory / "manifest.json").read_bytes())
    expected = {name for coin in COINS for name in (f"candles_{coin}_1d.json", f"funding_{coin}.json")}
    if not isinstance(manifest.get("datasets"), dict) or set(manifest["datasets"]) != expected:
        raise ValueError("manifest must list all expected candle and funding datasets")
    dataset_id = identity(manifest["datasets"])
    if manifest.get("dataset_id", dataset_id) != dataset_id:
        raise ValueError("snapshot identity mismatch")
    if len(directory.name) == 64 and directory.name != dataset_id:
        raise ValueError("snapshot directory mismatch")
    manifest["dataset_id"] = dataset_id
    tables = {}
    for name, meta in manifest["datasets"].items():
        payload = (directory / name).read_bytes()
        if digest(payload) != meta["sha256"]:
            raise ValueError(f"dataset hash mismatch: {name}")
        tables[name] = _decode(payload)
    for coin in COINS:
        validate_candles(coin, tables[f"candles_{coin}_1d.json"])
        funding = tables[f"funding_{coin}.json"]
        if any(item.get("coin") != coin for item in funding):
            raise ValueError(f"{coin}: missing or mismatched funding identity")
        validate_funding(coin, funding)
    return manifest, tables


def verify_snapshot(data_dir: Optional[Path] = None) -> Dict[str, Any]:
    return read_snapshot(DATA_DIR if data_dir is None else data_dir)[0]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", type=Path, metavar="SNAPSHOT")
    parser.add_argument("--store", type=Path, default=STORE / "datasets")
    args = parser.parse_args()
    if args.verify:
        print(verify_snapshot(args.verify)["dataset_id"])
    else:
        print(args.store / fetch_snapshot(args.store)["dataset_id"])


if __name__ == "__main__":
    main()
