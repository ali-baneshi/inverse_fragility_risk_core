"""Synthetic out-of-sample replay through X-Ray and RiskCore."""

from __future__ import annotations

import random
import math
from dataclasses import dataclass
from typing import Optional, Sequence, Tuple

from inverse_fragility.risk_core import RiskConfig, RiskCore, TradeIntent
from inverse_fragility.xray import XRayReport, run_xray


@dataclass(frozen=True)
class DeploymentPlan:
    deploy: bool
    start_in_canary: bool
    config: RiskConfig
    note: str


def derive_deployment_plan(
    report: XRayReport,
    ruin_dd: float = 0.25,
    max_s_struct: float = 0.30,
    holding_period_days: Optional[float] = None,
) -> DeploymentPlan:
    """
    Bridge X-Ray -> RiskCore with an explicit sizing formula:
      At start, cushion = ruin_dd * E, and RiskCore sizes notional/E = (ruin_dd / min_s_price) / vol_floor.
      Solving for min_s_price so initial sizing matches X-Ray's Inverse-Bootstrap safe_left_f:
          min_s_price = ruin_dd / (safe_left_f * vol_floor)
    """
    if not 0.0 < max_s_struct <= 1.0:
        raise ValueError("max_s_struct must be in (0, 1]")
    if (isinstance(holding_period_days, bool) or not isinstance(holding_period_days, (int, float))
            or not math.isfinite(holding_period_days) or holding_period_days <= 0):
        raise ValueError("holding_period_days must be a finite positive number")
    blocked_flag = any(flag.startswith(("LAB_OVERFIT_RISK", "LUCKY_OUTLIER_DEPENDENT"))
                       for flag in report.flags)
    if (report.verdict == "DANGEROUS" or report.safe_left_f <= 1e-4 or report.lab_noise_warning
            or blocked_flag or report.bootstrap_ruin_prob_at_1x >= 0.50):
        return DeploymentPlan(
            deploy=False,
            start_in_canary=True,
            config=RiskConfig(),
            note="BLOCKED_PRE_FLIGHT (DANGEROUS, OVERFIT, OUTLIER DEPENDENCE, OR EXTREME RUIN)",
        )

    vol_floor = max(report.std_ret / math.sqrt(holding_period_days), 0.03)
    min_s_price = max(6.0, ruin_dd / (report.safe_left_f * vol_floor))
    cfg = RiskConfig(
        min_s_price=min_s_price,
        max_s_struct=max_s_struct,
        initial_floor_ratio=1.0 - ruin_dd,
        vol_floor=vol_floor,
        canary_ratio=0.05,
        canary_unlock_ret=0.12,
        canary_unlock_trades=15,
        canary_unlock_sec=86400.0,
    )
    cautionary_flags = (
        "lab_noise_warning",
        "tail_bomb_warning",
        "LUCKY_OUTLIER_DEPENDENT",
        "NO_LOSING_TRADES_OBSERVED",
        "FRAGILE_TO_SLIPPAGE",
    )
    cold_start_canary = (
        report.lab_noise_warning
        or report.tail_bomb_warning
        or any(
            flag.startswith(name)
            for flag in report.flags
            for name in cautionary_flags
        )
    )
    note = (
        f"DEPLOY_COLD_START_CANARY (min_s_price={cfg.min_s_price}, vol_floor={cfg.vol_floor:.1%})"
        if cold_start_canary
        else f"DEPLOY_ACTIVE (min_s_price={cfg.min_s_price}, vol_floor={cfg.vol_floor:.1%})"
    )
    return DeploymentPlan(deploy=True, start_in_canary=cold_start_canary, config=cfg, note=note)


def replay_oos(
    oos_returns: Sequence[float],
    plan: DeploymentPlan,
    slippage_shock_step: int = -1,
) -> Tuple[float, float, float, float]:
    """Compare unprotected and protected long-only synthetic returns."""
    for raw_return in oos_returns:
        try:
            valid = (not isinstance(raw_return, bool) and isinstance(raw_return, (int, float))
                     and math.isfinite(raw_return) and raw_return >= -1.0)
        except OverflowError:
            valid = False
        if not valid:
            raise ValueError("synthetic long-only returns must be finite and at least -1")
    # 1. Raw unprotected 1.0x
    raw_eq = 10000.0
    raw_peak = raw_eq
    raw_mdd = 0.0
    for t, r in enumerate(oos_returns):
        eff_r = r - (0.03 if t == slippage_shock_step else 0.0)
        raw_eq = max(0.0, raw_eq * (1.0 + eff_r))
        raw_peak = max(raw_peak, raw_eq)
        if raw_peak > 0:
            raw_mdd = max(raw_mdd, (raw_peak - raw_eq) / raw_peak)

    # 2. Protected by X-Ray + RiskCore
    if not plan.deploy:
        return raw_eq, raw_mdd * 100.0, 10000.0, 0.0

    core = RiskCore(plan.config)
    core.register_sleeve("strat", 10000.0)
    core.register_close_producer("pipeline-demo", "synthetic replay")
    close_sequence = 0
    if plan.start_in_canary:
        core.start_canary("strat", 0.0)

    prot_peak = 10000.0
    prot_mdd = 0.0
    now = 0.0

    for t, r in enumerate(oos_returns):
        now += 7200.0  # 1 trade every 2 hours
        eq_now = core.sleeves["strat"].equity
        # Only yesterday's completed return is knowable before today's trade.
        prior_return = abs(oos_returns[t - 1]) if t > 0 else None
        core.on_snapshot(
            now,
            eq_now,
            [],
            {"ASSET": prior_return} if prior_return is not None else None,
        )
        dec = core.evaluate(
            TradeIntent("strat", "ASSET", "venue_A", "USDC", "long", desired_notional=eq_now),
            now=now + 1.0,
        )
        if dec.action == "REJECT" or dec.approved_notional <= 0:
            continue

        slip = 0.03 if t == slippage_shock_step else 0.0
        eff_r = r - slip
        pnl = dec.approved_notional * eff_r
        entry_notional = dec.approved_notional * (1.0 + slip)
        core.on_fill(
            order_id=dec.order_id,
            strategy_id="strat",
            realized_pnl=0.0,
            raw_return=0.0,
            timestamp=now + 2.0,
            expected_price=100.0,
            actual_price=100.0 * (1.0 + slip),
            asset="ASSET",
            side="long",
            is_close=False,
            counts_for_canary=False,
            filled_notional=entry_notional,
        )
        close_sequence += 1
        core.on_fill(
            order_id=None,
            strategy_id="strat",
            realized_pnl=pnl,
            raw_return=pnl / entry_notional,
            timestamp=now + 2.0,
            asset="ASSET",
            side="short",
            close_producer="pipeline-demo",
            close_sequence=close_sequence,
            execution_id=f"synthetic-{close_sequence}",
        )
        new_eq = core.sleeves["strat"].equity
        prot_peak = max(prot_peak, new_eq)
        if prot_peak > 0:
            prot_mdd = max(prot_mdd, (prot_peak - new_eq) / prot_peak)

    return raw_eq, raw_mdd * 100.0, core.sleeves["strat"].equity, prot_mdd * 100.0


def main() -> None:
    rng = random.Random(7)

    # In-sample backtests (what the trader sees BEFORE going live)
    is_trend = [abs(rng.gauss(0.08, 0.03)) if rng.random() < 0.38 else -abs(rng.gauss(0.03, 0.01)) for _ in range(250)]
    is_bomb = [-0.30 if rng.random() < 0.035 else rng.gauss(0.012, 0.003) for _ in range(250)]
    is_overfit = [rng.gauss(0.0018, 0.012) for _ in range(250)]

    cases = [
        ("1. Honest Trend (Healthy OOS + Vol Spike)", is_trend, 5, "trend"),
        ("2. Smooth Tail-Bomb (Random OOS Losses)", is_bomb, 3, "bomb"),
        ("3. Overfit Scalper (Negative-Drift OOS)", is_overfit, 500, "overfit"),
    ]

    for title, is_rets, trials, kind in cases:
        rep = run_xray(title, is_rets, ruin_dd=0.25, num_trials=trials)
        plan = derive_deployment_plan(rep, ruin_dd=0.25, max_s_struct=0.90, holding_period_days=1.0)

        raw_fs, raw_dds, prot_fs, prot_dds = [], [], [], []
        for s in range(100):
            rgen = random.Random(1000 + s)
            if kind == "trend":
                oos = [
                    (abs(rgen.gauss(0.08, 0.03)) if rgen.random() < 0.38 else -abs(rgen.gauss(0.03, 0.01)))
                    * (1.8 if 90 <= i <= 115 else 1.0)
                    for i in range(250)
                ]
                shock = 100
            elif kind == "bomb":
                oos = [-0.35 if rgen.random() < 0.04 else rgen.gauss(0.012, 0.003) for _ in range(250)]
                shock = -1
            else:
                oos = [rgen.gauss(-0.002, 0.012) for _ in range(250)]
                shock = -1

            rf, rdd, pf, pdd = replay_oos(oos, plan, slippage_shock_step=shock)
            raw_fs.append(rf); raw_dds.append(rdd)
            prot_fs.append(pf); prot_dds.append(pdd)

        raw_fs.sort(); raw_dds.sort(); prot_fs.sort(); prot_dds.sort()
        print(f"\n=== {title} ===")
        print(f"  X-Ray -> {rep.verdict} | SafeLeft={rep.safe_left_f:.2f}x | Plan: {plan.note}")
        print(f"  RAW 1.0x  | med_final=${raw_fs[50]:9.0f} | p10_final=${raw_fs[10]:8.0f} | med_MaxDD={raw_dds[50]:5.1f}%")
        print(f"  PROTECTED | med_final=${prot_fs[50]:9.0f} | p10_final=${prot_fs[10]:8.0f} | med_MaxDD={prot_dds[50]:5.1f}%")


if __name__ == "__main__":
    main()
