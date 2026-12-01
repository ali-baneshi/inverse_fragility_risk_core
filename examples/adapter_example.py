"""Example adapter for an explicitly normalized exchange interface."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

from inverse_fragility.risk_core import Decision, Position, RiskConfig, RiskCore, TradeIntent, _canonical_asset
from inverse_fragility.sidecar import LocalMonotonicClock


class RiskRejectedError(RuntimeError):
    def __init__(self, decision: Decision) -> None:
        super().__init__(f"RiskCore blocked order: {decision.reason}")
        self.decision = decision


class ExchangeOrderRejectedError(RuntimeError):
    """The exchange definitively rejected an order without executing it."""


def _finite_number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    try:
        number = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} must be a finite number") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    return number


def _risk_roots(value: Any) -> tuple:
    if not isinstance(value, (list, tuple)):
        raise ValueError("risk_roots must be a list or tuple")
    return tuple(value)


class GuardedExchange:
    """
    Illustrative wrapper, not a generic CCXT adapter or production integration.

    Every position must contain a numeric unrealized_pnl. A normalized complete
    fill must identify asset and side and provide status="filled", filled_qty,
    fill_price, realized_pnl and raw_return. PnL must include relevant fees.
    Unknown, incomplete or partial outcomes halt with the reservation retained.
    Only a definitively unexecuted rejection may raise ExchangeOrderRejectedError.
    Closing orders require a registered producer and an independently durable
    mapping from the venue execution ID to its contiguous producer sequence.
    """

    def __init__(
        self,
        exchange: Any,
        risk_core: RiskCore,
        strategy_id: str,
        venue: str,
        collateral: str = "USDT",
        close_producer: Optional[str] = None,
        close_sequence_for_execution: Optional[Callable[[str], int]] = None,
    ) -> None:
        self.exchange = exchange
        self.core = risk_core
        self.strategy_id = strategy_id
        self.venue = venue
        self.collateral = collateral
        self.close_producer = close_producer
        self.close_sequence_for_execution = close_sequence_for_execution
        self.clock = LocalMonotonicClock()

    def sync_snapshot(self, asset_daily_returns: Optional[Dict[str, float]] = None, now: Optional[float] = None) -> None:
        ts = now if now is not None else self.clock()
        try:
            raw_equity = self.exchange.fetch_total_equity()
            raw_positions = self.exchange.fetch_positions()
        except (OSError, TimeoutError, ConnectionError):
            self.core.recon_mismatch = True
            raise
        try:
            equity = _finite_number(raw_equity, "total_equity")
            if not isinstance(raw_positions, (list, tuple)):
                raise ValueError("positions must be a complete list or tuple")
            positions = []
            marks: Dict[str, List[float]] = {self.strategy_id: []}
            for raw_position in raw_positions:
                if not isinstance(raw_position, dict):
                    raise ValueError("position must be a mapping")
                sid = raw_position.get("strategy_id", self.strategy_id)
                mark = _finite_number(raw_position["unrealized_pnl"], "unrealized_pnl")
                position_id = raw_position.get("position_id")
                positions.append(Position(
                    strategy_id=sid,
                    asset=raw_position["asset"],
                    venue=self.venue,
                    collateral=self.collateral,
                    side=raw_position["side"],
                    notional=_finite_number(raw_position["notional"], "notional"),
                    horizon_days=_finite_number(raw_position.get("horizon_days", 1.0), "horizon_days"),
                    risk_roots=_risk_roots(raw_position.get("risk_roots", ())),
                    position_id=position_id,
                    unrealized_pnl=mark if position_id is not None else None,
                ))
                marks.setdefault(sid, []).append(mark)
            upnl_by_strategy = {sid: math.fsum(values) for sid, values in marks.items()}
            self.core.on_snapshot(
                timestamp=ts,
                confirmed_total_equity=equity,
                positions=positions,
                asset_daily_returns=asset_daily_returns,
                sleeve_unrealized_pnl=upnl_by_strategy,
            )
        except Exception as exc:
            self.core.mark_fault(f"SNAPSHOT_RECONCILIATION_FAILED_{type(exc).__name__}")
            raise

    def create_order(
        self,
        asset: str,
        side: str,
        desired_notional: float,
        expected_price: float,
        horizon_days: float = 1.0,
        reduce_only: bool = False,
        is_final_close: Optional[bool] = None,
        risk_roots: tuple = (),
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        ts = now if now is not None else self.clock()
        if is_final_close is None:
            is_final_close = reduce_only
        if not isinstance(is_final_close, bool):
            raise ValueError("is_final_close must be a boolean")
        if is_final_close and not reduce_only:
            raise ValueError("is_final_close requires reduce_only")
        if reduce_only and (
            self.close_producer not in self.core.close_streams
            or not callable(self.close_sequence_for_execution)
            or self.core.unverified_close_history
        ):
            raise ValueError("closing requires a registered producer and durable execution identity mapping")
        expected_price = _finite_number(expected_price, "expected_price")
        if expected_price <= 0.0:
            raise ValueError("expected_price must be finite and positive")
        roots = _risk_roots(risk_roots)
        intent = TradeIntent(
            strategy_id=self.strategy_id,
            asset=asset,
            venue=self.venue,
            collateral=self.collateral,
            side=side,
            desired_notional=desired_notional,
            horizon_days=horizon_days,
            reduce_only=reduce_only,
            risk_roots=roots,
        )
        decision = self.core.evaluate(intent, now=ts)
        if decision.action == "REJECT":
            raise RiskRejectedError(decision)

        qty = decision.approved_notional / expected_price
        if not math.isfinite(qty) or qty <= 0.0:
            if decision.order_id:
                self.core.on_cancel(decision.order_id)
            raise ValueError("calculated quantity must be finite and positive")
        try:
            fill = self.exchange.create_order(
                asset=asset, side=side, qty=qty, expected_price=expected_price, reduce_only=reduce_only
            )
        except ExchangeOrderRejectedError:
            if decision.order_id:
                self.core.on_cancel(decision.order_id)
            raise
        except Exception as exc:
            self.core.mark_fault(
                f"AMBIGUOUS_TRANSPORT_{type(exc).__name__}:{asset}:{side}"
            )
            raise

        try:
            if not isinstance(fill, dict):
                raise ValueError("fill must be a mapping")
            if (fill["status"] != "filled" or _canonical_asset(fill["asset"]) != _canonical_asset(asset)
                    or fill["side"] != side):
                raise ValueError("fill status or identity does not match the submitted order")
            filled_qty = _finite_number(fill["filled_qty"], "filled_qty")
            if filled_qty <= 0.0 or not math.isclose(filled_qty, qty, rel_tol=1e-12, abs_tol=0.0):
                raise ValueError("order must be completely filled at the submitted quantity")
            fill_price = _finite_number(fill["fill_price"], "fill_price")
            if fill_price <= 0.0:
                raise ValueError("fill_price must be positive")
            realized_pnl = _finite_number(fill["realized_pnl"], "realized_pnl")
            raw_return = _finite_number(fill["raw_return"], "raw_return")
            # Post-fill timestamp must never lag a concurrent snapshot that
            # advanced the core clock while the exchange call was in flight.
            # Re-read the wall clock only when the caller did not pin ``now``
            # (synthetic-time callers own the clock), and always respect the
            # core's accepted high-water mark.
            post_fill_ts = ts
            if now is None:
                post_fill_ts = max(post_fill_ts, self.clock())
            if self.core.clock_high_water is not None:
                post_fill_ts = max(post_fill_ts, self.core.clock_high_water)
            execution_id = fill.get("execution_id") if reduce_only else None
            if reduce_only and (
                not isinstance(execution_id, str) or not execution_id or len(execution_id) > 128
                or any(character not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.:-"
                       for character in execution_id)
            ):
                raise ValueError("close fill requires a valid immutable execution_id")
            close_sequence = self.close_sequence_for_execution(execution_id) if reduce_only else None
            booked = self.core.on_fill(
                order_id=decision.order_id,
                strategy_id=self.strategy_id,
                realized_pnl=realized_pnl,
                raw_return=raw_return,
                timestamp=post_fill_ts,
                expected_price=expected_price,
                actual_price=fill_price,
                asset=asset,
                side=side,
                is_close=reduce_only,
                counts_for_canary=is_final_close,
                released_unrealized_pnl=(
                    fill.get("released_unrealized_pnl") if reduce_only else None
                ),
                trade_realized_pnl=fill.get("trade_realized_pnl"),
                filled_notional=filled_qty * fill_price if not reduce_only else None,
                close_producer=self.close_producer if reduce_only else None,
                close_sequence=close_sequence,
                execution_id=execution_id,
            )
            if booked is False:
                raise ValueError("dispatched close matched a previously booked execution")
        except Exception as exc:
            # The exchange already filled but the core could not record it.
            # Never leak a silent in-flight reservation: halt and surface it.
            self.core.mark_fault(
                f"POST_FILL_RECONCILIATION_FAILED_{type(exc).__name__}:{asset}:{side}"
            )
            raise RuntimeError(
                "exchange fill is incomplete, ambiguous, or rejected by RiskCore; "
                "operator reconciliation required"
            ) from exc
        return {"decision": decision, "fill": fill}


# --- Self-contained Mock CCXT-style Exchange for Verification ---

@dataclass
class _MockExchange:
    equity: float = 10000.0
    fail_next: bool = False
    slippage_pct: float = 0.001
    open_positions: List[Dict[str, Any]] = None
    execution_sequence: int = 0

    def __post_init__(self) -> None:
        if self.open_positions is None:
            self.open_positions = []

    def fetch_total_equity(self) -> float:
        return self.equity

    def fetch_positions(self) -> List[Dict[str, Any]]:
        return list(self.open_positions)

    def create_order(self, asset: str, side: str, qty: float, expected_price: float, reduce_only: bool) -> Dict[str, Any]:
        if self.fail_next:
            self.fail_next = False
            raise ConnectionError("Exchange 503 Service Unavailable")
        if side == "long":
            fill_price = expected_price * (1.0 + self.slippage_pct)
        else:
            fill_price = expected_price * (1.0 - self.slippage_pct)
        self.execution_sequence += 1
        return {"asset": asset, "side": side, "status": "filled", "filled_qty": qty,
                "execution_id": f"mock-{self.execution_sequence}",
                "fill_price": fill_price, "realized_pnl": 0.0, "raw_return": 0.0}


def _demo() -> None:
    def fresh(equity: float = 10000.0):
        core = RiskCore(RiskConfig(min_s_price=10.0, max_s_struct=0.30, vol_floor=0.04))
        core.register_sleeve("trend_A", equity)
        core.register_close_producer("mock-exchange", "demo execution IDs")
        raw = _MockExchange(equity=equity)
        execution_sequences: Dict[str, int] = {}

        def sequence_for_execution(execution_id: str) -> int:
            if execution_id not in execution_sequences:
                execution_sequences[execution_id] = len(execution_sequences) + 1
            return execution_sequences[execution_id]

        safe = GuardedExchange(
            raw, core, strategy_id="trend_A", venue="binance", collateral="USDT",
            close_producer="mock-exchange", close_sequence_for_execution=sequence_for_execution,
        )
        safe.sync_snapshot({"BTC": 0.04}, now=5000.0)
        return core, raw, safe

    # 1. Oversized order gets auto-resized before reaching the exchange!
    core, raw_ex, safe_ex = fresh()
    res1 = safe_ex.create_order("BTC", "long", desired_notional=8000.0, expected_price=100000.0, now=5001.0)
    if not (res1["decision"].action == "RESIZE" and res1["decision"].approved_notional == 3000.0):
        raise AssertionError()
    if not (math.isclose(core.positions[0].notional, 3003.0)):
        raise AssertionError("filled entry must be tracked immediately")
    print(f"[1] Oversized BTC order  -> auto-resized to ${res1['decision'].approved_notional:.2f} before exchange call")

    # 2. Ambiguous transport failure keeps the reservation and halts new risk.
    core, raw_ex, safe_ex = fresh()
    raw_ex.fail_next = True
    try:
        safe_ex.create_order("BTC", "long", desired_notional=1000.0, expected_price=100000.0, now=5001.0)
    except ConnectionError:
        pass
    if not (len(core.in_flight) == 1 and core.fault_halted is True):
        raise AssertionError()
    print(f"[2] Exchange 503 error   -> In-Flight retained + fault halt (in_flight={len(core.in_flight)})")
    # Operator reconciles: release the unconfirmed reservation and acknowledge.
    for order_id in list(core.in_flight):
        core.on_cancel(order_id)
    core.acknowledge_fault("demo reconciliation: order never filled")
    safe_ex.sync_snapshot({"BTC": 0.04}, now=5002.5)

    # 3. Sudden 4% slippage triggers Reality-Gap Canary.  The filled entry is
    # tracked immediately, so the 5% canary cap is already exceeded and new
    # risk is rejected instead of stacking a second order on the probation sleeve.
    core, raw_ex, safe_ex = fresh()
    raw_ex.slippage_pct = 0.04
    safe_ex.create_order("BTC", "long", desired_notional=1000.0, expected_price=100000.0, now=5001.0)
    if not (core.sleeves["trend_A"].in_canary is True):
        raise AssertionError()
    if not (math.isclose(core.positions[0].notional, 1040.0)):
        raise AssertionError()
    try:
        safe_ex.create_order("BTC", "long", desired_notional=2000.0, expected_price=100000.0, now=5002.0)
        raise AssertionError("canary over-cap entry should have been rejected")
    except RiskRejectedError as exc:
        if not (exc.decision.reason == "CANARY_PROBATION_EXHAUSTED"):
            raise AssertionError()
    print("[3] 4% slippage shock    -> CANARY total-exposure cap blocks new risk")

    # 4. Stale snapshot blocks new entry, yet reduce_only exit passes immediately!
    core, raw_ex, safe_ex = fresh()
    safe_ex.create_order("BTC", "long", desired_notional=3000.0, expected_price=100000.0, now=5001.0)
    try:
        safe_ex.create_order("BTC", "long", desired_notional=500.0, expected_price=100000.0, now=5100.0)
        raise AssertionError("Should have been rejected!")
    except RiskRejectedError as e:
        print(f"[4a] Stale NEW order     -> blocked cleanly ({e.decision.reason})")

    res_exit = safe_ex.create_order("BTC", "short", desired_notional=3000.0, expected_price=100000.0, reduce_only=True, now=5100.0)
    if not (res_exit["decision"].action == "ALLOW"):
        raise AssertionError()
    print(f"[4b] Stale EXIT order    -> {res_exit['decision'].action} ({res_exit['decision'].reason})")

    print("\nALL ADAPTER INTEGRATION CHECKS PASSED.")


if __name__ == "__main__":
    _demo()
