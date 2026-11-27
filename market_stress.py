"""Optional Crypto Powder-Keg Adapter: maps observable market fragility -> dimensionless stress_mult (>= 1.0).

Keeps RiskCore 100% market-agnostic: RiskCore only consumes `market_stress_mult >= 1.0`,
never knowing anything about Open Interest, Funding Rates, or DeFi liquidations.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CryptoMarketTelemetry:
    oi_to_spot_ratio: float       # Perpetual Open Interest / Daily Spot Volume (normal ~0.5, crowded > 1.5)
    abs_funding_annual: float     # |Annualized Funding Rate| (normal ~0.10, extreme > 0.50)
    spread_vs_normal: float       # Current bid-ask spread / 30d median spread (normal ~1.0, thin > 3.0)
    liq_wall_dist_pct: float      # Distance (%) to major on-chain/perp liquidation cluster (safe > 0.15, close < 0.05)


def compute_crypto_stress_mult(t: CryptoMarketTelemetry, max_mult: float = 3.0) -> float:
    """
    Convert 4 observable, non-predictive fragility indicators into a bounded stress multiplier in [1.0, max_mult].
    Zero price prediction: only measures how full the market's powder keg is right now.
    """
    # Each component maps calmly into [0.0, 1.0]
    s_oi = min(1.0, max(0.0, (t.oi_to_spot_ratio - 0.8) / 1.2))
    s_fund = min(1.0, max(0.0, (t.abs_funding_annual - 0.15) / 0.60))
    s_spread = min(1.0, max(0.0, (t.spread_vs_normal - 1.5) / 3.5))
    s_liq = min(1.0, max(0.0, (0.12 - t.liq_wall_dist_pct) / 0.09))

    # Weighted blend -> [0.0, 1.0] -> mapped to [1.0, max_mult]
    powder_keg = 0.35 * s_oi + 0.30 * s_fund + 0.15 * s_spread + 0.20 * s_liq
    return round(1.0 + powder_keg * (max_mult - 1.0), 3)
