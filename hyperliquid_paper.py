"""Thin Hyperliquid public-data paper runner for the market-agnostic RiskCore.

The module is deliberately an adapter edge:
  - Hyperliquid request/response shapes stay here.
  - RiskCore receives only generic positions, intents, fills, returns, and stress multipliers.
  - No private keys, authenticated endpoints, or real order placement are used.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from forensics import analyze_audit_log, print_report
from market_stress import CryptoMarketTelemetry, compute_crypto_stress_mult
from risk_core import Position
from sidecar import SidecarEngine


INFO_URL = "https://api.hyperliquid.xyz/info"


def _local_iso(ts: float) -> str:
    return datetime.fromtimestamp(ts).astimezone().isoformat()


def _utc_iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def _json_safe(value: Any) -> Any:
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "Infinity" if value > 0 else "-Infinity"
        return value
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def _stats(values: Sequence[float]) -> Dict[str, Any]:
    if not values:
        return {"n": 0}
    ordered = sorted(float(value) for value in values)
    return {
        "n": len(ordered),
        "min": round(ordered[0], 6),
        "median": round(statistics.median(ordered), 6),
        "p95": round(ordered[min(len(ordered) - 1, int(0.95 * (len(ordered) - 1)))], 6),
        "max": round(ordered[-1], 6),
        "mean": round(statistics.fmean(ordered), 6),
    }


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


@dataclass(frozen=True)
class PaperFill:
    side: str
    price: float
    qty: float
    notional: float
    filled: bool
    partial: bool
    levels_consumed: int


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
    exit_qty: float = 0.0
    exit_notional: float = 0.0
    exit_fee: float = 0.0
    gross_pnl: float = 0.0
    exit_slippage_bps_sum: float = 0.0
    exit_fills: int = 0


class HyperliquidPublicClient:
    def __init__(self, timeout_sec: float = 10.0) -> None:
        self.timeout_sec = timeout_sec

    def _post(self, payload: Dict[str, Any]) -> Tuple[Any, float]:
        started = time.perf_counter()
        request = urllib.request.Request(
            INFO_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "User-Agent": "inverse-fragility-paper-audit/1.0",
            },
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=self.timeout_sec) as response:
            data = json.load(response)
        return data, (time.perf_counter() - started) * 1000.0

    def fetch_status(self) -> Dict[str, Any]:
        data, latency_ms = self._post({"type": "exchangeStatus"})
        if not isinstance(data, dict):
            raise ValueError("exchangeStatus returned a non-object")
        data["_latency_ms"] = latency_ms
        return data

    def fetch_book(self, coin: str) -> BookSnapshot:
        data, latency_ms = self._post({"type": "l2Book", "coin": coin})
        received_at = time.time()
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
                price = float(level["px"])
                size = float(level["sz"])
                if not math.isfinite(price) or not math.isfinite(size) or price <= 0.0 or size <= 0.0:
                    raise ValueError("l2Book contains a non-positive or non-finite level")
                parsed.append((price, size))
            return tuple(parsed)

        bids = parse_levels(levels[0])
        asks = parse_levels(levels[1])
        if not bids or not asks:
            raise ValueError("l2Book returned an empty side")
        bid = bids[0][0]
        ask = asks[0][0]
        if bid >= ask:
            raise ValueError("l2Book is crossed or locked")
        mid = 0.5 * (bid + ask)
        spread_bps = (ask - bid) / mid * 10_000.0
        return BookSnapshot(
            coin=coin,
            exchange_time_ms=int(data["time"]),
            received_at=received_at,
            bid=bid,
            ask=ask,
            mid=mid,
            spread_bps=spread_bps,
            bids=bids,
            asks=asks,
            latency_ms=latency_ms,
        )

    def fetch_context(self, coin: str) -> MarketContext:
        data, latency_ms = self._post({"type": "metaAndAssetCtxs"})
        received_at = time.time()
        if not isinstance(data, list) or len(data) != 2:
            raise ValueError("metaAndAssetCtxs returned an unexpected payload")
        meta, contexts = data
        universe = meta.get("universe") if isinstance(meta, dict) else None
        if not isinstance(universe, list) or not isinstance(contexts, list):
            raise ValueError("metaAndAssetCtxs is missing universe or contexts")
        index = next(
            (i for i, asset in enumerate(universe) if isinstance(asset, dict) and asset.get("name") == coin),
            None,
        )
        if index is None or index >= len(contexts):
            raise ValueError(f"metaAndAssetCtxs does not contain {coin}")
        raw = contexts[index]
        mark_px = float(raw["markPx"])
        mid_px = float(raw["midPx"])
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
        telemetry = CryptoMarketTelemetry(
            oi_to_spot_ratio=oi_to_volume,
            abs_funding_annual=abs_funding_annual,
            spread_vs_normal=1.0,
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
        )

    def fetch_daily_candles(self, coin: str, days: int = 130) -> Tuple[List[Dict[str, Any]], float]:
        now_ms = int(time.time() * 1000)
        data, latency_ms = self._post(
            {
                "type": "candleSnapshot",
                "req": {
                    "coin": coin,
                    "interval": "1d",
                    "startTime": now_ms - days * 86_400_000,
                    "endTime": now_ms,
                },
            }
        )
        if not isinstance(data, list):
            raise ValueError("candleSnapshot returned a non-list")
        closed = [candle for candle in data if isinstance(candle, dict) and int(candle["T"]) < now_ms]
        closed.sort(key=lambda candle: int(candle["t"]))
        if len(closed) < 30:
            raise ValueError("fewer than 30 closed daily candles returned")
        return closed, latency_ms


def simulate_market_fill(
    levels: Sequence[Tuple[float, float]],
    order_side: str,
    desired_notional: float,
) -> PaperFill:
    if order_side not in ("long", "short"):
        raise ValueError("order_side must be 'long' or 'short'")
    if not math.isfinite(desired_notional) or desired_notional <= 0.0:
        raise ValueError("desired_notional must be positive and finite")
    remaining = desired_notional
    qty = 0.0
    cost = 0.0
    consumed = 0
    for price, size in levels:
        if remaining <= 1e-9:
            break
        if not math.isfinite(price) or not math.isfinite(size) or price <= 0.0 or size <= 0.0:
            continue
        level_notional = price * size
        take = min(remaining, level_notional)
        qty += take / price
        cost += take
        remaining -= take
        consumed += 1
    if qty <= 1e-12:
        return PaperFill(order_side, 0.0, 0.0, 0.0, False, False, consumed)
    return PaperFill(
        side=order_side,
        price=cost / qty,
        qty=qty,
        notional=cost,
        filled=True,
        partial=remaining > 1e-6,
        levels_consumed=consumed,
    )


def momentum_bps(history: Sequence[Tuple[float, float]], lookback_sec: float) -> Optional[float]:
    if len(history) < 2 or lookback_sec <= 0.0:
        return None
    now_ts, now_mid = history[-1]
    target = now_ts - lookback_sec
    older: Optional[Tuple[float, float]] = None
    for ts, mid in reversed(history[:-1]):
        if ts <= target:
            older = (ts, mid)
            break
    if older is None or older[1] <= 0.0:
        return None
    return (now_mid / older[1] - 1.0) * 10_000.0


def _seed_volatility(engine: SidecarEngine, candles: Sequence[Dict[str, Any]], coin: str) -> List[float]:
    returns: List[float] = []
    for previous, current in zip(candles, candles[1:]):
        previous_close = float(previous["c"])
        current_close = float(current["c"])
        if previous_close <= 0.0 or current_close <= 0.0:
            raise ValueError("daily candle close must be positive")
        returns.append(current_close / previous_close - 1.0)
    engine.core.observe_returns(coin, returns)
    return returns


def _position_mark(position: Optional[PaperPosition], mid: float) -> Tuple[float, float]:
    if position is None:
        return 0.0, 0.0
    if position.side == "long":
        unrealized = position.qty * (mid - position.entry_price)
    else:
        unrealized = position.qty * (position.entry_price - mid)
    return position.qty * mid, unrealized


def _snapshot(
    engine: SidecarEngine,
    book: BookSnapshot,
    position: Optional[PaperPosition],
    coin: str,
    strategy_id: str,
    stress_mult: float,
) -> Tuple[float, float]:
    notional, unrealized = _position_mark(position, book.mid)
    positions = []
    if position is not None and notional > 0.0:
        positions.append(
            Position(
                strategy_id=strategy_id,
                asset=coin,
                venue="hyperliquid",
                collateral="USDC",
                side=position.side,
                notional=notional,
                horizon_days=1.0,
            )
        )
    confirmed_equity = engine.core.sleeves[strategy_id].equity + unrealized
    if confirmed_equity < 0.0:
        raise RuntimeError("paper equity became negative; refusing to fabricate a solvent snapshot")
    engine.handle(
        "/snapshot",
        {
            "timestamp": book.received_at,
            "total_equity": confirmed_equity,
            "positions": [asdict(item) for item in positions],
            "sleeve_unrealized_pnl": {strategy_id: unrealized},
            "market_stress_mult": stress_mult,
        },
    )
    return confirmed_equity, unrealized


def _apply_entry(
    engine: SidecarEngine,
    book: BookSnapshot,
    decision: Dict[str, Any],
    side: str,
    decision_mid: float,
    coin: str,
    strategy_id: str,
    fee_rate: float,
) -> Optional[PaperPosition]:
    levels = book.asks if side == "long" else book.bids
    fill = simulate_market_fill(levels, side, float(decision["approved_notional"]))
    if not fill.filled:
        engine.handle("/cancel", {"order_id": decision["order_id"], "now": book.received_at})
        return None
    entry_fee = fill.notional * fee_rate
    engine.handle(
        "/fill",
        {
            "order_id": decision["order_id"],
            "strategy_id": strategy_id,
            "realized_pnl": -entry_fee,
            "raw_return": 0.0,
            "timestamp": book.received_at,
            "expected_price": decision_mid,
            "actual_price": fill.price,
            "asset": coin,
            "side": side,
            "is_close": False,
            "counts_for_canary": False,
        },
    )
    slippage_bps = (
        (fill.price / decision_mid - 1.0) * 10_000.0
        if side == "long"
        else (decision_mid - fill.price) / decision_mid * 10_000.0
    )
    return PaperPosition(
        side=side,
        qty=fill.qty,
        initial_qty=fill.qty,
        entry_price=fill.price,
        initial_notional=fill.notional,
        initial_fee=entry_fee,
        entry_mid=decision_mid,
        entry_ts=book.received_at,
        entry_slippage_bps=slippage_bps,
    )


def _apply_exit(
    engine: SidecarEngine,
    book: BookSnapshot,
    position: PaperPosition,
    decision_mid: float,
    coin: str,
    strategy_id: str,
    fee_rate: float,
    reason: str,
) -> Tuple[Optional[PaperPosition], Optional[Dict[str, Any]]]:
    exit_side = "short" if position.side == "long" else "long"
    levels = book.bids if position.side == "long" else book.asks
    execution_reference = book.bid if position.side == "long" else book.ask
    desired_notional = position.qty * execution_reference
    fill = simulate_market_fill(levels, exit_side, desired_notional)
    if not fill.filled:
        return position, None

    filled_qty = min(fill.qty, position.qty)
    fill_notional = filled_qty * fill.price
    gross_pnl = (
        filled_qty * (fill.price - position.entry_price)
        if position.side == "long"
        else filled_qty * (position.entry_price - fill.price)
    )
    exit_fee = fill_notional * fee_rate
    net_pnl = gross_pnl - exit_fee
    # The entry fee was realized when the position opened. Allocate it pro rata so
    # the return reported to the Canary ledger is net of the full round trip.
    entry_fee_alloc = position.initial_fee * filled_qty / max(position.initial_qty, 1e-12)
    raw_return = (net_pnl - entry_fee_alloc) / max(filled_qty * position.entry_price, 1e-12)
    qty_before = position.qty
    is_final = (qty_before - filled_qty) <= 1e-12
    marked_unrealized = engine.core.sleeves[strategy_id].unrealized_pnl
    released = marked_unrealized if is_final else marked_unrealized * (filled_qty / max(qty_before, 1e-12))
    engine.handle(
        "/fill",
        {
            "order_id": None,
            "strategy_id": strategy_id,
            "realized_pnl": net_pnl,
            "raw_return": raw_return,
            "timestamp": book.received_at,
            "expected_price": decision_mid,
            "actual_price": fill.price,
            "asset": coin,
            "side": exit_side,
            "is_close": True,
            "counts_for_canary": is_final,
            "released_unrealized_pnl": released,
        },
    )
    exit_slippage_bps = (
        (decision_mid - fill.price) / decision_mid * 10_000.0
        if position.side == "long"
        else (fill.price / decision_mid - 1.0) * 10_000.0
    )
    position.qty = max(0.0, position.qty - filled_qty)
    position.exit_qty += filled_qty
    position.exit_notional += fill_notional
    position.exit_fee += exit_fee
    position.gross_pnl += gross_pnl
    position.exit_slippage_bps_sum += exit_slippage_bps
    position.exit_fills += 1

    if position.qty > 1e-12:
        return position, None

    total_net = position.gross_pnl - position.initial_fee - position.exit_fee
    trade = {
        "side": position.side,
        "entry_ts": _local_iso(position.entry_ts),
        "exit_ts": _local_iso(book.received_at),
        "hold_sec": round(book.received_at - position.entry_ts, 3),
        "entry_price": position.entry_price,
        "exit_vwap": round(position.exit_notional / max(position.exit_qty, 1e-12), 6),
        "entry_notional": round(position.initial_notional, 6),
        "exit_notional": round(position.exit_notional, 6),
        "entry_slippage_bps": round(position.entry_slippage_bps, 6),
        "exit_slippage_bps": round(
            position.exit_slippage_bps_sum / max(position.exit_fills, 1), 6
        ),
        "gross_pnl": round(position.gross_pnl, 8),
        "fees": round(position.initial_fee + position.exit_fee, 8),
        "net_pnl": round(total_net, 8),
        "return_pct": round(total_net / max(position.initial_notional, 1e-12) * 100.0, 6),
        "exit_reason": reason,
        "partial_exit_fills": position.exit_fills,
    }
    return None, trade


def _tamper_test(audit_path: Path) -> Dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        tampered_path = Path(tmp) / "audit_tampered.jsonl"
        lines = audit_path.read_text(encoding="utf-8").splitlines()
        tampered = list(lines)
        changed = False
        for index, line in enumerate(tampered):
            record = json.loads(line)
            if record.get("event") == "fill":
                record["realized_pnl"] = float(record.get("realized_pnl", 0.0)) + 1.0
                tampered[index] = json.dumps(record, sort_keys=True, ensure_ascii=False)
                changed = True
                break
        if not changed:
            tampered.append('{"event":"fill","realized_pnl":999}')
        tampered_path.write_text("\n".join(tampered) + "\n", encoding="utf-8")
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


def run_paper_session(args: argparse.Namespace) -> Dict[str, Any]:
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
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    state_path = out_dir / "state.json"
    audit_path = out_dir / "audit.jsonl"
    ticks_path = out_dir / "ticks.jsonl"
    summary_path = out_dir / "live_run_summary.json"
    if state_path.exists() or audit_path.exists() or ticks_path.exists():
        raise FileExistsError(
            f"{out_dir} already contains a paper run; choose a fresh --out-dir"
        )

    client = HyperliquidPublicClient(timeout_sec=args.timeout_sec)
    status = client.fetch_status()
    if status.get("specialStatuses"):
        raise RuntimeError(f"Hyperliquid reports a special exchange status: {status}")
    candles, candle_latency_ms = client.fetch_daily_candles(args.coin, days=args.seed_days)

    engine = SidecarEngine(state_path, audit_path)
    daily_returns = _seed_volatility(engine, candles, args.coin)
    engine.handle(
        "/register_sleeve",
        {
            "strategy_id": args.strategy_id,
            "equity": args.equity,
            "now": time.time(),
        },
    )

    started_at = time.time()
    deadline = started_at + args.duration
    fee_rate = args.fee_bps / 10_000.0
    history: List[Tuple[float, float]] = []
    ticks: List[Dict[str, Any]] = []
    trades: List[Dict[str, Any]] = []
    equity_curve: List[float] = []
    position: Optional[PaperPosition] = None
    pending_action: Optional[Dict[str, Any]] = None
    last_context: Optional[MarketContext] = None
    last_context_at = 0.0
    last_exchange_time_ms = 0
    last_progress = 0.0
    error: Optional[str] = None
    tick_index = 0

    with open(ticks_path, "w", encoding="utf-8") as ticks_file:
        try:
            while time.time() < deadline:
                tick_index += 1
                tick_started = time.time()
                try:
                    book = client.fetch_book(args.coin)
                except Exception as exc:
                    record = {
                        "seq": tick_index,
                        "local_ts": _local_iso(time.time()),
                        "utc_ts": _utc_iso(time.time()),
                        "error": f"book_fetch: {exc}",
                    }
                    ticks.append(record)
                    ticks_file.write(json.dumps(_json_safe(record), allow_nan=False) + "\n")
                    ticks_file.flush()
                    time.sleep(max(0.0, args.poll_sec - (time.time() - tick_started)))
                    continue

                if book.exchange_time_ms < last_exchange_time_ms:
                    record = {
                        "seq": tick_index,
                        "local_ts": _local_iso(book.received_at),
                        "utc_ts": _utc_iso(book.received_at),
                        "error": "out_of_order_book",
                        "exchange_time_ms": book.exchange_time_ms,
                    }
                    ticks.append(record)
                    ticks_file.write(json.dumps(_json_safe(record), allow_nan=False) + "\n")
                    ticks_file.flush()
                    time.sleep(max(0.0, args.poll_sec - (time.time() - tick_started)))
                    continue
                last_exchange_time_ms = book.exchange_time_ms
                history.append((book.received_at, book.mid))

                if last_context is None or book.received_at - last_context_at >= args.context_sec:
                    try:
                        last_context = client.fetch_context(args.coin)
                        last_context_at = book.received_at
                    except Exception as exc:
                        if last_context is None:
                            raise RuntimeError(f"initial market context failed: {exc}") from exc
                stress_mult = last_context.stress_mult if last_context is not None else 1.0
                confirmed_equity, unrealized = _snapshot(
                    engine,
                    book,
                    position,
                    args.coin,
                    args.strategy_id,
                    stress_mult,
                )
                equity_curve.append(confirmed_equity)

                action_record: Dict[str, Any] = {}
                if pending_action is not None:
                    if pending_action["kind"] == "entry":
                        if position is None:
                            decision = engine.handle(
                                "/evaluate",
                                {
                                    "now": book.received_at,
                                    "intent": {
                                        "strategy_id": args.strategy_id,
                                        "asset": args.coin,
                                        "venue": "hyperliquid",
                                        "collateral": "USDC",
                                        "side": pending_action["side"],
                                        "desired_notional": engine.core.sleeves[args.strategy_id].equity,
                                        "horizon_days": 1.0,
                                    },
                                },
                            )[1]
                            action_record = {
                                "kind": "entry",
                                "action": decision["action"],
                                "reason": decision["reason"],
                                "s_price": decision["s_price"],
                                "s_struct": decision["s_struct"],
                                "approved_notional": decision["approved_notional"],
                            }
                            if decision["action"] in ("ALLOW", "RESIZE", "CANARY"):
                                position = _apply_entry(
                                    engine,
                                    book,
                                    decision,
                                    pending_action["side"],
                                    pending_action["decision_mid"],
                                    args.coin,
                                    args.strategy_id,
                                    fee_rate,
                                )
                    else:
                        if position is not None:
                            exit_side = "short" if position.side == "long" else "long"
                            decision = engine.handle(
                                "/evaluate",
                                {
                                    "now": book.received_at,
                                    "intent": {
                                        "strategy_id": args.strategy_id,
                                        "asset": args.coin,
                                        "venue": "hyperliquid",
                                        "collateral": "USDC",
                                        "side": exit_side,
                                        "desired_notional": position.qty * book.mid,
                                        "horizon_days": 1.0,
                                        "reduce_only": True,
                                    },
                                },
                            )[1]
                            action_record = {
                                "kind": "exit",
                                "action": decision["action"],
                                "reason": decision["reason"],
                                "s_price": decision["s_price"],
                                "s_struct": decision["s_struct"],
                                "approved_notional": decision["approved_notional"],
                                "exit_reason": pending_action["exit_reason"],
                            }
                            position, trade = _apply_exit(
                                engine,
                                book,
                                position,
                                pending_action["decision_mid"],
                                args.coin,
                                args.strategy_id,
                                fee_rate,
                                pending_action["exit_reason"],
                            )
                            if trade is not None:
                                trades.append(trade)
                    pending_action = None

                momentum = momentum_bps(history, args.lookback_sec)
                threshold_bps = 2.0 * args.fee_bps + book.spread_bps
                if pending_action is None:
                    if position is not None:
                        if momentum is not None and (
                            (position.side == "long" and momentum < 0.0)
                            or (position.side == "short" and momentum > 0.0)
                        ):
                            pending_action = {
                                "kind": "exit",
                                "exit_reason": "MOMENTUM_FLIP",
                                "decision_mid": book.mid,
                                "decision_ts": book.received_at,
                            }
                        elif book.received_at - position.entry_ts >= args.max_hold_sec:
                            pending_action = {
                                "kind": "exit",
                                "exit_reason": "MAX_HOLD",
                                "decision_mid": book.mid,
                                "decision_ts": book.received_at,
                            }
                    elif momentum is not None and abs(momentum) >= threshold_bps:
                        pending_action = {
                            "kind": "entry",
                            "side": "long" if momentum > 0.0 else "short",
                            "decision_mid": book.mid,
                            "decision_ts": book.received_at,
                        }

                sleeve = engine.core.sleeves[args.strategy_id]
                record = {
                    "seq": tick_index,
                    "local_ts": _local_iso(book.received_at),
                    "utc_ts": _utc_iso(book.received_at),
                    "exchange_time_ms": book.exchange_time_ms,
                    "exchange_clock_skew_ms": round(book.exchange_time_ms - book.received_at * 1000.0, 3),
                    "book_latency_ms": round(book.latency_ms, 3),
                    "bid": book.bid,
                    "ask": book.ask,
                    "mid": book.mid,
                    "spread_bps": round(book.spread_bps, 6),
                    "market_stress_mult": stress_mult,
                    "funding_hourly": last_context.funding_hourly if last_context else None,
                    "oi_to_volume": last_context.oi_to_volume if last_context else None,
                    "confirmed_equity": round(confirmed_equity, 8),
                    "unrealized_pnl": round(unrealized, 8),
                    "sleeve_equity": round(sleeve.equity, 8),
                    "sleeve_canary": sleeve.in_canary,
                    "position_side": position.side if position else None,
                    "position_qty": round(position.qty, 12) if position else 0.0,
                    "momentum_bps": round(momentum, 6) if momentum is not None else None,
                    "entry_threshold_bps": round(threshold_bps, 6),
                    "sigma_eff": round(engine.core.sigma_eff(args.coin, 1.0), 10),
                    "action": action_record,
                    "pending_action": pending_action,
                }
                ticks.append(record)
                ticks_file.write(json.dumps(_json_safe(record), allow_nan=False) + "\n")
                ticks_file.flush()

                if book.received_at - last_progress >= 30.0:
                    last_progress = book.received_at
                    print(
                        f"[paper] {_local_iso(book.received_at)} "
                        f"mid={book.mid:.2f} spread={book.spread_bps:.3f}bps "
                        f"stress={stress_mult:.3f} equity={confirmed_equity:.2f} "
                        f"position={position.side if position else 'flat'} "
                        f"trades={len(trades)}",
                        flush=True,
                    )
                time.sleep(max(0.0, args.poll_sec - (time.time() - tick_started)))

            if position is not None:
                try:
                    final_book = client.fetch_book(args.coin)
                    _snapshot(
                        engine,
                        final_book,
                        position,
                        args.coin,
                        args.strategy_id,
                        last_context.stress_mult if last_context else 1.0,
                    )
                    decision = engine.handle(
                        "/evaluate",
                        {
                            "now": final_book.received_at,
                            "intent": {
                                "strategy_id": args.strategy_id,
                                "asset": args.coin,
                                "venue": "hyperliquid",
                                "collateral": "USDC",
                                "side": "short" if position.side == "long" else "long",
                                "desired_notional": position.qty * final_book.mid,
                                "horizon_days": 1.0,
                                "reduce_only": True,
                            },
                        },
                    )[1]
                    position, trade = _apply_exit(
                        engine,
                        final_book,
                        position,
                        final_book.mid,
                        args.coin,
                        args.strategy_id,
                        fee_rate,
                        "END_OF_RUN",
                    )
                    if trade is not None:
                        trades.append(trade)
                    _snapshot(
                        engine,
                        final_book,
                        position,
                        args.coin,
                        args.strategy_id,
                        last_context.stress_mult if last_context else 1.0,
                    )
                    equity_curve.append(engine.core.sleeves[args.strategy_id].equity)
                except Exception as exc:
                    error = f"end_of_run_close_failed: {exc}"
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        finally:
            ended_at = time.time()

    report = analyze_audit_log(audit_path)
    print_report(report)
    tamper_result = _tamper_test(audit_path)
    sleeve = engine.core.sleeves[args.strategy_id]
    spread_values = [tick["spread_bps"] for tick in ticks if "spread_bps" in tick]
    latency_values = [tick["book_latency_ms"] for tick in ticks if "book_latency_ms" in tick]
    stress_values = [tick["market_stress_mult"] for tick in ticks if "market_stress_mult" in tick]
    sigma_values = [tick["sigma_eff"] for tick in ticks if "sigma_eff" in tick]
    s_price_values = [
        tick["action"]["s_price"]
        for tick in ticks
        if tick.get("action") and isinstance(tick["action"].get("s_price"), (int, float))
    ]
    s_struct_values = [
        tick["action"]["s_struct"]
        for tick in ticks
        if tick.get("action") and isinstance(tick["action"].get("s_struct"), (int, float))
    ]
    open_position = None
    if position is not None:
        open_position = asdict(position)
        open_position["entry_ts_local"] = _local_iso(position.entry_ts)

    summary = {
        "run": {
            "started_local": _local_iso(started_at),
            "started_utc": _utc_iso(started_at),
            "ended_local": _local_iso(ended_at),
            "ended_utc": _utc_iso(ended_at),
            "requested_duration_sec": args.duration,
            "actual_duration_sec": round(ended_at - started_at, 3),
            "coin": args.coin,
            "strategy_id": args.strategy_id,
            "venue": "hyperliquid",
            "collateral": "USDC",
            "endpoint": INFO_URL,
            "public_read_only": True,
            "private_keys_used": False,
            "real_orders_placed": False,
            "error": error,
        },
        "initialization": {
            "closed_daily_candles": len(candles),
            "daily_returns": len(daily_returns),
            "candle_latency_ms": round(candle_latency_ms, 3),
            "exchange_status": status,
            "sigma_fast": round(engine.core.vols[args.coin].sigma_fast, 10),
            "sigma_slow": round(engine.core.vols[args.coin].sigma_slow, 10),
        },
        "config": asdict(engine.core.cfg),
        "paper_assumptions": {
            "taker_fee_bps_per_side": args.fee_bps,
            "lookback_sec": args.lookback_sec,
            "max_hold_sec": args.max_hold_sec,
            "poll_sec": args.poll_sec,
            "context_refresh_sec": args.context_sec,
            "horizon_days": 1.0,
            "fill_model": "displayed L2 book VWAP; partial fill when displayed depth is insufficient",
            "funding_payments": "not simulated",
            "stress_neutral_fields": {
                "spread_vs_normal": 1.0,
                "liq_wall_dist_pct": 0.15,
            },
        },
        "market": {
            "spread_bps": _stats(spread_values),
            "book_latency_ms": _stats(latency_values),
            "market_stress_mult": _stats(stress_values),
            "last_context": asdict(last_context) if last_context is not None else None,
        },
        "risk": {
            "sigma_eff": _stats(sigma_values),
            "s_price_on_decisions": _stats(s_price_values),
            "s_struct_on_decisions": _stats(s_struct_values),
            "ticks": len(ticks),
            "canary_events": report.canary_triggers,
            "stale_rejects": report.stale_rejects,
            "recon_halts": report.recon_halts,
            "final_sleeve_equity": round(sleeve.equity, 8),
            "final_canary": sleeve.in_canary,
            "final_floor": round(sleeve.floor, 8),
        },
        "trades": {
            **_trade_summary(trades),
            "max_drawdown_pct": round(_max_drawdown(equity_curve) * 100.0, 6),
            "open_position": open_position,
            "records": trades,
        },
        "forensics": asdict(report),
        "tamper_test": tamper_result,
        "artifacts": {
            "state": str(state_path),
            "audit": str(audit_path),
            "ticks": str(ticks_path),
            "summary": str(summary_path),
        },
    }
    summary_path.write_text(
        json.dumps(_json_safe(summary), indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    print(f"Saved paper-run summary to {summary_path}", flush=True)
    if error is not None:
        raise RuntimeError(error)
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
    parser.add_argument("--seed-days", type=int, default=130)
    parser.add_argument("--timeout-sec", type=float, default=10.0)
    parser.add_argument("--out-dir", default="live_run")
    args = parser.parse_args()
    run_paper_session(args)


if __name__ == "__main__":
    main()
