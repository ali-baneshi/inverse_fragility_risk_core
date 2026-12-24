"""Property-based invariant fuzzer for RiskCore: 6,000 adversarial steps.

The fuzzer exercises the state the production adapters actually feed the core:
populated confirmed positions (long and short at the same time), look-through
risk roots shared across assets and venues, a market stress multiplier above
1.0, capital flows and vault sweeps, randomized tightening and loosening of
every ``RiskConfig`` field, and clock-skew attacks against every clocked
entry point.
"""

from __future__ import annotations

import math
import random
from dataclasses import replace

from inverse_fragility.risk_core import Position, RiskConfig, RiskCore, TradeIntent


FIELD_CANDIDATES = {
    "min_s_price": (6.0, 10.0, 14.0),
    "max_s_struct": (0.2, 0.3, 0.4),
    "initial_floor_ratio": (0.7, 0.8, 0.9),
    "canary_floor_ratio": (0.8, 0.85, 0.9),
    "vol_floor": (0.02, 0.03, 0.05),
    "hedge_alpha": (0.0, 0.25, 0.6),
    "lease_ttl_sec": (15.0, 30.0, 60.0),
    "max_recon_drift": (0.01, 0.02, 0.05),
    "canary_ratio": (0.02, 0.05, 0.1),
    "canary_unlock_ret": (0.05, 0.12, 0.2),
    "canary_unlock_trades": (5, 15, 30),
    "canary_unlock_sec": (3600.0, 86400.0, 172800.0),
    "max_slippage_vol_mult": (0.25, 0.5, 1.0),
    "config_timelock_sec": (3600.0, 86400.0, 172800.0),
    "max_in_flight_reservations": (256, 1024, 2048),
}

# Fields where a smaller value grants more risk capacity or a faster unlock.
LOOSEN_IF_LOWER = frozenset(
    {
        "min_s_price",
        "initial_floor_ratio",
        "canary_floor_ratio",
        "vol_floor",
        "hedge_alpha",
        "canary_unlock_ret",
        "canary_unlock_trades",
        "canary_unlock_sec",
        "config_timelock_sec",
    }
)


def _loosens(field: str, old: float, new: float) -> bool:
    return new < old if field in LOOSEN_IF_LOWER else new > old


def _expect_value_error(fn, *args, **kwargs) -> None:
    try:
        fn(*args, **kwargs)
    except ValueError:
        return
    raise AssertionError(f"{getattr(fn, '__name__', fn)} accepted invalid input")


def _fixture_capital(core, strategy_id, amount, is_vault_sweep=False):
    sequence = core.capital_flow_streams.get("fuzzer", {}).get("sequence", 0) + 1
    return core.record_capital_flow(strategy_id, amount, is_vault_sweep, "fuzzer", sequence,
                                    core.clock_high_water or 0.0)


def _check_ulysses_all_fields() -> None:
    """Every RiskConfig field must timelock on loosening and apply on tightening."""
    for field, candidates in FIELD_CANDIDATES.items():
        for direction in ("loosen", "tighten"):
            core = RiskCore(RiskConfig())
            core.register_sleeve("A", 10000.0)
            core.on_snapshot(1000.0, 10000.0, [], {"BTC": 0.04})
            old_cfg = core.cfg
            current = getattr(old_cfg, field)
            chosen = None
            for candidate in candidates:
                if candidate == current:
                    continue
                if _loosens(field, current, candidate) == (direction == "loosen"):
                    chosen = candidate
                    break
            if not (chosen is not None):
                raise AssertionError(f"no {direction} candidate for {field}")
            new_cfg = replace(old_cfg, **{field: chosen})
            status = core.request_config_update(new_cfg, now=1000.0)
            if direction == "loosen":
                if not (status.startswith("TIMELOCKED_")):
                    raise AssertionError(f"{field} loosening not timelocked: {status}")
                if not (core.cfg == old_cfg):
                    raise AssertionError(f"{field} loosening changed the active config")
                if not (core.pending_cfg == new_cfg):
                    raise AssertionError()
                activate_at = core.pending_cfg_activates_at
                core.on_snapshot(activate_at - 1.0, core.total_equity, [], {"BTC": 0.04})
                if not (core.cfg == old_cfg):
                    raise AssertionError(f"{field} loosening activated before its timelock")
                core.on_snapshot(activate_at, core.total_equity, [], {"BTC": 0.04})
                if not (core.cfg == new_cfg):
                    raise AssertionError(f"{field} loosening never activated")
                if not (core.pending_cfg is None):
                    raise AssertionError()
            else:
                if not (status == "APPLIED_IMMEDIATELY"):
                    raise AssertionError(f"{field} tightening was delayed: {status}")
                if not (core.cfg == new_cfg):
                    raise AssertionError()
                if not (core.pending_cfg is None):
                    raise AssertionError()


def _check_clock_attacks() -> None:
    core = RiskCore()
    core.register_sleeve("A", 10000.0)
    core.register_close_producer("clock-test", "clock attack test")
    core.on_snapshot(1000.0, 10000.0, [], {"BTC": 0.04})

    dec = core.evaluate(TradeIntent("A", "BTC", "v", "USDC", "long", 100.0), now=999.0)
    if not (dec.action == "REJECT" and dec.reason == "CLOCK_SKEW_DETECTED"):
        raise AssertionError()

    _expect_value_error(core.request_config_update, replace(core.cfg, min_s_price=6.0), 0.0)
    if not (core.cfg.min_s_price == 10.0):
        raise AssertionError()

    _expect_value_error(core.on_snapshot, 999.0, 10000.0, [], {"BTC": 0.04})
    if not (core.recon_mismatch is True):
        raise AssertionError()
    core.on_snapshot(1001.0, 10000.0, [], {"BTC": 0.04})
    if not (core.recon_mismatch is False):
        raise AssertionError()

    _expect_value_error(core.on_fill, None, "A", 0.0, 0.0, 1000.5,
                        close_producer="clock-test", close_sequence=1, execution_id="close-1")
    if not (core.recon_mismatch is True):
        raise AssertionError()


def _check_binding_paths() -> None:
    """Both survival caps must be reachable and must report the binding one."""
    core = RiskCore(RiskConfig(min_s_price=10.0, max_s_struct=1.0, vol_floor=0.04))
    core.register_sleeve("A", 10000.0)
    core.on_snapshot(1000.0, 10000.0, [], {"BTC": 0.04})
    dec = core.evaluate(TradeIntent("A", "BTC", "v", "USDC", "long", 10000.0), now=1000.0)
    if not (dec.action == "RESIZE" and dec.reason == "CAPPED_BY_S_PRICE"):
        raise AssertionError(dec)

    core = RiskCore(RiskConfig(min_s_price=10.0, max_s_struct=0.30, vol_floor=0.04))
    core.register_sleeve("A", 10000.0)
    core.on_snapshot(
        1000.0,
        10000.0,
        [Position("A", "BTC", "v", "USDC", "long", 2500.0)],
        {"BTC": 0.04},
        sleeve_unrealized_pnl={"A": 0.0},
    )
    dec = core.evaluate(TradeIntent("A", "BTC", "v", "USDC", "long", 5000.0), now=1000.0)
    if not (dec.action == "RESIZE" and dec.reason == "CAPPED_BY_S_STRUCT"):
        raise AssertionError(dec)


def _check_hedge_alpha_math() -> None:
    def dollar_vol(alpha: float) -> float:
        core = RiskCore(RiskConfig(hedge_alpha=alpha))
        core.register_sleeve("A", 10000.0)
        core.on_snapshot(
            1000.0,
            10000.0,
            [
                Position("A", "BTC", "v", "USDC", "long", 1000.0),
                Position("A", "ETH", "v", "USDC", "short", 1000.0),
            ],
            {"BTC": 0.04, "ETH": 0.04},
            sleeve_unrealized_pnl={"A": 0.0},
        )
        return core._portfolio_dollar_vol(core.positions)

    if not (dollar_vol(0.0) < dollar_vol(0.25) < dollar_vol(1.0)):
        raise AssertionError()


class _Fuzzer:
    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)
        self.sleeves = ["strat_A", "strat_B", "strat_C"]
        self.assets = ["BTC", "ETH", "SOL", "DOGE"]
        self.venues = ["binance", "bybit", "okx", "hyperliquid"]
        self.colls = ["USDT", "USDC", "DAI"]
        self.core = RiskCore(
            RiskConfig(min_s_price=10.0, max_s_struct=0.30, vol_floor=0.03, lease_ttl_sec=30.0)
        )
        for sid in self.sleeves:
            self.core.register_sleeve(sid, 5000.0)
        self.core.register_close_producer("fuzzer", "synthetic executions")
        # Seed a hedged book with a shared look-through root so hedge credit and
        # structural bucketing are exercised from the first step.
        self.confirmed = [
            Position("strat_A", "BTC", "binance", "USDT", "long", 2000.0, 1.0,
                     ("root:ETH", "proto:lido"), "initial-A", 0.0),
            Position("strat_B", "ETH", "bybit", "USDT", "short", 1500.0, 1.0,
                     ("root:ETH",), "initial-B", 0.0),
        ]
        self.pending: dict[str, dict] = {}
        self.now = 10000.0
        self.core.on_snapshot(
            self.now,
            15000.0,
            list(self.confirmed),
            {a: 0.04 for a in self.assets},
            {sid: 0.0 for sid in self.sleeves},
        )
        self.counts = {
            "eval": 0,
            "snap": 0,
            "fill_entry": 0,
            "fill_close": 0,
            "fill_partial": 0,
            "cancel": 0,
            "cfg": 0,
            "timelock": 0,
            "apply": 0,
            "deposit": 0,
            "vault_sweep": 0,
            "capital_flow": 0,
            "restart": 0,
            "clock_attack": 0,
            "reduce_eval": 0,
            "lease_reject": 0,
            "fault_halt": 0,
            "recon_halt": 0,
            "canary": 0,
            "canary_zero": 0,
            "s_price_binding": 0,
            "s_struct_binding": 0,
            "risk_roots": 0,
            "stress_gt1": 0,
            "hedged_snapshot": 0,
            "slippage_shock": 0,
            "canary_slippage_reset": 0,
            "multi_position_release": 0,
            "restart_clock": 0,
            "invalid_intent": 0,
        }

    def _snapshot(self) -> None:
        rng = self.rng
        ledger_eq = sum(s.equity for s in self.core.sleeves.values())
        upnl_map = {sid: rng.uniform(-800.0, 400.0) for sid in self.sleeves}
        if rng.random() < 0.04:
            victim = rng.choice(self.sleeves)
            upnl_map[victim] = -self.core.sleeves[victim].equity
        for strategy_id in self.sleeves:
            indexes = [
                index for index, position in enumerate(self.confirmed)
                if position.strategy_id == strategy_id
            ]
            if not indexes:
                upnl_map[strategy_id] = 0.0
                continue
            total_notional = sum(self.confirmed[index].notional for index in indexes)
            remaining_mark = upnl_map[strategy_id]
            for index in indexes[:-1]:
                mark = upnl_map[strategy_id] * self.confirmed[index].notional / total_notional
                remaining_mark -= mark
                self.confirmed[index] = replace(self.confirmed[index], unrealized_pnl=mark)
            last_index = indexes[-1]
            self.confirmed[last_index] = replace(
                self.confirmed[last_index], unrealized_pnl=remaining_mark
            )
        drift_mult = rng.choice([1.0, 1.0, 1.0, 1.0, 0.85, 1.15])
        conf_eq = max(0.0, (ledger_eq + sum(upnl_map.values())) * drift_mult)
        rets = {a: rng.gauss(0.0, rng.choice([0.02, 0.05, 0.25])) for a in self.assets}
        stress = rng.choice([1.0, 1.0, 1.05, 1.2, 1.5])
        self.core.on_snapshot(
            self.now,
            conf_eq,
            list(self.confirmed),
            rets,
            upnl_map,
            market_stress_mult=stress,
        )
        ledger_total = sum(s.equity + s.unrealized_pnl for s in self.core.sleeves.values())
        if ledger_total > 0:
            expected = (abs(conf_eq - ledger_total) / ledger_total) > self.core.cfg.max_recon_drift
        else:
            expected = abs(conf_eq - ledger_total) > 1e-6
        if not (self.core.recon_mismatch == expected):
            raise AssertionError()
        if any(s.insolvency_unresolved for s in self.core.sleeves.values()):
            _expect_value_error(self.core.acknowledge_fault, "insolvency is not reconciled")
            if not (self.core.fault_halted):
                raise AssertionError()
        elif self.core.fault_halted:
            # A valid reconciled snapshot is the operator's recovery evidence;
            # the sticky fault still requires an explicit acknowledgement.
            self.core.acknowledge_fault("fuzzer reconciled snapshot")
            self.counts["fault_halt"] += 1
        self.counts["snap"] += 1
        if stress > 1.0:
            self.counts["stress_gt1"] += 1
        if {p.side for p in self.confirmed} == {"long", "short"}:
            self.counts["hedged_snapshot"] += 1

    def _fill_entry(self) -> None:
        rng = self.rng
        oid = rng.choice(list(self.pending))
        order = self.pending.pop(oid)
        fee = order["notional"] * 0.0005
        slip = rng.choice([0.0, 0.0005, 0.002, 0.05])
        expected = 100.0
        actual = expected * (1.0 + slip) if order["side"] == "long" else expected * (1.0 - slip)
        was_canary = self.core.sleeves[order["sid"]].in_canary
        self.core.on_fill(
            oid,
            order["sid"],
            realized_pnl=-fee,
            raw_return=0.0,
            timestamp=self.now,
            expected_price=expected,
            actual_price=actual,
            filled_notional=order["notional"] * actual / expected,
            asset=order["asset"],
            side=order["side"],
            is_close=False,
            counts_for_canary=False,
        )
        self.confirmed.append(
            Position(
                order["sid"],
                order["asset"],
                order["venue"],
                order["coll"],
                order["side"],
                order["notional"],
                order["horizon"],
                order["roots"],
                oid,
                0.0,
            )
        )
        self.counts["fill_entry"] += 1
        if slip >= 0.05:
            self.counts["slippage_shock"] += 1
            if was_canary:
                self.counts["canary_slippage_reset"] += 1

    def _fill_close(self) -> None:
        rng = self.rng
        self._snapshot()
        if any(sleeve.insolvency_unresolved for sleeve in self.core.sleeves.values()):
            return
        sequence = self.core.close_streams["fuzzer"]["sequence"] + 1
        identity = {"close_producer": "fuzzer", "close_sequence": sequence,
                    "execution_id": f"synthetic-{sequence}"}
        idx = rng.randrange(len(self.confirmed))
        pos = self.confirmed[idx]
        raw_r = rng.gauss(0.0, 0.08)
        mark = pos.unrealized_pnl
        exit_side = "short" if pos.side == "long" else "long"
        sleeve_positions = [
            p for p in self.confirmed if p.strategy_id == pos.strategy_id
        ]
        if len(sleeve_positions) > 1:
            self.counts["multi_position_release"] += 1
        if rng.random() < 0.35 and pos.notional > 50.0:
            frac = rng.uniform(0.2, 0.8)
            closed = pos.notional * frac
            self.confirmed[idx] = replace(
                pos, notional=pos.notional - closed, unrealized_pnl=mark * (1.0 - frac)
            )
            self.core.on_fill(
                None,
                pos.strategy_id,
                realized_pnl=closed * raw_r,
                raw_return=raw_r,
                timestamp=self.now,
                asset=pos.asset,
                side=exit_side,
                is_close=True,
                counts_for_canary=False,
                released_unrealized_pnl=mark * frac,
                position_id=pos.position_id,
                **identity,
            )
            self.counts["fill_partial"] += 1
        else:
            released = mark
            self.confirmed.pop(idx)
            self.core.on_fill(
                None,
                pos.strategy_id,
                realized_pnl=pos.notional * raw_r,
                raw_return=raw_r,
                timestamp=self.now,
                asset=pos.asset,
                side=exit_side,
                is_close=True,
                counts_for_canary=True,
                released_unrealized_pnl=released,
                position_id=pos.position_id,
                **identity,
            )
            self.counts["fill_close"] += 1

    def _config(self) -> None:
        rng = self.rng
        if self.core.last_snapshot_ts is None:
            return
        if self.now > self.core.last_snapshot_ts + self.core.cfg.lease_ttl_sec:
            return
        field = rng.choice(list(FIELD_CANDIDATES))
        current = getattr(self.core.cfg, field)
        options = [c for c in FIELD_CANDIDATES[field] if c != current]
        if not options:
            return
        chosen = rng.choice(options)
        old_cfg = self.core.cfg
        new_cfg = replace(old_cfg, **{field: chosen})
        status = self.core.request_config_update(new_cfg, now=self.now)
        self.counts["cfg"] += 1
        if _loosens(field, current, chosen):
            if not (status.startswith("TIMELOCKED_")):
                raise AssertionError(f"{field} loosening not timelocked: {status}")
            if not (self.core.cfg == old_cfg):
                raise AssertionError(f"{field} loosening changed the active config")
            if not (self.core.pending_cfg == new_cfg):
                raise AssertionError()
            self.counts["timelock"] += 1
        else:
            if not (status == "APPLIED_IMMEDIATELY"):
                raise AssertionError(f"{field} tightening was delayed: {status}")
            if not (self.core.cfg == new_cfg):
                raise AssertionError()
            if not (self.core.pending_cfg is None):
                raise AssertionError()
            self.counts["apply"] += 1

    def _capital_flow(self) -> None:
        rng = self.rng
        sid = rng.choice(self.sleeves)
        sleeve = self.core.sleeves[sid]
        if rng.random() < 0.5:
            delta = rng.uniform(10.0, 200.0)
            before = sleeve.equity
            _fixture_capital(self.core, sid, delta)
            if not (abs(self.core.sleeves[sid].equity - (before + delta)) < 1e-9):
                raise AssertionError()
            self.counts["deposit"] += 1
        else:
            sweep = self.core.suggest_vault_sweep(sid)
            if sweep <= 0.0:
                sweep = min(sleeve.equity * 0.02, 100.0)
            if sweep <= 0.0:
                return
            _fixture_capital(self.core, sid, -sweep, is_vault_sweep=True)
            self.counts["vault_sweep"] += 1
        original = self.core.snapshot_runtime_state()
        for strategy_id, amount in (
            ("unknown_sleeve", 10.0),
            (sid, float("nan")),
            (sid, -(self.core.sleeves[sid].equity + 1.0)),
        ):
            candidate = RiskCore()
            candidate.restore_runtime_state(original)
            _expect_value_error(_fixture_capital, candidate, strategy_id, amount)
            expected = dict(original)
            expected.update(fault_halted=True, fault_reason="INVALID_CAPITAL_FLOW", recon_mismatch=True)
            if not (candidate.snapshot_runtime_state() == expected):
                raise AssertionError()
            if not (self.core.snapshot_runtime_state() == original):
                raise AssertionError()
        self.counts["capital_flow"] += 1

    def _restart(self) -> None:
        before_floors = {k: v.floor for k, v in self.core.sleeves.items()}
        before_canary = {k: v.in_canary for k, v in self.core.sleeves.items()}
        before_cfg = self.core.cfg
        before_clock = self.core.clock_high_water
        before_in_flight = set(self.core.in_flight)
        saved = self.core.dump_state()
        self.core = RiskCore.load_state(saved)
        if not (set(self.core.in_flight) == before_in_flight):
            raise AssertionError()
        if not (set(self.core.in_flight) == set(self.pending)):
            raise AssertionError()
        if not (self.core.last_snapshot_ts is None):
            raise AssertionError("Must start Fail-Closed after reboot!")
        if not (self.core.clock_high_water == before_clock):
            raise AssertionError()
        if not (self.core.cfg == before_cfg):
            raise AssertionError()
        if not ({k: v.floor for k, v in self.core.sleeves.items()} == before_floors):
            raise AssertionError()
        if not ({k: v.in_canary for k, v in self.core.sleeves.items()} == before_canary):
            raise AssertionError()
        if any(s.insolvency_unresolved for s in self.core.sleeves.values()):
            _expect_value_error(self.core.acknowledge_fault, "insolvency is not reconciled")
            if not (self.core.fault_halted):
                raise AssertionError()
        elif self.core.fault_halted:
            self.core.acknowledge_fault("fuzzer restart recovery")
            self.counts["fault_halt"] += 1
        if before_clock is not None:
            _expect_value_error(
                self.core.on_snapshot,
                before_clock - 1.0,
                self.core.total_equity,
                list(self.confirmed),
                {"BTC": 0.04},
                {sid: 0.0 for sid in self.sleeves},
            )
            self.counts["restart_clock"] += 1
        dec = self.core.evaluate(
            TradeIntent("strat_A", "BTC", "binance", "USDT", "long", 100.0),
            now=max(self.now, before_clock or self.now),
        )
        if not (dec.action == "REJECT" and dec.reason == "STALE_TELEMETRY_LEASE_EXPIRED"):
            raise AssertionError()
        self.counts["restart"] += 1

    def _clock_attack(self) -> None:
        rng = self.rng
        if self.core.clock_high_water is None or self.core.last_snapshot_ts is None:
            return
        back = max(0.0, self.core.clock_high_water - rng.uniform(0.01, 100.0))
        kind = rng.choice(["evaluate", "snapshot", "fill", "config"])
        if kind == "evaluate":
            dec = self.core.evaluate(
                TradeIntent("strat_A", "BTC", "binance", "USDT", "long", 100.0), now=back
            )
            if not (dec.action == "REJECT" and dec.reason == "CLOCK_SKEW_DETECTED"):
                raise AssertionError()
        elif kind == "snapshot":
            _expect_value_error(
                self.core.on_snapshot, back, self.core.total_equity, list(self.confirmed), {"BTC": 0.04}
                , {sid: 0.0 for sid in self.sleeves}
            )
            if not (self.core.recon_mismatch is True):
                raise AssertionError()
        elif kind == "fill":
            sequence = self.core.close_streams["fuzzer"]["sequence"] + 1
            _expect_value_error(self.core.on_fill, None, "strat_A", 0.0, 0.0, back,
                                close_producer="fuzzer", close_sequence=sequence,
                                execution_id=f"synthetic-{sequence}")
            if not (self.core.recon_mismatch is True):
                raise AssertionError()
        else:
            _expect_value_error(
                self.core.request_config_update, replace(self.core.cfg, min_s_price=6.0), back
            )
        self.counts["clock_attack"] += 1

    def _evaluate(self) -> None:
        rng = self.rng
        sid = rng.choice(self.sleeves)
        asset = rng.choice(self.assets)
        venue = rng.choice(self.venues)
        coll = rng.choice(self.colls)
        side = rng.choice(["long", "short"])
        desired = rng.uniform(10.0, 50000.0)
        horizon = rng.choice([0.1, 1.0, 5.0])
        reduce_only = rng.random() < 0.15
        roots: tuple[str, ...] = ()
        if rng.random() < 0.4:
            roots = tuple(rng.sample(["ETH", "lido", "USDC", "btc-lst"], rng.randint(1, 2)))
            self.counts["risk_roots"] += 1

        if rng.random() < 0.05:
            bad = rng.choice([float("nan"), float("inf"), -100.0, 0.0])
            dec = self.core.evaluate(
                TradeIntent(sid, asset, venue, coll, side, bad, horizon, False), now=self.now
            )
            if not (dec.action == "REJECT" and dec.reason == "INVALID_INTENT_INPUT"):
                raise AssertionError()
            self.counts["invalid_intent"] += 1
            return

        intent = TradeIntent(sid, asset, venue, coll, side, desired, horizon, reduce_only, roots)
        stale_before = self.core.last_snapshot_ts is None or (
            self.now - self.core.last_snapshot_ts
        ) > self.core.cfg.lease_ttl_sec
        fault_before = self.core.fault_halted
        recon_before = self.core.recon_mismatch
        pre_active = self.core.positions + list(self.core.in_flight.values())
        pre_struct = self.core._max_struct_ratio(pre_active, self.core.total_equity)
        intent_keys = set(self.core._fault_keys(asset, venue, coll, roots))

        dec = self.core.evaluate(intent, now=self.now)
        self.counts["eval"] += 1

        if not (not math.isnan(dec.approved_notional)):
            raise AssertionError()
        if not (math.isfinite(dec.s_struct)):
            raise AssertionError()
        if not (0.0 <= dec.approved_notional <= round(desired, 2) + 1e-6):
            raise AssertionError()

        if reduce_only:
            if dec.reason == "REDUCE_ONLY_NO_MATCHING_POSITION":
                self.counts["reduce_unmatched"] = self.counts.get("reduce_unmatched", 0) + 1
                return
            if not (dec.action == "ALLOW" and dec.order_id is None):
                raise AssertionError(f"Blocked reduce_only exit: {dec}")
            self.counts["reduce_eval"] += 1
            return
        if stale_before:
            if not (dec.action == "REJECT" and dec.reason == "STALE_TELEMETRY_LEASE_EXPIRED"):
                raise AssertionError(dec)
            self.counts["lease_reject"] += 1
            return
        if fault_before:
            if not (dec.action == "REJECT" and dec.reason == "FAULT_HALT_OPERATOR_RESET_REQUIRED"):
                raise AssertionError(dec)
            self.counts["fault_halt"] += 1
            return
        if recon_before:
            if not (dec.action == "REJECT" and dec.reason == "RECONCILIATION_MISMATCH_HALT"):
                raise AssertionError(dec)
            self.counts["recon_halt"] += 1
            return

        if dec.action in ("ALLOW", "RESIZE", "CANARY"):
            cap = self.core.cfg.max_s_struct * self.core.total_equity
            for key in intent_keys:
                used = sum(
                    p.notional
                    for p in pre_active
                    if key in self.core._fault_keys(p.asset, p.venue, p.collateral, p.risk_roots)
                )
                if not (used + dec.approved_notional <= cap + 1e-6):
                    raise AssertionError(f"Structural bulkhead breached on {key}: used={used} "
                    f"approved={dec.approved_notional} cap={cap}")
            post_struct = self.core._max_struct_ratio(
                self.core.positions + list(self.core.in_flight.values()), self.core.total_equity
            )
            if not (post_struct <= self.core.cfg.max_s_struct):
                raise AssertionError(f"New risk left a structural limit exceeded: {dec} pre={pre_struct} post={post_struct}")
            if dec.action in ("ALLOW", "RESIZE"):
                if not (dec.s_price >= self.core.cfg.min_s_price - 0.05):
                    raise AssertionError(f"S_price breached: {dec}")
            if dec.action == "CANARY":
                if not (dec.s_price >= self.core.cfg.min_s_price - 0.05):
                    raise AssertionError(f"Canary S_price breached: {dec}")
                sleeve = self.core.sleeves[sid]
                eff_eq = sleeve.equity + min(0.0, sleeve.unrealized_pnl)
                canary_used = sum(
                    p.notional for p in pre_active if p.strategy_id == sid
                )
                if not (canary_used + dec.approved_notional
                    <= max(0.0, eff_eq)
                    * self.core.cfg.canary_ratio
                    / self.core.market_stress_mult
                    + 1e-6):
                    raise AssertionError(f"Canary exposure stacked beyond sleeve cap: {dec}")
                self.counts["canary"] += 1
            if dec.reason == "CAPPED_BY_S_PRICE":
                self.counts["s_price_binding"] += 1
            elif dec.reason == "CAPPED_BY_S_STRUCT":
                self.counts["s_struct_binding"] += 1
            if not (dec.order_id is not None):
                raise AssertionError()
            self.pending[dec.order_id] = {
                "sid": sid,
                "notional": dec.approved_notional,
                "asset": asset,
                "venue": venue,
                "coll": coll,
                "side": side,
                "horizon": horizon,
                "roots": roots,
            }
        else:
            if not (dec.action == "REJECT"):
                raise AssertionError()
            if dec.reason == "CANARY_PROBATION_EXHAUSTED":
                if not (dec.order_id is None):
                    raise AssertionError()
                self.counts["canary_zero"] += 1

    def run(self, steps: int) -> None:
        rng = self.rng
        for _ in range(steps):
            self.now += rng.uniform(0.1, 20.0)  # intentionally crosses lease_ttl_sec frequently
            op = rng.random()
            if op < 0.25:
                self._snapshot()
            elif op < 0.42:
                self._fill_entry() if self.pending else self._evaluate()
            elif op < 0.55:
                self._fill_close() if self.confirmed else self._evaluate()
            elif op < 0.60:
                if self.pending:
                    oid = rng.choice(list(self.pending))
                    self.pending.pop(oid)
                    self.core.on_cancel(oid)
                    self.counts["cancel"] += 1
                else:
                    self._evaluate()
            elif op < 0.68:
                self._config()
            elif op < 0.74:
                self._capital_flow()
                if rng.random() < 0.5:
                    self._snapshot()
            elif op < 0.77:
                self._restart()
            elif op < 0.82:
                self._clock_attack()
            else:
                self._evaluate()

            if any(s.insolvency_unresolved for s in self.core.sleeves.values()):
                _expect_value_error(self.core.acknowledge_fault, "unsettled insolvency")
                if not (self.core.fault_halted):
                    raise AssertionError()
                replacement = _Fuzzer(rng.getrandbits(64))
                self.core = replacement.core
                self.confirmed = replacement.confirmed
                self.pending = replacement.pending

        required = (
            "eval",
            "snap",
            "fill_entry",
            "fill_close",
            "fill_partial",
            "cancel",
            "cfg",
            "timelock",
            "apply",
            "deposit",
            "vault_sweep",
            "capital_flow",
            "restart",
            "clock_attack",
            "reduce_eval",
            "lease_reject",
            "recon_halt",
            "canary",
            "canary_zero",
            "s_price_binding",
            "s_struct_binding",
            "risk_roots",
            "stress_gt1",
            "hedged_snapshot",
            "slippage_shock",
            "canary_slippage_reset",
            "multi_position_release",
            "restart_clock",
            "invalid_intent",
        )
        missing = [name for name in required if self.counts[name] == 0]
        if not (not missing):
            raise AssertionError(f"fuzzer never exercised: {missing}\n{self.counts}")
        print(f"FUZZER PASSED {steps} ADVERSARIAL STEPS WITH ZERO INVARIANT VIOLATIONS!")
        print(f"Operation breakdown: {self.counts}")


def run_invariant_fuzzer(steps: int = 6000, seed: int = 1) -> None:
    _check_ulysses_all_fields()
    _check_clock_attacks()
    _check_binding_paths()
    _check_hedge_alpha_math()
    _Fuzzer(seed).run(steps)


if __name__ == "__main__":
    run_invariant_fuzzer()
