"""Independent decimal reconciliation of matched scheduled trades and averages."""

import json
from decimal import Decimal
from pathlib import Path


def _agree(actual: float, expected: Decimal, field: str) -> None:
    value = Decimal(str(actual))
    if not value.is_finite() or abs(value - expected) > Decimal("1e-8"):
        raise ValueError(f"matched audit mismatch: {field}")


def _walk(levels: list) -> tuple[Decimal, Decimal, int]:
    quantity = Decimal(0)
    amount = Decimal(0)
    count = 0
    for level in levels:
        size = min(Decimal(str(level["sz"])), Decimal("0.01") - quantity)
        amount += size * Decimal(str(level["px"]))
        quantity += size
        count += 1
        if quantity == Decimal("0.01"):
            break
    return quantity, amount, count


def _cost(entry: dict, exit_record: dict, recorded: dict) -> Decimal | None:
    flows = {}
    insufficient = []
    for name, sample, market, side in (
        ("spot_buy", entry, "spot", 1), ("perp_sell", entry, "perp", 0),
        ("spot_sell", exit_record, "spot", 0), ("perp_buy", exit_record, "perp", 1),
    ):
        quantity, amount, count = _walk(sample[market]["response"]["levels"][side])
        leg = recorded["legs"][name]
        _agree(leg["quantity"], quantity, "quantity")
        _agree(leg["notional"], amount, "notional")
        _agree(leg["vwap"], amount / quantity, "vwap")
        complete = quantity == Decimal("0.01")
        if leg["complete"] != complete or leg["levels"] != count:
            raise ValueError("matched depth mismatch")
        if not complete:
            insufficient.append(name)
        flows[name] = -amount if side else amount
    if recorded["insufficient_depth"] != insufficient:
        raise ValueError("matched depth exclusion mismatch")
    if insufficient:
        return None
    fees = sum(map(abs, flows.values()), Decimal(0)) / 2000
    gross = sum(flows.values(), Decimal(0))
    result = (fees - gross) * 10000 / flows["spot_buy"]
    _agree(recorded["fees_quote"], fees, "fees")
    _agree(recorded["gross_quote"], gross, "gross")
    _agree(recorded["net_before_funding_bps"], result, "basis points")
    return result


def audit_block(directory: Path, first: int, rows: list[dict]) -> tuple[set[int], dict[int, list[Decimal]]]:
    seen = set()
    samples = {}
    differences: dict[int, list[Decimal]] = {1: [], 10: [], 30: []}
    for index, row in enumerate(rows):
        hour = first + (index // 3) * 3600000
        duration = (1, 10, 30)[index % 3]
        start = hour - duration * 30000
        targets = [start + minutes * 60000 for minutes in (0, duration, 30, 30 + duration)]
        if (row["hour"], row["minutes"], row["targets"]) != (hour, duration, targets):
            raise ValueError("matched window mismatch")
        seen.update(targets)
        if "event" not in row:
            if row["delta_bps"] is not None or "excluded" not in row:
                raise ValueError("incomplete matched pair contributed a result")
            continue
        for target in targets:
            if target not in samples:
                path = directory / f"slot-{target}.json"
                samples[target] = json.loads(path.read_bytes())["sample"]
        before, after, control_before, control_after = [samples[target] for target in targets]
        event = _cost(before, after, row["event"])
        control = _cost(control_before, control_after, row["control"])
        if event is None or control is None:
            if row.get("excluded") != "insufficient_depth" or row["delta_bps"] is not None:
                raise ValueError("partial fill included in matched results")
            continue
        delta = event - control
        _agree(row["delta_bps"], delta, "paired difference")
        differences[duration].append(delta)
    if len(rows) != 18 or len(seen) != 61:
        raise ValueError("matched schedule incomplete")
    return seen, differences


def check_means(report: dict, differences: dict[int, list[Decimal]]) -> None:
    for duration, values in differences.items():
        summary = report["by_minutes"][str(duration)]
        if summary["pairs"] != len(values) or (not values and summary["mean_delta_bps"] is not None):
            raise ValueError("matched denominator mismatch")
        if values:
            _agree(summary["mean_delta_bps"], sum(values, Decimal(0)) / len(values), "paired mean")


def reconcile(directory: Path, spec: dict, report: dict) -> None:
    first = (spec["launch"] // 60000 + 16) // 60 * 3600000 + 3600000
    seen, differences = audit_block(directory, first, report["rows"])
    if report["slots"] != len(seen):
        raise ValueError("matched schedule incomplete")
    if {path.name for path in directory.glob("slot-*.json")} != {f"slot-{target}.json" for target in seen}:
        raise ValueError("unexpected matched slot set")
    check_means(report, differences)
    if report["feasible"] != (len(differences[10]) >= 5):
        raise ValueError("matched feasibility mismatch")
