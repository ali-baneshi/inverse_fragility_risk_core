"""Exploratory matched-quantity BTC carry sensitivity on development folds only."""

import argparse
import json
import math
from pathlib import Path
from typing import Sequence

from research.archive import digest, experiment, write
from research.strategy_research import DailyBar, Trade, carry_trades, load_study_window
from research.verify import check

COST = 0.0007
MAINTENANCE = 0.05
PENALTY = 0.02


def settle(bars: Sequence[DailyBar], trade: Trade, margin: float, discount: float) -> dict:
    if not 0 <= trade.entry_idx <= trade.exit_idx < len(bars):
        raise ValueError("invalid holding interval")
    if not 0 <= discount < 1 or not MAINTENANCE < margin <= 1:
        raise ValueError("invalid scenario")
    entry = bars[trade.entry_idx].open
    quantity = 1 / entry
    funding = 0.0
    forced = False
    for index in range(trade.entry_idx, trade.exit_idx + 1):
        bar = bars[index]
        opening_exit = index == trade.exit_idx and not trade.exit_at_close
        price = bar.open if opening_exit else bar.high
        notional = quantity * price
        if margin + funding + 1 - notional <= MAINTENANCE * notional:
            forced = True
            break
        if opening_exit:
            break
        if bar.funding is None or not math.isfinite(bar.funding):
            raise ValueError("missing funding during carry")
        price = bar.close
        notional = quantity * price
        funding += bar.funding * notional
        if margin + funding + 1 - notional <= MAINTENANCE * notional:
            forced = True
            break
    spot = notional * (1 - discount)
    fees = COST * (2 + spot + notional)
    liquidation = PENALTY * notional if forced else 0.0
    short_balance = margin + funding + 1 - notional - liquidation - COST * notional
    capital = 1 + margin + 2 * COST
    proceeds = spot * (1 - COST) + short_balance
    pnl = math.fsum([spot - 1, 1 - notional, funding, -fees, -liquidation])
    if not math.isclose(proceeds - capital, pnl, abs_tol=1e-12):
        raise ValueError("leg balances do not reconcile")
    return {"entry": trade.entry_day, "exit": bar.day, "forced": forced, "spot_pnl": spot - 1,
            "perp_pnl": 1 - notional, "funding": funding, "fees": fees, "penalty": liquidation,
            "short_balance": short_balance, "capital": capital, "return_on_capital": pnl / capital}


def run(dataset: Path, history: Path, output: Path) -> None:
    spec: dict = {"study": "carry_legs_v1", "history_sha256": digest((history / "status.json").read_bytes()),
            "margin": [0.1, 0.25, 0.5], "discount": [0.0, 0.001, 0.005],
            "cost": COST, "maintenance": MAINTENANCE, "penalty": PENALTY}
    with experiment(output, spec):
        if check(history)["status"] != "verified historical accounting":
            raise ValueError("expected expanding historical study")
        development = json.loads((history / "development.json").read_bytes())
        assets, metadata = load_study_window(dataset)
        if metadata["dataset_id"] != json.loads((history / "dataset.json").read_bytes())["dataset_id"]:
            raise ValueError("historical snapshot mismatch")
        rows = []
        for number, fold in enumerate(development["folds"]):
            document = json.loads((history / f"fold-{number}" / "path_a_summary.json").read_bytes())
            stage = document["stage3_is"]
            params = stage["carry_selected"] or stage["carry_diagnostic"]
            bars = [bar for bar in assets["BTC"] if development["training_start"] <= bar.day <= fold["end"]]
            trades = [trade for trade in carry_trades(bars, params["entry_ann"], params["exit_ann"], COST, 0.001)
                      if trade.entry_day >= fold["start"]]
            archived = document["stage5_replay"]["carry_raw"]["trade_returns"]
            if len(trades) != len(archived) or any(
                not math.isclose(trade.ret, expected, rel_tol=0, abs_tol=1e-14)
                for trade, expected in zip(trades, archived)
            ):
                raise ValueError("legacy opportunity returns differ")
            for margin in spec["margin"]:
                for discount in spec["discount"]:
                    rows.append({"fold": number, "margin": margin, "discount": discount,
                                 "trades": [settle(bars, trade, margin, discount) for trade in trades]})
        write(output / "outcomes.json", {"dataset_id": metadata["dataset_id"], "scenarios": rows})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, type=Path)
    parser.add_argument("--history", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()
    run(args.dataset, args.history, args.out_dir)
