"""Offline displayed-depth diagnostics for completed live funding boundary studies."""

import argparse
import json
import math
from pathlib import Path

from inverse_fragility.hyperliquid_paper import simulate_market_fill_by_qty
from research.archive import digest
from research.boundaries import OFFSETS, progress

QUANTITIES = (0.001, 0.01, 0.1, 1.0)
FEE_BPS = 5.0


def round_trip(before: dict, after: dict, quantity: float) -> dict:
    legs = {}
    for name, sample, market, side in (
        ("spot_buy", before, "spot", "long"),
        ("perp_sell", before, "perp", "short"),
        ("spot_sell", after, "spot", "short"),
        ("perp_buy", after, "perp", "long"),
    ):
        book = sample[market]["response"]["levels"]
        levels = [(float(level["px"]), float(level["sz"])) for level in book[int(side == "long")]]
        fill = simulate_market_fill_by_qty(levels, side, quantity)
        legs[name] = {"quantity": fill.qty, "vwap": fill.price, "notional": fill.notional,
                      "levels": fill.levels_consumed, "complete": fill.filled and not fill.partial}
    missing = [name for name, leg in legs.items() if not leg["complete"]]
    if missing:
        return {"quantity": quantity, "legs": legs, "insufficient_depth": missing}
    costs = {name: leg["notional"] for name, leg in legs.items()}
    gross = math.fsum([costs["spot_sell"], -costs["spot_buy"], costs["perp_sell"], -costs["perp_buy"]])
    fees = math.fsum(costs.values()) * FEE_BPS / 10000
    return {"quantity": quantity, "legs": legs, "insufficient_depth": [],
            "gross_quote": gross, "fees_quote": fees,
            "break_even_credit_quote": fees - gross,
            "net_before_funding_bps": (gross - fees) / costs["spot_buy"] * 10000}


def analyze(directory: Path) -> dict:
    status = progress(directory)
    if status["status"] != "verified boundary records":
        raise ValueError("a completed and verified boundary archive is required")
    manifest = directory / "status.json"
    report = json.loads((directory / "coverage.json").read_bytes())
    results = []
    for pair in report["boundaries"]:
        hour = pair["hour"]
        row = {"hour": hour, "before": pair["before"]["reason"], "after": pair["after"]["reason"]}
        if pair["complete"]:
            pre, post = [pair[key]["observation"] for key in ("before", "after")]
            event = post["settlement_time"]
            stamps = [observation[leg]["time"] for observation in (pre, post) for leg in ("spot", "perp")]
            row["event_ms"] = event
            row["book_offsets_ms"] = [stamp - event for stamp in stamps]
            row["settled_rate"] = post["settled_rate"]
            if max(stamps[:2]) >= event or min(stamps[2:]) <= event:
                row["excluded"] = "books_do_not_bracket_event"
            else:
                before, after = [json.loads((directory / f"{hour}_{offset}.json").read_bytes())["sample"]
                                 for offset in OFFSETS]
                row["scenarios"] = [round_trip(before, after, quantity) for quantity in QUANTITIES]
        results.append(row)
    return {"source_sha256": digest(manifest.read_bytes()), "fee_bps_per_leg": FEE_BPS,
            "scheduled": status["scheduled"], "paired": status["paired"],
            "bracketed": sum("scenarios" in row for row in results), "boundaries": results}


def evidence(directory: Path) -> dict:
    report = analyze(directory)
    for pair in report["boundaries"]:
        if "scenarios" not in pair:
            continue
        hour = pair["hour"]
        depth = {}
        for offset, names in zip(OFFSETS, (("spot_buy", "perp_sell"), ("spot_sell", "perp_buy"))):
            sample = json.loads((directory / f"{hour}_{offset}.json").read_bytes())["sample"]
            for name in names:
                market, side = name.split("_")
                levels = sample[market]["response"]["levels"][int(side == "buy")]
                used = max(scenario["legs"][name]["levels"] for scenario in pair["scenarios"])
                depth[name] = [[level["px"], level["sz"]] for level in levels[:used]]
        pair["displayed_depth"] = depth
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--evidence", action="store_true", help="include consumed price and size levels")
    args = parser.parse_args()
    print(json.dumps((evidence if args.evidence else analyze)(args.directory), allow_nan=False, indent=2))
