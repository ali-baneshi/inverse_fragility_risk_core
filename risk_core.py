"""Minimal, market-agnostic Ex-Ante Risk Core (v0.2 — hardened against real-world edge cases)."""

from __future__ import annotations

import json
import math
import uuid
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional, Tuple


@dataclass(frozen=True)
class RiskConfig:
    min_s_price: float = 10.0           # Min sigmas of adverse move to survival Floor
    max_s_struct: float = 0.30          # Max fraction of total equity in any single fault domain
    initial_floor_ratio: float = 0.80   # Initial survival floor as fraction of sleeve equity
    vol_floor: float = 0.03             # Minimum daily vol assumption (prevents Minsky trap)
    hedge_alpha: float = 0.25           # Residual risk weight on opposite-side (imperfect hedge)
    lease_ttl_sec: float = 30.0         # Dead-man's switch: reject new risk if snapshot is older
    max_recon_drift: float = 0.02       # Reject new risk if confirmed equity deviates >2% from ledger
    canary_ratio: float = 0.05          # Micro-size notional ratio during Canary probation
    canary_unlock_ret: float = 0.12     # Cumulative raw return required to earn back trust
    canary_unlock_trades: int = 15      # Minimum trades in Canary before unlock
    canary_unlock_sec: float = 86400.0  # Minimum elapsed wall time in Canary before unlock
    max_slippage_vol_mult: float = 0.5  # Slippage > 0.5 * daily sigma triggers Reality-Gap Canary
    config_timelock_sec: float = 86400.0  # Ulysses lock for loosening any safety threshold


@dataclass(frozen=True)
class Position:
    strategy_id: str
    asset: str
    venue: str
    collateral: str
    side: str               # "long" or "short"
    notional: float
    horizon_days: float = 1.0
    risk_roots: Tuple[str, ...] = ()  # Optional Look-Through fault domains (e.g. ("root:ETH", "proto:lido"))


@dataclass(frozen=True)
class TradeIntent:
    strategy_id: str
    asset: str
    venue: str
    collateral: str
    side: str               # "long" or "short"
    desired_notional: float
    horizon_days: float = 1.0
    reduce_only: bool = False  # True when closing/shrinking an existing position
    risk_roots: Tuple[str, ...] = ()  # Optional Look-Through fault domains for DeFi legos


@dataclass(frozen=True)
class Decision:
    action: str             # "ALLOW" | "RESIZE" | "CANARY" | "REJECT"
    approved_notional: float
    s_price: float
    s_struct: float
    reason: str
    order_id: Optional[str] = None


@dataclass
class SleeveState:
    equity: float
    ema_equity: float
    floor: float
    unrealized_pnl: float = 0.0
    in_canary: bool = False
    canary_cum_ret: float = 0.0
    canary_trades: int = 0
    canary_entered_at: float = 0.0
    vault_hwm: float = 0.0
    vault_swept_total: float = 0.0


@dataclass
class VolState:
    sigma_fast: float
    sigma_slow: float


class RiskCore:
    """
    Ex-Ante survival gate hardened against real-world failure modes:
      - Two dimensionless invariants: S_price (Distance-to-Floor) & S_struct (Max Fault Domain)
      - Conservative mark-to-market: unrealized losses shrink cushion immediately; unrealized gains never inflate it
      - Always-allow reduce-only exits (never trap positions inside a burning building)
      - Reconciliation guard (halts new risk if confirmed account equity diverges from virtual sleeves)
      - Dead-man's telemetry lease + In-flight reservation + Reality-gap slippage brake
      - Asymmetric Ulysses Timelock on config changes + JSON state persistence (anti-amnesia)
    """

    def __init__(self, config: RiskConfig = RiskConfig()) -> None:
        self.cfg = config
        self.sleeves: Dict[str, SleeveState] = {}
        self.vols: Dict[str, VolState] = {}
        self.market_stress_mult: float = 1.0  # Optional external market-fragility multiplier (>= 1.0)
        self.positions: List[Position] = []
        self.in_flight: Dict[str, Position] = {}
        self.total_equity: float = 0.0
        self.last_snapshot_ts: Optional[float] = None
        self.recon_mismatch: bool = False
        self.pending_cfg: Optional[RiskConfig] = None
        self.pending_cfg_activates_at: float = 0.0

    def register_sleeve(self, strategy_id: str, allocated_equity: float) -> None:
        self.sleeves[strategy_id] = SleeveState(
            equity=allocated_equity,
            ema_equity=allocated_equity,
            floor=allocated_equity * self.cfg.initial_floor_ratio,
            vault_hwm=allocated_equity,
        )
        self.total_equity = sum(s.equity for s in self.sleeves.values())

    def suggest_vault_sweep(self, strategy_id: str, sweep_ratio: float = 0.40, trigger_pct: float = 0.10) -> float:
        """Advisory One-Way Cold Vault Sweep: recommends withdrawing a slice of realized profit above HWM."""
        s = self.sleeves.get(strategy_id)
        if not s or s.in_canary or s.vault_hwm <= 0:
            return 0.0
        if s.equity >= s.vault_hwm * (1.0 + trigger_pct):
            return round((s.equity - s.vault_hwm) * sweep_ratio, 2)
        return 0.0

    def record_capital_flow(self, strategy_id: str, delta_amount: float, is_vault_sweep: bool = False) -> None:
        """
        Record an external deposit (+delta) or withdrawal/vault sweep (-delta) WITHOUT distorting PnL,
        triggering false Canary probation, or causing a Reconciliation Mismatch.
        """
        s = self.sleeves.get(strategy_id)
        if not s or not math.isfinite(delta_amount):
            return
        new_eq = max(0.0, s.equity + delta_amount)
        ratio = (new_eq / s.equity) if s.equity > 0 else 1.0
        s.equity = new_eq
        s.ema_equity *= ratio
        s.floor *= ratio
        if is_vault_sweep and delta_amount < 0:
            s.vault_swept_total += abs(delta_amount)
            s.vault_hwm = s.equity
        elif delta_amount > 0:
            s.vault_hwm += delta_amount
        self.total_equity = sum(sl.equity + sl.unrealized_pnl for sl in self.sleeves.values())

    def request_config_update(self, new_cfg: RiskConfig, now: float) -> str:
        """Ulysses Timelock: tightening applies immediately; loosening waits config_timelock_sec."""
        is_loosening = (
            new_cfg.min_s_price < self.cfg.min_s_price
            or new_cfg.max_s_struct > self.cfg.max_s_struct
            or new_cfg.vol_floor < self.cfg.vol_floor
            or new_cfg.lease_ttl_sec > self.cfg.lease_ttl_sec
            or new_cfg.canary_ratio > self.cfg.canary_ratio
        )
        if not is_loosening:
            self.cfg = new_cfg
            self.pending_cfg = None
            return "APPLIED_IMMEDIATELY"
        self.pending_cfg = new_cfg
        self.pending_cfg_activates_at = now + self.cfg.config_timelock_sec
        return f"TIMELOCKED_UNTIL_{int(self.pending_cfg_activates_at)}"

    def _maybe_activate_pending_config(self, now: float) -> None:
        if self.pending_cfg is not None and now >= self.pending_cfg_activates_at:
            self.cfg = self.pending_cfg
            self.pending_cfg = None

    def sigma_eff(self, asset: str, horizon_days: float = 1.0) -> float:
        v = self.vols.get(asset)
        daily = max(v.sigma_fast, v.sigma_slow, self.cfg.vol_floor) if v else max(0.05, self.cfg.vol_floor)
        return daily * self.market_stress_mult * math.sqrt(max(horizon_days, 1e-4))

    def on_snapshot(
        self,
        timestamp: float,
        confirmed_total_equity: float,
        positions: List[Position],
        asset_daily_returns: Optional[Dict[str, float]] = None,
        sleeve_unrealized_pnl: Optional[Dict[str, float]] = None,
        market_stress_mult: float = 1.0,
    ) -> None:
        """Ingest confirmed account state & market returns (renews Dead-Man's Lease)."""
        if not math.isfinite(confirmed_total_equity) or confirmed_total_equity < 0:
            self.recon_mismatch = True
            return
        self._maybe_activate_pending_config(timestamp)
        self.last_snapshot_ts = timestamp
        self.total_equity = confirmed_total_equity
        self.positions = list(positions)
        if math.isfinite(market_stress_mult) and market_stress_mult >= 1.0:
            self.market_stress_mult = market_stress_mult

        if asset_daily_returns:
            for asset, ret in asset_daily_returns.items():
                obs = abs(ret)
                if asset not in self.vols:
                    base = max(obs, self.cfg.vol_floor)
                    self.vols[asset] = VolState(sigma_fast=base, sigma_slow=base)
                else:
                    vs = self.vols[asset]
                    vs.sigma_fast = 0.40 * obs + 0.60 * vs.sigma_fast
                    vs.sigma_slow = 0.05 * obs + 0.95 * vs.sigma_slow

        for s in self.sleeves.values():
            s.unrealized_pnl = 0.0
        if sleeve_unrealized_pnl:
            for sid, upnl in sleeve_unrealized_pnl.items():
                if sid in self.sleeves:
                    s = self.sleeves[sid]
                    s.unrealized_pnl = upnl
                    eff_eq = s.equity + min(0.0, upnl)
                    if (eff_eq - s.floor) <= 0.02 * max(s.equity, 1.0):
                        self._enter_canary(s, timestamp)

        # Reconciliation guard: compare confirmed exchange equity vs virtual sleeve ledger
        ledger_total = sum(s.equity + s.unrealized_pnl for s in self.sleeves.values())
        if ledger_total > 0:
            drift = abs(confirmed_total_equity - ledger_total) / ledger_total
            self.recon_mismatch = drift > self.cfg.max_recon_drift
        else:
            self.recon_mismatch = False

    def on_fill(
        self,
        order_id: Optional[str],
        strategy_id: str,
        realized_pnl: float,
        raw_return: float,
        timestamp: float,
        expected_price: Optional[float] = None,
        actual_price: Optional[float] = None,
        asset: Optional[str] = None,
    ) -> None:
        """Release in-flight reservation, update realized sleeve ledger, check Canary/Reality Gap."""
        if order_id and order_id in self.in_flight:
            del self.in_flight[order_id]

        s = self.sleeves.get(strategy_id)
        if not s:
            return

        s.equity = max(0.0, s.equity + realized_pnl)
        self.total_equity = sum(sl.equity + sl.unrealized_pnl for sl in self.sleeves.values())

        if expected_price and actual_price and expected_price > 0:
            slip = abs(actual_price - expected_price) / expected_price
            ref_vol = self.sigma_eff(asset, 1.0) if asset else self.cfg.vol_floor
            if slip > self.cfg.max_slippage_vol_mult * ref_vol:
                self._enter_canary(s, timestamp)
                return

        if s.in_canary:
            s.canary_cum_ret += raw_return
            s.canary_trades += 1
            if s.canary_cum_ret < 0:
                s.canary_cum_ret = 0.0
                s.canary_trades = 0
            elif (
                s.canary_cum_ret >= self.cfg.canary_unlock_ret
                and s.canary_trades >= self.cfg.canary_unlock_trades
                and (timestamp - s.canary_entered_at) >= self.cfg.canary_unlock_sec
            ):
                s.floor = 0.85 * s.equity
                s.ema_equity = s.equity
                s.in_canary = False
                s.canary_cum_ret = 0.0
                s.canary_trades = 0
        else:
            s.ema_equity = 0.97 * s.ema_equity + 0.03 * s.equity
            s.floor = max(s.floor, self.cfg.initial_floor_ratio * s.ema_equity)
            eff_eq = s.equity + min(0.0, s.unrealized_pnl)
            if (eff_eq - s.floor) <= 0.02 * max(s.equity, 1.0):
                self._enter_canary(s, timestamp)

    def on_cancel(self, order_id: str) -> None:
        self.in_flight.pop(order_id, None)

    def _enter_canary(self, sleeve: SleeveState, timestamp: float) -> None:
        if not sleeve.in_canary:
            sleeve.in_canary = True
            sleeve.canary_cum_ret = 0.0
            sleeve.canary_trades = 0
            sleeve.canary_entered_at = timestamp

    def _portfolio_dollar_vol(self, positions: List[Position]) -> float:
        v_long = sum(p.notional * self.sigma_eff(p.asset, p.horizon_days) for p in positions if p.side == "long")
        v_short = sum(p.notional * self.sigma_eff(p.asset, p.horizon_days) for p in positions if p.side == "short")
        return max(v_long, v_short) + self.cfg.hedge_alpha * min(v_long, v_short)

    def _fault_keys(self, asset: str, venue: str, collateral: str, risk_roots: Tuple[str, ...]) -> Tuple[str, ...]:
        return (f"asset:{asset}", f"venue:{venue}", f"coll:{collateral}") + tuple(f"root:{r}" for r in risk_roots)

    def _max_struct_ratio(self, positions: List[Position], total_eq: float) -> float:
        if total_eq <= 0 or not positions:
            return 0.0
        buckets: Dict[str, float] = {}
        for p in positions:
            for key in set(self._fault_keys(p.asset, p.venue, p.collateral, p.risk_roots)):
                buckets[key] = buckets.get(key, 0.0) + p.notional
        return max(buckets.values(), default=0.0) / total_eq

    def _available_struct_notional(self, intent: TradeIntent, active: List[Position], total_eq: float) -> float:
        cap_dollars = self.cfg.max_s_struct * total_eq
        intent_keys = set(self._fault_keys(intent.asset, intent.venue, intent.collateral, intent.risk_roots))
        used_max = 0.0
        for key in intent_keys:
            used = sum(
                p.notional for p in active
                if key in self._fault_keys(p.asset, p.venue, p.collateral, p.risk_roots)
            )
            if used > used_max:
                used_max = used
        return max(0.0, cap_dollars - used_max)

    def _available_price_notional(
        self, intent: TradeIntent, sleeve_positions: List[Position], cushion: float
    ) -> float:
        if cushion <= 0:
            return 0.0
        max_dollar_vol = cushion / self.cfg.min_s_price
        sig = self.sigma_eff(intent.asset, intent.horizon_days)
        lo, hi = 0.0, max_dollar_vol / sig + intent.desired_notional
        for _ in range(32):
            mid = 0.5 * (lo + hi)
            cand = Position(
                intent.strategy_id, intent.asset, intent.venue,
                intent.collateral, intent.side, mid, intent.horizon_days
            )
            if self._portfolio_dollar_vol(sleeve_positions + [cand]) <= max_dollar_vol:
                lo = mid
            else:
                hi = mid
        return lo

    def evaluate(self, intent: TradeIntent, now: float) -> Decision:
        """Ex-Ante survival gate: always allows reduce-only exits; gates all new risk."""
        self._maybe_activate_pending_config(now)

        # Input sanity guard: never let NaN/inf/non-positive values poison risk math!
        if (
            not math.isfinite(intent.desired_notional)
            or intent.desired_notional <= 0.0
            or not math.isfinite(intent.horizon_days)
            or intent.horizon_days <= 0.0
            or intent.side not in ("long", "short")
        ):
            return Decision("REJECT", 0.0, 0.0, 0.0, "INVALID_INTENT_INPUT")

        # Rule 0: Never block closing/reducing an existing position (anti-trap invariant)
        if intent.reduce_only:
            return Decision("ALLOW", round(intent.desired_notional, 2), float("inf"), 0.0, "REDUCE_ONLY_ALWAYS_ALLOWED")

        if self.last_snapshot_ts is None or (now - self.last_snapshot_ts) > self.cfg.lease_ttl_sec:
            return Decision("REJECT", 0.0, 0.0, 0.0, "STALE_TELEMETRY_LEASE_EXPIRED")

        if self.recon_mismatch:
            return Decision("REJECT", 0.0, 0.0, 0.0, "RECONCILIATION_MISMATCH_HALT")

        s = self.sleeves.get(intent.strategy_id)
        if not s or self.total_equity <= 0:
            return Decision("REJECT", 0.0, 0.0, 0.0, "UNKNOWN_SLEEVE_OR_ZERO_EQUITY")

        active = self.positions + list(self.in_flight.values())
        sleeve_active = [p for p in active if p.strategy_id == intent.strategy_id]

        cap_struct = self._available_struct_notional(intent, active, self.total_equity)
        if cap_struct <= 1e-6:
            return Decision("REJECT", 0.0, 0.0, self._max_struct_ratio(active, self.total_equity), "STRUCTURAL_BULKHEAD_FULL")

        # Conservative mark-to-market: negative unrealized PnL immediately shrinks cushion
        eff_eq = s.equity + min(0.0, s.unrealized_pnl)
        cushion = max(0.0, eff_eq - s.floor)
        if cushion <= 0.02 * max(s.equity, 1.0):
            self._enter_canary(s, now)

        if s.in_canary:
            approved = min(intent.desired_notional, max(0.0, eff_eq) * self.cfg.canary_ratio, cap_struct)
            action = "CANARY" if approved > 1e-6 else "REJECT"
            reason = "SLEEVE_IN_CANARY_PROBATION"
        else:
            cap_price = self._available_price_notional(intent, sleeve_active, cushion)
            approved = min(intent.desired_notional, cap_price, cap_struct)
            if approved <= 1e-6:
                return Decision("REJECT", 0.0, 0.0, self._max_struct_ratio(active, self.total_equity), "PRICE_SURVIVAL_EXHAUSTED")
            if approved < intent.desired_notional - 1e-6:
                action = "RESIZE"
                reason = "CAPPED_BY_S_STRUCT" if cap_struct < cap_price else "CAPPED_BY_S_PRICE"
            else:
                action = "ALLOW"
                reason = "WITHIN_SURVIVAL_ENVELOPE"

        oid = str(uuid.uuid4())[:8]
        new_pos = Position(
            intent.strategy_id, intent.asset, intent.venue,
            intent.collateral, intent.side, approved, intent.horizon_days, intent.risk_roots
        )
        self.in_flight[oid] = new_pos

        post_all = active + [new_pos]
        post_sleeve = sleeve_active + [new_pos]
        dv = self._portfolio_dollar_vol(post_sleeve)
        s_price = (cushion / dv) if dv > 0 else float("inf")
        s_struct = self._max_struct_ratio(post_all, self.total_equity)

        return Decision(action, round(approved, 2), round(s_price, 2), round(s_struct, 4), reason, oid)

    def dump_state(self) -> str:
        """Serialize core state to JSON (anti-amnesia across restarts; forces fresh snapshot on load)."""
        payload: Dict[str, Any] = {
            "cfg": asdict(self.cfg),
            "sleeves": {k: asdict(v) for k, v in self.sleeves.items()},
            "vols": {k: asdict(v) for k, v in self.vols.items()},
            "pending_cfg": asdict(self.pending_cfg) if self.pending_cfg else None,
            "pending_cfg_activates_at": self.pending_cfg_activates_at,
        }
        return json.dumps(payload)

    @classmethod
    def load_state(cls, raw_json: str) -> "RiskCore":
        """Restore state safely: last_snapshot_ts stays None (Fail-Closed until live snapshot arrives)."""
        data = json.loads(raw_json)
        core = cls(RiskConfig(**data["cfg"]))
        core.sleeves = {k: SleeveState(**v) for k, v in data["sleeves"].items()}
        core.vols = {k: VolState(**v) for k, v in data["vols"].items()}
        core.total_equity = sum(s.equity for s in core.sleeves.values())
        if data.get("pending_cfg"):
            core.pending_cfg = RiskConfig(**data["pending_cfg"])
            core.pending_cfg_activates_at = data["pending_cfg_activates_at"]
        return core
