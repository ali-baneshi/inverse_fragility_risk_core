"""Expanding-window development folds, with a separately reserved terminal block."""

import argparse
import json
from pathlib import Path

from research.archive import experiment, write
from research.strategy_research import _study, carry_window, load_study_window


def run(dataset: Path, output: Path, *, days: int = 90, folds: int = 3) -> list[dict]:
    if days < 1 or folds < 1:
        raise ValueError("positive folds and days required")
    spec = {"study": "expanding_v2", "missing_data": "complete common training suffix", "days": days, "folds": folds,
            "reserved_days": days, "policy": "flat restart, discard spanning signals"}
    with experiment(output, spec):
        assets, metadata = load_study_window(dataset)
        timeline = assets["BTC"]
        start = len(timeline) - days * (folds + 1)
        latest_gap = max((index for bars in assets.values() for index, bar in enumerate(bars[:start])
                          if bar.funding is None), default=-1)
        if start < 1 or len(carry_window(timeline[latest_gap + 1:start])) < 365:
            raise ValueError("insufficient carry training history")
        write(output / "dataset.json", metadata)
        results = []
        for number in range(folds):
            begin = start + number * days
            end = begin + days
            cutoff = timeline[begin].day
            sample = {coin: bars[latest_gap + 1:end] for coin, bars in assets.items()}
            window = {"dataset_id": metadata["dataset_id"], "window_start": timeline[latest_gap + 1].day,
                      "window_end": timeline[end - 1].day, "days": end - latest_gap - 1}
            result = _study(sample, window, output / f"fold-{number}", cutoff)
            row = {"start": cutoff, "end": window["window_end"], "digest": result["metrics_sha256"]}
            for kind in ("trend", "carry"):
                deployment = result["stage5_replay"][kind + "_deployment"]
                row[kind] = {key: deployment["metrics"][key] for key in ("total_return", "max_drawdown", "trades")}
                row[kind]["status"] = deployment["status"]
            results.append(row)
        write(output / "development.json", {"training_start": timeline[latest_gap + 1].day, "folds": results, "reserved_start": timeline[-days].day})
        return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.dataset, args.out_dir), indent=2))
