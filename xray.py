"""Pre-Flight Risk X-Ray: exposes invisible risks BEFORE deploying capital (zero dependencies)."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import List, Sequence


@dataclass(frozen=True)
class XRayReport:
    name: str
    n_trades: int
    win_rate: float
    mean_ret: float
    std_ret: float
    skewness: float
    worst_trade: float
    tail_to_win_ratio: float           # |worst_trade| / avg_win
    mean_without_top3: float           # Mean return after stripping top 3 trades (lucky-outlier check)
    friction_break_even: float         # Extra round-trip cost per trade that kills edge to 0
    trades_for_95pct_proof: float      # Statistical Fog: trades needed to prove mu > 0 at 95%
    lab_noise_warning: bool            # True if Sharpe/t-stat looks explainable by multiple testing
    tail_bomb_warning: bool            # True if high win-rate + severe negative skew / hidden cliff
    empirical_kelly_f: float           # Peak geometric growth fraction on actual fat-tailed returns
    safe_left_f: float                 # Conservative Left-of-Kelly fraction (0.25x empirical Kelly, capped)
    bootstrap_ruin_prob_at_1x: float   # Probability of hitting ruin_dd at 1.0x sizing
    bootstrap_ruin_prob_at_safe: float # Probability of hitting ruin_dd at safe_left_f sizing
    verdict: str
    flags: List[str]


def _geometric_growth(returns: Sequence[float], f: float) -> float:
    total = 0.0
    for r in returns:
        x = 1.0 + f * r
        if x <= 1e-9:
            return -1e9
        total += math.log(x)
    return total / len(returns)


def _bootstrap_ruin_prob(
    returns: Sequence[float], f: float, ruin_dd: float, n_sims: int = 500, seed: int = 42
) -> float:
    if f <= 0:
        return 0.0
    rng = random.Random(seed)
    n = len(returns)
    ruins = 0
    for _ in range(n_sims):
        eq = 1.0
        peak = 1.0
        hit = False
        for _ in range(n):
            r = returns[rng.randrange(n)]
            eq *= max(0.0, 1.0 + f * r)
            if eq > peak:
                peak = eq
            if peak > 0 and (peak - eq) / peak >= ruin_dd:
                hit = True
                break
        if hit:
            ruins += 1
    return ruins / n_sims


def run_xray(
    name: str,
    trade_returns: Sequence[float],
    ruin_dd: float = 0.25,
    num_trials: int = 1,
) -> XRayReport:
    """
    Analyze a strategy's return stream from first principles:
      1. Tail-Bomb / Concavity check (high win-rate hiding negative skew)
      2. Statistical Fog & Multiple-Testing (Lab Error) audit
      3. Inverse Friction Breaking Point (how much extra slippage kills edge?)
      4. True empirical Left-of-Kelly sizing (respects fat tails directly, no Gaussian illusion)
      5. Bootstrap Ruin Probability at 1.0x vs Safe Left-of-Kelly
    """
    if not isinstance(name, str) or not name.strip():
        raise ValueError("name must be a non-empty string")
    if isinstance(trade_returns, (str, bytes)):
        raise ValueError("trade_returns must be a sequence of numbers")
    try:
        trade_returns = list(trade_returns)
    except TypeError as exc:
        raise ValueError("trade_returns must be a sequence of numbers") from exc
    for value in trade_returns:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
            raise ValueError("trade_returns must contain only finite numbers")
    if isinstance(ruin_dd, bool) or not isinstance(ruin_dd, (int, float)) or not math.isfinite(float(ruin_dd)):
        raise ValueError("ruin_dd must be a finite number")
    if not 0.0 < float(ruin_dd) < 1.0:
        raise ValueError("ruin_dd must be in (0, 1)")
    if isinstance(num_trials, bool) or not isinstance(num_trials, int) or num_trials < 1:
        raise ValueError("num_trials must be a positive integer")

    n = len(trade_returns)
    if n < 5:
        raise ValueError("Need at least 5 trade returns for X-Ray.")

    mean_r = sum(trade_returns) / n
    var_r = sum((r - mean_r) ** 2 for r in trade_returns) / max(n - 1, 1)
    std_r = math.sqrt(max(var_r, 1e-12))
    skew = (sum(((r - mean_r) / std_r) ** 3 for r in trade_returns) / n) if std_r > 1e-9 else 0.0

    wins = [r for r in trade_returns if r > 0]
    win_rate = len(wins) / n
    avg_win = (sum(wins) / len(wins)) if wins else 1e-9
    worst = min(trade_returns)
    tail_to_win = abs(worst) / avg_win if worst < 0 else 0.0
    # Keep at least three observations.  The old ``n > 5`` rule dropped zero
    # trades at n=5 and three at n=6, a 50% discontinuity for one extra sample.
    trim_k = min(3, max(0, n - 3))
    trimmed = sorted(trade_returns)[:-trim_k] if trim_k else list(trade_returns)
    mean_no_top3 = sum(trimmed) / len(trimmed)

    # 1. Tail-Bomb detection (Concave / Short-Vol signature)
    tail_bomb = (win_rate >= 0.70 and (skew < -1.0 or tail_to_win >= 5.0)) or (skew < -2.0)

    # 2. Statistical Fog & Multiple Testing (Lab Error)
    # t-stat = (mean / std) * sqrt(n). For 95% one-sided proof, need t >= 1.645 -> n >= (1.645 * std / mean)^2
    if mean_r > 1e-9:
        trades_needed = (1.645 * std_r / mean_r) ** 2
    else:
        trades_needed = float("inf")

    t_stat = (mean_r / std_r) * math.sqrt(n)
    # Expected max z-score of M independent noise trials is ~ sqrt(2 * ln(M))
    noise_threshold = math.sqrt(2.0 * math.log(max(num_trials, 1))) + 1.0 if num_trials > 1 else 1.645
    lab_noise = t_stat < noise_threshold

    # 3. Inverse Friction Breaking Point: extra per-trade cost that zeroes mean_r
    friction_be = max(0.0, mean_r)

    # 4. Empirical Kelly peak directly on actual return distribution (captures f^3, f^4 fat tails!)
    best_f = 0.0
    best_g = 0.0
    max_possible_f = (0.95 / abs(worst)) if worst < 0 else 5.0
    grid_hi = min(5.0, max_possible_f)
    steps = 200
    for i in range(1, steps + 1):
        cand_f = grid_hi * (i / steps)
        g = _geometric_growth(trade_returns, cand_f)
        if g > best_g:
            best_g = g
            best_f = cand_f

    # Safe Left-of-Kelly: start at min(0.25x empirical Kelly, single-hit cap, 1.0),
    # then tighten via Inverse Bootstrap Solver so P(hit ruin_dd) <= 5%!
    single_hit_cap = (0.40 * ruin_dd / abs(worst)) if worst < 0 else 1.0
    safe_f = min(0.25 * best_f, single_hit_cap, 1.0)
    if worst >= 0:
        # A positive-only sample cannot prove a downside bound.  Keep the
        # unproven-edge exposure cap even when empirical Kelly is unbounded.
        safe_f = min(safe_f, 0.15)
    if lab_noise:
        safe_f = min(safe_f, 0.15)  # Unproven edge -> force tiny exposure!

    ruin_1x = _bootstrap_ruin_prob(trade_returns, 1.0, ruin_dd)
    if safe_f > 0 and _bootstrap_ruin_prob(trade_returns, safe_f, ruin_dd) > 0.05:
        lo, hi = 0.0, safe_f
        for _ in range(14):
            mid = 0.5 * (lo + hi)
            if _bootstrap_ruin_prob(trade_returns, mid, ruin_dd) <= 0.05:
                lo = mid
            else:
                hi = mid
        safe_f = lo
    ruin_safe = _bootstrap_ruin_prob(trade_returns, safe_f, ruin_dd)

    flags: List[str] = []
    if mean_r <= 0:
        flags.append("NEGATIVE_OR_ZERO_EDGE")
    if tail_bomb:
        flags.append("TAIL_BOMB_HIDDEN_CONCAVITY")
    if lab_noise:
        flags.append(f"LAB_OVERFIT_RISK (t={t_stat:.2f} < noise_bar={noise_threshold:.2f} for {num_trials} trials)")
    if 0 < friction_be < 0.003:
        flags.append(f"FRAGILE_TO_SLIPPAGE (edge dies at +{friction_be:.2%} extra cost/trade)")
    if mean_r > 0 and mean_no_top3 <= 0:
        flags.append(f"LUCKY_OUTLIER_DEPENDENT (mean drops to {mean_no_top3:+.2%} without top 3 trades)")
    if worst >= 0:
        flags.append("NO_LOSING_TRADES_OBSERVED")
    if ruin_1x > 0.30:
        flags.append(f"HIGH_RUIN_AT_1X ({ruin_1x:.0%} chance of >{ruin_dd:.0%} DD)")

    if mean_r <= 0 or (tail_bomb and ruin_1x > 0.50):
        verdict = "DANGEROUS"
    elif flags:
        verdict = "CAUTION"
    else:
        verdict = "ROBUST"

    return XRayReport(
        name=name,
        n_trades=n,
        win_rate=win_rate,
        mean_ret=mean_r,
        std_ret=std_r,
        skewness=skew,
        worst_trade=worst,
        tail_to_win_ratio=tail_to_win,
        mean_without_top3=mean_no_top3,
        friction_break_even=friction_be,
        trades_for_95pct_proof=trades_needed,
        lab_noise_warning=lab_noise,
        tail_bomb_warning=tail_bomb,
        empirical_kelly_f=best_f,
        safe_left_f=safe_f,
        bootstrap_ruin_prob_at_1x=ruin_1x,
        bootstrap_ruin_prob_at_safe=ruin_safe,
        verdict=verdict,
        flags=flags,
    )


def _demo() -> None:
    rng = random.Random(7)

    # Strategy 1: Ugly-looking but honest Trend Follower (38% win rate, positive skew, 5 trials)
    s_trend = [
        abs(rng.gauss(0.08, 0.03)) if rng.random() < 0.38 else -abs(rng.gauss(0.03, 0.01))
        for _ in range(250)
    ]

    # Strategy 2: Sexy Smooth Short-Vol Tail Bomb (96% win rate +1.2%, 4% sudden -30% crash!)
    s_bomb = [
        -0.30 if rng.random() < 0.035 else rng.gauss(0.012, 0.003)
        for _ in range(250)
    ]

    # Strategy 3: Overfit Scalper picked after testing 500 parameter combinations (tiny edge +0.18%/trade)
    s_overfit = [rng.gauss(0.0018, 0.012) for _ in range(250)]

    for name, rets, trials in [
        ("1. Honest Trend (5 trials)", s_trend, 5),
        ("2. Smooth Tail-Bomb (3 trials)", s_bomb, 3),
        ("3. Overfit Scalper (500 trials)", s_overfit, 500),
    ]:
        rep = run_xray(name, rets, ruin_dd=0.25, num_trials=trials)
        print(f"\n=== {rep.name} | VERDICT: {rep.verdict} ===")
        print(f"  WinRate={rep.win_rate:.1%} | Mean={rep.mean_ret:+.2%} | Std={rep.std_ret:.2%} | Skew={rep.skewness:+.2f}")
        print(f"  WorstTrade={rep.worst_trade:+.1%} ({rep.tail_to_win_ratio:.1f}x avg win) | FrictionBreakEven={rep.friction_break_even:.2%}")
        print(f"  Trades for 95% Proof={rep.trades_for_95pct_proof:.0f} | EmpKelly={rep.empirical_kelly_f:.2f}x -> SafeLeft={rep.safe_left_f:.2f}x")
        print(f"  Ruin Odds (>25% DD): at 1.0x = {rep.bootstrap_ruin_prob_at_1x:.1%} -> at SafeLeft = {rep.bootstrap_ruin_prob_at_safe:.1%}")
        print(f"  Flags: {rep.flags or ['NONE']}")


if __name__ == "__main__":
    _demo()
