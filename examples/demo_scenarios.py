"""Verification suite testing 12 real-world edge cases & production bug traps on RiskCore v0.2."""

from dataclasses import replace

from inverse_fragility.risk_core import Position, RiskConfig, RiskCore, TradeIntent


def run_demos() -> None:
    cfg = RiskConfig(min_s_price=10.0, max_s_struct=0.30, vol_floor=0.04, lease_ttl_sec=30.0)
    core = RiskCore(cfg)
    core.register_sleeve("trend_A", 5000.0)
    core.register_sleeve("meanrev_B", 5000.0)
    core.register_close_producer("demo", "synthetic scenario executions")

    t = 1000.0
    core.on_snapshot(t, 10000.0, [], {"BTC": 0.04, "SOL": 0.08})

    # 1. Normal trade capped by S_price (cushion 1000 / 10 = 100 -> 2500 on 4% vol)
    d1 = core.evaluate(TradeIntent("trend_A", "BTC", "venue_A", "USDC", "long", 4000.0), now=t + 1)
    if not (d1.action == "RESIZE" and abs(d1.approved_notional - 2500.0) < 1.0):
        raise AssertionError()
    print(f"[1]  Normal BTC entry          -> {d1.action:6s} | size=${d1.approved_notional:7.2f} | S_price={d1.s_price:5.2f} | {d1.reason}")

    # 2. Concurrency burst blocked by in-flight reservation
    d2 = core.evaluate(TradeIntent("trend_A", "BTC", "venue_A", "USDC", "long", 2500.0), now=t + 1)
    if not (d2.action == "REJECT"):
        raise AssertionError()
    print(f"[2]  Concurrency burst         -> {d2.action:6s} | {d2.reason}")

    # 3. Correlated SOL stacking next to $1,500 BTC
    core.on_cancel(d1.order_id)
    btc_pos = Position("trend_A", "BTC", "venue_A", "USDC", "long", 1500.0)
    core.on_snapshot(
        t + 5,
        10000.0,
        [btc_pos],
        {"BTC": 0.04, "SOL": 0.08},
        sleeve_unrealized_pnl={"trend_A": 0.0},
    )
    d3 = core.evaluate(TradeIntent("trend_A", "SOL", "venue_B", "USDT", "long", 2000.0), now=t + 6)
    if not (d3.action == "RESIZE" and abs(d3.approved_notional - 500.0) < 1.0):
        raise AssertionError()
    print(f"[3]  Correlated SOL stack      -> {d3.action:6s} | size=${d3.approved_notional:7.2f} | S_price={d3.s_price:5.2f}")
    core.on_cancel(d3.order_id)

    # 4. Unrealized loss shrinks cushion immediately (without waiting for close!)
    # trend_A has -$500 unrealized PnL -> effective cushion drops from $1,000 to $500 -> max BTC drops from $2,500 to $1,250
    loss_pos = Position("trend_A", "ETH", "venue_A", "USDC", "short", 1e-8)
    core.on_snapshot(t + 10, 9500.0, [loss_pos], {"BTC": 0.04}, sleeve_unrealized_pnl={"trend_A": -500.0})
    d4 = core.evaluate(TradeIntent("trend_A", "BTC", "venue_A", "USDC", "long", 2500.0), now=t + 11)
    if not (d4.action == "RESIZE" and abs(d4.approved_notional - 1250.0) < 1.0):
        raise AssertionError()
    print(f"[4]  Unrealized -$500 loss     -> {d4.action:6s} | size=${d4.approved_notional:7.2f} (cut in half!) | S_price={d4.s_price:5.2f}")
    core.on_cancel(d4.order_id)

    # 5. Stale telemetry rejects NEW entry, yet ALWAYS ALLOWS reduce-only exit!
    d5_new = core.evaluate(TradeIntent("meanrev_B", "BTC", "venue_B", "USDT", "short", 500.0), now=t + 60)
    d5_exit = core.evaluate(TradeIntent("trend_A", "BTC", "venue_A", "USDC", "short", 1500.0, reduce_only=True), now=t + 60)
    if not (d5_new.action == "REJECT" and d5_exit.action == "ALLOW"):
        raise AssertionError()
    print(f"[5a] Stale telemetry NEW entry -> {d5_new.action:6s} | {d5_new.reason}")
    print(f"[5b] Stale telemetry EXIT      -> {d5_exit.action:6s} | {d5_exit.reason}")

    # 6. Reconciliation mismatch guard (exchange says $8,800 while ledger says $10,000 -> HALT!)
    core.on_snapshot(t + 70, 8800.0, [], {"BTC": 0.04})
    d6 = core.evaluate(TradeIntent("trend_A", "BTC", "venue_A", "USDC", "long", 500.0), now=t + 71)
    if not (d6.action == "REJECT" and d6.reason == "RECONCILIATION_MISMATCH_HALT"):
        raise AssertionError()
    print(f"[6]  Reconciliation mismatch   -> {d6.action:6s} | {d6.reason}")

    # 7. Isolated sleeve failure: meanrev_B dies into Canary, trend_A stays untouched
    b_position = Position("meanrev_B", "SOL", "venue_B", "USDT", "long", 5000.0)
    core.on_snapshot(t + 80, 10000.0, [b_position], {"BTC": 0.04},
                     sleeve_unrealized_pnl={"meanrev_B": 0.0})
    core.on_fill(None, "meanrev_B", realized_pnl=-950.0, raw_return=-0.19, timestamp=t + 80,
                 close_producer="demo", close_sequence=1, execution_id="synthetic-1")
    d7_b = core.evaluate(TradeIntent("meanrev_B", "SOL", "venue_B", "USDT", "long", 2000.0), now=t + 81)
    d7_a = core.evaluate(TradeIntent("trend_A", "BTC", "venue_A", "USDC", "long", 1500.0), now=t + 81)
    if not (d7_b.action == "CANARY" and d7_a.action == "ALLOW"):
        raise AssertionError()
    print(f"[7a] Dying sleeve B            -> {d7_b.action:6s} | size=${d7_b.approved_notional:7.2f}")
    print(f"[7b] Healthy sleeve A          -> {d7_a.action:6s} | size=${d7_a.approved_notional:7.2f}")
    core.on_cancel(d7_b.order_id); core.on_cancel(d7_a.order_id)

    # 8. Reality-Gap slippage brake + Time-gated Canary unlock
    a_short = Position("trend_A", "BTC", "venue_A", "USDC", "short", 1000.0)
    core.on_snapshot(t + 85, core.total_equity, [a_short], {"BTC": 0.04},
                     sleeve_unrealized_pnl={"trend_A": 0.0})
    core.on_fill(None, "trend_A", realized_pnl=-10.0, raw_return=-0.01, timestamp=t + 85,
                 expected_price=100.0, actual_price=103.0, asset="BTC", side="long",
                 close_producer="demo", close_sequence=2, execution_id="synthetic-2")
    if not (core.sleeves["trend_A"].in_canary is True):
        raise AssertionError()
    canary_position = Position("trend_A", "BTC", "venue_A", "USDC", "long", 300.0)
    for i in range(15):
        core.on_snapshot(t + 90 + i * 30, core.total_equity, [canary_position],
                         sleeve_unrealized_pnl={"trend_A": 0.0})
        core.on_fill(None, "trend_A", realized_pnl=3.0, raw_return=0.01, timestamp=t + 90 + i * 30,
                     close_producer="demo", close_sequence=i + 3, execution_id=f"synthetic-{i + 3}")
    if not (core.sleeves["trend_A"].in_canary is True):
        raise AssertionError()  # blocked by 24h time gate
    core.on_snapshot(t + 90000, core.total_equity, [canary_position], {"BTC": 0.04},
                     sleeve_unrealized_pnl={"trend_A": 0.0})
    core.on_fill(None, "trend_A", realized_pnl=3.0, raw_return=0.01, timestamp=t + 90000,
                 close_producer="demo", close_sequence=18, execution_id="synthetic-18")
    if not (core.sleeves["trend_A"].in_canary is False):
        raise AssertionError()
    print(f"[8]  Slippage->Canary->24h OK  -> unlocked={not core.sleeves['trend_A'].in_canary}")

    # 9. Anti-amnesia persistence: save & reload preserves meanrev_B Canary AND stays Fail-Closed until fresh snapshot!
    saved = core.dump_state()
    reborn = RiskCore.load_state(saved)
    if not (reborn.sleeves["meanrev_B"].in_canary is True):
        raise AssertionError()
    d9 = reborn.evaluate(TradeIntent("trend_A", "BTC", "venue_A", "USDC", "long", 500.0), now=t + 90005)
    if not (d9.action == "REJECT" and d9.reason == "STALE_TELEMETRY_LEASE_EXPIRED"):
        raise AssertionError()
    print(f"[9]  Crash-restart safety      -> meanrev_B_canary={reborn.sleeves['meanrev_B'].in_canary}, pre-snapshot={d9.action}")

    # 10. Ulysses Timelock: tightening is instant; loosening is timelocked 24h!
    now2 = t + 90010
    reborn.on_snapshot(now2, reborn.total_equity, [], {"BTC": 0.04})
    r_tight = reborn.request_config_update(replace(reborn.cfg, min_s_price=15.0), now=now2)
    if not (r_tight == "APPLIED_IMMEDIATELY" and reborn.cfg.min_s_price == 15.0):
        raise AssertionError()
    r_loose = reborn.request_config_update(replace(reborn.cfg, min_s_price=5.0), now=now2 + 1)
    if not (r_loose.startswith("TIMELOCKED_") and reborn.cfg.min_s_price == 15.0):
        raise AssertionError()
    reborn.on_snapshot(now2 + 90000, reborn.total_equity, [], {"BTC": 0.04})
    if not (reborn.cfg.min_s_price == 5.0):
        raise AssertionError()
    print(f"[10] Ulysses Timelock          -> tighten={r_tight}, loosen={r_loose} -> activated after 24h!")

    # 11. One-Way Cold Vault Sweep & Capital Flow: withdraw realized profit without false Canary or Recon Halt!
    sweep_position = Position("trend_A", "BTC", "venue_A", "USDC", "long", 5000.0)
    reborn.on_snapshot(now2 + 90005, reborn.total_equity, [sweep_position],
                       sleeve_unrealized_pnl={"trend_A": 0.0})
    reborn.on_fill(None, "trend_A", realized_pnl=2000.0, raw_return=0.40, timestamp=now2 + 90005,
                   close_producer="demo", close_sequence=19, execution_id="synthetic-19")
    sweep_amt = reborn.suggest_vault_sweep("trend_A", sweep_ratio=0.50, trigger_pct=0.10)
    if not (sweep_amt > 500.0):
        raise AssertionError()
    reborn.record_capital_flow("trend_A", -sweep_amt, True, "demo", 1, now2 + 90005)
    reborn.on_snapshot(now2 + 90010, reborn.total_equity, [], {"BTC": 0.04})
    if not (reborn.recon_mismatch is False and reborn.sleeves["trend_A"].in_canary is False):
        raise AssertionError()
    print(f"[11] One-Way Vault Sweep       -> swept=${sweep_amt:.2f} to Cold Vault | recon_ok={not reborn.recon_mismatch}, canary={reborn.sleeves['trend_A'].in_canary}")

    # 12. Look-Through DeFi Lego concentration: $2,000 ETH_PERP (root:ETH) + desired $2,000 stETH (root:ETH, lido)
    #     Even though asset/venue/collateral names are ALL different, shared root:ETH caps stETH so total <= 30%!
    lt_core = RiskCore(RiskConfig(min_s_price=5.0, max_s_struct=0.30, vol_floor=0.03))
    lt_core.register_sleeve("defi", 10000.0)
    eth_perp = Position("defi", "ETH_PERP", "binance", "USDT", "long", 2000.0, risk_roots=("ETH",))
    lt_core.on_snapshot(
        100.0,
        10000.0,
        [eth_perp],
        {"stETH": 0.03, "ETH_PERP": 0.03},
        sleeve_unrealized_pnl={"defi": 0.0},
    )
    d12 = lt_core.evaluate(
        TradeIntent("defi", "stETH", "lido_dex", "USDC", "long", 2000.0, risk_roots=("ETH", "lido")),
        now=101.0,
    )
    if not (d12.action == "RESIZE" and abs(d12.approved_notional - 1000.0) < 1.0 and abs(d12.s_struct - 0.30) < 1e-3):
        raise AssertionError()
    print(f"[12] Look-Through DeFi Lego    -> {d12.action:6s} | stETH capped to ${d12.approved_notional:.2f} via shared root:ETH (S_struct={d12.s_struct:.0%})")

    print("\nALL 12 HARDENED PRODUCTION SCENARIOS PASSED.")


if __name__ == "__main__":
    run_demos()
