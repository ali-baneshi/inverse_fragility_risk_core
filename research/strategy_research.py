"""Path A: 5-stage anti-self-deception study on real Hyperliquid public data.

Stage 1  Causal hypotheses are fixed in ``HYPOTHESES`` before any parameter run.
Stage 2  Chronological 70/30 split; every IS trial counts toward ``M``.
Stage 3  Plateau, 2x friction, sibling-asset transfer, top-3 removal (IS only).
Stage 4  IS-only X-Ray + deployment plan; one-shot holdout X-Ray diagnostic.
Stage 5  Holdout replay through the checked-out RiskCore / SidecarEngine /
         Forensics stack, raw vs protected, plus an isolated dual-sleeve run.

Everything runs offline from ``research/data`` (see ``fetch_public_data.py``).
Standard library only.

    python3 research/strategy_research.py
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from inverse_fragility.forensics import analyze_audit_log
from inverse_fragility.file_ownership import acquire_file_ownership
from inverse_fragility.json_utils import json_safe as _json_safe
from examples.pipeline_demo import derive_deployment_plan
from inverse_fragility.risk_core import Position, RiskConfig
from inverse_fragility.sidecar import SidecarEngine
from inverse_fragility.xray import run_xray
from research.fetch_public_data import DAY_MS, HOUR_MS, validate_funding, verify_snapshot

DATA_DIR = Path(__file__).resolve().parent / "data"
RESULTS_DIR = Path(__file__).resolve().parent / "results"
COINS = ("BTC", "ETH", "SOL")
IS_FRACTION = 0.70
FEE_BPS = 5.0
SLIP_BPS = 2.0
CARRY_BASIS_SHOCK_BPS = 10.0
BASIS_SHOCK_SENSITIVITY_BPS = (10.0, 50.0, 100.0)
# Hyperliquid moved to an hourly funding schedule on 2023-06-08.  Carry is
# split on its own valid funding window from that day so every complete day
# has 24 hourly records and no schedule-change distortion leaks in.
CARRY_START_DAY = "2023-06-08"
RUIN_DD = 0.25
TREND_ENTRY = (14, 20, 26)
TREND_EXIT = (7, 10, 13)
CARRY_ENTRY_ANN = (0.105, 0.15, 0.195)
CARRY_EXIT_ANN = (0.035, 0.05, 0.065)
M_TRIALS = len(TREND_ENTRY) * len(TREND_EXIT) + len(CARRY_ENTRY_ANN) * len(CARRY_EXIT_ANN)
START_EQUITY = 5000.0
DAY_SEC = 86_400.0

HYPOTHESES = {
    "trend_convex": (
        "Delayed multi-day trend waves driven by late FOMO and forced capitulation: "
        "a Donchian breakout enters after the crowd has confirmed direction and exits "
        "on a shorter channel break, accepting frequent small chop losses for "
        "infrequent right-tail winners."
    ),
    "carry_concave": (
        "Delta-neutral perpetual funding harvest: crowded leveraged longs pay a "
        "leverage rental while funding stays above round-trip friction; the sleeve "
        "steps out when funding decays below the hurdle or turns negative, accepting "
        "adverse basis/gap risk on exit."
    ),
}


# --------------------------------------------------------------------------- data


@dataclass(frozen=True)
class DailyBar:
    day: str
    open: float
    high: float
    low: float
    close: float
    volume: float
    funding: Optional[float]  # daily funding rate; None unless 24 hourly records


def _utc_day(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000.0, timezone.utc).strftime("%Y-%m-%d")


def load_asset(coin: str) -> List[DailyBar]:
    candles = json.loads((DATA_DIR / f"candles_{coin}_1d.json").read_text(encoding="utf-8"))
    funding = json.loads((DATA_DIR / f"funding_{coin}.json").read_text(encoding="utf-8"))
    validate_funding(coin, funding)
    sums: Dict[str, float] = {}
    hours_by_day: Dict[str, set[int]] = {}
    for record in funding:
        stamp = int(record["time"])
        day = _utc_day(stamp)
        sums[day] = sums.get(day, 0.0) + float(record["fundingRate"])
        hours_by_day.setdefault(day, set()).add((stamp % DAY_MS) // HOUR_MS)
    bars: List[DailyBar] = []
    for candle in candles:
        day = _utc_day(int(candle["t"]))
        funding_today = sums.get(day) if len(hours_by_day.get(day, ())) == 24 else None
        bars.append(
            DailyBar(
                day=day,
                open=float(candle["o"]),
                high=float(candle["h"]),
                low=float(candle["l"]),
                close=float(candle["c"]),
                volume=float(candle.get("v", 0.0)),
                funding=funding_today,
            )
        )
    return bars


def load_study_window() -> Tuple[Dict[str, List[DailyBar]], Dict[str, Any]]:
    verify_snapshot(DATA_DIR)
    assets = {coin: load_asset(coin) for coin in COINS}
    start = max(assets[c][0].day for c in COINS)
    end = min(assets[c][-1].day for c in COINS)
    windowed = {
        coin: [bar for bar in bars if start <= bar.day <= end] for coin, bars in assets.items()
    }
    complete = {
        coin: sum(1 for bar in bars if bar.funding is not None) for coin, bars in windowed.items()
    }
    zero_volume = {
        coin: sum(1 for bar in bars if bar.volume <= 0.0) for coin, bars in windowed.items()
    }
    meta = {
        "window_start": start,
        "window_end": end,
        "days": len(windowed["BTC"]),
        "complete_funding_days": complete,
        "zero_volume_days": zero_volume,
        "carry_window_start": CARRY_START_DAY,
        "note": (
            "zero_volume_days counts pre-Hyperliquid external backfill candles "
            "(v=0).  They are retained for the trend price series but carry is "
            "split only on the hourly-funding window from carry_window_start."
        ),
    }
    return windowed, meta


def split(bars: Sequence[DailyBar]) -> Tuple[List[DailyBar], List[DailyBar]]:
    index = int(len(bars) * IS_FRACTION)
    return list(bars[:index]), list(bars[index:])


def carry_window(bars: Sequence[DailyBar]) -> List[DailyBar]:
    return [bar for bar in bars if bar.day >= CARRY_START_DAY]


def _daily_returns(bars: Sequence[DailyBar]) -> List[float]:
    out = [0.0]
    for i in range(1, len(bars)):
        prev = bars[i - 1].close
        out.append(bars[i].close / prev - 1.0 if prev > 0 else 0.0)
    return out


def _prior_completed_returns(
    bars: Sequence[DailyBar],
    prior_return: Optional[float],
    prior_close: Optional[float],
) -> List[Optional[float]]:
    """Return, for each bar, the close-to-close return known when it opens.

    ``out[i]`` is the return of the last *completed* bar before ``bars[i]``
    opens: the final in-sample bar's return for ``i == 0``, then the
    close-to-close return of ``bars[i - 1]``.  No entry ever depends on
    ``bars[i].close``, and there is no synthetic ``0.0`` observation.
    """
    out: List[Optional[float]] = []
    last_close = prior_close
    last_return = prior_return
    for bar in bars:
        out.append(last_return)
        if last_close is not None and last_close > 0.0 and bar.close > 0.0:
            last_return = bar.close / last_close - 1.0
        else:
            last_return = None
        last_close = bar.close
    return out


# ------------------------------------------------------------------------ metrics


def summarize(returns: Sequence[float]) -> Dict[str, Any]:
    n = len(returns)
    if n == 0:
        return {
            "n": 0, "mean": 0.0, "total": 0.0, "win_rate": 0.0,
            "mean_without_top3": 0.0, "max_drawdown": 0.0,
        }
    equity = 1.0
    peak = 1.0
    worst = 0.0
    for value in returns:
        equity *= 1.0 + value
        peak = max(peak, equity)
        worst = max(worst, (peak - equity) / peak if peak > 0 else 0.0)
    trimmed = sorted(returns)[:-3] if n > 3 else list(returns)
    return {
        "n": n,
        "mean": statistics.fmean(returns),
        "total": equity - 1.0,
        "win_rate": sum(1 for value in returns if value > 0) / n,
        "mean_without_top3": statistics.fmean(trimmed),
        "max_drawdown": worst,
    }


def _t_stat(returns: Sequence[float]) -> float:
    """Sample t-statistic, identical to ``xray.py`` (sample stdev, N-1)."""
    if len(returns) < 2:
        return 0.0
    std = statistics.stdev(returns)
    if std <= 0.0:
        return 0.0
    return statistics.fmean(returns) / std * math.sqrt(len(returns))


def _noise_bar(trials: int) -> float:
    return math.sqrt(2.0 * math.log(max(trials, 1))) + 1.0 if trials > 1 else 1.645


# ------------------------------------------------------------------------- trend


@dataclass(frozen=True)
class Trade:
    entry_idx: int
    exit_idx: int
    entry_day: str
    exit_day: str
    ret: float
    exit_at_close: bool = False


def _trend_net_return(entry_price: float, exit_price: float, cost_per_side: float) -> float:
    """Exact linear net return with entry and exit fees on their own notionals."""
    if entry_price <= 0.0:
        raise ValueError("entry_price must be positive")
    gross = exit_price - entry_price
    entry_fee = entry_price * cost_per_side
    exit_fee = exit_price * cost_per_side
    return (gross - entry_fee - exit_fee) / entry_price


def trend_trades(
    bars: Sequence[DailyBar], entry_n: int, exit_n: int, cost_per_side: float
) -> List[Trade]:
    trades: List[Trade] = []
    entry_idx: Optional[int] = None
    start = max(entry_n, exit_n) + 1
    for i in range(start, len(bars) - 1):
        if entry_idx is None:
            upper = max(bar.high for bar in bars[i - entry_n : i])
            if bars[i].close > upper:
                entry_idx = i + 1
        else:
            lower = min(bar.low for bar in bars[i - exit_n : i])
            if bars[i].close < lower:
                exit_idx = i + 1
                ret = _trend_net_return(
                    bars[entry_idx].open, bars[exit_idx].open, cost_per_side
                )
                trades.append(
                    Trade(entry_idx, exit_idx, bars[entry_idx].day, bars[exit_idx].day, ret)
                )
                entry_idx = None
    if entry_idx is not None:
        exit_idx = len(bars) - 1
        ret = _trend_net_return(
            bars[entry_idx].open, bars[exit_idx].close, cost_per_side
        )
        trades.append(
            Trade(entry_idx, exit_idx, bars[entry_idx].day, bars[exit_idx].day, ret, True)
        )
    return trades


# ------------------------------------------------------------------------- carry


def carry_trades(
    bars: Sequence[DailyBar],
    entry_ann: float,
    exit_ann: float,
    cost_per_leg_side: float,
    basis_shock: float,
) -> List[Trade]:
    trades: List[Trade] = []
    entry_idx: Optional[int] = None
    funding_sum = 0.0
    start = 7
    # Stop one bar early so a last-bar exit signal never indexes past the end.
    for i in range(start, len(bars) - 1):
        window = [bar.funding for bar in bars[i - 6 : i + 1]]
        if entry_idx is None:
            if all(value is not None for value in window):
                if statistics.fmean(window) * 365.0 > entry_ann:
                    entry_idx = i + 1
                    funding_sum = 0.0
            continue
        # A completed day with unknown settlement cannot support a return.
        if bars[i].funding is None:
            raise ValueError(f"incomplete funding while carry exposed on {bars[i].day}")
        funding_sum += bars[i].funding
        exit_window = [bar.funding for bar in bars[i - 2 : i + 1]]
        if all(value is not None for value in exit_window) and (
            statistics.fmean(exit_window) * 365.0 < exit_ann
        ):
            exit_idx = i + 1
        else:
            continue
        ret = funding_sum - 4.0 * cost_per_leg_side - basis_shock
        trades.append(
            Trade(entry_idx, exit_idx, bars[entry_idx].day, bars[exit_idx].day, ret)
        )
        entry_idx = None
        funding_sum = 0.0
    if entry_idx is not None:
        exit_idx = len(bars) - 1
        if bars[exit_idx].funding is None:
            raise ValueError(f"incomplete funding while carry exposed on {bars[exit_idx].day}")
        funding_sum += bars[exit_idx].funding
        ret = funding_sum - 4.0 * cost_per_leg_side - basis_shock
        trades.append(
            Trade(entry_idx, exit_idx, bars[entry_idx].day, bars[exit_idx].day, ret, True)
        )
    return trades


def _in_segment(
    trades: Sequence[Trade], start_idx: int, end_idx: int
) -> List[Trade]:
    """Keep trades fully inside ``[start_idx, end_idx]``, rebased to local indices.

    A trade that straddles a segment boundary belongs to neither segment, so
    the IS and OOS samples never share a position.
    """
    kept = []
    for trade in trades:
        if trade.entry_idx >= start_idx and trade.exit_idx <= end_idx:
            kept.append(
                Trade(
                    trade.entry_idx - start_idx,
                    trade.exit_idx - start_idx,
                    trade.entry_day,
                    trade.exit_day,
                    trade.ret,
                    trade.exit_at_close,
                )
            )
    return kept


# ------------------------------------------------------------------------ stage 3


def stage3(
    windowed: Dict[str, List[DailyBar]],
) -> Tuple[Dict[str, Any], Dict[str, List[Trade]]]:
    cost = (FEE_BPS + SLIP_BPS) / 10_000.0
    stress_cost = 2.0 * cost
    is_bars = {coin: split(bars)[0] for coin, bars in windowed.items()}
    trend_is_first = {coin: len(is_bars[coin]) for coin in windowed}
    carry_bars = {coin: carry_window(windowed[coin]) for coin in windowed}
    carry_is_bars = {coin: split(carry_bars[coin])[0] for coin in windowed}
    carry_is_first = {coin: len(carry_is_bars[coin]) for coin in windowed}

    trend_grid: Dict[Tuple[int, int], Dict[str, Any]] = {}
    for i, entry_n in enumerate(TREND_ENTRY):
        for j, exit_n in enumerate(TREND_EXIT):
            base = _in_segment(
                trend_trades(is_bars["BTC"], entry_n, exit_n, cost),
                0, trend_is_first["BTC"] - 1,
            )
            stress = _in_segment(
                trend_trades(is_bars["BTC"], entry_n, exit_n, stress_cost),
                0, trend_is_first["BTC"] - 1,
            )
            siblings = {
                coin: summarize(
                    [
                        t.ret
                        for t in _in_segment(
                            trend_trades(is_bars[coin], entry_n, exit_n, cost),
                            0, trend_is_first[coin] - 1,
                        )
                    ]
                )
                for coin in ("ETH", "SOL")
            }
            trend_grid[(entry_n, exit_n)] = {
                "stats": summarize([t.ret for t in base]),
                "stress": summarize([t.ret for t in stress]),
                "siblings": siblings,
                "i": i,
                "j": j,
            }

    carry_grid: Dict[Tuple[float, float], Dict[str, Any]] = {}
    for i, entry_ann in enumerate(CARRY_ENTRY_ANN):
        for j, exit_ann in enumerate(CARRY_EXIT_ANN):
            base = _in_segment(
                carry_trades(
                    carry_is_bars["BTC"], entry_ann, exit_ann, cost,
                    CARRY_BASIS_SHOCK_BPS / 10_000.0,
                ),
                0, carry_is_first["BTC"] - 1,
            )
            stress = _in_segment(
                carry_trades(
                    carry_is_bars["BTC"], entry_ann, exit_ann, stress_cost,
                    2.0 * CARRY_BASIS_SHOCK_BPS / 10_000.0,
                ),
                0, carry_is_first["BTC"] - 1,
            )
            siblings = {
                coin: summarize(
                    [
                        t.ret
                        for t in _in_segment(
                            carry_trades(
                                carry_is_bars[coin], entry_ann, exit_ann, cost,
                                CARRY_BASIS_SHOCK_BPS / 10_000.0,
                            ),
                            0, carry_is_first[coin] - 1,
                        )
                    ]
                )
                for coin in ("ETH", "SOL")
            }
            carry_grid[(entry_ann, exit_ann)] = {
                "stats": summarize([t.ret for t in base]),
                "stress": summarize([t.ret for t in stress]),
                "siblings": siblings,
                "i": i,
                "j": j,
            }

    def _make_compute(trade_fn, bars: Sequence[DailyBar], is_end: int):
        cache: Dict[Tuple[Any, Any], float] = {}

        def compute(entry: Any, exit_: Any) -> float:
            key = (entry, exit_)
            if key not in cache:
                trades = _in_segment(trade_fn(bars, entry, exit_), 0, is_end)
                cache[key] = summarize([t.ret for t in trades])["mean"]
            return cache[key]

        return compute

    trend_compute = _make_compute(
        lambda b, e, x: trend_trades(b, e, x, cost), is_bars["BTC"], trend_is_first["BTC"] - 1
    )
    carry_compute = _make_compute(
        lambda b, e, x: carry_trades(b, e, x, cost, CARRY_BASIS_SHOCK_BPS / 10_000.0),
        carry_is_bars["BTC"], carry_is_first["BTC"] - 1,
    )

    def _plateau(
        grid: Dict[Any, Dict[str, Any]],
        key: Any,
        rows: Sequence[Any],
        cols: Sequence[Any],
        compute,
        cast,
    ) -> bool:
        """Full +-30% neighbourhood test.

        Every one of the eight neighbours must be positive.  Neighbours that
        fall outside the pre-registered 3x3 grid are probed at exactly +-30%
        of the candidate value (a robustness check, not an optimisation trial),
        so an edge cell can never be marked a plateau without its missing
        neighbour actually being evaluated.  ``M`` stays 18.
        """
        cell = grid[key]
        i, j = cell["i"], cell["j"]
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                if di == 0 and dj == 0:
                    continue
                if 0 <= i + di < len(rows):
                    entry = rows[i + di]
                else:
                    entry = cast(rows[i] * (1.3 if di > 0 else 0.7))
                if 0 <= j + dj < len(cols):
                    exit_ = cols[j + dj]
                else:
                    exit_ = cast(cols[j] * (1.3 if dj > 0 else 0.7))
                neighbor_key = (entry, exit_)
                if exit_ > entry:
                    continue
                if neighbor_key in grid:
                    mean = grid[neighbor_key]["stats"]["mean"]
                else:
                    mean = compute(entry, exit_)
                if mean <= 0.0:
                    return False
        return True

    def _eligible(cell: Dict[str, Any], min_trades: int, plateau: bool) -> bool:
        stats = cell["stats"]
        return (
            stats["n"] >= min_trades
            and stats["mean"] > 0.0
            and stats["mean_without_top3"] > 0.0
            and cell["stress"]["mean"] > 0.0
            and all(sib["n"] >= 5 and sib["mean"] > 0.0 for sib in cell["siblings"].values())
            and plateau
        )

    trend_ok = [
        (key, cell) for key, cell in trend_grid.items()
        if _eligible(
            cell,
            20,
            _plateau(
                trend_grid,
                key,
                TREND_ENTRY,
                TREND_EXIT,
                trend_compute,
                lambda v: max(1, int(round(v))),
            ),
        )
    ]
    carry_ok = [
        (key, cell) for key, cell in carry_grid.items()
        if _eligible(cell, 10, _plateau(carry_grid, key, CARRY_ENTRY_ANN, CARRY_EXIT_ANN, carry_compute, lambda v: round(v, 4)))
    ]

    def _pick(candidates: List[Tuple[Any, Dict[str, Any]]]) -> Optional[Tuple[Any, Dict[str, Any]]]:
        if not candidates:
            return None
        return max(candidates, key=lambda item: (item[1]["stats"]["mean"], item[1]["stats"]["n"]))

    trend_pick = _pick(trend_ok)
    carry_pick = _pick(carry_ok)

    def _diagnostic(grid: Dict[Any, Dict[str, Any]], min_trades: int = 5) -> Optional[Tuple[Any, Dict[str, Any]]]:
        candidates = [(key, cell) for key, cell in grid.items() if cell["stats"]["n"] >= min_trades]
        return _pick(candidates)

    trend_diag = _diagnostic(trend_grid)
    carry_diag = _diagnostic(carry_grid)

    # Basis-shock sensitivity for the selected (or diagnostic) carry params.
    basis_sensitivity: Dict[str, Any] = {}
    carry_ref = carry_pick or carry_diag
    if carry_ref is not None:
        for shock_bps in BASIS_SHOCK_SENSITIVITY_BPS:
            trades = _in_segment(
                carry_trades(
                    carry_is_bars["BTC"], carry_ref[0][0], carry_ref[0][1], cost,
                    shock_bps / 10_000.0,
                ),
                0, carry_is_first["BTC"] - 1,
            )
            basis_sensitivity[f"{shock_bps:g}bps"] = summarize([t.ret for t in trades])

    report = {
        "trials": M_TRIALS,
        "trend_grid": [
            {
                "entry_n": key[0], "exit_n": key[1],
                "stats": cell["stats"], "stress_mean": cell["stress"]["mean"],
                "siblings": {coin: sib["mean"] for coin, sib in cell["siblings"].items()},
                "plateau": _plateau(
                    trend_grid,
                    key,
                    TREND_ENTRY,
                    TREND_EXIT,
                    trend_compute,
                    lambda v: max(1, int(round(v))),
                ),
                "eligible": any(key == k for k, _ in trend_ok),
            }
            for key, cell in trend_grid.items()
        ],
        "carry_grid": [
            {
                "entry_ann": key[0], "exit_ann": key[1],
                "stats": cell["stats"], "stress_mean": cell["stress"]["mean"],
                "siblings": {coin: sib["mean"] for coin, sib in cell["siblings"].items()},
                "plateau": _plateau(carry_grid, key, CARRY_ENTRY_ANN, CARRY_EXIT_ANN, carry_compute, lambda v: round(v, 4)),
                "eligible": any(key == k for k, _ in carry_ok),
            }
            for key, cell in carry_grid.items()
        ],
        "trend_selected": None if trend_pick is None else {
            "entry_n": trend_pick[0][0], "exit_n": trend_pick[0][1], **trend_pick[1]["stats"]
        },
        "carry_selected": None if carry_pick is None else {
            "entry_ann": carry_pick[0][0], "exit_ann": carry_pick[0][1], **carry_pick[1]["stats"]
        },
        "trend_diagnostic": None if trend_diag is None else {
            "entry_n": trend_diag[0][0], "exit_n": trend_diag[0][1], **trend_diag[1]["stats"]
        },
        "carry_diagnostic": None if carry_diag is None else {
            "entry_ann": carry_diag[0][0], "exit_ann": carry_diag[0][1], **carry_diag[1]["stats"]
        },
        "carry_basis_sensitivity": basis_sensitivity,
        "plateau_rule": (
            "full +-30% neighbourhood: all eight neighbours must be positive; "
            "missing edge neighbours are probed at exactly +-30% as a robustness "
            "check (not an optimisation trial).  M stays 18."
        ),
        "multiple_testing_accounting": {
            "pre_registered_trials": M_TRIALS,
            "grid_cells_evaluated": len(trend_grid) + len(carry_grid),
            "plateau_edge_probes": "deterministic robustness checks, not ranking trials",
            "selection_uses_probe_means": False,
        },
        "note": (
            "Selected candidates pass every IS gate. Diagnostics are the highest-mean "
            "IS cells with at least 5 trades, recorded once for evidence only; they "
            "failed the pre-registered gates and are not deployable."
        ),
    }
    return report, {
        "trend": trend_pick[0] if trend_pick else None,
        "carry": carry_pick[0] if carry_pick else None,
        "trend_diagnostic": trend_diag[0] if trend_diag else None,
        "carry_diagnostic": carry_diag[0] if carry_diag else None,
    }


# ------------------------------------------------------------------------ stage 5


@dataclass
class _Book:
    strategy_id: str
    cash: float
    vaulted: float = 0.0
    position: Optional[Dict[str, Any]] = None
    trades: List[Dict[str, Any]] = field(default_factory=list)
    equity_curve: List[float] = field(default_factory=list)


def _stress_proxy(
    bars: Sequence[DailyBar],
    index: int,
    history: Sequence[DailyBar] = (),
) -> float:
    """Annualized trailing volatility, seeded with in-sample history.

    ``history`` supplies completed bars before ``bars[0]`` so the first OOS
    replay days use real trailing volatility instead of the 1.0 fallback.
    """
    closes = [bar.close for bar in history] + [bar.close for bar in bars[:index]]
    if len(closes) < 6:
        return 1.0
    window = closes[-31:]
    rets = [window[k] / window[k - 1] - 1.0 for k in range(1, len(window))]
    if len(rets) < 5:
        return 1.0
    vol_ann = statistics.pstdev(rets) * math.sqrt(365.0)
    return max(1.0, min(3.0, vol_ann / 0.55))


def _snapshot(
    engine: SidecarEngine,
    books: Dict[str, _Book],
    bars: Sequence[DailyBar],
    index: int,
    coin: str,
    now: float,
    asset_return: Optional[float],
    history: Sequence[DailyBar] = (),
) -> None:
    # Mark at the previous completed close.  On day zero, use history or the
    # day's open; bars[0].close is not knowable at the day-zero open.
    if index > 0:
        mark = bars[index - 1].close
    elif history:
        mark = history[-1].close
    else:
        mark = bars[0].open
    positions = []
    upnl: Dict[str, float] = {}
    confirmed = 0.0
    for sid, book in books.items():
        position = book.position
        if position is None:
            upnl[sid] = 0.0
        else:
            if position["kind"] == "trend":
                unrealized = position["qty"] * (mark - position["entry_price"])
                notional = position["qty"] * mark
                positions.append(
                    Position(sid, coin, "hyperliquid", "USDC", "long", notional, 1.0)
                )
            else:
                unrealized = 0.0
                notional = position["notional"]
                positions.append(
                    Position(sid, coin, "hyperliquid", "USDC", "short", notional, 1.0)
                )
            upnl[sid] = unrealized
        confirmed += book.cash + upnl[sid]
    if confirmed < 0.0:
        raise RuntimeError(
            "replay equity became negative; refusing to fabricate a solvent snapshot"
        )
    snapshot_payload: Dict[str, Any] = {
        "total_equity": confirmed,
        "positions": [position.__dict__ for position in positions],
        "sleeve_unrealized_pnl": upnl,
        "market_stress_mult": _stress_proxy(bars, index, history),
    }
    if asset_return is not None:
        snapshot_payload["asset_daily_returns"] = {coin: asset_return}
    code, payload = engine.handle("/snapshot", snapshot_payload, now=now)
    if code != 200:
        raise RuntimeError(f"replay snapshot rejected: {payload}")


def _replay(
    engine: SidecarEngine,
    bars: Sequence[DailyBar],
    coin: str,
    books: Dict[str, _Book],
    plans: Dict[str, Dict[int, Dict[str, Any]]],
    cost: float,
    start_ts: float,
    asset_returns: Sequence[Optional[float]],
    sweep_every: int = 0,
    history: Sequence[DailyBar] = (),
    seeded: bool = False,
) -> Dict[str, Any]:
    """Day-by-day holdout replay with a strictly monotonic intra-day clock.

    Every ``/evaluate`` and ``/fill`` call advances one shared cursor, so two
    sleeves acting on the same day can never collide on a timestamp and trip
    ``CLOCK_SKEW_DETECTED``.
    """
    cursor = start_ts - 1_000.0

    def nxt() -> float:
        nonlocal cursor
        cursor += 1.0
        return cursor

    sweeps = 0
    vault_total = 0.0
    funding_sequence = 0
    close_sequence = 0
    capital_flow_sequence = 0

    def accrue_funding(sid: str, book: _Book, index: int) -> None:
        nonlocal funding_sequence
        position = book.position
        funding = bars[index].funding
        if position is None or position["kind"] != "carry":
            return
        if funding is None:
            raise RuntimeError(f"incomplete funding while carry exposed on {bars[index].day}")
        amount = position["notional"] * funding
        code, payload = engine.handle(
            "/fill",
            {"strategy_id": sid, "realized_pnl": amount, "raw_return": 0.0,
             "is_close": False, "counts_for_canary": False,
             "cashflow_producer": "research-funding", "cashflow_sequence": funding_sequence + 1},
            now=nxt(),
        )
        if code != 200 or payload.get("duplicate"):
            raise RuntimeError(f"replay funding fill rejected or duplicated: {payload}")
        funding_sequence += 1
        position["funding"] += amount
        book.cash += amount

    for index in range(len(bars)):
        day_ts = start_ts + index * DAY_SEC
        cursor = day_ts
        # Today's close is unknowable at today's open.  ``asset_returns`` is
        # aligned so entry ``index`` carries the last completed return only.
        _snapshot(
            engine,
            books,
            bars,
            index,
            coin,
            day_ts,
            None if seeded and index == 0 else asset_returns[index],
            history,
        )

        if sweep_every and index > 0 and index % sweep_every == 0:
            code, health = engine.handle("/health", {}, now=nxt())
            if code != 200:
                raise RuntimeError(f"replay health rejected: {health}")
            for sid, amount in health["suggested_vault_sweeps"].items():
                if amount <= 0.0:
                    continue
                flow_code, payload = engine.handle(
                    "/capital_flow",
                    {"strategy_id": sid, "delta_amount": -amount, "is_vault_sweep": True,
                     "capital_flow_producer": "research-vault", "capital_flow_sequence": capital_flow_sequence + 1},
                    now=nxt(),
                )
                if flow_code != 200 or payload.get("duplicate"):
                    raise RuntimeError(f"replay vault sweep rejected or duplicated: {payload}")
                capital_flow_sequence += 1
                books[sid].cash -= amount
                books[sid].vaulted += amount
                vault_total += amount
                sweeps += 1
            if sweeps:
                _snapshot(engine, books, bars, index, coin, nxt(), None, history)

        for sid, book in books.items():
            day_actions = plans[sid].get(index, [])
            # A day can contain both an exit and an entry.  Exits must settle
            # before new risk is opened on the same date.
            ordered = sorted(
                day_actions, key=lambda action: 0 if action["action"] == "exit" else 1
            )
            exited_today = False
            for plan in ordered:
                if plan["action"] == "enter" and book.position is None:
                    sleeve = engine.core.sleeves[sid]
                    if sleeve.equity <= 0.0:
                        continue
                    if exited_today:
                        # Re-confirm equity after the exit settled so the new
                        # intent cannot double-count the closed position.
                        _snapshot(
                            engine, books, bars, index, coin, nxt(),
                            None, history,
                        )
                        exited_today = False
                    desired = sleeve.equity
                    side = "long" if plan["kind"] == "trend" else "short"
                    code, decision = engine.handle(
                        "/evaluate",
                        {
                            "intent": {
                                "strategy_id": sid,
                                "asset": coin,
                                "venue": "hyperliquid",
                                "collateral": "USDC",
                                "side": side,
                                "desired_notional": desired,
                                "horizon_days": 1.0,
                            }
                        },
                        now=nxt(),
                    )
                    if code != 200:
                        raise RuntimeError(f"replay entry rejected: {decision}")
                    if decision["action"] not in ("ALLOW", "RESIZE", "CANARY") or decision["approved_notional"] <= 0:
                        continue
                    approved = decision["approved_notional"]
                    if plan["kind"] == "trend":
                        price = bars[index].open
                        entry_fee = approved * cost
                        book.cash -= entry_fee
                        book.position = {
                            "kind": "trend", "qty": approved / price,
                            "entry_price": price, "entry_idx": index,
                            "entry_notional": approved,
                        }
                        realized = -entry_fee
                    else:
                        entry_cost = approved * 2.0 * cost
                        book.cash -= entry_cost
                        book.position = {
                            "kind": "carry", "notional": approved, "entry_idx": index,
                            "entry_cost": entry_cost, "funding": 0.0,
                        }
                        realized = -entry_cost
                    code, payload = engine.handle(
                        "/fill",
                        {
                            "order_id": decision["order_id"],
                            "filled_notional": approved,
                            "strategy_id": sid,
                            "realized_pnl": realized,
                            "raw_return": 0.0,
                            "is_close": False,
                            "counts_for_canary": False,
                            "side": side,
                        },
                        now=nxt(),
                    )
                    if code != 200:
                        raise RuntimeError(f"replay entry fill rejected: {payload}")
                elif plan["action"] == "exit" and book.position is not None:
                    position = book.position
                    exit_price = bars[index].close if plan.get("exit_at_close") else bars[index].open
                    if plan.get("exit_at_close") and position["kind"] == "carry":
                        accrue_funding(sid, book, index)
                    code, decision = engine.handle(
                        "/evaluate",
                        {
                            "intent": {
                                "strategy_id": sid,
                                "asset": coin,
                                "venue": "hyperliquid",
                                "collateral": "USDC",
                                "side": "short" if position["kind"] == "trend" else "long",
                                "desired_notional": (
                                    position["qty"] * exit_price
                                    if position["kind"] == "trend"
                                    else position["notional"]
                                ),
                                "horizon_days": 1.0,
                                "reduce_only": True,
                            }
                        },
                        now=nxt(),
                    )
                    if code != 200 or decision["action"] != "ALLOW":
                        raise RuntimeError(f"replay exit evaluation rejected: {decision}")
                    if position["kind"] == "trend":
                        price = exit_price
                        gross = position["qty"] * (price - position["entry_price"])
                        exit_fee = position["qty"] * price * cost
                        net = gross - exit_fee
                        released = engine.core.sleeves[sid].unrealized_pnl
                        raw_return = _trend_net_return(
                            position["entry_price"], price, cost
                        )
                    else:
                        exit_cost = position["notional"] * 2.0 * cost
                        shock = position["notional"] * CARRY_BASIS_SHOCK_BPS / 10_000.0
                        net = -exit_cost - shock
                        released = 0.0
                        trade_return = (
                            position["funding"] - 4.0 * cost * position["notional"] - shock
                        ) / max(position["notional"], 1e-12)
                        raw_return = trade_return
                    if close_sequence == 0:
                        code, payload = engine.handle(
                            "/register_close_producer", {"producer": "research-close", "reason": "new replay"}, now=nxt()
                        )
                        if code != 200:
                            raise RuntimeError(f"replay close producer registration rejected: {payload}")
                    code, payload = engine.handle(
                        "/fill",
                        {
                            "strategy_id": sid,
                            "realized_pnl": net,
                            "raw_return": raw_return,
                            "trade_realized_pnl": (
                                raw_return * position["entry_notional"]
                                if position["kind"] == "trend" else trade_return * position["notional"]
                            ),
                            "is_close": True,
                            "close_producer": "research-close",
                            "close_sequence": close_sequence + 1,
                            "execution_id": f"research-{close_sequence + 1}",
                            "counts_for_canary": True,
                            "released_unrealized_pnl": released,
                            "side": "short" if position["kind"] == "trend" else "long",
                        },
                        now=nxt(),
                    )
                    if code != 200 or payload.get("duplicate"):
                        raise RuntimeError(f"replay exit fill rejected or ambiguous: {payload}")
                    close_sequence += 1
                    book.cash += net
                    book.trades.append(
                        {
                            "entry_day": bars[position["entry_idx"]].day,
                            "exit_day": bars[index].day,
                            "return": trade_return if position["kind"] == "carry" else raw_return,
                        }
                    )
                    book.position = None
                    exited_today = True
        # Carry funding accrues on every day the delta-neutral position is held.
        for sid, book in books.items():
            accrue_funding(sid, book, index)
        for sid, book in books.items():
            position = book.position
            unrealized = 0.0
            if position is not None and position["kind"] == "trend":
                unrealized = position["qty"] * (bars[index].close - position["entry_price"])
            book.equity_curve.append(book.cash + book.vaulted + unrealized)
    return {"vault_sweeps": sweeps, "vault_total": vault_total}


def _plans_on_timeline(
    trades: Sequence[Trade], timeline_days: Sequence[str], kind: str
) -> Tuple[Dict[int, List[Dict[str, Any]]], int]:
    day_to_idx = {day: i for i, day in enumerate(timeline_days)}
    actions: Dict[int, List[Dict[str, Any]]] = {}
    same_day_skipped = 0
    for trade in trades:
        if trade.entry_day not in day_to_idx or trade.exit_day not in day_to_idx:
            continue
        entry_i = day_to_idx[trade.entry_day]
        exit_i = day_to_idx[trade.exit_day]
        if entry_i == exit_i:
            # A zero-day trade cannot be represented as an open followed by a
            # close on the same daily bar.  Count it explicitly instead of
            # silently overwriting one action with the other.
            same_day_skipped += 1
            continue
        if entry_i < exit_i:
            actions.setdefault(entry_i, []).append({"action": "enter", "kind": kind})
            actions.setdefault(exit_i, []).append({"action": "exit", "kind": kind,
                                                   "exit_at_close": trade.exit_at_close})
    return actions, same_day_skipped


def _raw_metrics(trades: Sequence[Trade], start_equity: float) -> Dict[str, Any]:
    equity = start_equity
    curve = [equity]
    for trade in trades:
        equity *= 1.0 + trade.ret
        curve.append(equity)
    peak = curve[0]
    worst = 0.0
    for value in curve:
        peak = max(peak, value)
        worst = max(worst, (peak - value) / peak if peak > 0 else 0.0)
    return {
        "final_equity": equity,
        "total_return": equity / start_equity - 1.0,
        "max_drawdown": worst,
        "trades": len(trades),
    }


def _book_metrics(book: _Book, start_equity: float) -> Dict[str, Any]:
    curve = book.equity_curve or [start_equity]
    peak = start_equity
    worst = 0.0
    for value in curve:
        peak = max(peak, value)
        worst = max(worst, (peak - value) / peak if peak > 0 else 0.0)
    final = curve[-1]
    return {
        "final_equity": final,
        "total_return": final / start_equity - 1.0,
        "max_drawdown": worst,
        "trades": len(book.trades),
        "trade_returns": [trade["return"] for trade in book.trades],
    }


def _forensics_block(report: Any, audit_path: Path) -> Dict[str, Any]:
    return {
        "chain_valid": report.chain_valid,
        "head_hash": report.head_hash,
        "events": report.total_events,
        "evaluations": report.total_evaluations,
        "actions": dict(report.actions),
        "reasons": dict(report.reasons),
        "canary_triggers": report.canary_triggers,
        "clock_skew_rejects": report.clock_skew_rejects,
        "recon_halts": report.recon_halts,
        "stale_rejects": report.stale_rejects,
        "rejected_events": report.rejected_events,
        "audit_name": audit_path.name,
    }


def _fresh_engine(
    results_dir: Path, name: str, config: Optional[RiskConfig] = None
) -> Tuple[SidecarEngine, Path]:
    audit_path = results_dir / f"path_a_{name}_audit.jsonl"
    state_path = results_dir / f"path_a_{name}_state.json"
    ownership = acquire_file_ownership([state_path, audit_path])
    try:
        for stale in (audit_path, state_path):
            if stale.exists():
                stale.unlink()
        return SidecarEngine(state_path, audit_path, config=config, _ownership=ownership), audit_path
    except BaseException:
        ownership.close()
        raise


def _run_single(
    results_dir: Path,
    name: str,
    bars: Sequence[DailyBar],
    trades: Sequence[Trade],
    kind: str,
    cost: float,
    is_returns: Sequence[float],
    prior_returns: Sequence[Optional[float]],
    config: Optional[RiskConfig] = None,
    start_in_canary: bool = False,
    sweep_every: int = 0,
    history_bars: Sequence[DailyBar] = (),
) -> Dict[str, Any]:
    """Replay one sleeve alone on its own OOS window with a fresh engine."""
    engine, audit_path = _fresh_engine(results_dir, name, config)
    sid = f"{kind}_sleeve"
    start_ts = 1_700_000_000.0
    engine.handle("/register_sleeve", {"strategy_id": sid, "equity": START_EQUITY}, now=start_ts - 2000.0)
    if start_in_canary:
        code, payload = engine.handle(
            "/start_canary", {"strategy_id": sid}, now=start_ts - 2000.0
        )
        if code != 200:
            raise RuntimeError(f"start_canary rejected: {payload}")
    engine.handle(
        "/seed_returns", {"asset": "BTC", "returns": list(is_returns)}, now=start_ts - 1500.0
    )
    books = {sid: _Book(sid, START_EQUITY)}
    timeline_days = [bar.day for bar in bars]
    timeline, same_day_skipped = _plans_on_timeline(trades, timeline_days, kind)
    plans = {sid: timeline}
    replay_info = _replay(
        engine, bars, "BTC", books, plans, cost, start_ts, prior_returns,
        sweep_every, history_bars, seeded=True,
    )
    report = analyze_audit_log(audit_path)
    raw = _raw_metrics(trades, START_EQUITY)
    protected = _book_metrics(books[sid], START_EQUITY)
    engine.close()
    return {
        "window_start": bars[0].day if bars else None,
        "window_end": bars[-1].day if bars else None,
        "raw": raw,
        "protected": protected,
        "vault_sweeps": replay_info["vault_sweeps"],
        "vault_total": replay_info["vault_total"],
        "same_day_skipped": same_day_skipped,
        "sweep_every": sweep_every,
        "forensics": _forensics_block(report, audit_path),
        "start_in_canary": start_in_canary,
    }


def _run_dual(
    results_dir: Path,
    trend_trades_oos: Sequence[Trade],
    carry_bars: Sequence[DailyBar],
    carry_trades_oos: Sequence[Trade],
    dual_config: Optional[RiskConfig],
    carry_start_in_canary: bool,
    cost: float,
    carry_is_returns: Sequence[float],
    prior_returns: Sequence[Optional[float]],
    history_bars: Sequence[DailyBar] = (),
) -> Dict[str, Any]:
    """Isolated dual-sleeve replay on the shared (carry) OOS window.

    Both sleeves trade BTC on hyperliquid/USDC, so they intentionally share
    the global ``S_struct`` fault-key bulkhead.  One ``RiskConfig`` applies to
    both sleeves; ``dual_config`` is the carry plan's config when deployable,
    otherwise the default.  Carry honours its Stage 4 Canary state; trend runs
    as a diagnostic under the same global config.
    """
    engine, audit_path = _fresh_engine(results_dir, "dual_sleeve", dual_config)
    trend_sid = "trend_convex"
    carry_sid = "carry_concave"
    start_ts = 1_700_000_000.0
    engine.handle("/register_sleeve", {"strategy_id": trend_sid, "equity": START_EQUITY}, now=start_ts - 3000.0)
    engine.handle("/register_sleeve", {"strategy_id": carry_sid, "equity": START_EQUITY}, now=start_ts - 2990.0)
    if carry_start_in_canary:
        code, payload = engine.handle(
            "/start_canary", {"strategy_id": carry_sid}, now=start_ts - 2900.0
        )
        if code != 200:
            raise RuntimeError(f"start_canary rejected: {payload}")
    engine.handle(
        "/seed_returns", {"asset": "BTC", "returns": list(carry_is_returns)}, now=start_ts - 2500.0
    )
    books = {
        trend_sid: _Book(trend_sid, START_EQUITY),
        carry_sid: _Book(carry_sid, START_EQUITY),
    }
    timeline_days = [bar.day for bar in carry_bars]
    trend_timeline, trend_skipped = _plans_on_timeline(
        trend_trades_oos, timeline_days, "trend"
    )
    carry_timeline, carry_skipped = _plans_on_timeline(
        carry_trades_oos, timeline_days, "carry"
    )
    plans = {trend_sid: trend_timeline, carry_sid: carry_timeline}
    replay_info = _replay(
        engine, carry_bars, "BTC", books, plans, cost, start_ts, prior_returns,
        sweep_every=30, history=history_bars, seeded=True,
    )
    report = analyze_audit_log(audit_path)
    engine.close()
    return {
        "window_start": carry_bars[0].day if carry_bars else None,
        "window_end": carry_bars[-1].day if carry_bars else None,
        "trend": _book_metrics(books[trend_sid], START_EQUITY),
        "carry": _book_metrics(books[carry_sid], START_EQUITY),
        "vault_sweeps": replay_info["vault_sweeps"],
        "vault_total": replay_info["vault_total"],
        "same_day_skipped": trend_skipped + carry_skipped,
        "sweep_every": 30,
        "config": asdict(engine.core.cfg),
        "carry_risk_representation": (
            "carry is modeled as a short BTC position with the shared "
            "BTC/hyperliquid/USDC fault key; spot-perp basis and short-leg "
            "liquidation are not modeled"
        ),
        "carry_start_in_canary": carry_start_in_canary,
        "bulkhead": "shared_btc_hyperliquid",
        "bulkhead_note": (
            "Both sleeves trade BTC on hyperliquid/USDC, so they share the global "
            f"S_struct fault-key bulkhead. Audit recorded {report.reasons.get('CAPPED_BY_S_STRUCT', 0)} "
            "structural-cap decisions; sleeves are otherwise isolated."
        ),
        "forensics": _forensics_block(report, audit_path),
    }


# --------------------------------------------------------------------------- main


def _strip_run_specific(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            key: _strip_run_specific(value)
            for key, value in obj.items()
            if key != "head_hash"
        }
    if isinstance(obj, list):
        return [_strip_run_specific(value) for value in obj]
    return obj


def run(out_dir: Optional[Path] = None) -> Dict[str, Any]:
    windowed, window_meta = load_study_window()
    trend_is_bars, trend_oos_bars = split(windowed["BTC"])
    carry_bars_all = carry_window(windowed["BTC"])
    carry_is_bars, carry_oos_bars = split(carry_bars_all)

    stage1 = {"hypotheses": HYPOTHESES, "trials_M": M_TRIALS}
    stage2 = {
        "trend": {
            "is_days": len(trend_is_bars),
            "oos_days": len(trend_oos_bars),
            "is_start": trend_is_bars[0].day,
            "is_end": trend_is_bars[-1].day,
            "oos_start": trend_oos_bars[0].day,
            "oos_end": trend_oos_bars[-1].day,
        },
        "carry": {
            "is_days": len(carry_is_bars),
            "oos_days": len(carry_oos_bars),
            "is_start": carry_is_bars[0].day,
            "is_end": carry_is_bars[-1].day,
            "oos_start": carry_oos_bars[0].day,
            "oos_end": carry_oos_bars[-1].day,
            "funding_window_start": CARRY_START_DAY,
        },
        "trials_M": M_TRIALS,
    }
    report3, picks = stage3(windowed)

    cost = (FEE_BPS + SLIP_BPS) / 10_000.0
    trend_first = len(trend_is_bars)
    carry_first = len(carry_is_bars)
    stage4: Dict[str, Any] = {}
    trend_params = picks["trend"] or picks["trend_diagnostic"]
    carry_params = picks["carry"] or picks["carry_diagnostic"]
    trend_basis = "eligible" if picks["trend"] else "diagnostic_is_best_no_eligible_candidate"
    carry_basis = "eligible" if picks["carry"] else "diagnostic_is_best_no_eligible_candidate"

    def _holdout(kind: str, params: Any, basis: str) -> Dict[str, Any]:
        if kind.startswith("trend"):
            trades = _in_segment(
                trend_trades(windowed["BTC"], params[0], params[1], cost),
                trend_first, len(windowed["BTC"]) - 1,
            )
            is_trades = _in_segment(
                trend_trades(trend_is_bars, params[0], params[1], cost),
                0, trend_first - 1,
            )
            param_payload = {"entry_n": params[0], "exit_n": params[1]}
        else:
            trades = _in_segment(
                carry_trades(
                    carry_bars_all, params[0], params[1], cost,
                    CARRY_BASIS_SHOCK_BPS / 10_000.0,
                ),
                carry_first, len(carry_bars_all) - 1,
            )
            is_trades = _in_segment(
                carry_trades(
                    carry_is_bars, params[0], params[1], cost,
                    CARRY_BASIS_SHOCK_BPS / 10_000.0,
                ),
                0, carry_first - 1,
            )
            param_payload = {"entry_ann": params[0], "exit_ann": params[1]}
        returns = [trade.ret for trade in trades]
        is_returns = [trade.ret for trade in is_trades]
        entry: Dict[str, Any] = {
            "params": param_payload,
            "selection_basis": basis,
            "holdout": summarize(returns),
            "plan_source": "in_sample_only",
            "is_trades": len(is_returns),
        }

        # Holdout X-Ray is a pure out-of-sample diagnostic.  It is recorded for
        # evidence but never feeds the deployment plan or Stage 5 config.
        if len(returns) < 5:
            entry["holdout_xray"] = {"verdict": "INSUFFICIENT_HOLDOUT_SAMPLE"}
        else:
            holdout_rep = run_xray(
                f"path_a_{kind}_holdout", returns, ruin_dd=RUIN_DD, num_trials=M_TRIALS
            )
            entry["holdout_xray"] = {
                "verdict": holdout_rep.verdict,
                "t_stat": _t_stat(returns),
                "noise_bar": _noise_bar(M_TRIALS),
                "trades_for_95pct_proof": holdout_rep.trades_for_95pct_proof,
                "safe_left_f": holdout_rep.safe_left_f,
                "bootstrap_ruin_prob_at_safe": holdout_rep.bootstrap_ruin_prob_at_safe,
                "flags": list(holdout_rep.flags),
            }

        if len(is_returns) < 5:
            entry["is_xray"] = {"verdict": "INSUFFICIENT_IS_SAMPLE"}
            entry["deploy"] = False
            entry["start_in_canary"] = False
            entry["plan_note"] = "fewer than 5 in-sample trades; X-Ray and sizing are undefined"
            entry["plan_config"] = None
            entry["deployment_decision"] = "BLOCKED_INSUFFICIENT_IS_SAMPLE"
            return entry
        rep = run_xray(f"path_a_{kind}_is", is_returns, ruin_dd=RUIN_DD, num_trials=M_TRIALS)
        holding_days = statistics.fmean(max(1, trade.exit_idx - trade.entry_idx) for trade in is_trades)
        plan = derive_deployment_plan(rep, ruin_dd=RUIN_DD, holding_period_days=holding_days)
        entry["holding_period_days"] = holding_days
        entry["is_xray"] = {
            "verdict": rep.verdict,
            "t_stat": _t_stat(is_returns),
            "noise_bar": _noise_bar(M_TRIALS),
            "trades_for_95pct_proof": rep.trades_for_95pct_proof,
            "safe_left_f": rep.safe_left_f,
            "bootstrap_ruin_prob_at_safe": rep.bootstrap_ruin_prob_at_safe,
            "flags": list(rep.flags),
        }
        # A diagnostic cell that failed the pre-registered IS gates is never
        # deployable, even if its in-sample X-Ray plan happens to look benign.
        entry["deploy"] = bool(plan.deploy and basis == "eligible")
        entry["start_in_canary"] = bool(plan.start_in_canary and entry["deploy"])
        entry["plan_note"] = plan.note
        entry["plan_config"] = dict(plan.config.__dict__)
        entry["deployment_decision"] = (
            "BLOCKED_IS_GATES_FAILED" if basis != "eligible" else
            ("DEPLOY" if plan.deploy else "BLOCKED_BY_XRAY_PLAN")
        )
        return entry

    if trend_params:
        stage4["trend_convex"] = _holdout("trend_convex", trend_params, trend_basis)
    if carry_params:
        stage4["carry_concave"] = _holdout("carry_concave", carry_params, carry_basis)

    results_dir = Path(out_dir) if out_dir else RESULTS_DIR
    results_dir.mkdir(parents=True, exist_ok=True)
    stage5 = stage5_replay(windowed, trend_params, carry_params, stage4, results_dir)

    metrics = {
        "stage1_hypotheses": stage1,
        "stage2_split": stage2,
        "dataset": window_meta,
        "stage3_is": report3,
        "stage4_holdout": stage4,
        "stage5_replay": stage5,
        "friction": {
            "fee_bps_per_side": FEE_BPS,
            "slippage_bps_per_side": SLIP_BPS,
            "carry_basis_shock_bps": CARRY_BASIS_SHOCK_BPS,
            "stress_multiplier": 2.0,
        },
        "non_claims": [
            "One 70/30 split of one historical window; no walk-forward or regime resampling.",
            "Trend is a long-only single-asset BTC sleeve; ETH/SOL are transfer checks only.",
            "Carry is a delta-neutral funding model on daily funding only: spot-perp basis, "
            "short-leg margin, and liquidation are NOT modeled; the 10/50/100 bps basis "
            "sensitivity is the only basis proxy.",
            "Paper replay assumes full fills at the modeled price with no queue position, "
            "funding timing jitter, or liquidation.",
            "The audit head hash is run-specific (wall-clock timestamps) and is integrity "
            "evidence, not a byte-reproducible value.",
            "Stage 4 deployment plans (X-Ray, min_s_price, vol_floor, Canary state) are "
            "derived strictly from in-sample trade returns; the holdout X-Ray is a "
            "diagnostic only and never feeds Stage 5.",
        ],
    }
    # The digest covers deterministic metrics only: audit head hashes are
    # run-specific integrity evidence, not reproducible values.
    hash_payload = _strip_run_specific(json.loads(json.dumps(_json_safe(metrics), allow_nan=False)))
    canonical = json.dumps(hash_payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    metrics["metrics_sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    summary_path = results_dir / "path_a_summary.json"
    summary_path.write_text(
        json.dumps(_json_safe(metrics), indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    return metrics


def stage5_replay(
    windowed: Dict[str, List[DailyBar]],
    trend_params: Optional[Tuple[int, int]],
    carry_params: Optional[Tuple[float, float]],
    stage4: Dict[str, Any],
    results_dir: Path,
) -> Dict[str, Any]:
    """Stage 5: genuinely distinct standalone and dual-sleeve replays."""
    cost = (FEE_BPS + SLIP_BPS) / 10_000.0
    trend_bars = windowed["BTC"]
    carry_bars_all = carry_window(trend_bars)
    trend_is_bars, trend_oos_bars = split(trend_bars)
    carry_is_bars, carry_oos_bars = split(carry_bars_all)
    trend_first = len(trend_is_bars)
    carry_first = len(carry_is_bars)

    trend_oos = (
        _in_segment(
            trend_trades(trend_bars, trend_params[0], trend_params[1], cost),
            trend_first, len(trend_bars) - 1,
        )
        if trend_params else []
    )
    carry_oos = (
        _in_segment(
            carry_trades(
                carry_bars_all, carry_params[0], carry_params[1], cost,
                CARRY_BASIS_SHOCK_BPS / 10_000.0,
            ),
            carry_first, len(carry_bars_all) - 1,
        )
        if carry_params else []
    )

    trend_is_returns = _daily_returns(trend_is_bars)
    carry_is_returns = _daily_returns(carry_is_bars)
    trend_prior_returns = _prior_completed_returns(
        trend_oos_bars, trend_is_returns[-1], trend_is_bars[-1].close
    )
    carry_prior_returns = _prior_completed_returns(
        carry_oos_bars, carry_is_returns[-1], carry_is_bars[-1].close
    )

    out: Dict[str, Any] = {
        "trend_window": {
            "oos_start": trend_oos_bars[0].day, "oos_end": trend_oos_bars[-1].day,
            "oos_days": len(trend_oos_bars),
        },
        "carry_window": {
            "oos_start": carry_oos_bars[0].day, "oos_end": carry_oos_bars[-1].day,
            "oos_days": len(carry_oos_bars),
        },
        "trend_raw": _raw_metrics(trend_oos, START_EQUITY),
        "carry_raw": _raw_metrics(carry_oos, START_EQUITY),
    }

    trend_plan = stage4.get("trend_convex", {})
    trend_planned = bool(trend_plan.get("deploy") and trend_plan.get("plan_config"))
    if trend_oos:
        out["trend_diagnostic_protected"] = _run_single(
            results_dir, "trend_diagnostic", trend_oos_bars, trend_oos, "trend",
            cost, trend_is_returns, trend_prior_returns,
            config=RiskConfig(**trend_plan["plan_config"]) if trend_planned else None,
            start_in_canary=bool(trend_plan.get("start_in_canary")) if trend_planned else False,
            history_bars=trend_is_bars,
        )
        out["trend_diagnostic_protected"]["label"] = (
            "planned" if trend_planned else "diagnostic_only"
        )

    # Carry alone under the default config (for a direct raw-vs-protected comparison).
    if carry_oos:
        out["carry_default_protected"] = _run_single(
            results_dir, "carry_default", carry_oos_bars, carry_oos, "carry",
            cost, carry_is_returns, carry_prior_returns, config=None,
            history_bars=carry_is_bars,
        )
    else:
        out["carry_default_protected"] = {
            "no_oos_trades": True,
            "reason": "selected carry candidate produced zero OOS trades; nothing to replay",
            "raw": out["carry_raw"],
        }

    # Carry alone under its actual Stage 4 DeploymentPlan (or blocked).
    carry_plan = stage4.get("carry_concave")
    carry_cfg: Optional[RiskConfig] = None
    carry_start_in_canary = False
    if carry_plan and carry_plan.get("deploy") and carry_plan.get("plan_config"):
        carry_cfg = RiskConfig(**carry_plan["plan_config"])
        carry_start_in_canary = bool(carry_plan.get("start_in_canary"))
    if carry_oos and carry_cfg is not None:
        out["carry_plan_protected"] = _run_single(
            results_dir, "carry_plan", carry_oos_bars, carry_oos, "carry",
            cost, carry_is_returns, carry_prior_returns,
            config=carry_cfg, start_in_canary=carry_start_in_canary,
            history_bars=carry_is_bars,
        )
        out["carry_plan_protected"]["plan_note"] = carry_plan.get("plan_note")
    else:
        out["carry_plan_protected"] = {
            "blocked": True,
            "reason": (
                "NO_OOS_TRADES" if carry_cfg is not None
                else (carry_plan.get("deployment_decision") if carry_plan else "NO_CARRY_CANDIDATE")
            ),
            "plan_note": carry_plan.get("plan_note") if carry_plan else None,
        }

    # Isolated dual-sleeve replay on the shared carry OOS window.
    if carry_oos_bars:
        out["dual_sleeve"] = _run_dual(
            results_dir, trend_oos, carry_oos_bars, carry_oos,
            carry_cfg, carry_start_in_canary, cost, carry_is_returns,
            carry_prior_returns,
            history_bars=carry_is_bars,
        )
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", default=None, help="override results directory")
    parser.add_argument("--clean", action="store_true", help="purge prior raw audit/state files first")
    args = parser.parse_args()
    results_dir = Path(args.out_dir) if args.out_dir else RESULTS_DIR
    if args.clean and results_dir.exists():
        stale_files = [stale for pattern in ("*.jsonl", "*_state.json") for stale in results_dir.glob(pattern)]
        with acquire_file_ownership(stale_files):
            for stale in stale_files:
                stale.unlink()
    metrics = run(results_dir)
    print(json.dumps(
        {
            "dataset": metrics["dataset"],
            "split": metrics["stage2_split"],
            "trend_selected": metrics["stage3_is"]["trend_selected"],
            "carry_selected": metrics["stage3_is"]["carry_selected"],
            "holdout": {
                key: {
                    "holdout_verdict": value["holdout_xray"]["verdict"],
                    "is_verdict": value["is_xray"]["verdict"],
                    "deploy": value["deploy"],
                    "start_in_canary": value["start_in_canary"],
                    "is_t_stat": value["is_xray"].get("t_stat"),
                    "holdout_t_stat": value["holdout_xray"].get("t_stat"),
                    "holdout": value["holdout"],
                }
                for key, value in metrics["stage4_holdout"].items()
            },
            "replay": {
                key: {
                    "raw_return": value.get("total_return"),
                    "trades": value.get("trades"),
                }
                for key, value in metrics["stage5_replay"].items()
                if key in ("trend_raw", "carry_raw")
            },
            "stage5_forensics": {
                key: value.get("forensics")
                for key, value in metrics["stage5_replay"].items()
                if isinstance(value, dict) and "forensics" in value
            },
            "metrics_sha256": metrics["metrics_sha256"],
        },
        indent=2,
        default=str,
    ))


if __name__ == "__main__":
    main()
