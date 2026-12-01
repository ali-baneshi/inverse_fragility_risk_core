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
    friction_break_even_geometric: float  # Cost that makes mean log growth zero
    trades_for_95pct_proof: float      # Statistical Fog: trades needed to prove mu > 0 at 95%
    lab_noise_warning: bool            # True if Sharpe/t-stat looks explainable by multiple testing
    tail_bomb_warning: bool            # True if high win-rate + severe negative skew / hidden cliff
    empirical_kelly_f: float           # Peak geometric growth fraction on actual fat-tailed returns
    safe_left_f: float                 # Conservative Left-of-Kelly fraction (0.25x empirical Kelly, capped)
    bootstrap_ruin_prob_at_1x: float   # Probability of hitting ruin_dd at 1.0x sizing
    bootstrap_ruin_prob_at_safe: float # Probability of hitting ruin_dd at safe_left_f sizing
    bootstrap_block_length: int
    bootstrap_n_sims: int
    deflated_sharpe_prob: float
    multiple_testing_threshold: float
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
    returns: Sequence[float],
    f: float,
    ruin_dd: float,
    n_sims: int = 2000,
    seed: int = 42,
    block_length: int = 1,
    horizon_trades: int = 252,
) -> float:
    if isinstance(horizon_trades, bool) or not isinstance(horizon_trades, int) or horizon_trades < 1:
        raise ValueError("horizon_trades must be a positive integer")
    if f <= 0:
        return 0.0
    rng = random.Random(seed)
    n = len(returns)
    block_length = max(1, min(block_length, n))
    ruins = 0
    for _ in range(n_sims):
        eq = 1.0
        peak = 1.0
        hit = False
        path: List[float] = []
        while len(path) < horizon_trades:
            start = rng.randrange(n)
            for offset in range(block_length):
                path.append(returns[(start + offset) % n])
                if len(path) >= horizon_trades:
                    break
        for r in path:
            eq *= max(0.0, 1.0 + f * r)
            if not math.isfinite(eq):
                raise ValueError("non-finite bootstrap equity")
            if eq > peak:
                peak = eq
            if peak > 0 and (peak - eq) / peak >= ruin_dd:
                hit = True
                break
        if hit:
            ruins += 1
    return ruins / n_sims


def _normal_cdf(value: float) -> float:
    return 0.5 * (1.0 + math.erf(value / math.sqrt(2.0)))


def _expected_max_normal(trials: int) -> float:
    if trials <= 1:
        return 0.0
    if trials > 10**12:
        root = math.sqrt(2.0 * math.log(trials))
        return root - (math.log(math.log(trials)) + math.log(4.0 * math.pi) - 2.0 * 0.5772156649015329) / (2.0 * root)
    steps = 256
    width = 10.0 / steps
    total = 0.0
    for index in range(steps + 1):
        probability = _normal_cdf(index * width)
        value = 1.0 - probability ** trials - (1.0 - probability) ** trials
        weight = 1 if index in (0, steps) else (4 if index % 2 else 2)
        total += weight * value
    return total * width / 3.0


def _deflated_sharpe_prob(
    mean_r: float,
    std_r: float,
    skew: float,
    kurtosis: float,
    n: int,
    num_trials: int,
) -> float:
    if std_r <= 0.0 or n <= 1:
        return 0.0
    sharpe = mean_r / std_r
    trials = max(num_trials, 1)
    expected_max_z = _expected_max_normal(trials)
    expected_max_sharpe = expected_max_z / math.sqrt(n)
    variance = (
        1.0
        - skew * sharpe
        + ((kurtosis - 1.0) / 4.0) * sharpe * sharpe
    ) / max(n - 1, 1)
    if not math.isfinite(variance) or variance <= 0.0:
        return 0.0
    return _normal_cdf((sharpe - expected_max_sharpe) / math.sqrt(variance))


def _geometric_friction_break_even(returns: Sequence[float]) -> float:
    if not returns:
        return 0.0
    if sum(math.log(max(1e-12, 1.0 + r)) for r in returns) / len(returns) <= 0.0:
        return 0.0
    hi = min(1.0, 1.0 + min(returns) - 1e-9)
    if hi <= 0.0:
        return 0.0
    lo = 0.0
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        growth = sum(math.log(max(1e-12, 1.0 + r - mid)) for r in returns)
        if growth > 0.0:
            lo = mid
        else:
            hi = mid
    return max(0.0, lo)


def _search_kelly(returns: Sequence[float], grid_hi: float) -> tuple[float, float]:
    if grid_hi <= 0.0:
        return 0.0, 0.0
    low = max(grid_hi * 1e-4, 1e-12)
    points = 80
    if grid_hi <= low:
        candidates = [grid_hi]
    else:
        ratio = grid_hi / low
        candidates = [
            low * (ratio ** (index / (points - 1))) for index in range(points)
        ]
    best_f = 0.0
    best_g = 0.0
    best_index = 0
    for index, candidate in enumerate(candidates):
        growth = _geometric_growth(returns, candidate)
        if growth > best_g:
            best_g = growth
            best_f = candidate
            best_index = index
    if best_g <= 0.0:
        return 0.0, 0.0
    left = candidates[max(0, best_index - 1)]
    right = candidates[min(len(candidates) - 1, best_index + 1)]
    if right > left:
        log_left = math.log(left)
        log_right = math.log(right)
        phi = (math.sqrt(5.0) - 1.0) / 2.0
        x1 = log_right - phi * (log_right - log_left)
        x2 = log_left + phi * (log_right - log_left)
        f1 = math.exp(x1)
        f2 = math.exp(x2)
        g1 = _geometric_growth(returns, f1)
        g2 = _geometric_growth(returns, f2)
        for _ in range(40):
            if g1 < g2:
                log_left = x1
                x1, x2 = x2, log_left + phi * (log_right - log_left)
                f1, f2 = f2, math.exp(x2)
                g1, g2 = g2, _geometric_growth(returns, f2)
            else:
                log_right = x2
                x1, x2 = log_right - phi * (log_right - log_left), x1
                f1, f2 = math.exp(x1), f1
                g1, g2 = _geometric_growth(returns, f1), g1
        refined_f = 0.5 * (f1 + f2)
        refined_g = _geometric_growth(returns, refined_f)
        if refined_g > best_g:
            best_f = refined_f
            best_g = refined_g
    return best_f, best_g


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
        try:
            valid = not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(float(value))
        except OverflowError:
            valid = False
        if not valid:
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
    try:
        squared_deviations = sum((r - mean_r) ** 2 for r in trade_returns)
    except OverflowError as exc:
        raise ValueError("non-finite X-Ray moments") from exc
    var_r = squared_deviations / max(n - 1, 1)
    observed_std = math.sqrt(squared_deviations / n)
    std_r = max(math.sqrt(var_r), 1e-12)
    skew = (sum(((r - mean_r) / observed_std) ** 3 for r in trade_returns) / n) if observed_std > 1e-12 else 0.0
    kurtosis = (
        sum(((r - mean_r) / observed_std) ** 4 for r in trade_returns) / n
        if observed_std > 1e-12
        else 3.0
    )
    if not all(math.isfinite(value) for value in (mean_r, var_r, skew, kurtosis)):
        raise ValueError("non-finite X-Ray moments")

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
    deflated_sharpe = _deflated_sharpe_prob(
        mean_r, std_r, skew, kurtosis, n, num_trials
    )
    lab_noise = t_stat < noise_threshold or deflated_sharpe < 0.95

    # 3. Inverse Friction Breaking Point: extra per-trade cost that zeroes mean_r
    friction_be = max(0.0, mean_r)
    friction_be_geometric = _geometric_friction_break_even(trade_returns)

    # 4. Empirical Kelly peak directly on actual return distribution (captures f^3, f^4 fat tails!)
    max_possible_f = (0.95 / abs(worst)) if worst < 0 else 5.0
    grid_hi = min(5.0, max_possible_f)
    best_f, _best_g = _search_kelly(trade_returns, grid_hi)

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

    bootstrap_block_length = max(2, min(20, int(round(n ** (1.0 / 3.0)))))
    bootstrap_n_sims = 2000
    ruin_1x = _bootstrap_ruin_prob(
        trade_returns,
        1.0,
        ruin_dd,
        n_sims=bootstrap_n_sims,
        seed=42,
        block_length=bootstrap_block_length,
    )
    if safe_f > 0 and _bootstrap_ruin_prob(
        trade_returns,
        safe_f,
        ruin_dd,
        n_sims=bootstrap_n_sims,
        seed=42,
        block_length=bootstrap_block_length,
    ) > 0.05:
        lo, hi = 0.0, safe_f
        for _ in range(14):
            mid = 0.5 * (lo + hi)
            if _bootstrap_ruin_prob(
                trade_returns,
                mid,
                ruin_dd,
                n_sims=bootstrap_n_sims,
                seed=42,
                block_length=bootstrap_block_length,
            ) <= 0.05:
                lo = mid
            else:
                hi = mid
        safe_f = lo
    ruin_safe = _bootstrap_ruin_prob(
        trade_returns,
        safe_f,
        ruin_dd,
        n_sims=bootstrap_n_sims,
        seed=42,
        block_length=bootstrap_block_length,
    )

    flags: List[str] = []
    if mean_r <= 0:
        flags.append("NEGATIVE_OR_ZERO_EDGE")
    if tail_bomb:
        flags.append("TAIL_BOMB_HIDDEN_CONCAVITY")
    if lab_noise:
        failures = []
        if t_stat < noise_threshold:
            failures.append(f"t={t_stat:.2f} < noise_bar={noise_threshold:.2f}")
        if deflated_sharpe < 0.95:
            failures.append(f"DSR={deflated_sharpe:.3f} < 0.95")
        flags.append(f"LAB_OVERFIT_RISK ({'; '.join(failures)}; {num_trials} trials)")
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
        friction_break_even_geometric=friction_be_geometric,
        trades_for_95pct_proof=trades_needed,
        lab_noise_warning=lab_noise,
        tail_bomb_warning=tail_bomb,
        empirical_kelly_f=best_f,
        safe_left_f=safe_f,
        bootstrap_ruin_prob_at_1x=ruin_1x,
        bootstrap_ruin_prob_at_safe=ruin_safe,
        bootstrap_block_length=bootstrap_block_length,
        bootstrap_n_sims=bootstrap_n_sims,
        deflated_sharpe_prob=deflated_sharpe,
        multiple_testing_threshold=noise_threshold,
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
