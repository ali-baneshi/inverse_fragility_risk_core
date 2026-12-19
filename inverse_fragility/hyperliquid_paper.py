"""Thin Hyperliquid public-data paper runner for the market-agnostic RiskCore.

The module is deliberately an adapter edge:
  - Hyperliquid request/response shapes stay here.
  - RiskCore receives only generic positions, intents, fills, returns, and stress multipliers.
  - No private keys, authenticated endpoints, or real order placement are used.
"""

from __future__ import annotations

import argparse
import http.client
import json
import math
import os
import signal
import sqlite3
import statistics
import tempfile
import threading
import time
import uuid
from collections import deque
from contextlib import closing
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, ROUND_DOWN, localcontext
from email.utils import parsedate_to_datetime
from itertools import chain
from pathlib import Path
from typing import Any, Callable, Deque, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

from inverse_fragility.forensics import analyze_audit_log, print_report
from inverse_fragility.file_ownership import acquire_file_ownership
from inverse_fragility.json_utils import json_safe as _json_safe
from inverse_fragility.json_utils import reject_duplicate_keys
from inverse_fragility.json_utils import reject_nonfinite_constant as _reject_nonfinite_json
from inverse_fragility.market_stress import CryptoMarketTelemetry, compute_crypto_stress_mult
from inverse_fragility.risk_core import Position, RiskCore
from inverse_fragility.recovery import evidence
from inverse_fragility.sidecar import LocalMonotonicClock, SidecarEngine


INFO_URL = "https://api.hyperliquid.xyz/info"
_INFO_PARTS = urlsplit(INFO_URL)
_PAPER_SESSION_INIT_LOCK = threading.Lock()


def _local_iso(ts: float) -> str:
    return datetime.fromtimestamp(ts).astimezone().isoformat()


def _utc_iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def _temporary_database(*, allow_cross_thread_close: bool = False) -> sqlite3.Connection:
    connection = sqlite3.connect("", check_same_thread=not allow_cross_thread_close)
    connection.execute("PRAGMA cache_size = -256")
    connection.execute("PRAGMA temp_store = FILE")
    return connection


class _DiskSequence(Sequence[Any]):
    def __init__(self) -> None:
        self._database = _temporary_database(allow_cross_thread_close=True)
        self._database.execute("CREATE TABLE records (payload TEXT NOT NULL)")
        self._count = 0

    def append(self, value: Any) -> None:
        payload = json.dumps(_json_safe(value), allow_nan=False)
        self._database.execute("INSERT INTO records VALUES (?)", (payload,))
        self._count += 1

    def __len__(self) -> int:
        return self._count

    def __getitem__(self, index: int) -> Any:
        if index < 0:
            index += self._count
        if index < 0 or index >= self._count:
            raise IndexError(index)
        row = self._database.execute("SELECT payload FROM records WHERE rowid = ?", (index + 1,)).fetchone()
        return json.loads(row[0])

    def __iter__(self) -> Iterator[Any]:
        for row in self._database.execute("SELECT payload FROM records ORDER BY rowid"):
            yield json.loads(row[0])

    def __reversed__(self) -> Iterator[Any]:
        for row in self._database.execute("SELECT payload FROM records ORDER BY rowid DESC"):
            yield json.loads(row[0])

    def __eq__(self, other: object) -> bool:
        if isinstance(other, (list, tuple)):
            return len(self) == len(other) and all(left == right for left, right in zip(self, other))
        return super().__eq__(other)

    def close(self) -> None:
        self._database.close()

    def __del__(self) -> None:
        database = getattr(self, "_database", None)
        if database is not None:
            database.close()


def _stats(values: Iterable[float]) -> Dict[str, Any]:
    def finite_values() -> Iterator[Tuple[float]]:
        for value in values:
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                try:
                    number = float(value)
                except OverflowError:
                    continue
                if math.isfinite(number):
                    yield (number,)

    with closing(_temporary_database()) as database:
        database.execute("CREATE TABLE samples (value REAL NOT NULL)")
        database.executemany("INSERT INTO samples VALUES (?)", finite_values())
        count = database.execute("SELECT COUNT(*) FROM samples").fetchone()[0]
        if not count:
            return {"n": 0}
        database.execute("CREATE INDEX sample_order ON samples(value)")

        def at(index: int) -> float:
            return database.execute("SELECT value FROM samples ORDER BY value LIMIT 1 OFFSET ?", (index,)).fetchone()[0]

        midpoint = (count - 1) / 2.0
        percentile = 0.95 * (count - 1)

        def interpolate(position: float) -> float:
            lower, upper = math.floor(position), math.ceil(position)
            low_value, high_value = at(lower), at(upper)
            fraction = position - lower
            if low_value < 0.0 < high_value:
                return (1.0 - fraction) * low_value + fraction * high_value
            return low_value + fraction * (high_value - low_value)

        mean = statistics.fmean(row[0] for row in database.execute("SELECT value FROM samples"))
        return {"n": count, "min": round(at(0), 6), "median": round(interpolate(midpoint), 6),
                "p95": round(interpolate(percentile), 6), "max": round(at(count - 1), 6),
                "mean": round(mean, 6)}


def _last_mid(ticks: Sequence[Dict[str, Any]]) -> Optional[float]:
    for tick in reversed(ticks):
        mid = tick.get("mid")
        if (
            isinstance(mid, (int, float))
            and not isinstance(mid, bool)
            and math.isfinite(float(mid))
        ):
            return float(mid)
    return None


def _max_drawdown(equity_curve: Sequence[float]) -> float:
    peak = 0.0
    worst = 0.0
    for equity in equity_curve:
        peak = max(peak, equity)
        if peak > 0.0:
            worst = max(worst, (peak - equity) / peak)
    return worst


@dataclass(frozen=True)
class BookSnapshot:
    coin: str
    exchange_time_ms: int
    received_at: float
    bid: float
    ask: float
    mid: float
    spread_bps: float
    bids: Tuple[Tuple[float, float], ...]
    asks: Tuple[Tuple[float, float], ...]
    latency_ms: float


@dataclass(frozen=True)
class MarketContext:
    coin: str
    received_at: float
    mark_px: float
    mid_px: float
    funding_hourly: float
    abs_funding_annual: float
    open_interest: float
    day_notional_volume: float
    oi_to_volume: float
    stress_mult: float
    latency_ms: float
    size_decimals: int


@dataclass(frozen=True)
class PaperFill:
    side: str
    price: float
    qty: float
    notional: float
    filled: bool
    partial: bool
    levels_consumed: int
    _exact_qty: Optional[Decimal] = field(default=None, repr=False, compare=False)


@dataclass
class PaperPosition:
    side: str
    qty: float
    initial_qty: float
    entry_price: float
    initial_notional: float
    initial_fee: float
    entry_mid: float
    entry_ts: float
    entry_slippage_bps: float
    size_decimals: int
    exit_qty: float = 0.0
    exit_notional: float = 0.0
    exit_fee: float = 0.0
    gross_pnl: float = 0.0
    exit_slippage_bps_sum: float = 0.0
    exit_slippage_qty_weighted_sum: float = 0.0
    exit_fills: int = 0
    entry_levels_consumed: int = 0
    entry_partial: bool = False
    funding_cashflow: float = 0.0
    exit_levels_consumed: int = 0
    exit_fills_detail: List[Dict[str, Any]] = field(default_factory=list)


class HyperliquidPublicClient:
    """Public read-only Hyperliquid ``info`` client with connection reuse.

    ``http.client`` keeps the TLS connection alive between polls.  Transient
    network failures, HTTP 429, and HTTP 5xx responses are retried with
    exponential backoff.  The client never signs a request and never touches
    an order endpoint.
    """

    def __init__(
        self,
        timeout_sec: float = 10.0,
        *,
        max_retries: int = 3,
        base_backoff_sec: float = 0.5,
        max_backoff_sec: float = 8.0,
        host: str = _INFO_PARTS.hostname or "api.hyperliquid.xyz",
        port: Optional[int] = None,
        path: str = _INFO_PARTS.path or "/info",
        use_tls: bool = True,
        clock: Any = time.time,
        sleep: Any = time.sleep,
        max_response_bytes: int = 10_485_760,
    ) -> None:
        self.timeout_sec = timeout_sec
        self.max_retries = max_retries
        self.base_backoff_sec = base_backoff_sec
        self.max_backoff_sec = max_backoff_sec
        self.host = host
        self.port = port
        self.path = path
        self.use_tls = use_tls
        self.clock = clock
        self.sleep = sleep
        self.max_response_bytes = max_response_bytes
        self._conn: Optional[http.client.HTTPConnection] = None
        self.request_count = 0
        self.request_attempt_count = 0
        self.retry_count = 0
        self.reconnect_count = 0
        self.last_latency_ms = 0.0
        self.http_failure_counts = {"http_status": 0, "invalid_json": 0, "transport": 0, "response_size": 0}
        self.last_http_failure: Optional[Dict[str, Any]] = None
        self.spread_history: List[float] = []
        self._retry_not_before = 0.0

    def _connection(self) -> http.client.HTTPConnection:
        if self._conn is None:
            if self.use_tls:
                self._conn = http.client.HTTPSConnection(
                    self.host, self.port, timeout=self.timeout_sec
                )
            else:
                self._conn = http.client.HTTPConnection(
                    self.host, self.port, timeout=self.timeout_sec
                )
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            connection = self._conn
            self._conn = None
            connection.close()

    def _close(self) -> None:
        if self._conn is not None:
            try:
                self.close()
            finally:
                self.reconnect_count += 1

    def _backoff(self, attempt: int, retry_after: Optional[str]) -> float:
        delay = min(self.max_backoff_sec, self.base_backoff_sec * (2 ** attempt))
        if retry_after is not None:
            try:
                retry_seconds = float(retry_after)
            except ValueError:
                try:
                    retry_date = parsedate_to_datetime(retry_after)
                    if retry_date.tzinfo is None:
                        raise ValueError("missing timezone")
                    retry_seconds = max(0.0, retry_date.timestamp() - self.clock())
                except (TypeError, ValueError, OverflowError, OSError, IndexError) as exc:
                    raise ValueError("invalid Retry-After") from exc
            if not math.isfinite(retry_seconds) or retry_seconds < 0.0:
                raise ValueError("invalid Retry-After")
            delay = max(delay, retry_seconds)
        return delay

    def _check_retry_cooldown(self) -> float:
        now = self.clock()
        if not math.isfinite(now):
            raise RuntimeError("HTTP retry clock is not finite")
        if now < self._retry_not_before:
            raise RuntimeError(
                f"HTTP retry cooldown active for {self._retry_not_before - now:.3f}s"
            )
        return now

    def _record_http_failure(
        self, kind: str, payload: Dict[str, Any], attempt: int, started_at: float,
        *, status: Optional[int] = None, error: Optional[Exception] = None,
    ) -> None:
        request_type = payload.get("type")
        if request_type not in ("exchangeStatus", "l2Book", "metaAndAssetCtxs", "candleSnapshot"):
            request_type = "other"
        self.http_failure_counts[kind] += 1
        self.last_http_failure = {
            "kind": kind, "request_type": request_type, "attempt": attempt + 1,
            "attempt_started_at": started_at, "status": status,
            "error_type": type(error).__name__ if error is not None else None,
        }

    def _post(self, payload: Dict[str, Any]) -> Tuple[Any, float]:
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "inverse-fragility-paper-audit/2.0",
        }
        last_error: Optional[Exception] = None
        started = time.perf_counter()
        for attempt in range(self.max_retries + 1):
            attempt_started_at = self._check_retry_cooldown()
            try:
                conn = self._connection()
                self.request_attempt_count += 1
                conn.request("POST", self.path, body=body, headers=headers)
                response = conn.getresponse()
                raw = response.read(self.max_response_bytes + 1)
                status = response.status
                retry_after = response.getheader("Retry-After")
                latency_ms = (time.perf_counter() - started) * 1000.0
                if len(raw) > self.max_response_bytes:
                    self._record_http_failure("response_size", payload, attempt, attempt_started_at, status=status)
                    self._close()
                    raise RuntimeError(
                        f"HTTP response exceeds {self.max_response_bytes} bytes"
                    )
                if status == 429 or 500 <= status < 600:
                    self._record_http_failure("http_status", payload, attempt, attempt_started_at, status=status)
                    self._close()
                    try:
                        delay = self._backoff(attempt, retry_after)
                        retry_not_before = self.clock() + delay
                        if not math.isfinite(retry_not_before):
                            raise ValueError("unrepresentable retry deadline")
                    except (TypeError, ValueError, OverflowError) as exc:
                        retry_now = self.clock()
                        if math.isfinite(retry_now):
                            self._retry_not_before = max(
                                self._retry_not_before, retry_now + self.max_backoff_sec
                            )
                        raise RuntimeError(f"invalid Retry-After or retry clock: {exc}") from exc
                    self._retry_not_before = max(self._retry_not_before, retry_not_before)
                    if delay > self.max_backoff_sec:
                        raise RuntimeError(f"HTTP {status}: retry cooldown {delay:.3f}s")
                    if attempt < self.max_retries:
                        self.retry_count += 1
                        self.sleep(delay)
                        continue
                    raise RuntimeError(
                        f"HTTP {status} after {attempt + 1} attempts: {raw[:200]!r}"
                    )
                if status != 200:
                    self._record_http_failure("http_status", payload, attempt, attempt_started_at, status=status)
                    self._close()
                    raise RuntimeError(f"HTTP {status}: {raw[:200]!r}")
                try:
                    data = json.loads(
                        raw.decode("utf-8"), parse_constant=_reject_nonfinite_json,
                        object_pairs_hook=reject_duplicate_keys,
                    )
                except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                    self._record_http_failure("invalid_json", payload, attempt, attempt_started_at, status=status, error=exc)
                    self._close()
                    if attempt < self.max_retries:
                        self.retry_count += 1
                        self.sleep(self._backoff(attempt, None))
                        continue
                    raise RuntimeError(f"invalid JSON response: {exc}") from exc
                self.request_count += 1
                self.last_latency_ms = latency_ms
                return data, latency_ms
            except (http.client.HTTPException, OSError, TimeoutError) as exc:
                self._record_http_failure("transport", payload, attempt, attempt_started_at, error=exc)
                last_error = exc
                self._close()
                if attempt < self.max_retries:
                    self.retry_count += 1
                    self.sleep(self._backoff(attempt, None))
                    continue
                raise
        raise RuntimeError(f"request failed: {last_error}")

    def fetch_status(self) -> Dict[str, Any]:
        data, latency_ms = self._post({"type": "exchangeStatus"})
        if not isinstance(data, dict):
            raise ValueError("exchangeStatus returned a non-object")
        data["_latency_ms"] = latency_ms
        return data

    def fetch_book(self, coin: str) -> BookSnapshot:
        data, latency_ms = self._post({"type": "l2Book", "coin": coin})
        received_at = self.clock()
        if not isinstance(data, dict) or data.get("coin") != coin:
            raise ValueError("l2Book returned an unexpected payload")
        levels = data.get("levels")
        if not isinstance(levels, list) or len(levels) != 2:
            raise ValueError("l2Book did not return bid and ask levels")

        def parse_levels(raw_levels: Any) -> Tuple[Tuple[float, float], ...]:
            parsed: List[Tuple[float, float]] = []
            if not isinstance(raw_levels, list):
                raise ValueError("l2Book levels must be a list")
            for level in raw_levels:
                if not isinstance(level, dict):
                    raise ValueError("l2Book level must be an object")
                if isinstance(level.get("px"), bool) or isinstance(level.get("sz"), bool):
                    raise ValueError("l2Book price and size cannot be boolean")
                price = float(level["px"])
                size = float(level["sz"])
                if not math.isfinite(price) or not math.isfinite(size) or price <= 0.0 or size <= 0.0:
                    raise ValueError("l2Book contains a non-positive or non-finite level")
                level_notional = price * size
                if not math.isfinite(level_notional) or level_notional <= 0.0:
                    raise ValueError("l2Book level notional must be positive and finite")
                parsed.append((price, size))
            return tuple(parsed)

        bids = parse_levels(levels[0])
        asks = parse_levels(levels[1])
        if not bids or not asks:
            raise ValueError("l2Book returned an empty side")
        if any(bids[i][0] <= bids[i + 1][0] for i in range(len(bids) - 1)):
            raise ValueError("l2Book bids must be in strictly descending price order")
        if any(asks[i][0] >= asks[i + 1][0] for i in range(len(asks) - 1)):
            raise ValueError("l2Book asks must be in strictly ascending price order")
        bid = bids[0][0]
        ask = asks[0][0]
        if bid >= ask:
            raise ValueError("l2Book is crossed or locked")
        mid = bid + 0.5 * (ask - bid)
        spread_bps = (ask - bid) / mid * 10_000.0
        exchange_time_ms = data.get("time")
        if (
            isinstance(exchange_time_ms, bool)
            or not isinstance(exchange_time_ms, int)
            or exchange_time_ms <= 0
        ):
            raise ValueError("l2Book time must be a positive integer")
        return BookSnapshot(
            coin=coin,
            exchange_time_ms=exchange_time_ms,
            received_at=received_at,
            bid=bid,
            ask=ask,
            mid=mid,
            spread_bps=spread_bps,
            bids=bids,
            asks=asks,
            latency_ms=latency_ms,
        )

    def observe_accepted_book(self, book: BookSnapshot) -> None:
        self.spread_history.append(book.spread_bps)
        if len(self.spread_history) > 60:
            self.spread_history = self.spread_history[-60:]

    def fetch_context(self, coin: str) -> MarketContext:
        data, latency_ms = self._post({"type": "metaAndAssetCtxs"})
        received_at = self.clock()
        if not isinstance(data, list) or len(data) != 2:
            raise ValueError("metaAndAssetCtxs returned an unexpected payload")
        meta, contexts = data
        universe = meta.get("universe") if isinstance(meta, dict) else None
        if not isinstance(universe, list) or not isinstance(contexts, list):
            raise ValueError("metaAndAssetCtxs is missing universe or contexts")
        matches = [
            i for i, asset in enumerate(universe)
            if isinstance(asset, dict) and asset.get("name") == coin
        ]
        if len(matches) != 1 or matches[0] >= len(contexts):
            raise ValueError(f"metaAndAssetCtxs does not contain a unique context for {coin}")
        index = matches[0]
        size_decimals = universe[index].get("szDecimals")
        if isinstance(size_decimals, bool) or not isinstance(size_decimals, int) or not 0 <= size_decimals <= 8:
            raise ValueError("metaAndAssetCtxs szDecimals must be an integer between 0 and 8")
        raw = contexts[index]
        if any(isinstance(raw[key], bool) for key in (
            "markPx", "midPx", "funding", "openInterest", "dayNtlVlm"
        )):
            raise ValueError("metaAndAssetCtxs market values cannot be boolean")
        mark_px = float(raw["markPx"])
        mid_px = mark_px if raw["midPx"] is None else float(raw["midPx"])
        funding_hourly = float(raw["funding"])
        open_interest = float(raw["openInterest"])
        day_notional_volume = float(raw["dayNtlVlm"])
        for name, value in (
            ("markPx", mark_px),
            ("midPx", mid_px),
            ("funding", funding_hourly),
            ("openInterest", open_interest),
            ("dayNtlVlm", day_notional_volume),
        ):
            if not math.isfinite(value):
                raise ValueError(f"metaAndAssetCtxs {name} is not finite")
        if mark_px <= 0.0 or mid_px <= 0.0 or open_interest < 0.0 or day_notional_volume <= 0.0:
            raise ValueError("metaAndAssetCtxs contains invalid market values")
        oi_to_volume = open_interest * mark_px / day_notional_volume
        abs_funding_annual = abs(funding_hourly * 24.0 * 365.0)
        if self.spread_history:
            normal_spread = statistics.median(self.spread_history)
            spread_vs_normal = (
                max(1e-9, self.spread_history[-1] / normal_spread)
                if normal_spread > 0.0
                else 1.0
            )
        else:
            spread_vs_normal = 1.0
        telemetry = CryptoMarketTelemetry(
            oi_to_spot_ratio=oi_to_volume,
            abs_funding_annual=abs_funding_annual,
            spread_vs_normal=spread_vs_normal,
            liq_wall_dist_pct=0.15,
        )
        return MarketContext(
            coin=coin,
            received_at=received_at,
            mark_px=mark_px,
            mid_px=mid_px,
            funding_hourly=funding_hourly,
            abs_funding_annual=abs_funding_annual,
            open_interest=open_interest,
            day_notional_volume=day_notional_volume,
            oi_to_volume=oi_to_volume,
            stress_mult=compute_crypto_stress_mult(telemetry),
            latency_ms=latency_ms,
            size_decimals=size_decimals,
        )

    def fetch_daily_candles(self, coin: str, days: int = 130) -> Tuple[List[Dict[str, Any]], float]:
        if isinstance(days, bool) or not isinstance(days, int) or days < 30:
            raise ValueError("days must be an integer of at least 30")
        now_ms = int(self.clock() * 1000)
        data, latency_ms = self._post(
            {
                "type": "candleSnapshot",
                "req": {
                    "coin": coin,
                    "interval": "1d",
                    "startTime": (now_ms // 86_400_000 - days - 1) * 86_400_000,
                    "endTime": now_ms,
                },
            }
        )
        if not isinstance(data, list):
            raise ValueError("candleSnapshot returned a non-list")
        now_ms = max(now_ms, int(self.clock() * 1000))
        day_ms = 86_400_000
        for candle in data:
            if not isinstance(candle, dict) or candle.get("s") != coin or candle.get("i") != "1d":
                raise ValueError("candleSnapshot contains a malformed or mismatched candle")
            start, end = candle.get("t"), candle.get("T")
            if (
                isinstance(start, bool) or not isinstance(start, int)
                or isinstance(end, bool) or not isinstance(end, int)
                or start < 0 or start > now_ms + 5_000 or start % day_ms != 0
                or end != start + day_ms - 1
            ):
                raise ValueError("candleSnapshot contains invalid daily timestamps")
            try:
                close = candle["c"]
                if isinstance(close, bool) or not math.isfinite(float(close)) or float(close) <= 0.0:
                    raise ValueError("invalid close")
            except (KeyError, TypeError, ValueError, OverflowError) as exc:
                raise ValueError("candleSnapshot contains an invalid close") from exc
        closed = sorted((candle for candle in data if candle["T"] < now_ms - 5_000), key=lambda candle: candle["t"])
        if len(closed) < days:
            raise ValueError(f"fewer than {days} closed daily candles returned")
        expected_last = (now_ms // day_ms - 1) * day_ms
        previous_day_grace = now_ms % day_ms <= 5_000 and closed[-1]["t"] == expected_last - day_ms
        if closed[-1]["t"] != expected_last and not previous_day_grace:
            raise ValueError("candleSnapshot is missing the most recently closed day")
        if any(second["t"] - first["t"] != day_ms for first, second in zip(closed, closed[1:])):
            raise ValueError("candleSnapshot contains duplicate or missing daily candles")
        return closed[-days:], latency_ms


def simulate_market_fill(
    levels: Sequence[Tuple[float, float]],
    order_side: str,
    desired_notional: float,
) -> PaperFill:
    if order_side not in ("long", "short"):
        raise ValueError("order_side must be 'long' or 'short'")
    if not math.isfinite(desired_notional) or desired_notional <= 0.0:
        raise ValueError("desired_notional must be positive and finite")
    with localcontext() as context:
        context.prec = 768
        context.rounding = ROUND_DOWN
        remaining = Decimal(str(desired_notional))
        qty = Decimal(0)
        cost = Decimal(0)
        consumed = 0
        for price, size in levels:
            if remaining <= 0:
                break
            if not math.isfinite(price) or not math.isfinite(size) or price <= 0.0 or size <= 0.0:
                continue
            level_price = Decimal(str(price))
            level_size = Decimal(str(size))
            level_notional = level_price * level_size
            take = min(remaining, level_notional)
            qty += level_size if take == level_notional else take / level_price
            cost += take
            remaining -= take
            consumed += 1
        return _paper_fill_from_walk(order_side, qty, cost, remaining, consumed)


def simulate_market_fill_by_qty(
    levels: Sequence[Tuple[float, float]],
    order_side: str,
    target_qty: float,
) -> PaperFill:
    """Walk displayed levels until ``target_qty`` is exhausted.

    Exits must be sized by quantity, not by a best-level notional estimate.
    A short exit that buys across higher asks would otherwise buy fewer units
    than the position holds even when the book has ample depth.
    """
    if order_side not in ("long", "short"):
        raise ValueError("order_side must be 'long' or 'short'")
    if not math.isfinite(target_qty) or target_qty <= 0.0:
        raise ValueError("target_qty must be positive and finite")
    with localcontext() as context:
        context.prec = 768
        context.rounding = ROUND_DOWN
        remaining = Decimal(str(target_qty))
        qty = Decimal(0)
        cost = Decimal(0)
        consumed = 0
        for price, size in levels:
            if remaining <= 0:
                break
            if not math.isfinite(price) or not math.isfinite(size) or price <= 0.0 or size <= 0.0:
                continue
            take = min(remaining, Decimal(str(size)))
            qty += take
            cost += take * Decimal(str(price))
            remaining -= take
            consumed += 1
        return _paper_fill_from_walk(order_side, qty, cost, remaining, consumed)


def _paper_fill_from_walk(
    side: str, qty: Decimal, cost: Decimal, remaining: Decimal, consumed: int
) -> PaperFill:
    if qty <= 0:
        return PaperFill(side, 0.0, 0.0, 0.0, False, False, consumed)
    price_float, qty_float, cost_float = float(cost / qty), float(qty), float(cost)
    if not all(math.isfinite(value) and value > 0 for value in (price_float, qty_float, cost_float)):
        raise ValueError("paper fill cannot be represented as finite positive floats")
    return PaperFill(side, price_float, qty_float, cost_float, True, remaining > 0, consumed, qty)


def _quantize_paper_fill(
    levels: Sequence[Tuple[float, float]], fill: PaperFill, size_decimals: int
) -> PaperFill:
    if isinstance(size_decimals, bool) or not isinstance(size_decimals, int) or not 0 <= size_decimals <= 8:
        raise ValueError("size_decimals must be an integer between 0 and 8")
    if not fill.filled:
        return fill
    step = Decimal(1).scaleb(-size_decimals)
    with localcontext() as context:
        context.prec = 768
        exact_qty = fill._exact_qty if fill._exact_qty is not None else Decimal(str(fill.qty))
        quantized = exact_qty.quantize(step, rounding=ROUND_DOWN)
    quantity = float(quantized)
    if not math.isfinite(quantity) or Decimal(str(quantity)) != quantized:
        raise ValueError("quantized paper quantity cannot be represented safely")
    if quantity <= 0.0:
        return PaperFill(fill.side, 0.0, 0.0, 0.0, False, True, 0)
    rounded = simulate_market_fill_by_qty(levels, fill.side, quantity)
    if not rounded.filled or rounded.partial:
        raise RuntimeError("rounded paper quantity exceeds available book depth")
    return PaperFill(
        fill.side, rounded.notional / quantity, quantity, rounded.notional,
        True, fill.partial, rounded.levels_consumed,
    )


def momentum_bps(history: Sequence[Tuple[float, float]], lookback_sec: float) -> Optional[float]:
    if len(history) < 2 or lookback_sec <= 0.0:
        return None
    now_ts, now_mid = history[-1]
    target = now_ts - lookback_sec
    older: Optional[Tuple[float, float]] = None
    prior = iter(reversed(history))
    next(prior)
    for ts, mid in prior:
        if ts <= target:
            older = (ts, mid)
            break
    if older is None or older[1] <= 0.0:
        return None
    return (now_mid / older[1] - 1.0) * 10_000.0


def _append_momentum_history(
    history: Deque[Tuple[float, float]], timestamp: float, mid: float, lookback_sec: float
) -> None:
    history.append((timestamp, mid))
    cutoff = timestamp - lookback_sec
    while len(history) > 1 and history[1][0] <= cutoff:
        history.popleft()


def _seed_volatility(
    engine: SidecarEngine,
    candles: Sequence[Dict[str, Any]],
    coin: str,
    now: float,
) -> List[float]:
    returns: List[float] = []
    for previous, current in zip(candles, candles[1:]):
        previous_close = float(previous["c"])
        current_close = float(current["c"])
        if (
            not math.isfinite(previous_close)
            or not math.isfinite(current_close)
            or previous_close <= 0.0
            or current_close <= 0.0
        ):
            raise ValueError("daily candle close must be positive and finite")
        daily_return = current_close / previous_close - 1.0
        if not math.isfinite(daily_return):
            raise ValueError("daily candle return must be finite")
        returns.append(daily_return)
    code, payload = engine.handle(
        "/seed_returns", {"asset": coin, "returns": returns}, now=now
    )
    if code != 200:
        raise RuntimeError(f"volatility seeding rejected: {payload}")
    return returns


def _position_mark(position: Optional[PaperPosition], mid: float) -> Tuple[float, float]:
    if position is None:
        return 0.0, 0.0
    if position.side == "long":
        unrealized = position.qty * (mid - position.entry_price)
    else:
        unrealized = position.qty * (position.entry_price - mid)
    return position.qty * mid, unrealized


@dataclass
class PaperBroker:
    """Independent paper account ledger.

    ``cash`` is changed only by paper fills, fees, and explicitly injected
    drift.  It is never read back from ``RiskCore.sleeves``, so the
    reconciliation guard is a genuine cross-check rather than a tautology.
    """

    cash: float
    position: Optional[PaperPosition] = None
    drift_total: float = 0.0
    funding_total: float = 0.0

    def apply_entry(self, position: PaperPosition, fee: float) -> None:
        if self.position is not None:
            raise RuntimeError("paper broker already holds a position")
        self.cash -= fee
        self.position = position

    def apply_exit(
        self,
        remaining: Optional[PaperPosition],
        gross_pnl: float,
        fee: float,
    ) -> None:
        self.cash += gross_pnl - fee
        self.position = remaining

    def apply_drift(self, amount: float) -> None:
        """Inject an unrecorded cash flow for reconciliation fault drills."""
        if not math.isfinite(amount):
            raise ValueError("drift must be finite")
        self.cash += amount
        self.drift_total += amount

    def apply_funding(self, amount: float) -> None:
        if isinstance(amount, bool) or not isinstance(amount, (int, float)):
            raise ValueError("funding amount must be finite")
        amount = float(amount)
        if not math.isfinite(amount):
            raise ValueError("funding amount must be finite")
        self.cash += amount
        self.funding_total += amount
        if self.position is not None:
            self.position.funding_cashflow += amount

    def mark(self, mid: float) -> Tuple[float, float]:
        return _position_mark(self.position, mid)

    def confirmed_equity(self, mid: float) -> float:
        _, unrealized = self.mark(mid)
        return self.cash + unrealized


def _snapshot(
    engine: SidecarEngine,
    broker: PaperBroker,
    book: BookSnapshot,
    coin: str,
    strategy_id: str,
    stress_mult: float,
    horizon_days: float,
    now: float,
    asset_daily_return: Optional[float] = None,
) -> Tuple[float, float]:
    notional, unrealized = broker.mark(book.mid)
    positions = []
    if broker.position is not None and notional > 0.0:
        positions.append(
            Position(
                strategy_id=strategy_id,
                asset=coin,
                venue="hyperliquid",
                collateral="USDC",
                side=broker.position.side,
                notional=notional,
                horizon_days=horizon_days,
            )
        )
    confirmed_equity = broker.confirmed_equity(book.mid)
    if confirmed_equity < 0.0:
        code, payload = engine.mark_fault(
            "PAPER_EQUITY_NEGATIVE", now=now
        )
        if code != 200:
            raise RuntimeError(
                "paper equity became negative and the fault could not be recorded: "
                f"{payload}"
            )
        raise RuntimeError("paper equity became negative; refusing to fabricate a solvent snapshot")
    snapshot_payload: Dict[str, Any] = {
        "total_equity": confirmed_equity,
        "positions": [asdict(item) for item in positions],
        "sleeve_unrealized_pnl": {strategy_id: unrealized},
        "market_stress_mult": stress_mult,
    }
    if asset_daily_return is not None:
        snapshot_payload["asset_daily_returns"] = {coin: asset_daily_return}
    code, payload = engine.handle("/snapshot", snapshot_payload, now=now)
    if code != 200:
        raise RuntimeError(f"snapshot rejected: {payload}")
    return confirmed_equity, unrealized


def _paper_fill_failure(engine: SidecarEngine, reason: str, now: float, exc: Exception) -> None:
    message = f"{reason}: {exc}"
    try:
        code, payload = engine.mark_fault(reason, now=now)
        if code != 200:
            message += f"; fault could not be recorded: {payload}"
    except Exception as fault_error:
        message += f"; fault could not be recorded: {fault_error}"
    raise RuntimeError(message) from exc


def _dispatch_paper_fill(
    engine: SidecarEngine, body: Dict[str, Any], now: float, reason: str
) -> Dict[str, Any]:
    try:
        code, payload = engine.handle("/fill", body, now=now)
    except Exception as exc:
        _paper_fill_failure(engine, reason, now, exc)
    if type(code) is not int or code != 200:
        _paper_fill_failure(engine, reason, now, RuntimeError(str(payload)))
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        _paper_fill_failure(engine, reason, now, RuntimeError("malformed fill response; broker state is ambiguous"))
    if payload.get("duplicate"):
        _paper_fill_failure(engine, reason, now, RuntimeError("duplicate fill response; broker state is ambiguous"))
    if "duplicate" in payload and payload["duplicate"] is not False:
        _paper_fill_failure(engine, reason, now, RuntimeError("malformed fill response; broker state is ambiguous"))
    return payload


def _require_paper_cash_delta(
    engine: SidecarEngine, broker: PaperBroker, strategy_id: str, amount: float, now: float
) -> None:
    sleeve = engine.core.sleeves.get(strategy_id)
    balances = (broker.cash,) if sleeve is None else (broker.cash, sleeve.equity)
    if not math.isfinite(amount) or any(
        not math.isfinite(balance + amount) or (amount != 0.0 and balance + amount == balance)
        for balance in balances
    ):
        _paper_fill_failure(engine, "PAPER_CASHFLOW_UNREPRESENTABLE", now,
                            ValueError("cash change cannot be represented"))


def _apply_entry(
    engine: SidecarEngine,
    broker: PaperBroker,
    book: BookSnapshot,
    decision: Dict[str, Any],
    side: str,
    decision_mid: float,
    coin: str,
    strategy_id: str,
    fee_rate: float,
    horizon_days: float,
    size_decimals: int,
    before_fill: Optional[Callable[[], None]] = None,
) -> Optional[PaperPosition]:
    levels = book.asks if side == "long" else book.bids
    try:
        fill = simulate_market_fill(levels, side, float(decision["approved_notional"]))
        fill = _quantize_paper_fill(levels, fill, size_decimals)
        if not fill.filled:
            code, payload = engine.handle(
                "/cancel", {"order_id": decision["order_id"]}, now=book.received_at
            )
            if code != 200:
                raise RuntimeError(f"unfilled entry cancellation rejected: {payload}")
            return None
        entry_fee = fill.notional * fee_rate
        if fee_rate > 0.0 and entry_fee == 0.0:
            _paper_fill_failure(engine, "PAPER_CASHFLOW_UNREPRESENTABLE", book.received_at,
                                ValueError("entry fee underflows"))
        _require_paper_cash_delta(engine, broker, strategy_id, -entry_fee, book.received_at)
        if before_fill is not None:
            before_fill()
    except Exception:
        if decision["order_id"] in engine.core.in_flight:
            cancel_time = max(book.received_at, engine.core.clock_high_water or book.received_at)
            try:
                code, payload = engine.handle("/cancel", {"order_id": decision["order_id"]}, now=cancel_time)
            except Exception as exc:
                engine.mark_fault("PAPER_ENTRY_CANCELLATION_AMBIGUOUS", now=cancel_time)
                raise RuntimeError(f"entry cancellation failed: {exc}") from exc
            if code != 200:
                engine.mark_fault("PAPER_ENTRY_CANCELLATION_AMBIGUOUS", now=cancel_time)
                raise RuntimeError(f"entry cancellation rejected: {payload}")
        raise
    _dispatch_paper_fill(
        engine,
        {
            "order_id": decision["order_id"],
            "strategy_id": strategy_id,
            "realized_pnl": -entry_fee,
            "raw_return": 0.0,
            "expected_price": decision_mid,
            "actual_price": fill.price,
            "filled_notional": fill.notional,
            "asset": coin,
            "side": side,
            "is_close": False,
            "counts_for_canary": False,
        },
        book.received_at,
        "PAPER_ENTRY_FILL_AMBIGUOUS",
    )
    slippage_bps = (
        (fill.price / decision_mid - 1.0) * 10_000.0
        if side == "long"
        else (decision_mid - fill.price) / decision_mid * 10_000.0
    )
    position = PaperPosition(
        side=side,
        qty=fill.qty,
        initial_qty=fill.qty,
        entry_price=fill.price,
        initial_notional=fill.notional,
        initial_fee=entry_fee,
        entry_mid=decision_mid,
        entry_ts=book.received_at,
        entry_slippage_bps=slippage_bps,
        size_decimals=size_decimals,
        entry_levels_consumed=fill.levels_consumed,
        entry_partial=fill.partial,
    )
    try:
        broker.apply_entry(position, entry_fee)
    except Exception as exc:
        _paper_fill_failure(engine, "PAPER_ENTRY_FILL_AMBIGUOUS", book.received_at, exc)
    return position


def _apply_exit(
    engine: SidecarEngine,
    broker: PaperBroker,
    book: BookSnapshot,
    decision_mid: float,
    coin: str,
    strategy_id: str,
    fee_rate: float,
    reason: str,
    horizon_days: float,
    before_fill: Optional[Callable[[], None]] = None,
    close_producer: Optional[str] = None,
    close_sequence: Optional[int] = None,
    execution_id: Optional[str] = None,
) -> Tuple[Optional[PaperPosition], Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    position = broker.position
    if position is None:
        return None, None, None
    exit_side = "short" if position.side == "long" else "long"
    levels = book.bids if position.side == "long" else book.asks
    fill = simulate_market_fill_by_qty(levels, exit_side, position.qty)
    fill = _quantize_paper_fill(levels, fill, position.size_decimals)
    if not fill.filled:
        return position, None, None
    with localcontext() as context:
        context.prec = 768
        exact_remainder = Decimal(str(position.qty)) - Decimal(str(fill.qty))
    if exact_remainder < 0:
        raise RuntimeError("paper exit fill exceeds position quantity")
    remainder = float(exact_remainder)
    if not math.isfinite(remainder) or Decimal(str(remainder)) != exact_remainder:
        reason = "PAPER_EXIT_REMAINDER_UNREPRESENTABLE"
        code, payload = engine.mark_fault(reason, now=book.received_at)
        if code != 200:
            raise RuntimeError(f"{reason}: fault could not be recorded: {payload}")
        raise RuntimeError(reason)

    qty_before = position.qty
    filled_qty = min(fill.qty, qty_before)
    fill_notional = filled_qty * fill.price
    gross_pnl = (
        filled_qty * (fill.price - position.entry_price)
        if position.side == "long"
        else filled_qty * (position.entry_price - fill.price)
    )
    exit_fee = fill_notional * fee_rate
    net_pnl = gross_pnl - exit_fee
    if ((fill.price != position.entry_price and gross_pnl == 0.0)
            or (fee_rate > 0.0 and exit_fee == 0.0)):
        _paper_fill_failure(engine, "PAPER_CASHFLOW_UNREPRESENTABLE", book.received_at,
                            ValueError("exit cashflow underflows"))
    _require_paper_cash_delta(engine, broker, strategy_id, net_pnl, book.received_at)
    is_final = remainder == 0.0
    if is_final:
        # The Canary ledger must judge the whole trade, not the last slice.
        # Include every prior partial slice, the full entry fee, every exit
        # fee, and accrued funding.
        prospective_total_net = (
            position.gross_pnl
            + gross_pnl
            - position.initial_fee
            - (position.exit_fee + exit_fee)
            + position.funding_cashflow
        )
        if not math.isfinite(position.initial_notional) or position.initial_notional <= 0.0:
            _paper_fill_failure(engine, "PAPER_RETURN_UNREPRESENTABLE", book.received_at,
                                ValueError("initial notional must be positive and finite"))
        raw_return = prospective_total_net / position.initial_notional
        if (not math.isfinite(raw_return) or not math.isfinite(raw_return * 100.0)
                or (prospective_total_net != 0.0 and raw_return == 0.0)):
            _paper_fill_failure(engine, "PAPER_RETURN_UNREPRESENTABLE", book.received_at,
                                ValueError("trade return must be finite"))
    else:
        # Non-final slices never count for Canary; the audit records 0.0 so a
        # fragment cannot be mistaken for a completed trade.
        raw_return = 0.0
    # Release exactly the mark the *core* is carrying for this sleeve: that is
    # the unrealized PnL that would otherwise be double-counted against the
    # realized slice booked below.  The broker keeps an independent mark, but
    # after a confirmed snapshot the two are identical; using the core mark
    # keeps the release consistent even if no snapshot has landed yet (rather
    # than injecting a phantom mark the core never recorded).
    core_mark = (
        engine.core.sleeves[strategy_id].unrealized_pnl
        if strategy_id in engine.core.sleeves
        else 0.0
    )
    released = (
        core_mark
        if is_final
        else core_mark * (filled_qty / max(qty_before, 1e-12))
    )
    if before_fill is not None:
        before_fill()
    _dispatch_paper_fill(
        engine,
        {
            "strategy_id": strategy_id,
            "realized_pnl": net_pnl,
            "raw_return": raw_return,
            "expected_price": decision_mid,
            "actual_price": fill.price,
            "asset": coin,
            "side": exit_side,
            "is_close": True,
            "counts_for_canary": is_final,
            "released_unrealized_pnl": released,
            "trade_realized_pnl": prospective_total_net if is_final else None,
            "close_producer": close_producer,
            "close_sequence": close_sequence,
            "execution_id": execution_id,
        },
        book.received_at,
        "PAPER_EXIT_FILL_AMBIGUOUS",
    )
    exit_slippage_bps = (
        (decision_mid - fill.price) / decision_mid * 10_000.0
        if position.side == "long"
        else (fill.price / decision_mid - 1.0) * 10_000.0
    )
    position.qty = remainder
    position.exit_qty += filled_qty
    position.exit_notional += fill_notional
    position.exit_fee += exit_fee
    position.gross_pnl += gross_pnl
    position.exit_slippage_bps_sum += exit_slippage_bps
    position.exit_slippage_qty_weighted_sum += exit_slippage_bps * filled_qty
    position.exit_fills += 1
    position.exit_levels_consumed += fill.levels_consumed
    if len(position.exit_fills_detail) < 256:
        position.exit_fills_detail.append({
            "filled_qty": filled_qty,
            "fill_price": fill.price,
            "decision_mid": decision_mid,
            "exit_slippage_bps": round(exit_slippage_bps, 6),
            "levels_consumed": fill.levels_consumed,
        })

    remaining = position if position.qty > 0.0 else None
    try:
        broker.apply_exit(remaining, gross_pnl, exit_fee)
    except Exception as exc:
        _paper_fill_failure(engine, "PAPER_EXIT_FILL_AMBIGUOUS", book.received_at, exc)
    fill_info = {
        "levels_consumed": fill.levels_consumed,
        "filled_qty": filled_qty,
        "fill_price": fill.price,
        "partial": remaining is not None,
        "remaining_qty": position.qty,
    }
    if remaining is not None:
        return remaining, None, fill_info

    total_net = (
        position.gross_pnl
        - position.initial_fee
        - position.exit_fee
        + position.funding_cashflow
    )
    trade = {
        "side": position.side,
        "entry_qty": position.initial_qty,
        "size_decimals": position.size_decimals,
        "entry_ts": _local_iso(position.entry_ts),
        "exit_ts": _local_iso(book.received_at),
        "hold_sec": round(book.received_at - position.entry_ts, 3),
        "entry_price": position.entry_price,
        "exit_vwap": position.exit_notional / position.exit_qty,
        "entry_notional": position.initial_notional,
        "exit_notional": position.exit_notional,
        "entry_slippage_bps": round(position.entry_slippage_bps, 6),
        "exit_slippage_bps": round(
            position.exit_slippage_qty_weighted_sum / max(position.exit_qty, 1e-12), 6
        ),
        "exit_slippage_bps_unweighted": round(
            position.exit_slippage_bps_sum / max(position.exit_fills, 1), 6
        ),
        "exit_fills": list(position.exit_fills_detail),
        "exit_fills_truncated": position.exit_fills > len(position.exit_fills_detail),
        "gross_pnl": position.gross_pnl,
        "fees": position.initial_fee + position.exit_fee,
        "funding": position.funding_cashflow,
        "net_pnl": total_net,
        "return_pct": total_net / position.initial_notional * 100.0,
        "exit_reason": reason,
        "exit_fill_count": position.exit_fills,
        "partial_exit_fill_count": position.exit_fills - 1,
        "entry_levels_consumed": position.entry_levels_consumed,
        "exit_levels_consumed": position.exit_levels_consumed,
    }
    return None, trade, fill_info


def _exit_reference(
    pending_action: Optional[Dict[str, Any]],
    book: BookSnapshot,
    stale_action_sec: float,
) -> Tuple[float, float, Optional[float]]:
    """Return the original decision mid, stale delay, and outage gap.

    Stale exits keep the original decision reference so a crash during a
    network outage is never hidden from the Reality-Gap brake.  The current
    book still supplies the executable fill price.
    """
    if pending_action is None or pending_action.get("kind") != "exit":
        return book.mid, 0.0, None
    age = max(0.0, book.received_at - float(pending_action["decision_ts"]))
    if age <= stale_action_sec:
        return float(pending_action["decision_mid"]), 0.0, None
    prior_mid = float(pending_action["decision_mid"])
    outage_gap_bps = (
        (book.mid / prior_mid - 1.0) * 10_000.0 if prior_mid > 0.0 else None
    )
    return prior_mid, age, outage_gap_bps


def _tamper_test(audit_path: Path) -> Dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        tampered_path = Path(tmp) / "audit_tampered.jsonl"
        changed = False
        ended_with_newline = True
        with open(audit_path, "r", encoding="utf-8") as source, open(
            tampered_path, "w", encoding="utf-8"
        ) as target:
            for line in source:
                ended_with_newline = line.endswith("\n")
                if not changed:
                    record = json.loads(line)
                    if record.get("event") == "fill":
                        record["realized_pnl"] = float(record.get("realized_pnl", 0.0)) + 1.0
                        line = json.dumps(record, sort_keys=True, ensure_ascii=False) + "\n"
                        changed = True
                target.write(line)
            if not changed:
                if not ended_with_newline:
                    target.write("\n")
                target.write('{"event":"fill","realized_pnl":999}\n')
        report = analyze_audit_log(tampered_path)
        return {
            "method": "modified_fill" if changed else "appended_unhashed_fill",
            "detected": not report.chain_valid,
            "tamper_line": report.tamper_line,
        }


def _trade_summary(trades: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    if not trades:
        return {
            "count": 0,
            "wins": 0,
            "win_rate": 0.0,
            "gross_pnl": 0.0,
            "fees": 0.0,
            "net_pnl": 0.0,
            "mean_return_pct": 0.0,
        }
    wins = sum(1 for trade in trades if trade["net_pnl"] > 0.0)
    return {
        "count": len(trades),
        "wins": wins,
        "win_rate": round(wins / len(trades), 6),
        "gross_pnl": round(sum(trade["gross_pnl"] for trade in trades), 8),
        "fees": round(sum(trade["fees"] for trade in trades), 8),
        "net_pnl": round(sum(trade["net_pnl"] for trade in trades), 8),
        "mean_return_pct": round(
            statistics.fmean(trade["return_pct"] for trade in trades), 6
        ),
    }


@dataclass(frozen=True)
class PaperConfig:
    coin: str
    strategy_id: str
    equity: float
    duration: float
    poll_sec: float
    context_sec: float
    lookback_sec: float
    max_hold_sec: float
    fee_bps: float
    horizon_days: float
    stale_action_sec: float
    book_freshness_sec: float
    context_stale_sec: float
    out_dir: Path
    max_feed_gap_sec: float = 60.0
    allow_estimated_funding: bool = False


class StopRequest:
    def __init__(self) -> None:
        self.signal_number: Optional[int] = None

    def handle(self, signal_number: int, frame: Any) -> None:
        if self.signal_number is None:
            self.signal_number = signal_number


class _BenignExecutionExpiry(RuntimeError):
    pass


class PaperSession:
    """Deterministic, injectable paper-session loop.

    ``client`` supplies books and context.  ``clock`` and ``sleep`` are
    injectable so fault drills can advance time without real waits.
    """

    def __init__(
        self,
        engine: SidecarEngine,
        client: Any,
        cfg: PaperConfig,
        ticks_path: Path,
        *,
        clock: Any = time.time,
        sleep: Any = time.sleep,
        stop_request: Optional[StopRequest] = None,
    ) -> None:
        self.engine = engine
        self.client = client
        self.cfg = cfg
        self.ticks_path = ticks_path
        self.clock = clock
        self.sleep = sleep
        self.stop_request = stop_request
        if self.ticks_path.exists():
            raise FileExistsError(f"paper ticks already exist: {self.ticks_path}")
        with _PAPER_SESSION_INIT_LOCK:
            core = self.engine.core
            expected = RiskCore(core.cfg)
            expected.register_sleeve(cfg.strategy_id, cfg.equity)
            if (
                self.engine.startup_integrity_halt is not None
                or core.fault_halted or core.recon_mismatch
                or core.positions or core.in_flight or core.cashflow_streams or core.close_streams
                or core.capital_flow_streams
                or core.pending_cfg is not None
                or (core.confirmed_total_equity is not None and core.confirmed_total_equity != cfg.equity)
                or core.sleeves != expected.sleeves or core.total_equity != cfg.equity
            ):
                raise ValueError("paper session requires a fresh, dedicated flat core")
            self.close_producer = "paper-" + uuid.uuid4().hex
            self.close_sequence = 0
            code, payload = self.engine.handle(
                "/register_close_producer",
                {"producer": self.close_producer, "reason": "new paper session"},
                now=self.clock(),
            )
            if code != 200:
                raise RuntimeError(f"paper close producer registration rejected: {payload}")
        self.broker = PaperBroker(cash=cfg.equity)
        self.checkpoint_enabled = False
        self.history: Deque[Tuple[float, float]] = deque()
        self.ticks = _DiskSequence()
        self.trades = _DiskSequence()
        self.equity_curve = _DiskSequence()
        self.pending_action: Optional[Dict[str, Any]] = None
        self.last_context: Optional[MarketContext] = None
        self.last_context_at = 0.0
        self.last_exchange_time_ms = 0
        self.last_exchange_advance_at = 0.0
        self.consumed_depth_timestamp: Dict[str, int] = {}
        self.last_progress = 0.0
        self.error: Optional[str] = None
        self.tick_index = 0
        self.recorded_http_failures = 0
        self.context_errors = 0
        self.stale_context_ticks = 0
        self.pending_expired = 0
        self.stale_book_ticks = 0
        self.feed_reference_at: Optional[float] = None
        self.feed_degraded = False
        self.feed_last_error: Optional[str] = None
        self.feed_rejected_ticks = 0
        self.max_observed_feed_gap_sec = 0.0
        self.last_utc_day: Optional[int] = None
        self.day_start_ts: Optional[float] = None
        self.day_open_mid: Optional[float] = None
        self.intraday_peak_mid: Optional[float] = None
        self.intraday_trough_mid: Optional[float] = None
        self.last_shock_ts = float("-inf")
        self.latest_daily_return: Optional[float] = None
        self.last_funding_hour: Optional[int] = None
        self.funding_cashflow = 0.0
        self.funding_fills = 0
        self.started_at = 0.0
        self.ended_at = 0.0
        self.stop_signal: Optional[int] = None

    def close(self) -> None:
        self.ticks.close()
        self.trades.close()
        self.equity_curve.close()

    def _stop_requested(self) -> bool:
        return self.stop_request is not None and self.stop_request.signal_number is not None

    def _wait_for_next_tick(self, delay: float) -> None:
        if self.stop_request is None:
            self.sleep(delay)
            return
        deadline = self.clock() + delay
        while not self._stop_requested():
            remaining = deadline - self.clock()
            if remaining <= 0.0:
                return
            self.sleep(min(remaining, 0.25))

    def checkpoint(self, finished: bool = False) -> None:
        payload = {
            "phase": "finished" if finished else "running", "error": self.error,
            "broker": asdict(self.broker), "strategy_id": self.cfg.strategy_id,
            "producer": self.close_producer, "sequence": self.close_sequence,
            "pending_action": self.pending_action, "tick": self.tick_index,
            "last_funding_hour": self.last_funding_hour, "audit_head": self.engine.last_audit_hash,
            "evidence": evidence(self.ticks_path.parent) if finished else None,
        }
        _atomic_write_text(self.ticks_path.with_name("broker.json"), json.dumps(payload, allow_nan=False))

    def _record(self, ticks_file: Any, record: Dict[str, Any]) -> None:
        failures = getattr(self.client, "http_failure_counts", None)
        if failures is not None:
            count = sum(failures.values())
            if count != self.recorded_http_failures:
                record["http_failure_counts"] = dict(failures)
                last_failure = self.client.last_http_failure
                record["http_last_failure"] = dict(last_failure) if last_failure is not None else None
                self.recorded_http_failures = count
        self.ticks.append(record)
        ticks_file.write(json.dumps(_json_safe(record), allow_nan=False) + "\n")
        ticks_file.flush()
        if self.checkpoint_enabled:
            os.fsync(ticks_file.fileno())
            self.checkpoint()

    def _record_execution_attempt(
        self, book: BookSnapshot, action: Dict[str, Any], side: str,
        target_kind: str, target: float, size_decimals: int, decision_mid: float,
        *, shutdown: bool = False,
    ) -> None:
        levels = book.asks if side == "long" else book.bids
        if len(levels) > 100:
            raise ValueError("paper execution depth exceeds evidence limit")
        attempt_id = f"{self.tick_index + int(shutdown)}:{'shutdown' if shutdown else 'tick'}"
        evidence = {
            "attempt_id": attempt_id, "side": side, "target_kind": target_kind,
            "target": target, "size_decimals": size_decimals, "decision_mid": decision_mid,
            "received_at": book.received_at, "exchange_time_ms": book.exchange_time_ms,
            "bid": book.bid, "ask": book.ask, "book_latency_ms": book.latency_ms,
            "levels": levels, "action": dict(action),
        }
        with open(self.ticks_path.with_name("execution.jsonl"), "a", encoding="utf-8") as handle:
            handle.write(json.dumps(_json_safe(evidence), allow_nan=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        dir_fd = os.open(self.ticks_path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
        action["execution_attempt_id"] = attempt_id

    def _mark_feed_fault(self, reason: str, *, now: Optional[float] = None) -> None:
        code, payload = self.engine.mark_fault(reason, now=self.clock() if now is None else now)
        if code != 200:
            raise RuntimeError(f"{reason}: feed fault could not be recorded: {payload}")

    def _check_paper_ledger(self, book: Optional[BookSnapshot] = None) -> None:
        sleeve = self.engine.core.sleeves[self.cfg.strategy_id]
        pairs = [(self.broker.cash, sleeve.equity)]
        if book is not None:
            _, unrealized = self.broker.mark(book.mid)
            pairs.append((unrealized, sleeve.unrealized_pnl))
            pairs.append((self.broker.cash + unrealized, sleeve.equity + sleeve.unrealized_pnl))
        for broker_value, core_value in pairs:
            if (
                not math.isfinite(broker_value)
                or not math.isfinite(core_value)
                or abs(broker_value - core_value) > max(
                    1e-8, 16 * math.ulp(max(1.0, abs(broker_value), abs(core_value)))
                )
            ):
                reason = f"PAPER_LEDGER_MISMATCH: broker={broker_value!r} core={core_value!r}"
                if not self.engine.core.fault_halted:
                    code, payload = self.engine.mark_fault("PAPER_LEDGER_MISMATCH", now=self.clock())
                    if code != 200:
                        raise RuntimeError(f"{reason}; fault could not be recorded: {payload}")
                raise RuntimeError(reason)

    def _check_feed_gap(self) -> None:
        if self.feed_reference_at is None:
            return
        gap = max(0.0, self.clock() - self.feed_reference_at)
        self.max_observed_feed_gap_sec = max(self.max_observed_feed_gap_sec, gap)
        if gap >= self.cfg.max_feed_gap_sec:
            self.feed_degraded = True
            self.feed_last_error = "PAPER_FEED_GAP_EXCEEDED"
            self._mark_feed_fault("PAPER_FEED_GAP_EXCEEDED")
            raise RuntimeError(f"PAPER_FEED_GAP_EXCEEDED: {gap:.3f}s without an accepted book")

    def _reject_book(
        self, ticks_file: Any, record: Dict[str, Any], *,
        context_error: Optional[str], context_latency_ms: Optional[float],
        book: Optional[BookSnapshot] = None,
    ) -> None:
        self.feed_degraded = True
        self.feed_last_error = record["error"]
        self.feed_rejected_ticks += 1
        record["context_error"] = context_error
        record["context_latency_ms"] = round(context_latency_ms, 3) if context_latency_ms is not None else None
        if book is not None:
            record["book_latency_ms"] = round(book.latency_ms, 3)
        self._record(ticks_file, record)
        self._check_feed_gap()

    def _book_timestamp_issue(self, book: BookSnapshot) -> Optional[str]:
        age_sec = book.received_at - book.exchange_time_ms / 1000.0
        if age_sec > self.cfg.book_freshness_sec:
            return "stale_book_timestamp"
        if age_sec < 0.0:
            return "future_book_timestamp"
        return None

    def _depth_consumed(self, book: BookSnapshot, side: str) -> bool:
        return self.consumed_depth_timestamp.get(side) == book.exchange_time_ms

    def _require_execution_data(
        self, book: BookSnapshot, *, order_id: Optional[str] = None,
        decision_ts: Optional[float] = None, shutdown: bool = False,
    ) -> None:
        now = self.clock()
        issue = None
        if not math.isfinite(now) or now < book.received_at:
            issue = "PAPER_CLOCK_INVALID_BEFORE_FILL"
        elif now - book.exchange_time_ms / 1000.0 > self.cfg.book_freshness_sec:
            issue = "PAPER_BOOK_STALE_BEFORE_FILL"
        elif not shutdown and self.feed_reference_at is not None and now - self.feed_reference_at >= self.cfg.max_feed_gap_sec:
            issue = "PAPER_FEED_GAP_BEFORE_FILL"
        elif int(now // 3600) != int(book.exchange_time_ms // 3_600_000):
            issue = "PAPER_FUNDING_BOUNDARY_BEFORE_FILL"
        elif order_id is not None and (
            self.last_context is None or now < self.last_context_at
            or now - self.last_context_at > self.cfg.context_stale_sec
        ):
            issue = "PAPER_CONTEXT_STALE_BEFORE_FILL"
        elif decision_ts is not None and now - decision_ts > self.cfg.stale_action_sec:
            issue = "PAPER_SIGNAL_STALE_BEFORE_FILL"
        if issue is None:
            return
        trusted_now = max(book.received_at, self.engine.core.clock_high_water or book.received_at)
        if math.isfinite(now):
            trusted_now = max(trusted_now, now)
        if order_id is not None:
            code, payload = self.engine.handle("/cancel", {"order_id": order_id}, now=trusted_now)
            if code != 200:
                raise RuntimeError(f"{issue}: cancellation rejected: {payload}")
        benign_expiry = issue in ("PAPER_CONTEXT_STALE_BEFORE_FILL", "PAPER_SIGNAL_STALE_BEFORE_FILL")
        benign_expiry |= issue == "PAPER_FUNDING_BOUNDARY_BEFORE_FILL" and self.broker.position is None
        if not shutdown and not benign_expiry:
            self.feed_degraded = True
            self.feed_last_error = issue
            self._mark_feed_fault(issue, now=trusted_now)
        if not shutdown and benign_expiry:
            raise _BenignExecutionExpiry(issue)
        raise RuntimeError(issue)

    def _observe_market_volatility(self, book: BookSnapshot) -> Optional[float]:
        """Return a new volatility observation, or ``None`` on a calm tick.

        A UTC-day rollover uses the prior day's open-to-current move.  Inside a
        day, a symmetric peak-or-trough-to-current shock is observed at most
        once per hour and only when it exceeds the *un-stressed* daily
        volatility estimate.  Returning ``None`` on calm ticks keeps the
        caller from replaying one stale return into ``/snapshot`` every two
        seconds, which would collapse ``sigma_fast``/``sigma_slow`` onto that
        single number.
        """
        utc_day = int(book.received_at // 86_400.0)
        if self.last_utc_day is None:
            self.last_utc_day = utc_day
            self.day_start_ts = book.received_at
            self.day_open_mid = book.mid
            self.intraday_peak_mid = book.mid
            self.intraday_trough_mid = book.mid
            return None

        candidate: Optional[float] = None
        if utc_day != self.last_utc_day:
            coverage = (
                book.received_at - self.day_start_ts
                if self.day_start_ts is not None
                else 0.0
            )
            if (
                coverage >= 18.0 * 3600.0
                and self.day_open_mid is not None
                and self.day_open_mid > 0.0
            ):
                candidate = book.mid / self.day_open_mid - 1.0
            self.last_utc_day = utc_day
            self.day_start_ts = book.received_at
            self.day_open_mid = book.mid
            self.intraday_peak_mid = book.mid
            self.intraday_trough_mid = book.mid
        else:
            if self.intraday_peak_mid is None or self.intraday_peak_mid <= 0.0:
                self.intraday_peak_mid = book.mid
            if self.intraday_trough_mid is None or self.intraday_trough_mid <= 0.0:
                self.intraday_trough_mid = book.mid
            self.intraday_peak_mid = max(self.intraday_peak_mid, book.mid)
            self.intraday_trough_mid = min(self.intraday_trough_mid, book.mid)
            down_shock = abs(book.mid / self.intraday_peak_mid - 1.0)
            up_shock = abs(book.mid / self.intraday_trough_mid - 1.0)
            shock = max(down_shock, up_shock)
            vol_state = self.engine.core.get_vol_state(self.cfg.coin)
            if vol_state is not None:
                current_sigma = max(
                    vol_state.sigma_fast,
                    vol_state.sigma_slow,
                    self.engine.core.cfg.vol_floor,
                )
            else:
                # No seeded estimate yet: strip the stress multiplier so a
                # stressed market does not make shock detection harder.
                current_sigma = max(
                    self.engine.core.sigma_eff(self.cfg.coin, 1.0)
                    / max(self.engine.core.market_stress_mult, 1.0),
                    self.engine.core.cfg.vol_floor,
                )
            if (
                shock >= current_sigma
                and book.received_at - self.last_shock_ts >= 3600.0
            ):
                candidate = shock
                self.last_shock_ts = book.received_at
                self.intraday_peak_mid = book.mid
                self.intraday_trough_mid = book.mid

        if candidate is not None and math.isfinite(candidate):
            self.latest_daily_return = float(candidate)
        return candidate

    def _apply_hourly_funding(self, book: BookSnapshot) -> float:
        """Apply one signed funding cashflow per crossed UTC hour."""
        hour = int(book.exchange_time_ms // 3_600_000)
        if self.broker.position is not None and int(book.received_at // 3600.0) > hour:
            reason = "FUNDING_BOUNDARY_SKEW"
            code, payload = self.engine.mark_fault(reason, now=book.received_at)
            if code != 200:
                raise RuntimeError(f"{reason}: funding fault could not be recorded: {payload}")
            raise RuntimeError(reason)
        if self.last_funding_hour is None:
            self.last_funding_hour = hour
            return 0.0
        if hour <= self.last_funding_hour:
            return 0.0
        position = self.broker.position
        total = 0.0
        if position is not None:
            if self.cfg.allow_estimated_funding is not True:
                reason = "FUNDING_SETTLEMENT_UNRESOLVED"
                code, payload = self.engine.mark_fault(reason, now=book.received_at)
                if code != 200:
                    raise RuntimeError(f"{reason}: funding fault could not be recorded: {payload}")
                raise RuntimeError(reason)
            context = self.last_context
            reason = None
            if hour - self.last_funding_hour > 1:
                reason = f"FUNDING_CONTEXT_GAP:{self.last_funding_hour}->{hour}"
            elif context is None:
                reason = "FUNDING_CONTEXT_UNAVAILABLE"
            elif (
                isinstance(context.received_at, bool)
                or not isinstance(context.received_at, (int, float))
                or not math.isfinite(context.received_at)
            ):
                reason = "FUNDING_CONTEXT_INVALID"
            else:
                context_age = book.received_at - context.received_at
                if not math.isfinite(context_age):
                    reason = "FUNDING_CONTEXT_INVALID"
                elif context_age < 0.0:
                    reason = "FUNDING_CONTEXT_FUTURE"
                elif context_age > self.cfg.context_stale_sec:
                    reason = "FUNDING_CONTEXT_STALE"
                elif (
                    isinstance(context.funding_hourly, bool)
                    or not isinstance(context.funding_hourly, (int, float))
                    or not math.isfinite(context.funding_hourly)
                ):
                    reason = "FUNDING_RATE_INVALID"
            if reason is not None:
                code, payload = self.engine.mark_fault(reason, now=book.received_at)
                if code != 200:
                    raise RuntimeError(f"{reason}: funding fault could not be recorded: {payload}")
                raise RuntimeError(reason)
            rate = context.funding_hourly
            funding_price = book.mid
            if (isinstance(context.mark_px, (int, float)) and not isinstance(context.mark_px, bool)
                    and math.isfinite(context.mark_px) and context.mark_px > 0.0):
                funding_price = context.mark_px
            signed_notional = position.qty * funding_price * (
                1.0 if position.side == "long" else -1.0
            )
            for _ in range(self.last_funding_hour + 1, hour + 1):
                amount = -signed_notional * rate
                if not math.isfinite(amount):
                    _paper_fill_failure(self.engine, "PAPER_CASHFLOW_UNREPRESENTABLE",
                                        book.received_at, ValueError("funding cashflow must be finite"))
                if signed_notional != 0.0 and rate != 0.0 and amount == 0.0:
                    _paper_fill_failure(self.engine, "PAPER_CASHFLOW_UNREPRESENTABLE",
                                        book.received_at, ValueError("funding underflows"))
                _require_paper_cash_delta(self.engine, self.broker, self.cfg.strategy_id,
                                          amount, book.received_at)
                # Core first: a rejected /fill must leave the broker ledger
                # untouched so the two ledgers cannot diverge.
                try:
                    code, payload = self.engine.handle(
                        "/fill",
                        {
                            "strategy_id": self.cfg.strategy_id,
                            "realized_pnl": amount,
                            "raw_return": 0.0,
                            "is_close": False,
                            "counts_for_canary": False,
                            "cashflow_producer": "paper-funding",
                            "cashflow_sequence": self.funding_fills + 1,
                        },
                        now=book.received_at,
                    )
                except Exception as exc:
                    _paper_fill_failure(self.engine, "PAPER_FUNDING_FILL_AMBIGUOUS", book.received_at, exc)
                if type(code) is not int or code != 200:
                    _paper_fill_failure(
                        self.engine, "PAPER_FUNDING_FILL_AMBIGUOUS", book.received_at,
                        RuntimeError(f"funding fill rejected: {payload}"),
                    )
                if not isinstance(payload, dict) or payload.get("ok") is not True:
                    _paper_fill_failure(self.engine, "PAPER_FUNDING_FILL_AMBIGUOUS", book.received_at,
                                        RuntimeError("malformed funding fill response"))
                if payload.get("duplicate"):
                    code, fault = self.engine.mark_fault(
                        "PAPER_FUNDING_REPLAY_AMBIGUOUS", now=book.received_at
                    )
                    if code != 200:
                        raise RuntimeError(f"funding replay fault could not be recorded: {fault}")
                    raise RuntimeError("PAPER_FUNDING_REPLAY_AMBIGUOUS")
                if "duplicate" in payload and payload["duplicate"] is not False:
                    _paper_fill_failure(self.engine, "PAPER_FUNDING_FILL_AMBIGUOUS", book.received_at,
                                        RuntimeError("malformed funding fill response"))
                try:
                    self.broker.apply_funding(amount)
                except Exception as exc:
                    _paper_fill_failure(self.engine, "PAPER_FUNDING_FILL_AMBIGUOUS", book.received_at, exc)
                total += amount
                self.funding_cashflow += amount
                self.funding_fills += 1
        self.last_funding_hour = hour
        return total

    def run(self) -> None:
        self.started_at = self.clock()
        if self.feed_reference_at is None:
            self.feed_reference_at = self.started_at
        self.last_progress = self.started_at
        deadline = self.started_at + self.cfg.duration
        with open(self.ticks_path, "x", encoding="utf-8") as ticks_file:
            try:
                while self.clock() < deadline and not self._stop_requested():
                    tick_started = self.clock()
                    try:
                        self._tick(ticks_file)
                    except _BenignExecutionExpiry as exc:
                        self.pending_action = None
                        self.pending_expired += 1
                        now = self.clock()
                        self._record(ticks_file, {
                            "seq": self.tick_index,
                            "local_ts": _local_iso(now),
                            "utc_ts": _utc_iso(now),
                            "action": {"kind": "entry", "action": "EXPIRED", "reason": str(exc)},
                            "reason": str(exc),
                        })
                    self._wait_for_next_tick(max(0.0, self.cfg.poll_sec - (self.clock() - tick_started)))
                if self.pending_action is not None and self.pending_action.get("kind") == "entry":
                    self.pending_action = None
                self._check_feed_gap()
                if self.feed_degraded:
                    reason = f"PAPER_FEED_DEGRADED_AT_SHUTDOWN: {self.feed_last_error}"
                    try:
                        self._close_at_end(ticks_file)
                    finally:
                        if not self.engine.core.fault_halted:
                            self._mark_feed_fault("PAPER_FEED_DEGRADED_AT_SHUTDOWN")
                    self.error = f"{reason}; {self.error}" if self.error else reason
                else:
                    self._close_at_end(ticks_file)
            except Exception as exc:
                self.error = f"{type(exc).__name__}: {exc}"
            finally:
                try:
                    self._check_paper_ledger()
                except Exception as exc:
                    self.error = f"{self.error}; {exc}" if self.error else str(exc)
                self.ended_at = self.clock()
                if self.stop_request is not None:
                    self.stop_signal = self.stop_request.signal_number

    def _tick(self, ticks_file: Any) -> None:
        self.tick_index += 1
        if self.feed_reference_at is None:
            self.feed_reference_at = self.clock()
        self._check_feed_gap()
        context_error: Optional[str] = None
        context_latency_ms: Optional[float] = None
        context_now = self.clock()
        if (
            self.last_context is None
            or context_now - self.last_context_at >= self.cfg.context_sec
        ):
            try:
                self.last_context = self.client.fetch_context(self.cfg.coin)
                self.last_context_at = self.last_context.received_at
                context_latency_ms = self.last_context.latency_ms
            except Exception as exc:
                context_error = f"{type(exc).__name__}: {exc}"
                self.context_errors += 1
                if self.last_context is None:
                    raise RuntimeError(f"initial market context failed: {exc}") from exc

        try:
            book = self.client.fetch_book(self.cfg.coin)
        except Exception as exc:
            self._reject_book(
                ticks_file,
                {
                    "seq": self.tick_index,
                    "local_ts": _local_iso(self.clock()),
                    "utc_ts": _utc_iso(self.clock()),
                    "error": f"book_fetch: {exc}",
                },
                context_error=context_error, context_latency_ms=context_latency_ms,
            )
            return

        if book.exchange_time_ms < self.last_exchange_time_ms:
            self._reject_book(
                ticks_file,
                {
                    "seq": self.tick_index,
                    "local_ts": _local_iso(book.received_at),
                    "utc_ts": _utc_iso(book.received_at),
                    "error": "out_of_order_book",
                    "exchange_time_ms": book.exchange_time_ms,
                },
                context_error=context_error, context_latency_ms=context_latency_ms, book=book,
            )
            return

        if book.exchange_time_ms == self.last_exchange_time_ms:
            frozen_for = book.received_at - self.last_exchange_advance_at
            if frozen_for > self.cfg.book_freshness_sec:
                self.stale_book_ticks += 1
                self._reject_book(
                    ticks_file,
                    {
                        "seq": self.tick_index,
                        "local_ts": _local_iso(book.received_at),
                        "utc_ts": _utc_iso(book.received_at),
                        "error": "stale_frozen_book",
                        "exchange_time_ms": book.exchange_time_ms,
                        "frozen_for_sec": round(frozen_for, 3),
                        "book_freshness_sec": self.cfg.book_freshness_sec,
                    },
                    context_error=context_error, context_latency_ms=context_latency_ms, book=book,
                )
                return
        timestamp_issue = self._book_timestamp_issue(book)
        if timestamp_issue is not None:
            self.stale_book_ticks += 1
            self._reject_book(
                ticks_file,
                {
                    "seq": self.tick_index,
                    "local_ts": _local_iso(book.received_at),
                    "utc_ts": _utc_iso(book.received_at),
                    "error": timestamp_issue,
                    "exchange_time_ms": book.exchange_time_ms,
                    "book_age_sec": round(book.received_at - book.exchange_time_ms / 1000.0, 3),
                    "book_freshness_sec": self.cfg.book_freshness_sec,
                },
                context_error=context_error, context_latency_ms=context_latency_ms, book=book,
            )
            return
        self._check_feed_gap()
        self.feed_reference_at = self.clock()
        self.feed_degraded = False
        self.feed_last_error = None
        if book.exchange_time_ms != self.last_exchange_time_ms:
            self.last_exchange_time_ms = book.exchange_time_ms
            self.last_exchange_advance_at = book.received_at

        observe_book = getattr(self.client, "observe_accepted_book", None)
        if observe_book is not None:
            observe_book(book)
        _append_momentum_history(
            self.history, book.received_at, book.mid, self.cfg.lookback_sec
        )

        context_age = (
            book.received_at - self.last_context_at if self.last_context is not None else None
        )
        context_stale = context_age is not None and context_age > self.cfg.context_stale_sec
        if context_stale:
            self.stale_context_ticks += 1
        stress_mult = self.last_context.stress_mult if self.last_context is not None else 1.0
        if (
            self.broker.position is not None and self.last_context is not None
            and self.broker.position.size_decimals != self.last_context.size_decimals
        ):
            code, payload = self.engine.mark_fault("PAPER_SIZE_PRECISION_CHANGED", now=book.received_at)
            if code != 200:
                raise RuntimeError(f"size precision fault could not be recorded: {payload}")
            raise RuntimeError("PAPER_SIZE_PRECISION_CHANGED")

        # Funding must be booked before the snapshot that confirms equity so the
        # broker ledger and the core sleeve ledger move together.
        self._check_paper_ledger()
        self._apply_hourly_funding(book)
        self._check_paper_ledger()
        daily_return = self._observe_market_volatility(book)

        confirmed_equity, unrealized = _snapshot(
            self.engine,
            self.broker,
            book,
            self.cfg.coin,
            self.cfg.strategy_id,
            stress_mult,
            self.cfg.horizon_days,
            book.received_at,
            asset_daily_return=daily_return,
        )
        self._check_paper_ledger(book)
        action_record: Dict[str, Any] = {}
        pending_expired = False
        account_changed = False
        if self.pending_action is not None:
            age = book.received_at - self.pending_action["decision_ts"]
            if self.pending_action["kind"] == "entry" and self._stop_requested():
                action_record = {"kind": "entry", "action": "SKIPPED", "reason": "STOP_REQUESTED"}
                self.pending_action = None
            elif self.pending_action["kind"] == "entry" and age > self.cfg.stale_action_sec:
                pending_expired = True
                self.pending_expired += 1
                action_record = {
                    "kind": "entry",
                    "action": "EXPIRED",
                    "reason": "STALE_PENDING_ACTION",
                    "age_sec": round(age, 3),
                }
                self.pending_action = None
            elif (
                self.pending_action["kind"] == "entry"
                and not context_stale
                and self._depth_consumed(book, self.pending_action["side"])
            ) or (
                self.pending_action["kind"] == "exit"
                and self.broker.position is not None
                and self._depth_consumed(
                    book, "short" if self.broker.position.side == "long" else "long"
                )
            ):
                action_record = {
                    "kind": self.pending_action["kind"],
                    "action": "DEFERRED",
                    "reason": "BOOK_DEPTH_ALREADY_CONSUMED",
                    "age_sec": round(age, 3),
                }
            elif self.pending_action["kind"] == "entry":
                if context_stale:
                    # Stale market context means stress_mult / funding are
                    # unreliable: fail closed on new risk while still allowing
                    # reduce-only exits to proceed.
                    action_record = {
                        "kind": "entry",
                        "action": "EXPIRED",
                        "reason": "CONTEXT_STALE",
                        "age_sec": round(age, 3),
                    }
                    self.pending_action = None
                elif self.broker.position is not None:
                    self.pending_action = None
                else:
                    sleeve_equity = self.engine.core.sleeves[
                        self.cfg.strategy_id
                    ].equity
                    if sleeve_equity <= 0.0:
                        action_record = {
                            "kind": "entry",
                            "action": "SKIPPED",
                            "reason": "NON_POSITIVE_EQUITY",
                            "age_sec": round(age, 3),
                        }
                        self.pending_action = None
                    else:
                        code, decision = self.engine.handle(
                            "/evaluate",
                            {
                                "intent": {
                                    "strategy_id": self.cfg.strategy_id,
                                    "asset": self.cfg.coin,
                                    "venue": "hyperliquid",
                                    "collateral": "USDC",
                                    "side": self.pending_action["side"],
                                    "desired_notional": sleeve_equity,
                                    "horizon_days": self.cfg.horizon_days,
                                }
                            },
                            now=book.received_at,
                        )
                        if code != 200:
                            raise RuntimeError(f"entry evaluation rejected: {decision}")
                        action_record = {
                            "kind": "entry",
                            "action": decision["action"],
                            "reason": decision["reason"],
                            "s_price": decision["s_price"],
                            "s_struct": decision["s_struct"],
                            "approved_notional": decision["approved_notional"],
                            "age_sec": round(age, 3),
                        }
                        if decision["action"] in ("ALLOW", "RESIZE", "CANARY") and self._stop_requested():
                            code, payload = self.engine.handle(
                                "/cancel", {"order_id": decision["order_id"]}, now=book.received_at
                            )
                            if code != 200:
                                raise RuntimeError(f"stop cancellation rejected: {payload}")
                            action_record["action"] = "CANCELLED"
                            action_record["reason"] = "STOP_REQUESTED"
                        elif decision["action"] in ("ALLOW", "RESIZE", "CANARY"):
                            try:
                                self._record_execution_attempt(
                                    book, action_record, self.pending_action["side"], "notional",
                                    decision["approved_notional"], self.last_context.size_decimals,
                                    self.pending_action["decision_mid"],
                                )
                            except Exception:
                                try:
                                    cancel_code, cancel_payload = self.engine.handle(
                                        "/cancel", {"order_id": decision["order_id"]},
                                        now=book.received_at,
                                    )
                                    if cancel_code != 200:
                                        raise RuntimeError(f"entry cancellation rejected: {cancel_payload}")
                                except Exception as cancel_error:
                                    self._mark_feed_fault("PAPER_EXECUTION_EVIDENCE_UNAVAILABLE")
                                    raise RuntimeError(
                                        f"execution evidence unavailable; entry cancellation ambiguous: {cancel_error}"
                                    ) from cancel_error
                                self._mark_feed_fault("PAPER_EXECUTION_EVIDENCE_UNAVAILABLE")
                                raise
                            position = _apply_entry(
                                self.engine,
                                self.broker,
                                book,
                                decision,
                                self.pending_action["side"],
                                self.pending_action["decision_mid"],
                                self.cfg.coin,
                                self.cfg.strategy_id,
                                self.cfg.fee_bps / 10_000.0,
                                self.cfg.horizon_days,
                                self.last_context.size_decimals,
                                before_fill=lambda: self._require_execution_data(
                                    book, order_id=decision["order_id"],
                                    decision_ts=self.pending_action["decision_ts"],
                                ),
                            )
                            account_changed = position is not None
                            if position is not None:
                                self.consumed_depth_timestamp[self.pending_action["side"]] = book.exchange_time_ms
                            action_record["levels_consumed"] = (
                                position.entry_levels_consumed if position is not None else None
                            )
                            action_record["filled_notional"] = (
                                position.initial_notional if position is not None else 0.0
                            )
                            action_record["filled_qty"] = position.initial_qty if position is not None else 0.0
                            action_record["size_decimals"] = self.last_context.size_decimals
                            action_record["partial"] = (
                                position.entry_partial if position is not None else None
                            )
                        self.pending_action = None
            else:
                decision_mid, stale_delay, outage_gap_bps = _exit_reference(
                    self.pending_action, book, self.cfg.stale_action_sec
                )
                if self.broker.position is not None:
                    exit_side = (
                        "short" if self.broker.position.side == "long" else "long"
                    )
                    code, decision = self.engine.handle(
                        "/evaluate",
                        {
                            "intent": {
                                "strategy_id": self.cfg.strategy_id,
                                "asset": self.cfg.coin,
                                "venue": "hyperliquid",
                                "collateral": "USDC",
                                "side": exit_side,
                                "desired_notional": self.broker.position.qty * book.mid,
                                "horizon_days": self.cfg.horizon_days,
                                "reduce_only": True,
                            }
                        },
                        now=book.received_at,
                    )
                    if code != 200:
                        raise RuntimeError(f"exit evaluation rejected: {decision}")
                    action_record = {
                        "kind": "exit",
                        "action": decision["action"],
                        "reason": decision["reason"],
                        "s_price": decision["s_price"],
                        "s_struct": decision["s_struct"],
                        "approved_notional": decision["approved_notional"],
                        "exit_reason": self.pending_action["exit_reason"],
                        "age_sec": round(age, 3),
                        "stale_delay_sec": round(stale_delay, 3),
                        "decision_mid": decision_mid,
                    }
                    if outage_gap_bps is not None:
                        action_record["outage_gap_bps"] = round(outage_gap_bps, 6)
                    try:
                        self._record_execution_attempt(
                            book, action_record, exit_side, "quantity", self.broker.position.qty,
                            self.broker.position.size_decimals, decision_mid,
                        )
                    except Exception:
                        self._mark_feed_fault("PAPER_EXECUTION_EVIDENCE_UNAVAILABLE")
                        raise
                    remaining, trade, fill_info = _apply_exit(
                        self.engine,
                        self.broker,
                        book,
                        decision_mid,
                        self.cfg.coin,
                        self.cfg.strategy_id,
                        self.cfg.fee_bps / 10_000.0,
                        self.pending_action["exit_reason"],
                        self.cfg.horizon_days,
                        before_fill=lambda: self._require_execution_data(book),
                        close_producer=self.close_producer,
                        close_sequence=self.close_sequence + 1,
                        execution_id=action_record["execution_attempt_id"],
                    )
                    if fill_info is not None:
                        self.consumed_depth_timestamp[exit_side] = book.exchange_time_ms
                        self.close_sequence += 1
                        account_changed = True
                        action_record["size_decimals"] = (
                            remaining.size_decimals if remaining is not None
                            else self.last_context.size_decimals
                        )
                        action_record["levels_consumed"] = fill_info["levels_consumed"]
                        action_record["filled_qty"] = fill_info["filled_qty"]
                        action_record["fill_price"] = fill_info["fill_price"]
                        action_record["partial"] = fill_info["partial"]
                        action_record["remaining_qty"] = fill_info["remaining_qty"]
                    if trade is not None:
                        self.trades.append(trade)
                    if remaining is not None:
                        self.pending_action = {
                            **self.pending_action,
                            "partial": True,
                        }
                    else:
                        self.pending_action = None
                else:
                    self.pending_action = None

        if account_changed:
            self._check_paper_ledger()
            confirmed_equity, unrealized = _snapshot(
                self.engine,
                self.broker,
                book,
                self.cfg.coin,
                self.cfg.strategy_id,
                stress_mult,
                self.cfg.horizon_days,
                book.received_at,
            )
            self._check_paper_ledger(book)
        self.equity_curve.append(confirmed_equity)

        momentum = momentum_bps(self.history, self.cfg.lookback_sec)
        threshold_bps = 2.0 * self.cfg.fee_bps + book.spread_bps
        if self.pending_action is None:
            if self.broker.position is not None:
                if momentum is not None and (
                    (self.broker.position.side == "long" and momentum < 0.0)
                    or (self.broker.position.side == "short" and momentum > 0.0)
                ):
                    self.pending_action = {
                        "kind": "exit",
                        "exit_reason": "MOMENTUM_FLIP",
                        "decision_mid": book.mid,
                        "decision_ts": book.received_at,
                    }
                elif book.received_at - self.broker.position.entry_ts >= self.cfg.max_hold_sec:
                    self.pending_action = {
                        "kind": "exit",
                        "exit_reason": "MAX_HOLD",
                        "decision_mid": book.mid,
                        "decision_ts": book.received_at,
                    }
            elif (
                not self._stop_requested()
                and not context_stale
                and self.engine.core.sleeves[self.cfg.strategy_id].equity > 0.0
                and momentum is not None
                and abs(momentum) >= threshold_bps
            ):
                self.pending_action = {
                    "kind": "entry",
                    "side": "long" if momentum > 0.0 else "short",
                    "decision_mid": book.mid,
                    "decision_ts": book.received_at,
                }

        sleeve = self.engine.core.sleeves[self.cfg.strategy_id]
        record = {
            "seq": self.tick_index,
            "local_ts": _local_iso(book.received_at),
            "utc_ts": _utc_iso(book.received_at),
            "exchange_time_ms": book.exchange_time_ms,
            "exchange_clock_skew_ms": round(
                book.exchange_time_ms - book.received_at * 1000.0, 3
            ),
            "book_latency_ms": round(book.latency_ms, 3),
            "context_latency_ms": round(context_latency_ms, 3)
            if context_latency_ms is not None
            else None,
            "bid": book.bid,
            "ask": book.ask,
            "mid": book.mid,
            "spread_bps": round(book.spread_bps, 6),
            "market_stress_mult": stress_mult,
            "context_error": context_error,
            "context_age_sec": round(context_age, 3) if context_age is not None else None,
            "context_stale": context_stale,
            "funding_hourly": self.last_context.funding_hourly
            if self.last_context is not None
            else None,
            "oi_to_volume": self.last_context.oi_to_volume
            if self.last_context is not None
            else None,
            "confirmed_equity": round(confirmed_equity, 8),
            "broker_cash": round(self.broker.cash, 8),
            "unrealized_pnl": round(unrealized, 8),
            "sleeve_equity": round(sleeve.equity, 8),
            "sleeve_canary": sleeve.in_canary,
            "open_position_side": self.broker.position.side
            if self.broker.position is not None
            else None,
            "position_qty": round(self.broker.position.qty, 12)
            if self.broker.position is not None
            else 0.0,
            "size_decimals": self.last_context.size_decimals if self.last_context is not None else None,
            "momentum_bps": round(momentum, 6) if momentum is not None else None,
            "entry_threshold_bps": round(threshold_bps, 6),
            "sigma_eff": round(
                self.engine.core.sigma_eff(self.cfg.coin, self.cfg.horizon_days), 10
            ),
            "action": action_record,
            "pending_action": self.pending_action,
            "pending_expired": pending_expired,
            "http_requests": getattr(
                self.client, "request_attempt_count", getattr(self.client, "request_count", None)
            ),
            "http_successful_responses": getattr(self.client, "request_count", None),
            "http_retries": getattr(self.client, "retry_count", None),
            "http_reconnects": getattr(self.client, "reconnect_count", None),
        }
        self._record(ticks_file, record)

        if book.received_at - self.last_progress >= 30.0:
            self.last_progress = book.received_at
            print(
                f"[paper] {_local_iso(book.received_at)} "
                f"mid={book.mid:.2f} spread={book.spread_bps:.3f}bps "
                f"stress={stress_mult:.3f} equity={confirmed_equity:.2f} "
                f"position={self.broker.position.side if self.broker.position else 'flat'} "
                f"trades={len(self.trades)}",
                flush=True,
            )

    def _close_at_end(self, ticks_file: Any) -> None:
        if self.broker.position is None:
            return
        prior_error = self.error
        for attempt in range(1, 4):
            action_record: Dict[str, Any] = {}
            retry_safe = True
            try:
                if (
                    self.last_context is not None
                    and self.broker.position.size_decimals != self.last_context.size_decimals
                ):
                    raise RuntimeError("end-of-run size precision is unavailable or changed")
                size_decimals = self.broker.position.size_decimals
                final_book = self.client.fetch_book(self.cfg.coin)
                if final_book.exchange_time_ms < self.last_exchange_time_ms:
                    raise RuntimeError(
                        "end-of-run book exchange time moved backwards: "
                        f"{final_book.exchange_time_ms} < {self.last_exchange_time_ms}"
                    )
                frozen_for = 0.0
                if final_book.exchange_time_ms == self.last_exchange_time_ms:
                    frozen_for = final_book.received_at - self.last_exchange_advance_at
                    if frozen_for > self.cfg.book_freshness_sec:
                        self.stale_book_ticks += 1
                        raise RuntimeError("end-of-run book timestamp is frozen")
                timestamp_issue = self._book_timestamp_issue(final_book)
                if timestamp_issue is not None:
                    self.stale_book_ticks += 1
                    raise RuntimeError(f"end-of-run {timestamp_issue}")
                if final_book.exchange_time_ms != self.last_exchange_time_ms:
                    self.last_exchange_time_ms = final_book.exchange_time_ms
                    self.last_exchange_advance_at = final_book.received_at
                observe_book = getattr(self.client, "observe_accepted_book", None)
                if observe_book is not None:
                    observe_book(final_book)
                # Book any funding hour crossed since the last tick before the
                # closing snapshot so cash and core equity move together.
                retry_safe = False
                self._check_paper_ledger()
                self._apply_hourly_funding(final_book)
                self._check_paper_ledger()
                retry_safe = True
                stress_mult = (
                    self.last_context.stress_mult if self.last_context is not None else 1.0
                )
                retry_safe = False
                _snapshot(
                    self.engine,
                    self.broker,
                    final_book,
                    self.cfg.coin,
                    self.cfg.strategy_id,
                    stress_mult,
                    self.cfg.horizon_days,
                    final_book.received_at,
                )
                self._check_paper_ledger(final_book)
                retry_safe = True
                exit_side = "short" if self.broker.position.side == "long" else "long"
                if self._depth_consumed(final_book, exit_side):
                    raise RuntimeError("BOOK_DEPTH_ALREADY_CONSUMED")
                retry_safe = False
                code, decision = self.engine.handle(
                    "/evaluate",
                    {
                        "intent": {
                            "strategy_id": self.cfg.strategy_id,
                            "asset": self.cfg.coin,
                            "venue": "hyperliquid",
                            "collateral": "USDC",
                            "side": exit_side,
                            "desired_notional": self.broker.position.qty * final_book.mid,
                            "horizon_days": self.cfg.horizon_days,
                            "reduce_only": True,
                        }
                    },
                    now=final_book.received_at,
                )
                if code != 200:
                    raise RuntimeError(f"end-of-run evaluation rejected: {decision}")
                retry_safe = True
                if self.pending_action is None or self.pending_action.get("kind") != "exit":
                    self.pending_action = {
                        "kind": "exit", "exit_reason": "END_OF_RUN",
                        "decision_mid": final_book.mid, "decision_ts": final_book.received_at,
                    }
                decision_mid, stale_delay, outage_gap_bps = _exit_reference(
                    self.pending_action, final_book, self.cfg.stale_action_sec
                )
                action_record = {
                    "kind": "exit",
                    "action": decision["action"],
                    "reason": decision["reason"],
                    "s_price": decision["s_price"],
                    "s_struct": decision["s_struct"],
                    "approved_notional": decision["approved_notional"],
                    "exit_reason": "END_OF_RUN",
                    "attempt": attempt,
                    "decision_mid": decision_mid,
                    "stale_delay_sec": round(stale_delay, 3),
                }
                if outage_gap_bps is not None:
                    action_record["outage_gap_bps"] = round(outage_gap_bps, 6)
                retry_safe = False
                self._record_execution_attempt(
                    final_book, action_record, exit_side, "quantity", self.broker.position.qty,
                    size_decimals, decision_mid, shutdown=True,
                )
                retry_safe = True
                def before_shutdown_fill() -> None:
                    nonlocal retry_safe
                    self._require_execution_data(final_book, shutdown=True)
                    retry_safe = False

                remaining, trade, fill_info = _apply_exit(
                    self.engine,
                    self.broker,
                    final_book,
                    decision_mid,
                    self.cfg.coin,
                    self.cfg.strategy_id,
                    self.cfg.fee_bps / 10_000.0,
                    "END_OF_RUN",
                    self.cfg.horizon_days,
                    before_fill=before_shutdown_fill,
                    close_producer=self.close_producer,
                    close_sequence=self.close_sequence + 1,
                    execution_id=action_record["execution_attempt_id"],
                )
                self._check_paper_ledger()
                if fill_info is not None:
                    self.consumed_depth_timestamp[exit_side] = final_book.exchange_time_ms
                    self.close_sequence += 1
                    action_record["levels_consumed"] = fill_info["levels_consumed"]
                    action_record["size_decimals"] = size_decimals
                    action_record["filled_qty"] = fill_info["filled_qty"]
                    action_record["fill_price"] = fill_info["fill_price"]
                    action_record["partial"] = fill_info["partial"]
                    action_record["remaining_qty"] = fill_info["remaining_qty"]
                if trade is not None:
                    self.trades.append(trade)
                if remaining is not None:
                    self.pending_action = {
                        **(self.pending_action or {}),
                        "kind": "exit",
                        "exit_reason": "END_OF_RUN",
                        "partial": True,
                    }
                retry_safe = False
                confirmed_equity, _ = _snapshot(
                    self.engine,
                    self.broker,
                    final_book,
                    self.cfg.coin,
                    self.cfg.strategy_id,
                    stress_mult,
                    self.cfg.horizon_days,
                    final_book.received_at,
                )
                self._check_paper_ledger(final_book)
                self.equity_curve.append(confirmed_equity)
                self.tick_index += 1
                self._record(
                    ticks_file,
                    {
                        "seq": self.tick_index,
                        "local_ts": _local_iso(final_book.received_at),
                        "utc_ts": _utc_iso(final_book.received_at),
                        "exchange_time_ms": final_book.exchange_time_ms,
                        "mid": final_book.mid,
                        "confirmed_equity": round(confirmed_equity, 8),
                        "broker_cash": round(self.broker.cash, 8),
                        "position_qty": round(self.broker.position.qty, 12)
                        if self.broker.position is not None
                        else 0.0,
                        "end_of_run": True,
                        "action": action_record,
                    },
                )
                if remaining is None:
                    self.error = prior_error
                    return
                retry_safe = True
                if attempt < 3:
                    self.sleep(self.cfg.poll_sec)
                else:
                    code, payload = self.engine.mark_fault(
                        "PAPER_SHUTDOWN_OPEN_EXPOSURE", now=final_book.received_at
                    )
                    if code != 200:
                        raise RuntimeError(f"open-exposure fault could not be recorded: {payload}")
                    self.error = f"end_of_run_unclosed_exposure: {remaining.qty}"
            except Exception as exc:
                self.tick_index += 1
                error_record: Dict[str, Any] = {
                    "seq": self.tick_index,
                    "local_ts": _local_iso(self.clock()),
                    "utc_ts": _utc_iso(self.clock()),
                    "end_of_run": True,
                    "attempt": attempt,
                    "error": f"end_of_run_close: {exc}",
                }
                if action_record:
                    error_record["action"] = action_record
                self.error = f"end_of_run_close_failed: {exc}"
                if (not retry_safe or attempt >= 3) and not self.engine.core.fault_halted:
                    try:
                        code, payload = self.engine.mark_fault(
                            "PAPER_SHUTDOWN_CLOSE_FAILED", now=self.clock()
                        )
                        if code != 200:
                            self.error += f"; shutdown fault could not be recorded: {payload}"
                    except Exception as fault_error:
                        self.error += f"; shutdown fault could not be recorded: {fault_error}"
                self._record(ticks_file, error_record)
                if retry_safe and attempt < 3 and not self.engine.core.fault_halted:
                    self.sleep(self.cfg.poll_sec)
                    continue
                return


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
        dir_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def _atomic_write_jsonl(path: Path, records: Iterable[Dict[str, Any]]) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(_json_safe(record), allow_nan=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def run_paper_session(
    args: argparse.Namespace, *, stop_request: Optional[StopRequest] = None
) -> Dict[str, Any]:
    out_dir = Path(args.out_dir)
    with acquire_file_ownership([out_dir / "state.json", out_dir / "audit.jsonl"]) as ownership:
        return _run_paper_session_owned(args, ownership, stop_request)


def _run_paper_session_owned(
    args: argparse.Namespace, ownership: Any, stop_request: Optional[StopRequest]
) -> Dict[str, Any]:
    if not args.coin.strip() or not args.strategy_id.strip():
        raise ValueError("coin and strategy_id must be non-empty")
    if args.equity <= 0.0 or not math.isfinite(args.equity):
        raise ValueError("equity must be positive and finite")
    if args.duration <= 0.0 or args.poll_sec <= 0.0 or args.context_sec <= 0.0:
        raise ValueError("duration, poll_sec, and context_sec must be positive")
    if args.lookback_sec <= 0.0 or args.max_hold_sec <= 0.0:
        raise ValueError("lookback_sec and max_hold_sec must be positive")
    if args.fee_bps < 0.0 or not math.isfinite(args.fee_bps):
        raise ValueError("fee_bps must be finite and non-negative")
    if args.seed_days < 30 or args.timeout_sec <= 0.0:
        raise ValueError("seed_days must be at least 30 and timeout_sec must be positive")
    if args.horizon_days <= 0.0 or not math.isfinite(args.horizon_days):
        raise ValueError("horizon_days must be positive and finite")
    if args.stale_action_sec <= 0.0 or args.book_freshness_sec <= 0.0:
        raise ValueError("stale_action_sec and book_freshness_sec must be positive")
    if args.context_stale_sec <= 0.0:
        raise ValueError("context_stale_sec must be positive")
    max_feed_gap_sec = getattr(args, "max_feed_gap_sec", 60.0)
    if (
        isinstance(max_feed_gap_sec, bool)
        or not isinstance(max_feed_gap_sec, (int, float))
        or not math.isfinite(max_feed_gap_sec)
        or max_feed_gap_sec <= 0.0
    ):
        raise ValueError("max_feed_gap_sec must be positive and finite")
    if args.max_retries < 0 or args.backoff_base_sec <= 0.0 or args.backoff_max_sec <= 0.0:
        raise ValueError("retry and backoff parameters must be non-negative and positive")
    for field_name in (
        "duration",
        "poll_sec",
        "context_sec",
        "lookback_sec",
        "max_hold_sec",
        "timeout_sec",
        "stale_action_sec",
        "book_freshness_sec",
        "context_stale_sec",
        "backoff_base_sec",
        "backoff_max_sec",
    ):
        value = getattr(args, field_name)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"{field_name} must be finite")
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    state_path = out_dir / "state.json"
    audit_path = out_dir / "audit.jsonl"
    ticks_path = out_dir / "ticks.jsonl"
    summary_path = out_dir / "live_run_summary.json"
    execution_path = out_dir / "execution.jsonl"
    trades_path = out_dir / "trades.jsonl"
    reserved = (state_path, audit_path, ticks_path, summary_path, execution_path,
                trades_path, out_dir / "run.log", out_dir / "broker.json")
    if getattr(args, "clean", False):
        for stale in reserved:
            if stale.exists():
                stale.unlink()
    if any(path.exists() for path in reserved):
        raise FileExistsError(
            f"{out_dir} already contains a paper run; choose a fresh --out-dir"
        )

    # Local receive-time source immune to NTP step-backs during long live runs.
    clock = LocalMonotonicClock()
    client = HyperliquidPublicClient(
        timeout_sec=args.timeout_sec,
        max_retries=args.max_retries,
        base_backoff_sec=args.backoff_base_sec,
        max_backoff_sec=args.backoff_max_sec,
        clock=clock,
    )
    try:
        return _run_paper_session_with_client(args, ownership, clock, client, out_dir, stop_request)
    finally:
        client.close()


def _run_paper_session_with_client(
    args: argparse.Namespace,
    ownership: Any,
    clock: LocalMonotonicClock,
    client: HyperliquidPublicClient,
    out_dir: Path,
    stop_request: Optional[StopRequest],
) -> Dict[str, Any]:
    state_path = out_dir / "state.json"
    audit_path = out_dir / "audit.jsonl"
    ticks_path = out_dir / "ticks.jsonl"
    summary_path = out_dir / "live_run_summary.json"
    if stop_request is not None and stop_request.signal_number is not None:
        raise InterruptedError("stop requested during startup")
    status = client.fetch_status()
    if stop_request is not None and stop_request.signal_number is not None:
        raise InterruptedError("stop requested during startup")
    if not isinstance(status, dict) or "specialStatuses" not in status:
        raise ValueError("exchangeStatus is missing specialStatuses")
    special_statuses = status["specialStatuses"]
    if special_statuses is not None and not isinstance(special_statuses, list):
        raise ValueError("exchangeStatus specialStatuses must be null or a list")
    if special_statuses:
        raise RuntimeError(f"Hyperliquid reports a special exchange status: {status}")
    candles, candle_latency_ms = client.fetch_daily_candles(args.coin, days=args.seed_days)
    if stop_request is not None and stop_request.signal_number is not None:
        raise InterruptedError("stop requested during startup")

    engine = SidecarEngine(state_path, audit_path, clock=clock, _ownership=ownership)
    seed_now = clock()
    daily_returns = _seed_volatility(engine, candles, args.coin, seed_now)
    seed_volatility = engine.core.get_vol_state(args.coin)
    seed_sigma_fast = seed_volatility.sigma_fast
    seed_sigma_slow = seed_volatility.sigma_slow
    code, payload = engine.handle(
        "/register_sleeve",
        {"strategy_id": args.strategy_id, "equity": args.equity},
        now=seed_now,
    )
    if code != 200:
        raise RuntimeError(f"sleeve registration rejected: {payload}")

    cfg = PaperConfig(
        coin=args.coin,
        strategy_id=args.strategy_id,
        equity=args.equity,
        duration=args.duration,
        poll_sec=args.poll_sec,
        context_sec=args.context_sec,
        lookback_sec=args.lookback_sec,
        max_hold_sec=args.max_hold_sec,
        fee_bps=args.fee_bps,
        horizon_days=args.horizon_days,
        stale_action_sec=args.stale_action_sec,
        book_freshness_sec=args.book_freshness_sec,
        context_stale_sec=args.context_stale_sec,
        out_dir=out_dir,
        max_feed_gap_sec=getattr(args, "max_feed_gap_sec", 60.0),
    )
    session = PaperSession(engine, client, cfg, ticks_path, clock=clock, stop_request=stop_request)
    with closing(session):
        session.checkpoint_enabled = True
        session.checkpoint()
        session.run()

        report = analyze_audit_log(audit_path)
        print_report(report)
        if not report.chain_valid or report.numeric_errors or not report.total_events:
            raise RuntimeError("Paper audit is invalid, empty, or has incomplete numeric metrics")
        tamper_result = _tamper_test(audit_path)
        sleeve = engine.core.sleeves[args.strategy_id]
        spread_values = (tick["spread_bps"] for tick in session.ticks if "spread_bps" in tick)
        latency_values = (
            tick["book_latency_ms"] for tick in session.ticks if "book_latency_ms" in tick
        )
        context_latency_values = (
            tick["context_latency_ms"]
            for tick in session.ticks
            if tick.get("context_latency_ms") is not None
        )
        context_age_values = (
            tick["context_age_sec"]
            for tick in session.ticks
            if tick.get("context_age_sec") is not None
        )
        stress_values = (
            tick["market_stress_mult"]
            for tick in session.ticks
            if "market_stress_mult" in tick
        )
        sigma_values = (tick["sigma_eff"] for tick in session.ticks if "sigma_eff" in tick)

        def decision_prices(kind: str) -> Iterator[float]:
            return (tick["action"]["s_price"] for tick in session.ticks
                    if tick.get("action", {}).get("kind") == kind
                    and "s_price" in tick.get("action", {}))

        s_struct_values = (
            tick["action"]["s_struct"]
            for tick in session.ticks
            if tick.get("action") and isinstance(tick["action"].get("s_struct"), (int, float))
        )
        open_position = None
        if session.broker.position is not None:
            open_position = asdict(session.broker.position)
            open_position["entry_ts_local"] = _local_iso(session.broker.position.entry_ts)
        last_mid = _last_mid(session.ticks)
        trades_path = out_dir / "trades.jsonl"
        _atomic_write_jsonl(trades_path, session.trades)

        summary = {
            "run": {
                "started_local": _local_iso(session.started_at),
                "started_utc": _utc_iso(session.started_at),
                "ended_local": _local_iso(session.ended_at),
                "ended_utc": _utc_iso(session.ended_at),
                "requested_duration_sec": cfg.duration,
                "actual_duration_sec": round(session.ended_at - session.started_at, 3),
                "coin": cfg.coin,
                "strategy_id": cfg.strategy_id,
                "venue": "hyperliquid",
                "collateral": "USDC",
                "endpoint": INFO_URL,
                "public_read_only": True,
                "private_keys_used": False,
                "real_orders_placed": False,
                "error": session.error,
                "stop_signal": session.stop_signal,
            },
            "initialization": {
                "closed_daily_candles": len(candles),
                "daily_returns": len(daily_returns),
                "candle_latency_ms": round(candle_latency_ms, 3),
                "seed_via": "sidecar /seed_returns",
                "exchange_status": status,
                "sigma_fast": round(seed_sigma_fast, 10),
                "sigma_slow": round(seed_sigma_slow, 10),
            },
            "config": asdict(engine.core.cfg),
            "paper_assumptions": {
                "taker_fee_bps_per_side": cfg.fee_bps,
                "lookback_sec": cfg.lookback_sec,
                "max_hold_sec": cfg.max_hold_sec,
                "poll_sec": cfg.poll_sec,
                "context_refresh_sec": cfg.context_sec,
                "horizon_days": cfg.horizon_days,
                "stale_action_sec": cfg.stale_action_sec,
                "book_freshness_sec": cfg.book_freshness_sec,
                "context_stale_sec": cfg.context_stale_sec,
                "max_feed_gap_sec": cfg.max_feed_gap_sec,
                "fill_model": (
                    "displayed L2 book VWAP; quantities rounded down to polled szDecimals; "
                    "exits walk by target quantity; "
                    "partial exits retry on subsequent ticks"
                ),
                "funding_payments": (
                    "Unresolved settlement with open exposure halts at a crossed UTC "
                    "hour without booking a cashflow or advancing the cursor; the "
                    "public runner does not obtain a finalized rate and settlement oracle."
                ),
                "broker_ledger": "independent cash ledger updated by paper fills, fees, funding, and injected drift",
                "stress_spread_model": "latest accepted spread divided by median of up to 60 accepted spreads; 1.0 when unavailable",
                "stress_neutral_fields": {
                    "liq_wall_dist_pct": 0.15,
                },
            },
            "market": {
                "spread_bps": _stats(spread_values),
                "book_latency_ms": _stats(latency_values),
                "context_latency_ms": _stats(context_latency_values),
                "context_age_sec": _stats(context_age_values),
                "market_stress_mult": _stats(stress_values),
                "context_errors": session.context_errors,
                "stale_context_ticks": session.stale_context_ticks,
                "last_context": asdict(session.last_context)
                if session.last_context is not None
                else None,
            },
            "risk": {
                "sigma_eff": _stats(sigma_values),
                "latest_daily_return": session.latest_daily_return,
                "s_price_entry_decisions": _stats(decision_prices("entry")),
                "s_price_exit_decisions": _stats(decision_prices("exit")),
                "s_price_on_decisions": _stats(chain(decision_prices("entry"), decision_prices("exit"))),
                "s_struct_on_decisions": _stats(s_struct_values),
                "ticks": len(session.ticks),
                "stale_book_ticks": session.stale_book_ticks,
                "feed_rejected_ticks": session.feed_rejected_ticks,
                "feed_degraded": session.feed_degraded,
                "feed_last_error": session.feed_last_error,
                "max_observed_feed_gap_sec": round(session.max_observed_feed_gap_sec, 3),
                "pending_expired": session.pending_expired,
                "canary_events": report.canary_triggers,
                "canary_fill_entries": report.canary_fill_entries,
                "stale_rejects": report.stale_rejects,
                "recon_halts": report.recon_halts,
                "final_sleeve_equity": round(sleeve.equity, 8),
                "final_canary": sleeve.in_canary,
                "final_floor": round(sleeve.floor, 8),
            },
            "broker": {
                "independent": True,
                "cash": round(session.broker.cash, 8),
                "drift_total": round(session.broker.drift_total, 8),
                "funding_total": round(session.broker.funding_total, 8),
                "funding_fills": session.funding_fills,
                "confirmed_equity": round(
                    session.broker.confirmed_equity(last_mid), 8
                )
                if last_mid is not None
                else None,
                "core_sleeve_equity": round(sleeve.equity, 8),
                "ledger_gap": round(session.broker.cash - sleeve.equity, 8),
                "recon_mismatch": engine.core.recon_mismatch,
            },
            "http": {
                "requests": client.request_attempt_count,
                "successful_responses": client.request_count,
                "retries": client.retry_count,
                "reconnects": client.reconnect_count,
                "failure_counts": getattr(client, "http_failure_counts", None),
                "last_failure": getattr(client, "last_http_failure", None),
                "last_latency_ms": round(client.last_latency_ms, 3),
                "connection_reuse": True,
                "max_retries": args.max_retries,
                "backoff_base_sec": args.backoff_base_sec,
                "backoff_max_sec": args.backoff_max_sec,
            },
            "trades": {
                **_trade_summary(session.trades),
                "max_drawdown_pct": round(_max_drawdown(session.equity_curve) * 100.0, 6),
                "open_position": open_position,
                "records_path": str(trades_path),
                "entry_levels_consumed": _stats(
                    (trade["entry_levels_consumed"] for trade in session.trades)
                ),
                "exit_levels_consumed": _stats(
                    (trade["exit_levels_consumed"] for trade in session.trades)
                ),
            },
            "forensics": asdict(report),
            "tamper_test": tamper_result,
            "artifacts": {
                "state": str(state_path),
                "audit": str(audit_path),
                "ticks": str(ticks_path),
                "execution": str(out_dir / "execution.jsonl") if (out_dir / "execution.jsonl").exists() else None,
                "summary": str(summary_path),
            },
        }
        _atomic_write_text(
            summary_path, json.dumps(_json_safe(summary), indent=2, allow_nan=False) + "\n"
        )
        session.checkpoint(finished=True)
        print(f"Saved paper-run summary to {summary_path}", flush=True)
        if session.error is not None:
            raise RuntimeError(session.error)
        return summary


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run a public-data Hyperliquid paper session through RiskCore and Forensics"
    )
    parser.add_argument("--coin", default="BTC")
    parser.add_argument("--strategy-id", default="paper_btc_momentum")
    parser.add_argument("--equity", type=float, default=10000.0)
    parser.add_argument("--duration", type=float, default=900.0)
    parser.add_argument("--poll-sec", type=float, default=2.0)
    parser.add_argument("--context-sec", type=float, default=10.0)
    parser.add_argument("--lookback-sec", type=float, default=300.0)
    parser.add_argument("--max-hold-sec", type=float, default=120.0)
    parser.add_argument("--fee-bps", type=float, default=5.0)
    parser.add_argument("--horizon-days", type=float, default=1.0)
    parser.add_argument("--seed-days", type=int, default=130)
    parser.add_argument("--timeout-sec", type=float, default=10.0)
    parser.add_argument("--stale-action-sec", type=float, default=10.0)
    parser.add_argument("--book-freshness-sec", type=float, default=5.0)
    parser.add_argument("--context-stale-sec", type=float, default=60.0)
    parser.add_argument("--max-feed-gap-sec", type=float, default=60.0)
    parser.add_argument("--max-retries", type=int, default=3)
    parser.add_argument("--backoff-base-sec", type=float, default=0.5)
    parser.add_argument("--backoff-max-sec", type=float, default=8.0)
    parser.add_argument("--out-dir", default="artifacts/live_latest")
    parser.add_argument("--clean", action="store_true", help="purge prior raw run files in --out-dir first")
    args = parser.parse_args()
    stop_request = StopRequest()
    previous_handlers: Dict[int, Any] = {}
    try:
        for signal_number in (signal.SIGINT, signal.SIGTERM):
            previous_handlers[signal_number] = signal.signal(signal_number, stop_request.handle)
        run_paper_session(args, stop_request=stop_request)
    finally:
        for signal_number, handler in previous_handlers.items():
            signal.signal(signal_number, handler)


if __name__ == "__main__":
    main()
