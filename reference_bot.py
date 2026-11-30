"""Reference Blueprint: Dual-Sleeve Bot (Convex Trend + Concave Carry) wired to RiskCore, MarketStress, VaultSweep & Forensics."""

from __future__ import annotations

import math
import random
import tempfile
from contextlib import ExitStack
from pathlib import Path
from typing import List, Tuple

from forensics import analyze_audit_log, print_report
from market_stress import CryptoMarketTelemetry, compute_crypto_stress_mult
from risk_core import RiskConfig
from sidecar import SidecarEngine


def _position_return(side: str, entry_price: float, price: float) -> float:
    """Linear USD return for a long or short position."""
    if side == "long":
        return price / entry_price - 1.0
    return (entry_price - price) / entry_price


def _trend_exit_accounting(
    side: str,
    entry_notional: float,
    entry_price: float,
    price: float,
    taker_fee_rt: float,
) -> Tuple[float, float, float, float, float]:
    """Linear-USD exit notional, fees, and net round-trip return.

    Quantity is ``entry_notional / entry_price`` for both sides, so the exit
    notional is ``qty * price = entry_notional * price / entry_price``.  A
    profitable short therefore exits with *less* notional than it entered.
    """
    gross_r = _position_return(side, entry_price, price)
    exit_notional = entry_notional * (price / entry_price)
    entry_fee = entry_notional * taker_fee_rt / 2.0
    exit_fee = exit_notional * taker_fee_rt / 2.0
    net_r = (entry_notional * gross_r - entry_fee - exit_fee) / entry_notional
    return gross_r, exit_notional, entry_fee, exit_fee, net_r


def generate_multi_regime_feed(n_days: int = 365, seed: int = 2026) -> List[Tuple[float, float, CryptoMarketTelemetry]]:
    """Generates (price, daily_funding_rate, market_telemetry) across Bull, Chop, Crash & Recovery."""
    rng = random.Random(seed)
    price = 50000.0
    feed: List[Tuple[float, float, CryptoMarketTelemetry]] = []

    for d in range(n_days):
        if d < 100:  # Calm Bull
            ret = rng.gauss(0.004, 0.025)
            fund_ann = rng.uniform(0.18, 0.35)
            tel = CryptoMarketTelemetry(0.9, fund_ann, 1.1, 0.20)
        elif d < 140:  # Overheated Powder-Keg before Crash
            ret = rng.gauss(0.002, 0.020)
            fund_ann = rng.uniform(0.55, 0.85)
            tel = CryptoMarketTelemetry(1.85, fund_ann, 2.8, 0.04)
        elif d == 140:  # Sudden Liquidation Cascade Crash!
            ret = -0.28
            fund_ann = -0.40
            tel = CryptoMarketTelemetry(2.2, 0.70, 5.0, 0.02)
        elif d < 210:  # High-Vol Downtrend / Crisis
            ret = rng.gauss(-0.005, 0.050)
            fund_ann = rng.uniform(-0.25, 0.05)
            tel = CryptoMarketTelemetry(1.2, abs(fund_ann), 2.5, 0.09)
        else:  # Choppy Recovery & New Bull
            ret = rng.gauss(0.003, 0.030)
            fund_ann = rng.uniform(0.12, 0.30)
            tel = CryptoMarketTelemetry(0.8, fund_ann, 1.2, 0.18)

        price = max(1000.0, price * math.exp(ret))
        feed.append((price, fund_ann / 365.0, tel))
    return feed


def run_reference_bot(*, audit_out: Path | None = None) -> SidecarEngine:
    """Run the 1-year dual-sleeve blueprint.

    ``audit_out`` keeps the SHA-256 audit chain in a caller-chosen location so
    tests can verify fill semantics; by default it lives in a temp directory.
    The returned engine is closed; its in-memory core is available for inspection.
    """
    feed = generate_multi_regime_feed(365, seed=2026)
    taker_fee_rt = 0.0016  # Honest round-trip taker cost (avoids Limit Adverse Selection)

    with tempfile.TemporaryDirectory() as tmp, ExitStack() as resources:
        state_path = Path(tmp) / "state.json"
        audit_path = Path(audit_out) if audit_out is not None else Path(tmp) / "audit.jsonl"
        cfg = RiskConfig(
            min_s_price=8.0,
            max_s_struct=0.45,
            initial_floor_ratio=0.80,
            vol_floor=0.035,
            lease_ttl_sec=90000.0,
            canary_unlock_sec=86400.0 * 7,
        )
        engine = resources.enter_context(SidecarEngine(state_path, audit_path, config=cfg))

        # Isolated watertight sleeves: 50% Convex Trend + 50% Concave Carry
        engine.handle("/register_sleeve", {"strategy_id": "trend_convex", "equity": 5000.0}, now=0.0)
        engine.handle("/register_sleeve", {"strategy_id": "carry_concave", "equity": 5000.0}, now=0.0)
        code, payload = engine.handle(
            "/register_close_producer", {"producer": "reference-close", "reason": "new simulation"}, now=0.0
        )
        if code != 200:
            raise RuntimeError(f"reference close producer registration rejected: {payload}")

        prices: List[float] = []
        trend_pos = None  # (side, notional, entry_price)
        carry_notional = 0.0
        carry_cum_ret = 0.0
        carry_funding_sequence = 0
        close_sequence = 0
        now = 0.0

        for day, (price, daily_fund, tel) in enumerate(feed):
            now += 86400.0
            prev_price = prices[-1] if prices else price
            daily_ret = (price / prev_price) - 1.0
            prices.append(price)

            stress_mult = compute_crypto_stress_mult(tel)
            active_positions = []
            trend_upnl = 0.0
            if trend_pos:
                t_side, t_not, t_entry = trend_pos
                t_ret = _position_return(t_side, t_entry, price)
                trend_upnl = t_not * t_ret
                active_positions.append({
                    "strategy_id": "trend_convex", "asset": "BTC", "venue": "binance",
                    "collateral": "USDC", "side": t_side, "notional": t_not
                })
            if carry_notional > 0:
                active_positions.append({
                    "strategy_id": "carry_concave", "asset": "BTC_CARRY", "venue": "okx",
                    "collateral": "USDT", "side": "long", "notional": carry_notional,
                    # Look through to BTC so the two sleeves share the structural
                    # fault domain even though carry uses a distinct asset label.
                    "risk_roots": ["BTC"],
                })

            total_eq = (
                engine.core.sleeves["trend_convex"].equity + trend_upnl
                + engine.core.sleeves["carry_concave"].equity
            )
            # Renew Dead-Man's Lease + inject market volatility & Powder-Keg stress.
            # Snapshots go through the sidecar so they appear in audit.jsonl.
            code, snap = engine.handle(
                "/snapshot",
                {
                    "total_equity": total_eq,
                    "positions": active_positions,
                    "asset_daily_returns": {"BTC": daily_ret, "BTC_CARRY": abs(daily_fund) * 10.0},
                    "sleeve_unrealized_pnl": {"trend_convex": trend_upnl, "carry_concave": 0.0},
                    "market_stress_mult": stress_mult,
                },
                now=now,
            )
            if code != 200:
                raise RuntimeError(f"reference snapshot rejected: {snap}")

            # --- SLEEVE 1: CONVEX TREND (Simple 20-day Donchian Breakout, 10-day Exit) ---
            if day >= 20:
                hi20 = max(prices[-21:-1])
                lo20 = min(prices[-21:-1])
                hi10 = max(prices[-11:-1])
                lo10 = min(prices[-11:-1])

                if trend_pos:
                    t_side, t_not, t_entry = trend_pos
                    should_exit = (t_side == "long" and price <= lo10) or (t_side == "short" and price >= hi10)
                    if should_exit:
                        # Always-allowed reduce-only exit
                        engine.handle(
                            "/evaluate",
                            {
                                "intent": {
                                    "strategy_id": "trend_convex", "asset": "BTC", "venue": "binance",
                                    "collateral": "USDC", "side": "short" if t_side == "long" else "long",
                                    "desired_notional": t_not, "reduce_only": True,
                                }
                            },
                            now=now + 1,
                        )
                        gross_r, _exit_notional, _entry_fee, exit_fee, net_r = (
                            _trend_exit_accounting(
                                t_side, t_not, t_entry, price, taker_fee_rt
                            )
                        )
                        code, fill = engine.handle(
                            "/fill",
                            {
                                "strategy_id": "trend_convex",
                                "realized_pnl": t_not * gross_r - exit_fee,
                                "raw_return": net_r,
                                "trade_realized_pnl": t_not * net_r,
                                "released_unrealized_pnl": trend_upnl,
                                "is_close": True,
                                "close_producer": "reference-close",
                                "close_sequence": close_sequence + 1,
                                "execution_id": f"reference-{close_sequence + 1}",
                                "counts_for_canary": True,
                                "expected_price": price,
                                "actual_price": price,
                                "asset": "BTC",
                                "side": "short" if t_side == "long" else "long",
                            },
                            now=now + 2,
                        )
                        if code != 200 or fill.get("duplicate"):
                            raise RuntimeError(f"trend exit fill rejected or ambiguous: {fill}")
                        close_sequence += 1
                        trend_pos = None

                if trend_pos is None and (price >= hi20 or price <= lo20):
                    side = "long" if price >= hi20 else "short"
                    desired = engine.core.sleeves["trend_convex"].equity * 1.2
                    _, dec = engine.handle(
                        "/evaluate",
                        {
                            "intent": {
                                "strategy_id": "trend_convex", "asset": "BTC", "venue": "binance",
                                "collateral": "USDC", "side": side, "desired_notional": desired,
                                "horizon_days": 5.0,
                            }
                        },
                        now=now + 3,
                    )
                    if dec["action"] in ("ALLOW", "RESIZE", "CANARY") and dec["approved_notional"] > 0:
                        trend_pos = (side, dec["approved_notional"], price)
                        entry_fee = dec["approved_notional"] * taker_fee_rt / 2.0
                        engine.handle(
                            "/fill",
                            {
                                "order_id": dec["order_id"],
                                "filled_notional": dec["approved_notional"],
                                "strategy_id": "trend_convex",
                                "realized_pnl": -entry_fee,
                                "raw_return": 0.0,
                                "is_close": False,
                                "counts_for_canary": False,
                                "expected_price": price,
                                "actual_price": price,
                                "asset": "BTC",
                                "side": side,
                            },
                            now=now + 4,
                        )

            # --- SLEEVE 2: CONCAVE CARRY (Harvest positive funding; step back when powder-keg overheats!) ---
            if carry_notional > 0:
                # Realize daily carry (plus basis shock if crash day!)
                basis_shock = -0.08 if day == 140 else 0.0
                c_ret = daily_fund + basis_shock
                # Daily accrual is not a completed trade: it must not advance
                # Canary credits or the EMA.  The cumulative return is presented
                # once, when the carry position actually closes.
                code, payload = engine.handle(
                    "/fill",
                    {
                        "strategy_id": "carry_concave",
                        "realized_pnl": carry_notional * c_ret,
                        "raw_return": 0.0,
                        "is_close": False,
                        "counts_for_canary": False,
                        "cashflow_producer": "reference-carry",
                        "cashflow_sequence": carry_funding_sequence + 1,
                    },
                    now=now + 5,
                )
                if code != 200 or payload.get("duplicate"):
                    raise RuntimeError(f"reference funding fill rejected or duplicated: {payload}")
                carry_funding_sequence += 1
                carry_cum_ret += c_ret
                if daily_fund <= 0 or stress_mult > 2.2:
                    code, dec = engine.handle(
                        "/evaluate",
                        {
                            "intent": {
                                "strategy_id": "carry_concave",
                                "asset": "BTC_CARRY",
                                "venue": "okx",
                                "collateral": "USDT",
                                "side": "short",
                                "desired_notional": carry_notional,
                                "horizon_days": 1.0,
                                "reduce_only": True,
                                "risk_roots": ["BTC"],
                            }
                        },
                        now=now + 6,
                    )
                    if code != 200 or dec["action"] != "ALLOW":
                        raise RuntimeError(f"carry exit evaluation rejected: {dec}")
                    exit_fee = carry_notional * taker_fee_rt / 2.0
                    code, fill = engine.handle(
                        "/fill",
                        {
                            "strategy_id": "carry_concave",
                            "realized_pnl": -exit_fee,
                            # Funding PnL was already realized daily (as a
                            # non-Canary accrual).  The closing fill only books
                            # the exit fee, so it must report a sign-consistent
                            # (fee-adjusted) return; reporting a positive
                            # cumulative return on a loss fill would trip the
                            # Canary dust-return guard.
                            "raw_return": -taker_fee_rt,
                            "is_close": True,
                            "close_producer": "reference-close",
                            "close_sequence": close_sequence + 1,
                            "execution_id": f"reference-{close_sequence + 1}",
                            "counts_for_canary": True,
                            "released_unrealized_pnl": 0.0,
                            "side": "short",
                        },
                        now=now + 7,
                    )
                    if code != 200 or fill.get("duplicate"):
                        raise RuntimeError(f"carry exit fill rejected or ambiguous: {fill}")
                    close_sequence += 1
                    carry_notional = 0.0
                    carry_cum_ret = 0.0
            elif daily_fund * 365.0 > 0.15 and stress_mult < 1.8:
                desired_c = engine.core.sleeves["carry_concave"].equity
                _, dec = engine.handle(
                    "/evaluate",
                    {
                        "intent": {
                            "strategy_id": "carry_concave", "asset": "BTC_CARRY", "venue": "okx",
                            "collateral": "USDT", "side": "long", "desired_notional": desired_c,
                            "horizon_days": 1.0, "risk_roots": ["BTC"],
                        }
                    },
                    now=now + 6,
                )
                if dec["action"] in ("ALLOW", "RESIZE", "CANARY") and dec["approved_notional"] > 0:
                    carry_notional = dec["approved_notional"]
                    carry_cum_ret = 0.0
                    entry_fee = carry_notional * taker_fee_rt / 2.0
                    engine.handle(
                        "/fill",
                        {
                            "order_id": dec["order_id"],
                            "filled_notional": carry_notional,
                            "strategy_id": "carry_concave",
                            "realized_pnl": -entry_fee,
                            "raw_return": 0.0,
                            "is_close": False,
                            "counts_for_canary": False,
                        },
                        now=now + 7,
                    )

            # --- ONE-WAY COLD VAULT SWEEP (Check every 30 days) ---
            if day > 0 and day % 30 == 0:
                _, health = engine.handle("/health", {}, now=now + 8)
                for sid, sweep_amt in health["suggested_vault_sweeps"].items():
                    if sweep_amt >= 100.0:
                        engine.handle(
                            "/capital_flow",
                            {
                                "strategy_id": sid, "delta_amount": -sweep_amt,
                                "is_vault_sweep": True,
                                "capital_flow_producer": sid, "capital_flow_sequence": (
                                    engine.core.capital_flow_streams.get(sid, {}).get("sequence", 0) + 1
                                ),
                            },
                            now=now + 9,
                        )

        # Final summary + Post-Flight Forensics from audit.jsonl!
        s_t = engine.core.sleeves["trend_convex"]
        s_c = engine.core.sleeves["carry_concave"]
        active_total = s_t.equity + s_c.equity
        vault_total = s_t.vault_swept_total + s_c.vault_swept_total
        print("=== 1-YEAR REFERENCE BOT SUMMARY (Start: $10,000) ===")
        print(f"Trend (Convex)  : active=${s_t.equity:,.2f} | cold_vault=${s_t.vault_swept_total:,.2f} | canary={s_t.in_canary}")
        print(f"Carry (Concave) : active=${s_c.equity:,.2f} | cold_vault=${s_c.vault_swept_total:,.2f} | canary={s_c.in_canary}")
        print(f"TOTAL WEALTH    : ${active_total + vault_total:,.2f} (active=${active_total:,.2f} + cold_vault=${vault_total:,.2f})\n")
        print_report(analyze_audit_log(audit_path))
        return engine


if __name__ == "__main__":
    run_reference_bot()
