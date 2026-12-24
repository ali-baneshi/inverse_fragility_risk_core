"""Minimal, market-agnostic Ex-Ante Risk Core (v0.2 — hardened against real-world edge cases)."""

from __future__ import annotations

import copy
import hashlib
import json
import math
import sys
import uuid
from dataclasses import asdict, dataclass, fields, replace
from typing import Any, Dict, List, Optional, Sequence, Tuple

from inverse_fragility.json_utils import reject_duplicate_keys

_RETAIN_MARKET_STRESS = object()
_STATE_V8_FIELDS = frozenset({
    "schema_version", "cfg", "sleeves", "vols", "positions", "in_flight",
    "market_stress_mult", "confirmed_total_equity", "pending_cfg",
    "pending_cfg_activates_at", "clock_high_water", "recon_mismatch", "fault_halted",
    "fault_reason", "unverified_legacy_equity", "cashflow_streams", "close_streams",
    "unverified_close_history", "capital_flow_streams", "unverified_capital_history",
})


def _require_state_fields(payload: Dict[str, Any], required: Any, label: str) -> None:
    missing = set(required).difference(payload)
    if missing:
        raise ValueError(f"{label} is missing required fields: {', '.join(sorted(missing))}")


def _require_state_dataclass(payload: Dict[str, Any], cls: Any, label: str) -> None:
    _require_state_fields(payload, (field.name for field in fields(cls)), label)


def _require_finite(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    try:
        number = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} must be a finite number") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    return number


def _require_text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _require_cashflow_producer(value: Any) -> str:
    producer = _require_text(value, "cashflow_producer")
    allowed = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.:-"
    if len(producer) > 128 or any(character not in allowed for character in producer):
        raise ValueError("cashflow_producer must contain 1-128 ASCII letters, digits, _, ., :, or -")
    return producer


def _require_cashflow_sequence(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 2**63 - 1:
        raise ValueError("cashflow_sequence must be an integer between 1 and 2^63-1")
    return value


def _reject_json_constant(value: str) -> Any:
    """``json.loads`` hook: RFC 8259 has no NaN/Infinity literals."""
    raise ValueError(f"non-finite JSON constant is not allowed: {value}")


def _validate_risk_roots(risk_roots: Any) -> None:
    if not isinstance(risk_roots, (tuple, list)):
        raise ValueError("risk_roots must be a tuple or list of strings")
    for root in risk_roots:
        _canonical_root(root)


def _canonical_asset(value: Any) -> str:
    return _require_text(value, "asset").strip().upper()


def _canonical_venue(value: Any) -> str:
    return _require_text(value, "venue").strip().lower()


def _canonical_collateral(value: Any) -> str:
    return _require_text(value, "collateral").strip().upper()


def _canonical_root(value: Any) -> str:
    token = _require_text(value, "risk_root").strip().upper()
    if token.startswith("ROOT:"):
        token = token[5:].strip()
    if not token:
        raise ValueError("risk_root must be a non-empty string")
    return f"root:{token}"


@dataclass(frozen=True)
class RiskConfig:
    min_s_price: float = 10.0           # Min sigmas of adverse move to survival Floor
    max_s_struct: float = 0.30          # Max fraction of total equity in any single fault domain
    initial_floor_ratio: float = 0.80   # Initial survival floor as fraction of sleeve equity
    canary_floor_ratio: float = 0.85    # Floor ratio applied when a sleeve earns out of Canary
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
    max_in_flight_reservations: int = 1024

    def __post_init__(self) -> None:
        numeric_fields = (
            "min_s_price",
            "max_s_struct",
            "initial_floor_ratio",
            "canary_floor_ratio",
            "vol_floor",
            "hedge_alpha",
            "lease_ttl_sec",
            "max_recon_drift",
            "canary_ratio",
            "canary_unlock_ret",
            "canary_unlock_sec",
            "max_slippage_vol_mult",
            "config_timelock_sec",
        )
        for name in numeric_fields:
            _require_finite(getattr(self, name), name)
        if not isinstance(self.canary_unlock_trades, int) or isinstance(self.canary_unlock_trades, bool):
            raise ValueError("canary_unlock_trades must be an integer")
        if self.canary_unlock_trades < 0:
            raise ValueError("canary_unlock_trades must be non-negative")
        if (isinstance(self.max_in_flight_reservations, bool)
                or not isinstance(self.max_in_flight_reservations, int)
                or not 1 <= self.max_in_flight_reservations <= 1000000):
            raise ValueError("max_in_flight_reservations must be an integer in [1, 1000000]")
        if self.min_s_price <= 0.0:
            raise ValueError("min_s_price must be positive")
        if not 0.0 < self.max_s_struct <= 1.0:
            raise ValueError("max_s_struct must be in (0, 1]")
        if not 0.0 < self.initial_floor_ratio < 1.0:
            raise ValueError("initial_floor_ratio must be in (0, 1)")
        if not 0.0 < self.canary_floor_ratio < 1.0:
            raise ValueError("canary_floor_ratio must be in (0, 1)")
        if self.vol_floor <= 0.0:
            raise ValueError("vol_floor must be positive")
        if not 0.0 <= self.hedge_alpha <= 1.0:
            raise ValueError("hedge_alpha must be in [0, 1]")
        if self.lease_ttl_sec <= 0.0:
            raise ValueError("lease_ttl_sec must be positive")
        if not 0.0 <= self.max_recon_drift <= 1.0:
            raise ValueError("max_recon_drift must be in [0, 1]")
        if not 0.0 < self.canary_ratio <= 1.0:
            raise ValueError("canary_ratio must be in (0, 1]")
        if self.canary_unlock_ret < 0.0:
            raise ValueError("canary_unlock_ret must be non-negative")
        if self.canary_unlock_sec < 0.0:
            raise ValueError("canary_unlock_sec must be non-negative")
        if self.max_slippage_vol_mult < 0.0:
            raise ValueError("max_slippage_vol_mult must be non-negative")
        if self.config_timelock_sec <= 0.0:
            raise ValueError("config_timelock_sec must be positive")


@dataclass(frozen=True)
class Position:
    strategy_id: str
    asset: str
    venue: str
    collateral: str
    side: str               # "long" or "short"
    notional: float
    horizon_days: float = 1.0
    risk_roots: Tuple[str, ...] = ()  # Optional Look-Through domains: ("ETH",) or ("root:ETH",)
    position_id: Optional[str] = None
    unrealized_pnl: Optional[float] = None
    synthetic_entry: bool = False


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
    risk_roots: Tuple[str, ...] = ()  # Optional Look-Through domains for DeFi legos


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
    cumulative_realized_pnl: float = 0.0
    insolvency_unresolved: bool = False
    recovery_deposit: float = 0.0
    recovery_floor_added: float = 0.0
    recovery_floor_anchor: float = 0.0
    recovery_withdrawal: float = 0.0
    recovery_floor_removed: float = 0.0


@dataclass
class VolState:
    sigma_fast: float
    sigma_slow: float


class RiskCore:
    """
    Ex-Ante survival gate hardened against real-world failure modes:
      - Two dimensionless invariants: S_price (Distance-to-Floor) & S_struct (Max Fault Domain)
      - Conservative mark-to-market: unrealized losses shrink cushion immediately; unrealized gains never inflate it
      - Matching reduce-only exits bypass ordinary risk gates without inventing exposure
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
        self.confirmed_total_equity: Optional[float] = None
        self.last_snapshot_ts: Optional[float] = None
        # Monotonic high-water mark over accepted event timestamps.  Backdated
        # snapshots, fills, and config requests are rejected rather than
        # silently rewinding a timelock or a Canary clock.
        self.clock_high_water: Optional[float] = None
        self.recon_mismatch: bool = False
        self.fault_halted: bool = False
        self.fault_reason: Optional[str] = None
        self.unverified_legacy_equity: bool = False
        self.pending_cfg: Optional[RiskConfig] = None
        self.pending_cfg_activates_at: float = 0.0
        self.cashflow_streams: Dict[str, Dict[str, Any]] = {}
        self.close_streams: Dict[str, Dict[str, Any]] = {}
        self.unverified_close_history: bool = False
        self.capital_flow_streams: Dict[str, Dict[str, Any]] = {}
        self.unverified_capital_history: bool = False

    def snapshot_runtime_state(self) -> Dict[str, Any]:
        """Capture every in-memory field for transactional sidecar rollback."""
        return copy.deepcopy(self.__dict__)

    def restore_runtime_state(self, state: Dict[str, Any]) -> None:
        """Restore a runtime checkpoint without using fail-closed disk loading."""
        if not isinstance(state, dict):
            raise ValueError("runtime state must be a dictionary")
        self.__dict__.clear()
        self.__dict__.update(copy.deepcopy(state))

    def mark_fault(self, reason: str) -> None:
        """Enter a sticky fail-closed halt that requires explicit operator recovery."""
        self.fault_reason = _require_text(reason, "fault_reason")
        self.fault_halted = True
        self.recon_mismatch = True

    def acknowledge_fault(self, reason: str) -> None:
        """Clear the sticky fault flag after an audited operator acknowledgement.

        Reconciliation drift is intentionally left for the next authoritative
        snapshot to resolve.
        """
        _require_text(reason, "reason")
        if not self.fault_halted:
            raise ValueError("core is not fault-halted")
        if self.unverified_legacy_equity:
            raise ValueError("unverified legacy equity requires retiring this state")
        if self.unverified_close_history:
            raise ValueError("legacy close history requires explicit reconciliation")
        if self.unverified_capital_history:
            raise ValueError("legacy capital history requires explicit reconciliation")
        if any(s.insolvency_unresolved for s in self.sleeves.values()):
            raise ValueError("unresolved insolvency requires retiring this state")
        self.fault_halted = False
        self.fault_reason = None

    def register_close_producer(self, producer: str, reason: str) -> None:
        producer = _require_cashflow_producer(producer)
        _require_text(reason, "reason")
        if producer in self.close_streams:
            raise ValueError("close producer already registered")
        if len(self.close_streams) >= 128:
            raise ValueError("close producer limit reached")
        self.close_streams[producer] = {"sequence": 0, "execution_id": None, "digest": None}

    def confirm_close_history(self, reason: str, now: float) -> None:
        _require_text(reason, "reason")
        now = _require_finite(now, "now")
        if not self.unverified_close_history:
            raise ValueError("close history does not require reconciliation")
        if (
            self.last_snapshot_ts is None or self.in_flight or self.recon_mismatch
            or now < self.last_snapshot_ts
            or now - self.last_snapshot_ts > self.cfg.lease_ttl_sec
        ):
            raise ValueError("fresh reconciled snapshot and no in-flight orders required")
        self.unverified_close_history = False

    def confirm_capital_history(self, reason: str, now: float) -> None:
        _require_text(reason, "reason")
        now = _require_finite(now, "now")
        if not self.unverified_capital_history:
            raise ValueError("capital history does not require reconciliation")
        if (
            self.last_snapshot_ts is None or self.in_flight or self.recon_mismatch
            or now < self.last_snapshot_ts
            or now - self.last_snapshot_ts > self.cfg.lease_ttl_sec
        ):
            raise ValueError("fresh reconciled snapshot and no in-flight orders required")
        self.unverified_capital_history = False

    def register_sleeve(self, strategy_id: str, allocated_equity: float) -> None:
        _require_text(strategy_id, "strategy_id")
        allocated_equity = _require_finite(allocated_equity, "allocated_equity")
        if allocated_equity <= 0.0:
            raise ValueError("allocated_equity must be positive")
        if strategy_id in self.sleeves:
            raise ValueError(f"Sleeve already registered: {strategy_id}")
        self._checked_equity_totals({strategy_id: (allocated_equity, 0.0)})
        self.sleeves[strategy_id] = SleeveState(
            equity=allocated_equity,
            ema_equity=allocated_equity,
            floor=allocated_equity * self.cfg.initial_floor_ratio,
            vault_hwm=allocated_equity,
        )
        self._sync_total_equity()

    def _checked_equity_totals(
        self, overrides: Optional[Dict[str, Tuple[float, float]]] = None
    ) -> Tuple[float, float]:
        values = {
            strategy_id: (sleeve.equity, sleeve.unrealized_pnl)
            for strategy_id, sleeve in self.sleeves.items()
        }
        values.update(overrides or {})
        marked_values = []
        capacity_values = []
        for strategy_id, (equity, mark) in values.items():
            marked_values.append(_require_finite(
                equity + mark, f"marked equity for {strategy_id}"
            ))
            capacity_values.append(_require_finite(
                equity + min(0.0, mark), f"capacity equity for {strategy_id}"
            ))
        try:
            return (
                _require_finite(math.fsum(marked_values), "total marked equity"),
                _require_finite(math.fsum(capacity_values), "total capacity equity"),
            )
        except OverflowError as exc:
            raise ValueError("aggregate equity must be finite") from exc

    def _sync_total_equity(self) -> None:
        # Conservative mark-to-market: only unrealized *losses* shrink capacity
        # between snapshots.  An unconfirmed unrealized gain must never inflate
        # risk capacity; the next authoritative snapshot carries exact equity.
        ledger_equity = max(0.0, self._checked_equity_totals()[1])
        if self.confirmed_total_equity is None:
            self.total_equity = ledger_equity
        else:
            self.total_equity = max(0.0, min(self.confirmed_total_equity, ledger_equity))

    def suggest_vault_sweep(self, strategy_id: str, sweep_ratio: float = 0.40, trigger_pct: float = 0.10) -> float:
        """Advisory One-Way Cold Vault Sweep: recommends withdrawing a slice of realized profit above HWM."""
        sweep_ratio = _require_finite(sweep_ratio, "sweep_ratio")
        trigger_pct = _require_finite(trigger_pct, "trigger_pct")
        if not 0.0 < sweep_ratio <= 1.0:
            raise ValueError("sweep_ratio must be in (0.0, 1.0]")
        if trigger_pct < 0.0:
            raise ValueError("trigger_pct must be non-negative")
        s = self.sleeves.get(strategy_id)
        if not s or s.in_canary or s.vault_hwm <= 0:
            return 0.0
        if s.equity >= s.vault_hwm * (1.0 + trigger_pct):
            return round((s.equity - s.vault_hwm) * sweep_ratio, 2)
        return 0.0

    def _record_capital_flow(self, strategy_id: str, delta_amount: float, is_vault_sweep: bool = False) -> None:
        """Apply an external deposit or withdrawal without counting it as PnL."""
        _require_text(strategy_id, "strategy_id")
        delta_amount = _require_finite(delta_amount, "delta_amount")
        if not isinstance(is_vault_sweep, bool):
            raise ValueError("is_vault_sweep must be a boolean")
        s = self.sleeves.get(strategy_id)
        if s is None:
            raise ValueError(f"Unknown sleeve: {strategy_id}")
        new_eq = _require_finite(s.equity + delta_amount, "equity after capital flow")
        marked_equity = _require_finite(
            new_eq + s.unrealized_pnl, "marked equity after capital flow"
        )
        next_confirmed = None
        if self.confirmed_total_equity is not None:
            next_confirmed = _require_finite(
                self.confirmed_total_equity + delta_amount, "confirmed equity after capital flow"
            )
        if delta_amount != 0.0 and (
            new_eq == s.equity
            or (next_confirmed is not None and next_confirmed == self.confirmed_total_equity)
        ):
            raise ValueError("capital flow is too small to affect recorded equity")
        if delta_amount < 0.0 and new_eq < 0.0:
            raise ValueError("capital flow would overdraw sleeve equity")
        next_ema = s.ema_equity
        next_floor = s.floor
        next_hwm = s.vault_hwm
        next_recovery_deposit = s.recovery_deposit
        next_recovery_floor_added = s.recovery_floor_added
        next_recovery_floor_anchor = s.recovery_floor_anchor
        next_recovery_withdrawal = s.recovery_withdrawal
        next_recovery_floor_removed = s.recovery_floor_removed
        next_swept = s.vault_swept_total
        if (s.equity == 0.0 and delta_amount > 0.0 and s.floor == 0.0
                and s.recovery_deposit == 0.0 and s.recovery_withdrawal == 0.0):
            next_floor = new_eq * self.cfg.initial_floor_ratio
            next_ema = new_eq
            next_hwm = new_eq
            next_recovery_deposit = delta_amount
            next_recovery_floor_added = next_floor
        else:
            ratio = _require_finite(
                (new_eq / s.equity) if s.equity > 0.0 else 1.0,
                "capital flow scaling ratio",
            )
            next_ema *= ratio
            deficit = max(0.0, s.floor - (s.equity + min(0.0, s.unrealized_pnl)))
            if delta_amount > 0.0 and next_recovery_withdrawal > 0.0:
                restored = min(delta_amount, next_recovery_withdrawal)
                fraction = restored / next_recovery_withdrawal
                floor_restored = next_recovery_floor_removed * fraction
                next_floor += floor_restored
                next_recovery_withdrawal -= restored
                next_recovery_floor_removed -= floor_restored
                if next_recovery_withdrawal == 0.0:
                    next_recovery_floor_removed = 0.0
                remaining = delta_amount - restored
                if remaining > 0.0:
                    base_equity = s.equity + restored
                    remaining_deficit = max(
                        0.0, next_floor - (base_equity + min(0.0, s.unrealized_pnl))
                    )
                    if remaining_deficit > 0.0:
                        next_recovery_floor_anchor = next_floor
                        floor_added = max(0.0, remaining - remaining_deficit) * self.cfg.initial_floor_ratio
                        next_floor += floor_added
                        next_recovery_deposit = remaining
                        next_recovery_floor_added = floor_added
                    else:
                        next_recovery_floor_anchor = next_floor
                        next_floor *= new_eq / base_equity
                        next_recovery_deposit = remaining
                        next_recovery_floor_added = next_floor - next_recovery_floor_anchor
            elif delta_amount > 0.0 and deficit > 0.0:
                if next_recovery_deposit == 0.0:
                    next_recovery_floor_anchor = s.floor
                floor_added = max(0.0, delta_amount - deficit) * self.cfg.initial_floor_ratio
                next_floor += floor_added
                next_recovery_deposit += delta_amount
                next_recovery_floor_added += floor_added
            elif delta_amount > 0.0 and next_recovery_deposit > 0.0:
                next_floor *= ratio
                next_recovery_deposit += delta_amount
                next_recovery_floor_added += next_floor - s.floor
            elif delta_amount > 0.0:
                next_recovery_floor_anchor = next_floor
                next_floor *= ratio
                next_recovery_deposit = delta_amount
                next_recovery_floor_added = next_floor - s.floor
            elif delta_amount < 0.0 and next_recovery_deposit > 0.0:
                recovered = min(-delta_amount, next_recovery_deposit)
                fraction = recovered / next_recovery_deposit
                floor_released = next_recovery_floor_added * fraction
                next_floor = max(next_recovery_floor_anchor, next_floor - floor_released)
                next_recovery_deposit -= recovered
                next_recovery_floor_added -= floor_released
                if next_recovery_deposit == 0.0:
                    next_recovery_floor_added = 0.0
                    next_recovery_floor_anchor = 0.0
                remaining = -delta_amount - recovered
                if (remaining > 0.0 and s.unrealized_pnl >= 0.0
                        and new_eq + remaining + min(0.0, s.unrealized_pnl)
                        > next_floor):
                    base_floor = next_floor
                    next_floor *= new_eq / (new_eq + remaining)
                    next_recovery_withdrawal += remaining
                    next_recovery_floor_removed += base_floor - next_floor
                elif remaining > 0.0:
                    next_recovery_withdrawal += remaining
            elif delta_amount >= 0.0 or (deficit == 0.0 and s.unrealized_pnl >= 0.0):
                next_floor *= ratio
                if delta_amount < 0.0:
                    next_recovery_withdrawal -= delta_amount
                    next_recovery_floor_removed += s.floor - next_floor
            elif delta_amount < 0.0:
                next_recovery_withdrawal -= delta_amount
            if is_vault_sweep and delta_amount < 0.0:
                next_swept += abs(delta_amount)
                next_hwm = new_eq
            elif delta_amount > 0.0:
                next_hwm += delta_amount
            elif delta_amount < 0.0:
                next_hwm *= ratio
        next_ema = _require_finite(next_ema, "EMA after capital flow")
        next_floor = _require_finite(next_floor, "floor after capital flow")
        next_hwm = _require_finite(next_hwm, "vault high-water mark after capital flow")
        next_swept = _require_finite(next_swept, "vault total after capital flow")
        next_recovery_deposit = _require_finite(next_recovery_deposit, "recovery deposit")
        next_recovery_floor_added = _require_finite(next_recovery_floor_added, "recovery floor added")
        next_recovery_floor_anchor = _require_finite(next_recovery_floor_anchor, "recovery floor anchor")
        next_recovery_withdrawal = _require_finite(next_recovery_withdrawal, "recovery withdrawal")
        next_recovery_floor_removed = _require_finite(next_recovery_floor_removed, "recovery floor removed")
        self._checked_equity_totals({strategy_id: (new_eq, s.unrealized_pnl)})
        s.equity = new_eq
        s.ema_equity = next_ema
        s.floor = next_floor
        s.vault_hwm = next_hwm
        s.vault_swept_total = next_swept
        s.recovery_deposit = next_recovery_deposit
        s.recovery_floor_added = next_recovery_floor_added
        s.recovery_floor_anchor = next_recovery_floor_anchor
        s.recovery_withdrawal = next_recovery_withdrawal
        s.recovery_floor_removed = next_recovery_floor_removed
        if next_confirmed is not None:
            self.confirmed_total_equity = next_confirmed
        if marked_equity < 0.0 and not s.insolvency_unresolved:
            s.insolvency_unresolved = True
            self.mark_fault("Marked sleeve equity is negative; settlement is unresolved")
        self._sync_total_equity()

    def record_capital_flow(
        self, strategy_id: Optional[str] = None, delta_amount: Optional[float] = None,
        is_vault_sweep: Optional[bool] = None, producer: Optional[str] = None,
        sequence: Optional[int] = None, timestamp: Optional[float] = None,
    ) -> bool:
        try:
            strategy_id = _require_text(strategy_id, "strategy_id")
            delta_amount = _require_finite(delta_amount, "delta_amount")
            if not isinstance(is_vault_sweep, bool):
                raise ValueError("is_vault_sweep must be a boolean")
            if self.unverified_capital_history:
                raise ValueError("legacy capital history requires explicit reconciliation")
            producer = _require_cashflow_producer(producer)
            sequence = _require_cashflow_sequence(sequence)
            timestamp = _require_finite(timestamp, "timestamp")
            previous = self.capital_flow_streams.get(producer)
            if previous is None:
                if len(self.capital_flow_streams) >= 128:
                    raise ValueError("capital flow producer limit reached")
                if sequence != 1:
                    raise ValueError("capital flow sequence must start at 1")
            elif sequence == previous["sequence"]:
                if (strategy_id, delta_amount, is_vault_sweep) != (
                    previous["strategy_id"], previous["delta_amount"], previous["is_vault_sweep"]
                ):
                    raise ValueError("capital flow sequence conflicts with the latest event")
                return False
            elif sequence != previous["sequence"] + 1:
                raise ValueError("capital flow sequence is old or has a gap")
            if self.clock_high_water is not None and timestamp < self.clock_high_water:
                raise ValueError("capital flow timestamp moved backwards")
            self._record_capital_flow(strategy_id, delta_amount, is_vault_sweep)
        except ValueError as exc:
            self._fail_closed(f"Invalid capital flow: {exc}", "INVALID_CAPITAL_FLOW")
        self.capital_flow_streams[producer] = {
            "sequence": sequence, "strategy_id": strategy_id,
            "delta_amount": delta_amount, "is_vault_sweep": is_vault_sweep,
        }
        self.clock_high_water = timestamp
        self.recon_mismatch = True
        return True

    def request_config_update(self, new_cfg: RiskConfig, now: float) -> str:
        """Ulysses Timelock: tightening applies immediately; loosening waits config_timelock_sec."""
        if not isinstance(new_cfg, RiskConfig):
            raise ValueError("new_cfg must be a RiskConfig")
        now = _require_finite(now, "now")
        if self.last_snapshot_ts is None:
            raise ValueError("config update requires an accepted snapshot clock")
        if self.clock_high_water is not None and now < self.clock_high_water:
            raise ValueError("config update timestamp moved backwards")
        if now > self.last_snapshot_ts + self.cfg.lease_ttl_sec:
            raise ValueError("config update timestamp exceeds the telemetry lease")
        active_cfg = self.cfg
        is_loosening = (
            new_cfg.min_s_price < active_cfg.min_s_price
            or new_cfg.max_s_struct > active_cfg.max_s_struct
            or new_cfg.initial_floor_ratio < active_cfg.initial_floor_ratio
            or new_cfg.canary_floor_ratio < active_cfg.canary_floor_ratio
            or new_cfg.vol_floor < active_cfg.vol_floor
            or new_cfg.hedge_alpha < active_cfg.hedge_alpha
            or new_cfg.lease_ttl_sec > active_cfg.lease_ttl_sec
            or new_cfg.max_recon_drift > active_cfg.max_recon_drift
            or new_cfg.canary_ratio > active_cfg.canary_ratio
            or new_cfg.canary_unlock_ret < active_cfg.canary_unlock_ret
            or new_cfg.canary_unlock_trades < active_cfg.canary_unlock_trades
            or new_cfg.canary_unlock_sec < active_cfg.canary_unlock_sec
            or new_cfg.max_slippage_vol_mult > active_cfg.max_slippage_vol_mult
            or new_cfg.config_timelock_sec < active_cfg.config_timelock_sec
            or new_cfg.max_in_flight_reservations > active_cfg.max_in_flight_reservations
        )
        deadline = None
        if is_loosening:
            deadline = now + active_cfg.config_timelock_sec
            if not math.isfinite(deadline) or deadline <= now:
                raise ValueError("timelock deadline is not representable")
            if deadline - now < active_cfg.config_timelock_sec:
                deadline = math.nextafter(deadline, math.inf)
                if not math.isfinite(deadline):
                    raise ValueError("timelock deadline is not representable")
        self.clock_high_water = now
        if not is_loosening:
            self.cfg = new_cfg
            self.pending_cfg = None
            return "APPLIED_IMMEDIATELY"
        self.pending_cfg = new_cfg
        self.pending_cfg_activates_at = deadline
        return f"TIMELOCKED_UNTIL_{math.ceil(deadline)}"

    def _maybe_activate_pending_config(self, now: float) -> None:
        if (not self.fault_halted and not self.recon_mismatch
                and self.pending_cfg is not None and now >= self.pending_cfg_activates_at):
            self.cfg = self.pending_cfg
            self.pending_cfg = None

    def validate_intent(self, intent: TradeIntent) -> None:
        """Validate a trade intent without evaluating it (public boundary check)."""
        if not isinstance(intent, TradeIntent):
            raise ValueError("intent must be a TradeIntent")
        _require_text(intent.strategy_id, "strategy_id")
        _require_text(intent.asset, "asset")
        _require_text(intent.venue, "venue")
        _require_text(intent.collateral, "collateral")
        if intent.side not in ("long", "short"):
            raise ValueError("side must be 'long' or 'short'")
        if _require_finite(intent.desired_notional, "desired_notional") <= 0.0:
            raise ValueError("desired_notional must be positive")
        if _require_finite(intent.horizon_days, "horizon_days") <= 0.0:
            raise ValueError("horizon_days must be positive")
        if not isinstance(intent.reduce_only, bool):
            raise ValueError("reduce_only must be a boolean")
        _validate_risk_roots(intent.risk_roots)

    # Retained as a thin internal alias; external callers use ``validate_intent``.
    _validate_intent = validate_intent

    def _validate_position(self, position: Position) -> None:
        if not isinstance(position, Position):
            raise ValueError("positions must contain Position objects")
        _require_text(position.strategy_id, "position.strategy_id")
        _require_text(position.asset, "position.asset")
        _require_text(position.venue, "position.venue")
        _require_text(position.collateral, "position.collateral")
        if position.strategy_id not in self.sleeves:
            raise ValueError(f"Position references unknown sleeve: {position.strategy_id}")
        if position.side not in ("long", "short"):
            raise ValueError("position.side must be 'long' or 'short'")
        if _require_finite(position.notional, "position.notional") <= 0.0:
            raise ValueError("position.notional must be positive")
        if _require_finite(position.horizon_days, "position.horizon_days") <= 0.0:
            raise ValueError("position.horizon_days must be positive")
        _validate_risk_roots(position.risk_roots)
        if not isinstance(position.synthetic_entry, bool):
            raise ValueError("position.synthetic_entry must be a boolean")
        if position.synthetic_entry and (position.position_id is not None or position.unrealized_pnl is not None):
            raise ValueError("synthetic entries cannot have a position identity or mark")
        if (position.position_id is None) != (position.unrealized_pnl is None):
            raise ValueError("position identity and unrealized mark must be supplied together")
        if position.position_id is not None:
            _require_text(position.position_id, "position.position_id")
            _require_finite(position.unrealized_pnl, "position.unrealized_pnl")

    def _fail_closed(self, message: str, reason: str) -> None:
        self.mark_fault(reason)
        raise ValueError(message)

    def get_vol_state(self, asset: str) -> Optional[VolState]:
        """Return the volatility estimate for the canonical asset identity."""
        return self.vols.get(_canonical_asset(asset))

    def sigma_eff(self, asset: str, horizon_days: float = 1.0) -> float:
        horizon_days = _require_finite(horizon_days, "horizon_days")
        if horizon_days <= 0.0:
            raise ValueError("horizon_days must be positive")
        v = self.get_vol_state(asset)
        daily = max(v.sigma_fast, v.sigma_slow, self.cfg.vol_floor) if v else max(0.05, self.cfg.vol_floor)
        return daily * self.market_stress_mult * math.sqrt(max(horizon_days, 1e-4))

    def _observe_return(self, asset: str, daily_return: float) -> None:
        obs = abs(_require_finite(daily_return, f"asset_daily_returns[{asset}]"))
        asset = _canonical_asset(asset)
        if asset not in self.vols:
            base = max(obs, self.cfg.vol_floor)
            self.vols[asset] = VolState(sigma_fast=base, sigma_slow=base)
        else:
            vs = self.vols[asset]
            vs.sigma_fast = 0.40 * obs + 0.60 * vs.sigma_fast
            vs.sigma_slow = 0.05 * obs + 0.95 * vs.sigma_slow

    def observe_returns(self, asset: str, returns: Sequence[float]) -> None:
        """Update volatility estimates without renewing the Dead-Man's Lease.

        Adapters use this to seed historical volatility before the first live
        snapshot.  Returns are generic daily observations; no venue or candle
        concepts enter the core.
        """
        _require_text(asset, "asset")
        if not isinstance(returns, (list, tuple)):
            raise ValueError("returns must be a list or tuple")
        if not returns:
            raise ValueError("returns must be non-empty")
        # Validate the whole batch before touching state: a rejected seed must
        # never leave the core with a partially updated volatility estimate.
        validated = [
            _require_finite(daily_return, f"returns[{index}]")
            for index, daily_return in enumerate(returns)
        ]
        for daily_return in validated:
            self._observe_return(asset, daily_return)

    def on_snapshot(
        self,
        timestamp: float,
        confirmed_total_equity: float,
        positions: List[Position],
        asset_daily_returns: Optional[Dict[str, float]] = None,
        sleeve_unrealized_pnl: Optional[Dict[str, float]] = None,
        market_stress_mult: Any = _RETAIN_MARKET_STRESS,
    ) -> None:
        """Ingest confirmed account state & market returns (renews Dead-Man's Lease)."""
        try:
            if market_stress_mult is _RETAIN_MARKET_STRESS:
                market_stress_mult = self.market_stress_mult
            timestamp = _require_finite(timestamp, "timestamp")
            confirmed_total_equity = _require_finite(confirmed_total_equity, "confirmed_total_equity")
            if confirmed_total_equity < 0.0:
                raise ValueError("confirmed_total_equity must be non-negative")
            if self.clock_high_water is not None and timestamp < self.clock_high_water:
                raise ValueError("snapshot timestamp moved backwards")
            if not isinstance(positions, (list, tuple)):
                raise ValueError("positions must be a list or tuple")
            for position in positions:
                self._validate_position(position)
            positions = [replace(position, synthetic_entry=False) for position in positions]
            if asset_daily_returns is not None:
                if not isinstance(asset_daily_returns, dict):
                    raise ValueError("asset_daily_returns must be a dictionary")
                canonical_assets = set()
                for asset, ret in asset_daily_returns.items():
                    canonical_asset = _canonical_asset(asset)
                    if canonical_asset in canonical_assets:
                        raise ValueError("asset_daily_returns contains duplicate asset identities")
                    canonical_assets.add(canonical_asset)
                    _require_finite(ret, f"asset_daily_returns[{asset}]")
            if sleeve_unrealized_pnl is not None:
                if not isinstance(sleeve_unrealized_pnl, dict):
                    raise ValueError("sleeve_unrealized_pnl must be a dictionary")
                for sid, upnl in sleeve_unrealized_pnl.items():
                    _require_text(sid, "sleeve_unrealized_pnl key")
                    if sid not in self.sleeves:
                        raise ValueError(f"Unrealized PnL references unknown sleeve: {sid}")
                    _require_finite(upnl, f"sleeve_unrealized_pnl[{sid}]")
            sleeves_with_positions = {position.strategy_id for position in positions}
            if sleeve_unrealized_pnl is not None:
                for strategy_id, mark in sleeve_unrealized_pnl.items():
                    if strategy_id not in sleeves_with_positions and mark != 0.0:
                        raise ValueError("unrealized mark without a position")
            if sleeves_with_positions:
                if sleeve_unrealized_pnl is None:
                    raise ValueError(
                        "sleeve_unrealized_pnl is required when positions are non-empty"
                    )
                missing_marks = sleeves_with_positions.difference(sleeve_unrealized_pnl)
                if missing_marks:
                    raise ValueError(
                        "sleeve_unrealized_pnl is missing marks for: "
                        + ", ".join(sorted(missing_marks))
                    )
            for strategy_id in sleeves_with_positions:
                sleeve_positions = [
                    position for position in positions if position.strategy_id == strategy_id
                ]
                identified = [
                    position for position in sleeve_positions if position.position_id is not None
                ]
                if identified:
                    if len(identified) != len(sleeve_positions):
                        raise ValueError("all positions in a marked sleeve require identity and marks")
                    position_ids = [position.position_id for position in identified]
                    if len(position_ids) != len(set(position_ids)):
                        raise ValueError("position IDs must be unique within a sleeve")
                    leg_total = _require_finite(
                        math.fsum(position.unrealized_pnl for position in identified),
                        "sum of position marks",
                    )
                    if not math.isclose(
                        leg_total, sleeve_unrealized_pnl[strategy_id],
                        rel_tol=0.0, abs_tol=1e-8,
                    ):
                        raise ValueError("position marks do not sum to the sleeve mark")
            marks = sleeve_unrealized_pnl or {}
            self._checked_equity_totals({
                strategy_id: (sleeve.equity, marks.get(strategy_id, 0.0))
                for strategy_id, sleeve in self.sleeves.items()
            })
            market_stress_mult = _require_finite(market_stress_mult, "market_stress_mult")
            if market_stress_mult < 1.0:
                raise ValueError("market_stress_mult must be >= 1.0")
        except (ValueError, OverflowError) as exc:
            self._fail_closed(f"Invalid snapshot: {exc}", "INVALID_SNAPSHOT")

        self.clock_high_water = timestamp
        self.last_snapshot_ts = timestamp
        self.confirmed_total_equity = confirmed_total_equity
        self.positions = list(positions)
        self.market_stress_mult = market_stress_mult
        self._sync_total_equity()

        if asset_daily_returns:
            for asset, ret in asset_daily_returns.items():
                self._observe_return(asset, ret)

        for s in self.sleeves.values():
            s.unrealized_pnl = 0.0
        if sleeve_unrealized_pnl:
            for sid, upnl in sleeve_unrealized_pnl.items():
                if sid in self.sleeves:
                    s = self.sleeves[sid]
                    s.unrealized_pnl = upnl
        for s in self.sleeves.values():
            if s.equity + s.unrealized_pnl < 0.0 and not s.insolvency_unresolved:
                s.insolvency_unresolved = True
                self.mark_fault("Marked sleeve equity is negative; settlement is unresolved")
        self._sync_total_equity()
        for s in self.sleeves.values():
            self._check_floor_breach(s, timestamp)

        # Reconciliation guard: compare confirmed exchange equity vs virtual sleeve ledger
        ledger_total = self._checked_equity_totals()[0]
        if ledger_total > 0:
            drift = abs(confirmed_total_equity - ledger_total) / ledger_total
            self.recon_mismatch = drift > self.cfg.max_recon_drift
        else:
            self.recon_mismatch = abs(confirmed_total_equity - ledger_total) > 1e-6
        self._maybe_activate_pending_config(timestamp)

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
        side: Optional[str] = None,
        is_close: bool = True,
        counts_for_canary: bool = True,
        released_unrealized_pnl: Optional[float] = None,
        trade_realized_pnl: Optional[float] = None,
        filled_notional: Optional[float] = None,
        position_id: Optional[str] = None,
        cashflow_producer: Optional[str] = None,
        cashflow_sequence: Optional[int] = None,
        close_producer: Optional[str] = None,
        close_sequence: Optional[int] = None,
        execution_id: Optional[str] = None,
    ) -> Optional[bool]:
        """Release an in-flight reservation and update the realized sleeve ledger.

        ``side`` is the execution side: ``"long"`` buys and ``"short"`` sells.
        It alone determines adverse slippage (a buy is adverse above the
        expected price, a sell below it).

        ``is_close`` distinguishes a fill that realizes an existing position
        from an opening/increasing fill.  ``counts_for_canary`` is true only
        for a completed trade; entries and partial exits must pass false so
        they neither consume Canary trade credits nor double-step the EMA.

        ``released_unrealized_pnl`` is the portion of the sleeve's marked
        unrealized PnL that this fill realizes.  Supplying it prevents the
        same loss from being counted once in realized equity and again in the
        stale unrealized mark.  It is required for every partial close and
        every close that does not count for Canary.  The only omission allowed
        is a completed Canary-counting close on a sleeve with at most one
        confirmed position, which releases the full current mark.

        ``trade_realized_pnl`` is the completed trade's net PnL, including
        earlier fills, fees, and funding. When supplied, its sign is checked
        against ``raw_return`` instead of the final fill's PnL.

        ``filled_notional`` is required for a reservation-backed opening fill.
        It is the actual executed quantity times its execution price. Settle
        the reservation only after any unfilled remainder is no longer live.

        Multi-position closes require ``position_id`` and adapter-supplied
        per-position marks consistent with the latest snapshot. A partial close
        reduces that leg's mark; a completed close removes that position.
        A close requires a position and a snapshot accepted since startup;
        opening reservations cannot be used to authorize closing fills.

        Reservation-free, non-close cashflows require a producer and contiguous
        sequence starting at one. Repeating its latest identical event returns
        False without applying it again; older, conflicting, and gapped events
        fault. Reservation-backed opening fills use their reservation identity.

        Closing fills require a registered producer, contiguous sequence, and
        immutable execution ID. Only the most recent identical close per
        producer can be retried idempotently; older, conflicting, and gapped
        events fault. The adapter must durably map venue executions to those
        sequences and reconcile legacy history before cutover.
        """
        try:
            _require_text(strategy_id, "strategy_id")
            if strategy_id not in self.sleeves:
                raise ValueError(f"Fill references unknown sleeve: {strategy_id}")
            realized_pnl = _require_finite(realized_pnl, "realized_pnl")
            raw_return = _require_finite(raw_return, "raw_return")
            timestamp = _require_finite(timestamp, "timestamp")
            if not isinstance(is_close, bool):
                raise ValueError("is_close must be a boolean")
            if not isinstance(counts_for_canary, bool):
                raise ValueError("counts_for_canary must be a boolean")
            if counts_for_canary and not is_close:
                raise ValueError("only closing fills can count for Canary")
            if trade_realized_pnl is not None:
                trade_realized_pnl = _require_finite(trade_realized_pnl, "trade_realized_pnl")
                if not counts_for_canary or not is_close:
                    raise ValueError("trade_realized_pnl requires a completed closing fill")
            if counts_for_canary:
                return_pnl = realized_pnl if trade_realized_pnl is None else trade_realized_pnl
                if (
                    (return_pnl > 0.0 and raw_return <= 0.0)
                    or (return_pnl < 0.0 and raw_return >= 0.0)
                    or (return_pnl == 0.0 and raw_return != 0.0)
                    or (raw_return == 0.0 and return_pnl != 0.0)
                ):
                    raise ValueError(
                        "trade PnL and raw_return must have consistent signs "
                        "for Canary-counting fills"
                    )
            if not is_close and released_unrealized_pnl is not None:
                raise ValueError("opening fills cannot release unrealized PnL")
            if position_id is not None:
                _require_text(position_id, "position_id")
                if not is_close:
                    raise ValueError("position_id is only valid for closing fills")
            if asset is not None:
                _require_text(asset, "asset")
            in_flight_position: Optional[Position] = None
            if order_id is not None:
                _require_text(order_id, "order_id")
                if is_close:
                    raise ValueError("opening reservation cannot authorize a closing fill")
                in_flight_position = self.in_flight.get(order_id)
                if in_flight_position is None:
                    raise ValueError(f"Unknown or already-settled order_id: {order_id}")
                if in_flight_position.strategy_id != strategy_id:
                    raise ValueError("Fill strategy_id does not match the in-flight order")
                if asset is not None and _canonical_asset(in_flight_position.asset) != _canonical_asset(asset):
                    raise ValueError("Fill asset does not match the in-flight order")

            if not is_close and in_flight_position is not None:
                filled_notional = _require_finite(filled_notional, "filled_notional")
                if filled_notional <= 0.0:
                    raise ValueError("filled_notional must be positive")
            elif filled_notional is not None:
                raise ValueError("filled_notional requires a reservation-backed opening fill")

            inferred_side = in_flight_position.side if in_flight_position is not None else None
            if side is not None:
                if side not in ("long", "short"):
                    raise ValueError("side must be 'long' or 'short'")
                if inferred_side is not None and side != inferred_side:
                    raise ValueError("Fill side does not match the in-flight order")
            else:
                side = inferred_side
            if asset is None and in_flight_position is not None:
                asset = in_flight_position.asset

            if (expected_price is None) != (actual_price is None):
                raise ValueError("expected_price and actual_price must be provided together")
            if expected_price is not None:
                expected_price = _require_finite(expected_price, "expected_price")
                actual_price = _require_finite(actual_price, "actual_price")
                if expected_price <= 0.0 or actual_price <= 0.0:
                    raise ValueError("expected_price and actual_price must be positive")
                if side is None:
                    raise ValueError("side is required for priced fills without an in-flight order")

            close_record = None
            if is_close:
                if cashflow_producer is not None or cashflow_sequence is not None:
                    raise ValueError("cashflow identity is only valid for reservation-free cashflows")
                if self.unverified_close_history:
                    raise ValueError("legacy close history requires explicit reconciliation")
                producer = _require_cashflow_producer(close_producer)
                sequence = _require_cashflow_sequence(close_sequence)
                execution_id = _require_cashflow_producer(execution_id)
                if released_unrealized_pnl is not None:
                    released_unrealized_pnl = _require_finite(
                        released_unrealized_pnl, "released_unrealized_pnl"
                    )
                digest_fields = [strategy_id, realized_pnl, raw_return, expected_price, actual_price,
                                 _canonical_asset(asset) if asset is not None else None,
                                 side, counts_for_canary, released_unrealized_pnl,
                                 trade_realized_pnl, position_id, execution_id]
                digest = hashlib.sha256(json.dumps(
                    digest_fields, ensure_ascii=False, allow_nan=False, separators=(",", ":"),
                ).encode("utf-8")).hexdigest()
                previous = self.close_streams.get(producer)
                if previous is None:
                    raise ValueError("close producer is not registered")
                if sequence == previous["sequence"]:
                    digest_fields[5] = asset
                    legacy_digest = hashlib.sha256(json.dumps(
                        digest_fields, ensure_ascii=False, allow_nan=False, separators=(",", ":"),
                    ).encode("utf-8")).hexdigest()
                    if (execution_id != previous["execution_id"]
                            or previous["digest"] not in (digest, legacy_digest)):
                        raise ValueError("close sequence conflicts with latest execution")
                    return False
                if sequence != previous["sequence"] + 1:
                    raise ValueError("close sequence is old or has a gap")
                if execution_id == previous["execution_id"]:
                    raise ValueError("close execution ID was already used")
                close_record = {"sequence": sequence, "execution_id": execution_id, "digest": digest}
            elif close_producer is not None or close_sequence is not None or execution_id is not None:
                raise ValueError("close identity is only valid for closing fills")

            cashflow_record = None
            if order_id is None and not is_close:
                if (
                    raw_return != 0.0 or counts_for_canary or asset is not None
                    or side is not None or expected_price is not None
                    or actual_price is not None or position_id is not None
                    or trade_realized_pnl is not None or filled_notional is not None
                ):
                    raise ValueError("reservation-free cashflows cannot describe an order or trade")
                producer = _require_cashflow_producer(cashflow_producer)
                sequence = _require_cashflow_sequence(cashflow_sequence)
                previous = self.cashflow_streams.get(producer)
                if previous is None:
                    if len(self.cashflow_streams) >= 128:
                        raise ValueError("cashflow producer limit reached")
                    if sequence != 1:
                        raise ValueError("cashflow sequence must start at 1")
                elif sequence == previous["sequence"]:
                    if strategy_id != previous["strategy_id"] or realized_pnl != previous["realized_pnl"]:
                        raise ValueError("cashflow sequence conflicts with the latest event")
                    return False
                elif sequence != previous["sequence"] + 1:
                    raise ValueError("cashflow sequence is old or has a gap")
                cashflow_record = {
                    "sequence": sequence, "strategy_id": strategy_id,
                    "realized_pnl": realized_pnl,
                }
            elif cashflow_producer is not None or cashflow_sequence is not None:
                raise ValueError("cashflow identity is only valid for reservation-free cashflows")

            if self.clock_high_water is not None and timestamp < self.clock_high_water:
                raise ValueError("fill timestamp moved backwards")

            s = self.sleeves[strategy_id]
            next_economic_equity = _require_finite(
                s.equity + realized_pnl, "equity after realized_pnl"
            )
            next_cumulative_realized = _require_finite(
                s.cumulative_realized_pnl + realized_pnl, "cumulative realized PnL"
            )
            sleeve_positions = [
                position for position in self.positions if position.strategy_id == strategy_id
            ]
            open_positions = len(sleeve_positions)
            if is_close and self.last_snapshot_ts is None:
                raise ValueError("closing fill requires a snapshot accepted since startup")
            if is_close and not sleeve_positions:
                raise ValueError("closing fill requires a recorded position")
            if is_close and open_positions == 1:
                only_position = sleeve_positions[0]
                if asset is not None and _canonical_asset(asset) != _canonical_asset(only_position.asset):
                    raise ValueError("fill asset does not match the recorded position")
                if side is not None and side == only_position.side:
                    raise ValueError("closing fill side must oppose the recorded position")
            target_position = None
            identified_single = (
                open_positions == 1 and sleeve_positions[0].position_id is not None
            )
            if is_close and (open_positions > 1 or position_id is not None or identified_single):
                if identified_single and position_id is None:
                    position_id = sleeve_positions[0].position_id
                if position_id is None or any(
                    position.position_id is None and not position.synthetic_entry
                    for position in sleeve_positions
                ):
                    raise ValueError("multi-position close requires identified per-leg marks")
                matches = [
                    position for position in sleeve_positions if position.position_id == position_id
                ]
                if len(matches) != 1:
                    raise ValueError("position_id does not identify one confirmed position")
                target_position = matches[0]
                if asset is not None and _canonical_asset(asset) != _canonical_asset(target_position.asset):
                    raise ValueError("fill asset does not match the identified position")
                if side is not None and side == target_position.side:
                    raise ValueError("closing fill side must oppose the identified position")
            if released_unrealized_pnl is not None:
                released_unrealized_pnl = _require_finite(
                    released_unrealized_pnl, "released_unrealized_pnl"
                )
            if is_close:
                if released_unrealized_pnl is not None:
                    release = released_unrealized_pnl
                else:
                    if not counts_for_canary or open_positions > 1:
                        raise ValueError(
                            "released_unrealized_pnl is required for partial or "
                            "non-Canary closes"
                        )
                    release = s.unrealized_pnl
            else:
                release = 0.0
            if target_position is not None:
                mark = target_position.unrealized_pnl
                if (mark != 0.0 and release != 0.0 and (mark > 0.0) == (release > 0.0)
                        and abs(release) > abs(mark)
                        and abs(release - mark) <= min(
                            1e-8, 4 * max(math.ulp(mark), math.ulp(release))
                        )):
                    release = mark
            if (
                is_close and counts_for_canary and open_positions == 1
                and (s.unrealized_pnl != release if target_position is None else
                     not math.isclose(s.unrealized_pnl, release, rel_tol=0.0, abs_tol=1e-8))
            ):
                raise ValueError("completed close must release the full single-position mark")
            if target_position is not None:
                mark = target_position.unrealized_pnl
                if release != 0.0 and (
                    mark == 0.0
                    or (mark > 0.0 and (release < 0.0 or release > mark))
                    or (mark < 0.0 and (release > 0.0 or release < mark))
                ):
                    raise ValueError("release is inconsistent with the identified position mark")
                if counts_for_canary and (
                    (mark == 0.0) != (release == 0.0)
                    or not math.isclose(mark, release, rel_tol=0.0, abs_tol=1e-8)
                ):
                    raise ValueError("completed close must release the full position mark")
            elif release != 0.0:
                mark = s.unrealized_pnl
                if mark == 0.0:
                    raise ValueError(
                        "released_unrealized_pnl cannot be inferred from a zero sleeve mark"
                    )
                if mark < 0.0 and (release > 0.0 or release < mark):
                    raise ValueError(
                        "released_unrealized_pnl would flip a negative sleeve mark positive"
                    )
                if mark > 0.0 and release > mark:
                    raise ValueError(
                        "released_unrealized_pnl exceeds the positive sleeve mark"
                    )
                if open_positions == 1 and mark > 0.0 and release < 0.0:
                    raise ValueError(
                        "released_unrealized_pnl has the opposite sign to the single-position mark"
                    )
            next_unrealized = _require_finite(
                s.unrealized_pnl - release, "unrealized equity after release"
            )
            if target_position is not None:
                remaining = [position for position in sleeve_positions if position is not target_position]
                if not counts_for_canary:
                    remaining.append(replace(target_position, unrealized_pnl=target_position.unrealized_pnl - release))
                if all(position.position_id is not None or position.synthetic_entry for position in remaining):
                    next_unrealized = _require_finite(
                        math.fsum(position.unrealized_pnl for position in remaining
                                  if position.position_id is not None), "remaining position marks")
            elif is_close and counts_for_canary and open_positions == 1:
                next_unrealized = 0.0
            next_marked_equity = _require_finite(
                next_economic_equity + next_unrealized, "marked sleeve equity"
            )
            self._checked_equity_totals({
                strategy_id: (next_economic_equity, next_unrealized)
            })
            next_confirmed_equity = None
            if self.confirmed_total_equity is not None:
                next_confirmed_equity = _require_finite(
                    self.confirmed_total_equity + realized_pnl + next_unrealized - s.unrealized_pnl,
                    "confirmed equity after fill",
                )
        except ValueError as exc:
            self._fail_closed(f"Invalid fill: {exc}", "INVALID_FILL")

        self.clock_high_water = timestamp
        if cashflow_record is not None:
            self.cashflow_streams[producer] = cashflow_record
        if close_record is not None:
            self.close_streams[producer] = close_record
        if order_id is not None:
            del self.in_flight[order_id]

        if target_position is not None:
            position_index = self.positions.index(target_position)
            if counts_for_canary:
                self.positions.pop(position_index)
            else:
                self.positions[position_index] = replace(
                    target_position, unrealized_pnl=target_position.unrealized_pnl - release
                )
        elif is_close and counts_for_canary and open_positions == 1:
            self.positions.remove(sleeve_positions[0])

        s = self.sleeves[strategy_id]
        s.unrealized_pnl = next_unrealized

        s.cumulative_realized_pnl = next_cumulative_realized
        s.equity = next_economic_equity
        if next_marked_equity < 0.0 and not s.insolvency_unresolved:
            s.insolvency_unresolved = True
            self.mark_fault("Marked sleeve equity is negative; settlement is unresolved")
        # Keep the authoritative confirmed total in sync with realized cash
        # events.  A fill converts ``release`` of marked unrealized PnL into
        # ``realized_pnl`` of settled equity, so the exchange-visible total
        # moves by exactly the realized equity delta plus the change in the
        # full (signed) unrealized mark.  Without this the conservative
        # ``min(confirmed, ledger)`` capacity bound would permanently suppress
        # realized gains until the next snapshot and accumulate recon drift.
        if next_confirmed_equity is not None:
            self.confirmed_total_equity = next_confirmed_equity
        self._sync_total_equity()

        # A filled entry is real exposure the moment it settles.  The in-flight
        # reservation was released above, so without recording the position the
        # core would forget it until the next authoritative snapshot; a burst
        # of entries could then each be sized against an empty book and breach
        # S_price / S_struct.  The next snapshot replaces this list wholesale.
        if not is_close and in_flight_position is not None:
            self.positions.append(replace(
                in_flight_position,
                notional=max(in_flight_position.notional, filled_notional),
                synthetic_entry=True,
            ))

        heartbeat = self.last_snapshot_ts if self.last_snapshot_ts is not None else timestamp
        # Fail-safe asymmetry: entering/restarting Canary must never be backdated
        # to a stale snapshot, or the wall-time unlock gate collapses to seconds.
        # ``timestamp`` is already >= clock_high_water, so a spoofed future value
        # can only make Canary harder to leave.
        enter_ts = max(heartbeat, timestamp)
        if expected_price is not None and actual_price is not None and side is not None:
            adverse = actual_price > expected_price if side == "long" else actual_price < expected_price
            slip = abs(actual_price - expected_price) / expected_price if adverse else 0.0
            v = self.get_vol_state(asset) if asset else None
            ref_vol = (
                max(v.sigma_fast, v.sigma_slow, self.cfg.vol_floor)
                if v is not None
                else self.cfg.vol_floor
            )
            if slip > self.cfg.max_slippage_vol_mult * ref_vol:
                self._enter_canary(s, enter_ts, restart=True)
                return

        if counts_for_canary:
            if s.in_canary:
                if raw_return >= 0.0:
                    growth_base = 1.0 + s.canary_cum_ret
                    remaining = sys.float_info.max - s.canary_cum_ret
                    if raw_return > remaining / growth_base:
                        s.canary_cum_ret = sys.float_info.max
                    else:
                        s.canary_cum_ret += growth_base * raw_return
                        if not math.isfinite(s.canary_cum_ret):
                            s.canary_cum_ret = sys.float_info.max
                else:
                    s.canary_cum_ret = (1.0 + s.canary_cum_ret) * (1.0 + raw_return) - 1.0
                s.canary_trades += 1
                if s.canary_cum_ret < 0:
                    s.canary_cum_ret = 0.0
                    s.canary_trades = 0
                elif (
                    s.equity > 0.0
                    and s.canary_cum_ret >= self.cfg.canary_unlock_ret
                    and s.canary_trades >= self.cfg.canary_unlock_trades
                    and self.last_snapshot_ts is not None
                    and (self.last_snapshot_ts - s.canary_entered_at)
                    >= self.cfg.canary_unlock_sec
                ):
                    s.floor = max(
                        s.recovery_floor_anchor,
                        max(self.cfg.initial_floor_ratio, self.cfg.canary_floor_ratio) * s.equity,
                    )
                    s.ema_equity = s.equity
                    s.in_canary = False
                    s.canary_cum_ret = 0.0
                    s.canary_trades = 0
            else:
                s.ema_equity = max(0.0, 0.97 * s.ema_equity + 0.03 * s.equity)
                s.floor = max(s.floor, self.cfg.initial_floor_ratio * s.ema_equity)

        self._check_floor_breach(s, enter_ts)

    def on_cancel(self, order_id: str) -> None:
        _require_text(order_id, "order_id")
        self.in_flight.pop(order_id, None)

    def start_canary(self, strategy_id: str, timestamp: float) -> None:
        """Explicitly place a registered sleeve into Canary probation.

        This is an operator/research transition, not a clock authority.  It
        never advances ``clock_high_water``; a later confirmed snapshot remains
        the only source that renews the telemetry lease.
        """
        _require_text(strategy_id, "strategy_id")
        sleeve = self.sleeves.get(strategy_id)
        if sleeve is None:
            raise ValueError(f"Unknown sleeve: {strategy_id}")
        entered_at = _require_finite(timestamp, "timestamp")
        if self.last_snapshot_ts is not None:
            entered_at = max(entered_at, self.last_snapshot_ts)
        self._enter_canary(sleeve, entered_at, restart=True)

    def _enter_canary(
        self, sleeve: SleeveState, timestamp: float, *, restart: bool = False
    ) -> None:
        if restart or not sleeve.in_canary:
            sleeve.in_canary = True
            sleeve.canary_cum_ret = 0.0
            sleeve.canary_trades = 0
            sleeve.canary_entered_at = timestamp

    def _check_floor_breach(self, sleeve: SleeveState, timestamp: float) -> None:
        eff_eq = sleeve.equity + min(0.0, sleeve.unrealized_pnl)
        if (eff_eq - sleeve.floor) <= self._floor_breach_buffer(sleeve.equity):
            self._enter_canary(sleeve, timestamp)

    def _floor_breach_buffer(self, equity: float) -> float:
        """Scale-safe breach buffer that cannot trap a high-floor sleeve at birth."""
        equity = max(0.0, equity)
        return min(
            0.02 * equity,
            0.25 * (1.0 - max(self.cfg.initial_floor_ratio, self.cfg.canary_floor_ratio)) * equity,
        )

    def _dollar_vol_buckets(self, positions: List[Position]) -> Tuple[float, float]:
        long_vol = 0.0
        short_vol = 0.0
        for position in positions:
            sigma = self.sigma_eff(position.asset, position.horizon_days)
            contribution = position.notional * sigma
            if not math.isfinite(sigma) or sigma <= 0.0 or not math.isfinite(contribution) or contribution <= 0.0:
                raise ValueError("non-finite or underflowed dollar volatility")
            if position.side == "long":
                long_vol += contribution
            else:
                short_vol += contribution
            if not math.isfinite(long_vol) or not math.isfinite(short_vol):
                raise ValueError("non-finite dollar volatility bucket")
        return long_vol, short_vol

    def _portfolio_dollar_vol(self, positions: List[Position]) -> float:
        long_vol, short_vol = self._dollar_vol_buckets(positions)
        total = max(long_vol, short_vol) + self.cfg.hedge_alpha * min(long_vol, short_vol)
        if not math.isfinite(total):
            raise ValueError("non-finite portfolio dollar volatility")
        return total

    def _fault_keys(self, asset: str, venue: str, collateral: str, risk_roots: Tuple[str, ...]) -> Tuple[str, ...]:
        canonical_asset = _canonical_asset(asset)
        keys = {
            f"asset:{canonical_asset}",
            f"root:{canonical_asset}",
            f"venue:{_canonical_venue(venue)}",
            f"coll:{_canonical_collateral(collateral)}",
        }
        for root in risk_roots:
            keys.add(_canonical_root(root))
        return tuple(sorted(keys))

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
        if not math.isfinite(max_dollar_vol) or max_dollar_vol <= 0.0 or not math.isfinite(sig) or sig <= 0.0:
            raise ValueError("non-finite or underflowed price risk")
        long_vol, short_vol = self._dollar_vol_buckets(sleeve_positions)
        own, opposite = (long_vol, short_vol) if intent.side == "long" else (short_vol, long_vol)
        alpha = self.cfg.hedge_alpha
        base = max(own, opposite) + alpha * min(own, opposite)
        if not math.isfinite(base):
            raise ValueError("non-finite portfolio dollar volatility")
        if base >= max_dollar_vol:
            return 0.0
        # Adding to the smaller side keeps the portfolio in the hedged
        # regime until the two sides meet.  Past that point the added leg
        # becomes the larger side and the marginal cost changes from
        # alpha*sig to sig.  Solve both linear regimes and take the one the
        # cushion actually reaches.
        regime_boundary = (1.0 + alpha) * opposite
        if not math.isfinite(regime_boundary):
            raise ValueError("non-finite hedged regime boundary")
        if own <= opposite and max_dollar_vol < regime_boundary:
            denominator = alpha * sig
            if not math.isfinite(denominator) or denominator <= 0.0:
                raise ValueError("non-finite or underflowed hedge volatility")
            capacity = (max_dollar_vol - opposite - alpha * own) / denominator
        else:
            capacity = (max_dollar_vol - own - alpha * opposite) / sig if sig > 0.0 else 0.0
        if not math.isfinite(capacity):
            raise ValueError("non-finite price capacity")
        return max(0.0, min(intent.desired_notional, capacity))

    def _reduce_only_capacity(self, intent: TradeIntent) -> Tuple[float, Optional[str]]:
        """Return recorded reduction capacity and a rejection reason, if any."""
        matches = [
            position for position in self.positions
            if position.strategy_id == intent.strategy_id
            and _canonical_asset(position.asset) == _canonical_asset(intent.asset)
            and position.venue == intent.venue
            and position.collateral == intent.collateral
            and position.side != intent.side
        ]
        if not matches:
            return 0.0, "REDUCE_ONLY_NO_MATCHING_POSITION"
        capacity = math.fsum(position.notional for position in matches)
        if not math.isfinite(capacity) or capacity <= 0.0:
            return 0.0, "REDUCE_ONLY_NO_MATCHING_POSITION"
        if intent.desired_notional > capacity and not math.isclose(
            intent.desired_notional, capacity, rel_tol=0.0,
            abs_tol=max(1e-9, 4 * math.ulp(capacity)),
        ):
            return capacity, "REDUCE_ONLY_EXCEEDS_POSITION"
        return capacity, None

    def evaluate(self, intent: TradeIntent, now: float) -> Decision:
        """Ex-Ante survival gate: matching reductions bypass ordinary risk gates."""
        try:
            self.validate_intent(intent)
        except ValueError:
            return Decision("REJECT", 0.0, 0.0, 0.0, "INVALID_INTENT_INPUT")

        # Rule 0: Never block a matching reduction because of ordinary risk gates,
        # but do not approve a reduction for a nonexistent or incompatible position.
        if intent.reduce_only:
            _, reduction_error = self._reduce_only_capacity(intent)
            if reduction_error is not None:
                return Decision("REJECT", 0.0, float("inf"), 0.0, reduction_error)
            # Preserve sub-cent dust so adapters can still close tiny residuals;
            # never round a positive exit up above the requested notional.
            approved = round(intent.desired_notional, 2)
            if approved <= 0.0 or approved > intent.desired_notional:
                approved = intent.desired_notional
            return Decision("ALLOW", approved, float("inf"), 0.0, "REDUCE_ONLY_MATCHED_POSITION")

        try:
            now = _require_finite(now, "now")
        except ValueError:
            return Decision("REJECT", 0.0, 0.0, 0.0, "INVALID_CLOCK")

        if self.clock_high_water is not None and now < self.clock_high_water:
            return Decision("REJECT", 0.0, 0.0, 0.0, "CLOCK_SKEW_DETECTED")

        if self.last_snapshot_ts is None or (now - self.last_snapshot_ts) > self.cfg.lease_ttl_sec:
            return Decision("REJECT", 0.0, 0.0, 0.0, "STALE_TELEMETRY_LEASE_EXPIRED")

        if self.fault_halted:
            return Decision(
                "REJECT", 0.0, 0.0, 0.0, "FAULT_HALT_OPERATOR_RESET_REQUIRED"
            )

        if self.recon_mismatch:
            return Decision("REJECT", 0.0, 0.0, 0.0, "RECONCILIATION_MISMATCH_HALT")

        if len(self.in_flight) >= self.cfg.max_in_flight_reservations:
            return Decision("REJECT", 0.0, 0.0, 0.0, "IN_FLIGHT_RESERVATION_LIMIT")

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
        if cushion <= self._floor_breach_buffer(s.equity):
            self._check_floor_breach(s, self.last_snapshot_ts)

        try:
            cap_price = self._available_price_notional(intent, sleeve_active, cushion)
        except ValueError:
            return Decision("REJECT", 0.0, 0.0, 0.0, "NON_FINITE_PRICE_RISK")

        if s.in_canary:
            if cap_price <= 1e-6:
                return Decision(
                    "REJECT", 0.0, 0.0,
                    self._max_struct_ratio(active, self.total_equity),
                    "PRICE_SURVIVAL_EXHAUSTED",
                )
            used_canary = sum(p.notional for p in sleeve_active)
            remaining_canary = max(
                0.0,
                max(0.0, eff_eq)
                * self.cfg.canary_ratio
                / self.market_stress_mult
                - used_canary,
            )
            approved = min(intent.desired_notional, remaining_canary, cap_struct, cap_price)
            if approved <= 1e-6:
                return Decision(
                    "REJECT", 0.0, 0.0,
                    self._max_struct_ratio(active, self.total_equity),
                    "CANARY_PROBATION_EXHAUSTED",
                )
            action = "CANARY"
            reason = "SLEEVE_IN_CANARY_PROBATION"
        else:
            approved = min(intent.desired_notional, cap_price, cap_struct)
            if approved <= 1e-6:
                return Decision("REJECT", 0.0, 0.0, self._max_struct_ratio(active, self.total_equity), "PRICE_SURVIVAL_EXHAUSTED")
            if approved < intent.desired_notional - 1e-6:
                action = "RESIZE"
                reason = "CAPPED_BY_S_STRUCT" if cap_struct < cap_price else "CAPPED_BY_S_PRICE"
            else:
                action = "ALLOW"
                reason = "WITHIN_SURVIVAL_ENVELOPE"

        # Floor to cents so display rounding can never increase approved risk.
        cents = approved * 100.0
        if not math.isfinite(cents):
            return Decision("REJECT", 0.0, 0.0, 0.0, "NOTIONAL_ROUNDING_OVERFLOW")
        rounded_cents = math.floor(cents)
        approved_rounded = rounded_cents / 100.0
        if approved_rounded > approved:
            approved_rounded = (rounded_cents - 1) / 100.0
        if approved_rounded > approved:
            return Decision("REJECT", 0.0, 0.0, 0.0, "NOTIONAL_ROUNDING_OVERFLOW")
        if approved_rounded <= 0.0:
            return Decision(
                "REJECT",
                0.0,
                0.0,
                self._max_struct_ratio(active, self.total_equity),
                "BELOW_MINIMUM_NOTIONAL",
            )

        oid = uuid.uuid4().hex
        new_pos = Position(
            intent.strategy_id, _canonical_asset(intent.asset), intent.venue,
            intent.collateral, intent.side, approved_rounded, intent.horizon_days,
            intent.risk_roots
        )
        post_all = active + [new_pos]
        post_sleeve = sleeve_active + [new_pos]
        try:
            dv = self._portfolio_dollar_vol(post_sleeve)
            s_price = cushion / dv
            if not math.isfinite(s_price):
                raise ValueError("non-finite price survival")
        except (ValueError, ZeroDivisionError):
            return Decision("REJECT", 0.0, 0.0, 0.0, "NON_FINITE_PRICE_RISK")
        if s_price < self.cfg.min_s_price:
            return Decision("REJECT", 0.0, 0.0, 0.0, "PRICE_SURVIVAL_ROUNDING")
        s_struct = self._max_struct_ratio(post_all, self.total_equity)
        if not math.isfinite(s_struct) or s_struct > self.cfg.max_s_struct:
            return Decision("REJECT", 0.0, 0.0, s_struct, "STRUCTURAL_LIMIT_EXCEEDED")
        self.in_flight[oid] = new_pos

        return Decision(
            action, approved_rounded, round(s_price, 2), round(s_struct, 4), reason, oid
        )

    def dump_state(self) -> str:
        """Serialize core state to JSON (anti-amnesia across restarts; forces fresh snapshot on load)."""
        payload: Dict[str, Any] = {
            "schema_version": 10,
            "cfg": asdict(self.cfg),
            "sleeves": {k: asdict(v) for k, v in self.sleeves.items()},
            "vols": {k: asdict(v) for k, v in self.vols.items()},
            "positions": [asdict(position) for position in self.positions],
            "in_flight": {k: asdict(v) for k, v in self.in_flight.items()},
            "market_stress_mult": self.market_stress_mult,
            "confirmed_total_equity": self.confirmed_total_equity,
            "pending_cfg": asdict(self.pending_cfg) if self.pending_cfg else None,
            "pending_cfg_activates_at": self.pending_cfg_activates_at,
            "clock_high_water": self.clock_high_water,
            "recon_mismatch": self.recon_mismatch,
            "fault_halted": self.fault_halted,
            "fault_reason": self.fault_reason,
            "unverified_legacy_equity": self.unverified_legacy_equity,
            "cashflow_streams": self.cashflow_streams,
            "close_streams": self.close_streams,
            "unverified_close_history": self.unverified_close_history,
            "capital_flow_streams": self.capital_flow_streams,
            "unverified_capital_history": self.unverified_capital_history,
        }
        return json.dumps(payload, allow_nan=False)

    @classmethod
    def load_state(cls, raw_json: str) -> "RiskCore":
        """Restore state safely: last_snapshot_ts stays None (Fail-Closed until live snapshot arrives)."""
        try:
            data = json.loads(
                raw_json, parse_constant=_reject_json_constant,
                object_pairs_hook=reject_duplicate_keys,
            )
        except json.JSONDecodeError as exc:
            raise ValueError(f"state is not valid JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError("state root must be a JSON object")
        if "schema_version" not in data and (
            "capital_flow_streams" in data or "unverified_capital_history" in data
        ):
            raise ValueError("state schema_version is required for capital history")
        schema_version = data.get("schema_version", 1)
        if (
            isinstance(schema_version, bool)
            or not isinstance(schema_version, int)
            or schema_version not in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10)
        ):
            raise ValueError("state.schema_version must be between 1 and 10")
        if schema_version >= 8:
            _require_state_fields(data, _STATE_V8_FIELDS, "state")
        for key in ("cfg", "sleeves", "vols"):
            if not isinstance(data.get(key), dict):
                raise ValueError(f"state.{key} must be a JSON object")
        recon_mismatch = data.get("recon_mismatch", False)
        if not isinstance(recon_mismatch, bool):
            raise ValueError("state.recon_mismatch must be a boolean")
        fault_halted = data.get("fault_halted", False)
        if not isinstance(fault_halted, bool):
            raise ValueError("state.fault_halted must be a boolean")
        fault_reason = data.get("fault_reason")
        if fault_reason is not None:
            _require_text(fault_reason, "state.fault_reason")
        unverified_legacy_equity = data.get("unverified_legacy_equity", False)
        if not isinstance(unverified_legacy_equity, bool):
            raise ValueError("state.unverified_legacy_equity must be a boolean")
        if unverified_legacy_equity and not fault_halted:
            raise ValueError("unverified legacy equity requires a fault halt")
        unverified_close_history = data.get("unverified_close_history") if schema_version >= 7 else False
        if not isinstance(unverified_close_history, bool):
            raise ValueError("state.unverified_close_history must be a boolean")
        if unverified_close_history and not fault_halted:
            raise ValueError("unverified close history requires a fault halt")
        unverified_capital_history = data.get("unverified_capital_history") if schema_version >= 8 else False
        if not isinstance(unverified_capital_history, bool):
            raise ValueError("state.unverified_capital_history must be a boolean")
        if unverified_capital_history and not fault_halted:
            raise ValueError("unverified capital history requires a fault halt")
        pending_cfg = data.get("pending_cfg")
        if pending_cfg is not None:
            if not isinstance(pending_cfg, dict):
                raise ValueError("state.pending_cfg must be a JSON object or null")
            if schema_version >= 8:
                required = (field.name for field in fields(RiskConfig)
                            if schema_version >= 9 or field.name != "max_in_flight_reservations")
                _require_state_fields(pending_cfg, required, "state.pending_cfg")
            _require_finite(data.get("pending_cfg_activates_at"), "pending_cfg_activates_at")

        try:
            if schema_version >= 8:
                required = (field.name for field in fields(RiskConfig)
                            if schema_version >= 9 or field.name != "max_in_flight_reservations")
                _require_state_fields(data["cfg"], required, "state.cfg")
            core = cls(RiskConfig(**data["cfg"]))
            sleeves: Dict[str, SleeveState] = {}
            for strategy_id, raw_sleeve in data["sleeves"].items():
                _require_text(strategy_id, "state sleeve key")
                if not isinstance(raw_sleeve, dict):
                    raise ValueError("state sleeve entries must be JSON objects")
                if schema_version >= 8:
                    required = (field.name for field in fields(SleeveState)
                                if (schema_version >= 10 or field.name not in
                                    {"recovery_withdrawal", "recovery_floor_removed"})
                                and (schema_version >= 9 or field.name not in
                                    {"recovery_deposit", "recovery_floor_added", "recovery_floor_anchor"}))
                    _require_state_fields(raw_sleeve, required, "state sleeve")
                if schema_version >= 3 and not {
                    "cumulative_realized_pnl", "insolvency_unresolved"
                }.issubset(raw_sleeve):
                    raise ValueError("sleeve is missing financial state")
                sleeve = SleeveState(**raw_sleeve)
                if schema_version < 4 and (
                    sleeve.insolvency_unresolved or sleeve.equity <= 0.0
                ):
                    raise ValueError("legacy sleeve may contain clipped losses")
                for name in (
                    "equity",
                    "ema_equity",
                    "floor",
                    "cumulative_realized_pnl",
                    "unrealized_pnl",
                    "canary_cum_ret",
                    "canary_entered_at",
                    "vault_hwm",
                    "vault_swept_total",
                    "recovery_deposit",
                    "recovery_floor_added",
                    "recovery_floor_anchor",
                    "recovery_withdrawal",
                    "recovery_floor_removed",
                ):
                    _require_finite(getattr(sleeve, name), f"sleeve.{name}")
                if not isinstance(sleeve.canary_trades, int) or isinstance(sleeve.canary_trades, bool):
                    raise ValueError("sleeve.canary_trades must be an integer")
                if sleeve.canary_trades < 0:
                    raise ValueError("sleeve.canary_trades must be non-negative")
                if not isinstance(sleeve.in_canary, bool):
                    raise ValueError("sleeve.in_canary must be a boolean")
                if not isinstance(sleeve.insolvency_unresolved, bool):
                    raise ValueError("sleeve.insolvency_unresolved must be a boolean")
                if sleeve.insolvency_unresolved and not fault_halted:
                    raise ValueError("unresolved insolvency requires a fault halt")
                marked_equity = _require_finite(
                    sleeve.equity + sleeve.unrealized_pnl, "sleeve marked equity"
                )
                if marked_equity < 0.0 and not sleeve.insolvency_unresolved:
                    raise ValueError("negative marked sleeve equity requires unresolved insolvency")
                if sleeve.ema_equity < 0.0 or sleeve.floor < 0.0:
                    raise ValueError("sleeve EMA and floor must be non-negative")
                if sleeve.vault_hwm < 0.0 or sleeve.vault_swept_total < 0.0:
                    raise ValueError("sleeve vault values must be non-negative")
                if (sleeve.recovery_deposit < 0.0 or sleeve.recovery_floor_added < 0.0
                        or sleeve.recovery_floor_anchor < 0.0 or sleeve.recovery_withdrawal < 0.0
                        or sleeve.recovery_floor_removed < 0.0):
                    raise ValueError("sleeve recovery values must be non-negative")
                if sleeve.recovery_deposit == 0.0 and (
                    sleeve.recovery_floor_added != 0.0 or sleeve.recovery_floor_anchor != 0.0
                ):
                    raise ValueError("sleeve recovery floor requires a deposit")
                if (sleeve.recovery_floor_added > sleeve.recovery_deposit
                        or sleeve.recovery_floor_anchor > sleeve.floor):
                    raise ValueError("sleeve recovery accounting is inconsistent")
                if ((sleeve.recovery_withdrawal == 0.0 and sleeve.recovery_floor_removed != 0.0)
                        or (sleeve.recovery_withdrawal > 0.0 and sleeve.recovery_deposit > 0.0)):
                    raise ValueError("sleeve recovery withdrawal accounting is inconsistent")
                sleeves[strategy_id] = sleeve
            vols: Dict[str, VolState] = {}
            for asset, raw_vol in data["vols"].items():
                canonical_asset = _canonical_asset(asset)
                if not isinstance(raw_vol, dict):
                    raise ValueError("state volatility entries must be JSON objects")
                if schema_version >= 8:
                    _require_state_dataclass(raw_vol, VolState, "state volatility")
                vol = VolState(**raw_vol)
                _require_finite(vol.sigma_fast, "vol.sigma_fast")
                _require_finite(vol.sigma_slow, "vol.sigma_slow")
                if vol.sigma_fast < 0.0 or vol.sigma_slow < 0.0:
                    raise ValueError("volatility values must be non-negative")
                existing = vols.get(canonical_asset)
                if existing is None:
                    vols[canonical_asset] = vol
                else:
                    existing.sigma_fast = max(existing.sigma_fast, vol.sigma_fast)
                    existing.sigma_slow = max(existing.sigma_slow, vol.sigma_slow)
            core.sleeves = sleeves
            core.vols = vols
            raw_streams = data.get("cashflow_streams") if schema_version >= 6 else {}
            if not isinstance(raw_streams, dict) or len(raw_streams) > 128:
                raise ValueError("state.cashflow_streams must be an object with at most 128 producers")
            for raw_producer, raw_stream in raw_streams.items():
                producer = _require_cashflow_producer(raw_producer)
                if not isinstance(raw_stream, dict) or set(raw_stream) != {
                    "sequence", "strategy_id", "realized_pnl"
                }:
                    raise ValueError("state cashflow stream has an invalid structure")
                sequence = _require_cashflow_sequence(raw_stream["sequence"])
                strategy_id = _require_text(raw_stream["strategy_id"], "cashflow strategy_id")
                if strategy_id not in sleeves:
                    raise ValueError("state cashflow stream references an unknown sleeve")
                realized_pnl = _require_finite(raw_stream["realized_pnl"], "cashflow realized_pnl")
                core.cashflow_streams[producer] = {
                    "sequence": sequence, "strategy_id": strategy_id,
                    "realized_pnl": realized_pnl,
                }
            raw_capital_streams = data.get("capital_flow_streams") if schema_version >= 8 else {}
            if not isinstance(raw_capital_streams, dict) or len(raw_capital_streams) > 128:
                raise ValueError("state.capital_flow_streams must be an object with at most 128 producers")
            for raw_producer, raw_stream in raw_capital_streams.items():
                producer = _require_cashflow_producer(raw_producer)
                if not isinstance(raw_stream, dict) or set(raw_stream) != {
                    "sequence", "strategy_id", "delta_amount", "is_vault_sweep"
                }:
                    raise ValueError("state capital flow stream has an invalid structure")
                sequence = _require_cashflow_sequence(raw_stream["sequence"])
                strategy_id = _require_text(raw_stream["strategy_id"], "capital flow strategy_id")
                if strategy_id not in sleeves:
                    raise ValueError("state capital flow stream references an unknown sleeve")
                delta_amount = _require_finite(raw_stream["delta_amount"], "capital flow delta_amount")
                if not isinstance(raw_stream["is_vault_sweep"], bool):
                    raise ValueError("state capital flow is_vault_sweep must be a boolean")
                core.capital_flow_streams[producer] = {
                    "sequence": sequence, "strategy_id": strategy_id,
                    "delta_amount": delta_amount, "is_vault_sweep": raw_stream["is_vault_sweep"],
                }
            raw_close_streams = data.get("close_streams") if schema_version >= 7 else {}
            if not isinstance(raw_close_streams, dict) or len(raw_close_streams) > 128:
                raise ValueError("state.close_streams must be an object with at most 128 producers")
            for raw_producer, raw_stream in raw_close_streams.items():
                producer = _require_cashflow_producer(raw_producer)
                if not isinstance(raw_stream, dict) or set(raw_stream) != {"sequence", "execution_id", "digest"}:
                    raise ValueError("state close stream has an invalid structure")
                sequence = raw_stream["sequence"]
                if isinstance(sequence, bool) or not isinstance(sequence, int) or not 0 <= sequence <= 2**63 - 1:
                    raise ValueError("state close sequence is invalid")
                execution_id, digest = raw_stream["execution_id"], raw_stream["digest"]
                if sequence == 0:
                    if execution_id is not None or digest is not None:
                        raise ValueError("empty close stream has an execution")
                else:
                    _require_cashflow_producer(execution_id)
                    if not isinstance(digest, str) or len(digest) != 64 or any(
                        character not in "0123456789abcdef" for character in digest
                    ):
                        raise ValueError("state close digest is invalid")
                core.close_streams[producer] = dict(raw_stream)
            raw_positions = data.get("positions") if schema_version >= 5 else []
            if not isinstance(raw_positions, list):
                raise ValueError("state.positions must be a list")
            positions = []
            for raw_position in raw_positions:
                if not isinstance(raw_position, dict):
                    raise ValueError("state positions must be JSON objects")
                if schema_version >= 8:
                    required = (field.name for field in fields(Position)
                                if schema_version >= 9 or field.name != "synthetic_entry")
                    _require_state_fields(raw_position, required, "state position")
                position_data = dict(raw_position)
                roots = position_data.get("risk_roots", ())
                if not isinstance(roots, (list, tuple)):
                    raise ValueError("state position risk_roots must be a list")
                position_data["risk_roots"] = tuple(roots)
                position = Position(**position_data)
                core._validate_position(position)
                positions.append(position)
            for strategy_id, sleeve in sleeves.items():
                sleeve_positions = [
                    position for position in positions if position.strategy_id == strategy_id
                ]
                if schema_version >= 5 and not sleeve_positions and sleeve.unrealized_pnl != 0.0:
                    raise ValueError("state unrealized mark without a position")
                identified = [
                    position for position in sleeve_positions if position.position_id is not None
                ]
                position_ids = [position.position_id for position in identified]
                if len(position_ids) != len(set(position_ids)):
                    raise ValueError("state position IDs must be unique within a sleeve")
                if identified and len(identified) == len(sleeve_positions):
                    try:
                        leg_total = _require_finite(
                            math.fsum(position.unrealized_pnl for position in identified),
                            "state sum of position marks",
                        )
                    except OverflowError as exc:
                        raise ValueError("state sum of position marks must be finite") from exc
                    if not math.isclose(
                        leg_total, sleeve.unrealized_pnl, rel_tol=0.0, abs_tol=1e-8
                    ):
                        raise ValueError("state position marks do not sum to the sleeve mark")
            core.positions = positions
            raw_in_flight = data.get("in_flight", {})
            if not isinstance(raw_in_flight, dict):
                raise ValueError("state.in_flight must be a JSON object")
            in_flight: Dict[str, Position] = {}
            for order_id, raw_position in raw_in_flight.items():
                _require_text(order_id, "state in_flight key")
                if not isinstance(raw_position, dict):
                    raise ValueError("state in_flight entries must be JSON objects")
                if schema_version >= 8:
                    required = (field.name for field in fields(Position)
                                if schema_version >= 9 or field.name != "synthetic_entry")
                    _require_state_fields(raw_position, required, "state in_flight")
                position_data = dict(raw_position)
                roots = position_data.get("risk_roots", ())
                if not isinstance(roots, (list, tuple)):
                    raise ValueError("state in_flight risk_roots must be a list")
                position_data["risk_roots"] = tuple(roots)
                position = Position(**position_data)
                core._validate_position(position)
                if position.synthetic_entry:
                    raise ValueError("state in_flight positions cannot be synthetic")
                if position.notional <= 0.0:
                    raise ValueError("state in_flight notional must be positive")
                in_flight[order_id] = position
            core.in_flight = in_flight
            market_stress_mult = (
                data.get("market_stress_mult") if schema_version >= 8
                else data.get("market_stress_mult", 1.0)
            )
            market_stress_mult = _require_finite(
                market_stress_mult, "state.market_stress_mult"
            )
            if market_stress_mult < 1.0:
                raise ValueError("state.market_stress_mult must be >= 1.0")
            core.market_stress_mult = market_stress_mult
            confirmed_total_equity = data.get("confirmed_total_equity")
            if confirmed_total_equity is not None:
                confirmed_total_equity = _require_finite(
                    confirmed_total_equity, "state.confirmed_total_equity"
                )
            core.confirmed_total_equity = confirmed_total_equity
            core.recon_mismatch = recon_mismatch
            core.fault_halted = fault_halted
            core.fault_reason = fault_reason
            core.unverified_legacy_equity = unverified_legacy_equity
            core.unverified_close_history = unverified_close_history
            core.unverified_capital_history = unverified_capital_history
            if schema_version < 4 and sleeves:
                core.unverified_legacy_equity = True
                core.mark_fault("UNVERIFIED_LEGACY_EQUITY")
            if schema_version < 7 and sleeves:
                core.unverified_close_history = True
                core.mark_fault("UNVERIFIED_LEGACY_CLOSE_HISTORY")
            if schema_version < 8 and sleeves:
                core.unverified_capital_history = True
                core.mark_fault("UNVERIFIED_LEGACY_CAPITAL_HISTORY")
            clock_high_water = data.get("clock_high_water")
            if clock_high_water is not None:
                core.clock_high_water = _require_finite(clock_high_water, "clock_high_water")
            core._sync_total_equity()
            if pending_cfg is not None:
                core.pending_cfg = RiskConfig(**pending_cfg)
                core.pending_cfg_activates_at = _require_finite(
                    data["pending_cfg_activates_at"], "pending_cfg_activates_at"
                )
        except (TypeError, KeyError, AttributeError) as exc:
            raise ValueError(f"state has an invalid structure: {exc}") from exc
        return core
