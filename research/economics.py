"""Shared event ordering, execution economics and independent wealth reconstruction."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence


@dataclass(frozen=True, order=True)
class MarketEvent:
    phase: int
    sleeve: str
    kind: str

    @property
    def entering(self) -> bool:
        return self.phase == 1


Schedule = dict[int, list[dict[str, Any]]]


def events(plans: Mapping[str, Schedule], index: int) -> list[MarketEvent]:
    result = []
    for sleeve, schedule in plans.items():
        for action in schedule.get(index, []):
            if action["kind"] not in ("carry", "trend") or action["action"] not in ("exit", "enter"):
                raise ValueError("invalid scheduled action")
            phase = 1 if action["action"] == "enter" else 2 if action.get("exit_at_close") else 0
            result.append(MarketEvent(phase, sleeve, action["kind"]))
    if len(set(result)) != len(result):
        raise ValueError("duplicate scheduled event")
    return sorted(result)


def allocation(requests: Mapping[str, float], capacity: float, cost: float,
               structural_ratio: float, kinds: Mapping[str, str]) -> dict[str, float]:
    total = math.fsum(requests.values())
    fees = math.fsum(amount * cost * (2 if kinds[sleeve] == "carry" else 1)
                     for sleeve, amount in requests.items())
    scale = min(1.0, max(0.0, capacity) / (total + fees * structural_ratio)) if total else 0.0
    return {sleeve: math.floor(amount * scale * 100) / 100 for sleeve, amount in requests.items()}


@dataclass(frozen=True)
class ExecutionModel:
    cost: float
    basis: float

    def entry(self, kind: str, amount: float, price: float, index: int) -> tuple[dict[str, Any], float]:
        if kind == "trend":
            return {"kind": kind, "qty": amount / price, "entry_price": price,
                    "entry_idx": index, "entry_notional": amount}, amount * self.cost
        return {"kind": kind, "notional": amount, "entry_idx": index,
                "entry_cost": 2 * amount * self.cost, "funding": 0.0}, 2 * amount * self.cost

    def exit(self, position: dict[str, Any], price: float) -> tuple[float, float]:
        if position["kind"] == "trend":
            amount = position["entry_notional"]
            cashflow = position["qty"] * (price - position["entry_price"] - price * self.cost)
            return cashflow, cashflow / amount - self.cost
        amount = position["notional"]
        cashflow = -amount * (2 * self.cost + self.basis)
        return cashflow, (position["funding"] + cashflow - position["entry_cost"]) / amount


@dataclass
class ReferenceLedger:
    """Revalue directly from original fills and market observations, without broker cash deltas."""

    settled: float
    cost: float
    basis: float
    opened: tuple[str, int, float] | None = None
    marks: list[float] = field(default_factory=list)

    def enter(self, kind: str, index: int, notional: float) -> None:
        if self.opened is not None or notional <= 0:
            raise ValueError("invalid reference entry")
        self.opened = (kind, index, notional)

    def value(self, bars: Sequence[Any], index: int, close: bool, exiting: bool) -> float:
        if self.opened is None:
            return self.settled
        kind, start, amount = self.opened
        if kind == "trend":
            price = bars[index].close if close else bars[index].open
            proceeds = amount * (price / bars[start].open)
            return self.settled - amount * (1 + self.cost) + proceeds * (1 - self.cost * exiting)
        rates = [bar.funding for bar in bars[start:index + int(close)]]
        if None in rates:
            raise RuntimeError("incomplete funding in reference ledger")
        return self.settled + amount * (math.fsum(rates) - 2 * self.cost * (1 + exiting) - self.basis * exiting)

    def exit(self, bars: Sequence[Any], index: int, close: bool) -> None:
        if self.opened is None:
            raise ValueError("unmatched reference exit")
        self.settled = self.value(bars, index, close, True)
        self.opened = None

    def verify(self, bars: Sequence[Any], index: int, wealth: float) -> None:
        expected = self.value(bars, index, True, False)
        if not math.isfinite(wealth) or not math.isclose(expected, wealth, abs_tol=1e-8, rel_tol=1e-11):
            raise RuntimeError(f"independent ledger mismatch at {index}: {expected} != {wealth}")
        self.marks.append(expected)


def wealth_metrics(initial: float, curve: Sequence[float]) -> dict[str, Any]:
    peak = initial
    worst = 0.0
    duration = longest = 0
    for wealth in curve:
        if not math.isfinite(wealth):
            raise ValueError("nonfinite wealth")
        peak = max(peak, wealth)
        worst = max(worst, (peak - wealth) / peak)
        duration = duration + 1 if wealth < peak else 0
        longest = max(longest, duration)
    final = curve[-1] if curve else initial
    return {"final_equity": final, "total_return": final / initial - 1,
            "max_drawdown": worst, "longest_drawdown_steps": longest,
            "unrecovered_steps": duration, "ruined": any(value <= 0 for value in curve)}
