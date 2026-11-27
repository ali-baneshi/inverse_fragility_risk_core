"""Property-based invariant fuzzer for RiskCore: 5,000 adversarial steps verifying 6 sacred invariants."""

from __future__ import annotations

import math
import random
from dataclasses import replace

from risk_core import Position, RiskConfig, RiskCore, TradeIntent


def run_invariant_fuzzer(steps: int = 5000, seed: int = 12345) -> None:
    rng = random.Random(seed)
    core = RiskCore(RiskConfig(min_s_price=10.0, max_s_struct=0.30, vol_floor=0.03, lease_ttl_sec=30.0))
    sleeves = ["strat_A", "strat_B", "strat_C"]
    for sid in sleeves:
        core.register_sleeve(sid, 5000.0)

    assets = ["BTC", "ETH", "SOL", "DOGE"]
    venues = ["binance", "bybit", "okx", "hyperliquid"]
    colls = ["USDT", "USDC", "DAI"]
    confirmed_positions = []
    pending_orders = []  # list of (order_id, strategy_id, notional, asset)

    now = 10000.0
    core.on_snapshot(now, 15000.0, [], {a: 0.04 for a in assets})

    counts = {"eval": 0, "snap": 0, "fill": 0, "cancel": 0, "cfg": 0, "restart": 0, "reduce": 0}

    for step in range(steps):
        now += rng.uniform(0.1, 40.0)  # intentionally crosses lease_ttl_sec=30.0 frequently!
        op = rng.random()

        if op < 0.25:
            # Snapshot (sometimes with recon drift, sometimes with extreme returns or unrealized loss)
            counts["snap"] += 1
            ledger_eq = sum(s.equity for s in core.sleeves.values())
            upnl_map = {sid: rng.uniform(-800.0, 400.0) for sid in sleeves}
            drift_mult = rng.choice([1.0, 1.0, 1.0, 0.85, 1.15])  # inject reconciliation mismatches!
            conf_eq = max(0.0, (ledger_eq + sum(upnl_map.values())) * drift_mult)
            rets = {a: rng.gauss(0.0, rng.choice([0.02, 0.05, 0.25])) for a in assets}
            core.on_snapshot(now, conf_eq, confirmed_positions, rets, upnl_map)

        elif op < 0.40 and pending_orders:
            # Fill a pending order
            counts["fill"] += 1
            idx = rng.randrange(len(pending_orders))
            oid, sid, notional, asset = pending_orders.pop(idx)
            raw_r = rng.gauss(0.0, 0.08)
            slip = rng.choice([0.001, 0.002, 0.05])
            core.on_fill(
                oid, sid, realized_pnl=notional * raw_r, raw_return=raw_r,
                timestamp=now, expected_price=100.0, actual_price=100.0 * (1.0 + slip), asset=asset
            )

        elif op < 0.50 and pending_orders:
            # Cancel a pending order
            counts["cancel"] += 1
            idx = rng.randrange(len(pending_orders))
            oid, *_ = pending_orders.pop(idx)
            core.on_cancel(oid)

        elif op < 0.55:
            # Random config update (test Ulysses Timelock invariant: loosening NEVER activates immediately!)
            counts["cfg"] += 1
            if core.last_snapshot_ts is None:
                continue
            old_cfg = core.cfg
            new_min_s = rng.choice([6.0, 10.0, 14.0])
            new_cfg = replace(old_cfg, min_s_price=new_min_s)
            res = core.request_config_update(new_cfg, now=now)
            if new_min_s < old_cfg.min_s_price:
                assert res.startswith("TIMELOCKED_"), f"Loosening was not timelocked: {res}"
                assert core.cfg.min_s_price == old_cfg.min_s_price
            else:
                assert res == "APPLIED_IMMEDIATELY"

        elif op < 0.58:
            # Crash & restart roundtrip (Invariant 6: Zero-Amnesia + Fail-Closed on reboot)
            counts["restart"] += 1
            before_floors = {k: v.floor for k, v in core.sleeves.items()}
            before_canary = {k: v.in_canary for k, v in core.sleeves.items()}
            saved = core.dump_state()
            core = RiskCore.load_state(saved)
            pending_orders.clear()  # in-flight lost on crash -> exchange snapshot reconciles
            assert core.last_snapshot_ts is None, "Must start Fail-Closed after reboot!"
            assert {k: v.floor for k, v in core.sleeves.items()} == before_floors
            assert {k: v.in_canary for k, v in core.sleeves.items()} == before_canary

        else:
            # Evaluate an adversarial TradeIntent
            counts["eval"] += 1
            sid = rng.choice(sleeves)
            asset = rng.choice(assets)
            venue = rng.choice(venues)
            coll = rng.choice(colls)
            side = rng.choice(["long", "short"])
            desired = rng.uniform(10.0, 10000.0)
            horizon = rng.choice([0.1, 1.0, 5.0])
            reduce_only = rng.random() < 0.15

            # Occasionally inject malformed NaN/inf/negative notional to test NaN-poisoning defense
            if rng.random() < 0.05:
                bad_val = rng.choice([float("nan"), float("inf"), -100.0, 0.0])
                bad_dec = core.evaluate(TradeIntent(sid, asset, venue, coll, side, bad_val, horizon, False), now=now)
                assert bad_dec.action == "REJECT" and bad_dec.reason == "INVALID_INTENT_INPUT"
                continue

            intent = TradeIntent(sid, asset, venue, coll, side, desired, horizon, reduce_only)
            stale_before = core.last_snapshot_ts is None or (now - core.last_snapshot_ts) > core.cfg.lease_ttl_sec
            recon_before = core.recon_mismatch

            dec = core.evaluate(intent, now=now)

            # Invariant 1: finite, non-negative, never exceeds desired
            assert not math.isnan(dec.approved_notional)
            assert 0.0 <= dec.approved_notional <= round(desired, 2) + 1e-6

            if reduce_only:
                counts["reduce"] += 1
                # Invariant 4: reduce-only exits MUST ALWAYS be allowed
                assert dec.action == "ALLOW", f"Blocked reduce_only exit! {dec}"
                continue

            # Invariant 5: Fail-Closed on stale lease or recon mismatch
            if stale_before or recon_before:
                assert dec.action == "REJECT", f"Failed open! stale={stale_before}, recon={recon_before}, dec={dec}"
                continue

            if dec.action in ("ALLOW", "RESIZE", "CANARY"):
                # Invariant 2: Structural bulkhead NEVER breached on approved new risk
                assert dec.s_struct <= core.cfg.max_s_struct + 1e-3, f"S_struct breached: {dec}"
                if dec.order_id:
                    pending_orders.append((dec.order_id, sid, dec.approved_notional, asset))

            if dec.action in ("ALLOW", "RESIZE"):
                # Invariant 3: Price survival NEVER breached outside Canary
                assert dec.s_price >= core.cfg.min_s_price - 0.05, f"S_price breached: {dec}"

    print(f"FUZZER PASSED {steps} ADVERSARIAL STEPS WITH ZERO INVARIANT VIOLATIONS!")
    print(f"Operation breakdown: {counts}")


if __name__ == "__main__":
    run_invariant_fuzzer()
