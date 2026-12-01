"""Optional Crypto Powder-Keg Adapter: maps observable market fragility -> dimensionless stress_mult (>= 1.0).

Keeps RiskCore 100% market-agnostic: RiskCore only consumes `market_stress_mult >= 1.0`,
never knowing anything about Open Interest, Funding Rates, or DeFi liquidations.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CryptoMarketTelemetry:
    oi_to_spot_ratio: float       # Perpetual Open Interest / Daily Spot Volume (normal ~0.5, crowded > 1.5)
    abs_funding_annual: float     # |Annualized Funding Rate| (normal ~0.10, extreme > 0.50)
    spread_vs_normal: float       # Current bid-ask spread / 30d median spread (normal ~1.0, thin > 3.0)
    liq_wall_dist_pct: float      # Distance (%) to major on-chain/perp liquidation cluster (safe > 0.15, close < 0.05)


def _finite(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    try:
        number = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} must be a finite number") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    return number


def compute_crypto_stress_mult(t: CryptoMarketTelemetry, max_mult: float = 3.0) -> float:
    """
    Convert 4 observable, non-predictive fragility indicators into a bounded stress multiplier in [1.0, max_mult].
    Zero price prediction: only measures how full the market's powder keg is right now.
    """
    oi_to_spot_ratio = _finite(t.oi_to_spot_ratio, "oi_to_spot_ratio")
    abs_funding_annual = _finite(t.abs_funding_annual, "abs_funding_annual")
    spread_vs_normal = _finite(t.spread_vs_normal, "spread_vs_normal")
    liq_wall_dist_pct = _finite(t.liq_wall_dist_pct, "liq_wall_dist_pct")
    max_mult = _finite(max_mult, "max_mult")
    if max_mult < 1.0:
        raise ValueError("max_mult must be >= 1.0")
    if oi_to_spot_ratio < 0.0:
        raise ValueError("oi_to_spot_ratio must be non-negative")
    if abs_funding_annual < 0.0:
        raise ValueError("abs_funding_annual must be non-negative")
    if spread_vs_normal <= 0.0:
        raise ValueError("spread_vs_normal must be positive")
    if liq_wall_dist_pct < 0.0:
        raise ValueError("liq_wall_dist_pct must be non-negative")

    # Each component maps calmly into [0.0, 1.0]
    s_oi = min(1.0, max(0.0, (oi_to_spot_ratio - 0.8) / 1.2))
    s_fund = min(1.0, max(0.0, (abs_funding_annual - 0.15) / 0.60))
    s_spread = min(1.0, max(0.0, (spread_vs_normal - 1.5) / 3.5))
    s_liq = min(1.0, max(0.0, (0.12 - liq_wall_dist_pct) / 0.09))

    # Weighted blend -> [0.0, 1.0] -> mapped to [1.0, max_mult]
    powder_keg = 0.35 * s_oi + 0.30 * s_fund + 0.15 * s_spread + 0.20 * s_liq
    return min(max_mult, round(1.0 + powder_keg * (max_mult - 1.0), 3))
