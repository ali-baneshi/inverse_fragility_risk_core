"""Convert preflight diagnostics into a deployment decision."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from inverse_fragility.risk_core import RiskConfig
from inverse_fragility.xray import XRayReport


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
