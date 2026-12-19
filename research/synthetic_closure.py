"""Run the preregistered, offline synthetic closure study."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import random
from dataclasses import asdict
from pathlib import Path

from examples.pipeline_demo import DeploymentPlan, derive_deployment_plan, replay_oos
from inverse_fragility.xray import run_xray


ROOT = Path(__file__).resolve().parent.parent
CALIBRATION_SEED = 7
CALIBRATION_STEPS = 250
PATH_STEPS = 250
EVALUATION_SEEDS = tuple(range(21000, 21100))
BOOTSTRAP_SEED = 45931
BOOTSTRAP_RESAMPLES = 10000
INITIAL_EQUITY = 10000.0
SCENARIOS = (
    ("trend", "1. Honest Trend (Healthy OOS + Vol Spike)", 5),
    ("bomb", "2. Smooth Tail-Bomb (Random OOS Losses)", 3),
    ("overfit", "3. Overfit Scalper (Negative-Drift OOS)", 500),
)
INPUT_FILES = (
    "research/PREREGISTRATION.md",
    "research/synthetic_closure.py",
    "examples/pipeline_demo.py",
    "examples/__init__.py",
    "inverse_fragility/deployment.py",
    "inverse_fragility/xray.py",
    "inverse_fragility/risk_core.py",
    "inverse_fragility/json_utils.py",
    "inverse_fragility/__init__.py",
)


def _calibration_returns(seed: int = CALIBRATION_SEED, steps: int = CALIBRATION_STEPS) -> dict[str, list[float]]:
    rng = random.Random(seed)
    trend = [abs(rng.gauss(0.08, 0.03)) if rng.random() < 0.38 else -abs(rng.gauss(0.03, 0.01))
             for index in range(steps)]
    bomb = [-0.30 if rng.random() < 0.035 else rng.gauss(0.012, 0.003) for index in range(steps)]
    overfit = [rng.gauss(0.0018, 0.012) for index in range(steps)]
    return {"trend": trend, "bomb": bomb, "overfit": overfit}


def _out_of_sample(kind: str, seed: int, steps: int = PATH_STEPS) -> list[float]:
    rng = random.Random(seed)
    if kind == "trend":
        return [(abs(rng.gauss(0.08, 0.03)) if rng.random() < 0.38 else -abs(rng.gauss(0.03, 0.01)))
                * (1.8 if 90 <= index <= 115 else 1.0) for index in range(steps)]
    if kind == "bomb":
        return [-0.35 if rng.random() < 0.04 else rng.gauss(0.012, 0.003) for index in range(steps)]
    if kind == "overfit":
        return [rng.gauss(-0.002, 0.012) for index in range(steps)]
    raise ValueError(f"unknown scenario: {kind}")


def _simulate_path(kind: str, seed: int, plan: DeploymentPlan, steps: int) -> dict:
    returns = _out_of_sample(kind, seed, steps)
    raw_equity, raw_drawdown, gated_equity, gated_drawdown = replay_oos(
        returns, plan, slippage_shock_step=100 if kind == "trend" else -1,
    )
    if not plan.deploy and (gated_equity != INITIAL_EQUITY or gated_drawdown != 0.0):
        raise RuntimeError("blocked deployment did not produce no-trade cash")
    return {
        "seed": seed,
        "raw_1x": {"terminal_equity": raw_equity, "max_drawdown_pct": raw_drawdown},
        "gated": {"terminal_equity": gated_equity, "max_drawdown_pct": gated_drawdown},
        "cash": {"terminal_equity": INITIAL_EQUITY, "max_drawdown_pct": 0.0},
    }


def _bootstrap_indices(path_count: int, resamples: int, seed: int) -> list[list[int]]:
    rng = random.Random(seed)
    return [[rng.randrange(path_count) for index in range(path_count)] for sample in range(resamples)]


def _percentile(sorted_values: list[float], percentile: float) -> float:
    position = (len(sorted_values) - 1) * percentile
    lower = int(position)
    upper = min(lower + 1, len(sorted_values) - 1)
    fraction = position - lower
    return sorted_values[lower] + fraction * (sorted_values[upper] - sorted_values[lower])


def _summarize(paths: list[dict], samples: list[list[int]]) -> tuple[dict, dict]:
    metrics = ("terminal_equity", "max_drawdown_pct")
    means = {
        policy: {f"mean_{metric}": sum(path[policy][metric] for path in paths) / len(paths)
                 for metric in metrics}
        for policy in ("raw_1x", "gated", "cash")
    }
    differences = {}
    for baseline in ("raw_1x", "cash"):
        comparisons = {}
        for metric in metrics:
            values = [path["gated"][metric] - path[baseline][metric] for path in paths]
            bootstrap = sorted(sum(values[index] for index in sample) / len(sample) for sample in samples)
            name = "max_drawdown_percentage_points" if metric == "max_drawdown_pct" else metric
            comparisons[name] = {
                "mean": sum(values) / len(values),
                "bootstrap_95pct_ci": [_percentile(bootstrap, 0.025), _percentile(bootstrap, 0.975)],
            }
        differences[f"gated_minus_{baseline}"] = comparisons
    return means, differences


def _input_hashes() -> dict[str, str]:
    return {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in INPUT_FILES}


def run_study() -> dict:
    calibration = _calibration_returns()
    samples = _bootstrap_indices(len(EVALUATION_SEEDS), BOOTSTRAP_RESAMPLES, BOOTSTRAP_SEED)
    scenarios = {}
    for kind, title, trials in SCENARIOS:
        report = run_xray(title, calibration[kind], ruin_dd=0.25, num_trials=trials)
        plan = derive_deployment_plan(report, ruin_dd=0.25, max_s_struct=0.90, holding_period_days=1.0)
        paths = [_simulate_path(kind, seed, plan, PATH_STEPS) for seed in EVALUATION_SEEDS]
        means, differences = _summarize(paths, samples)
        scenarios[kind] = {
            "calibration": {
                "title": title,
                "trials": trials,
                "return_count": report.n_trades,
                "mean_return": report.mean_ret,
                "std_return": report.std_ret,
                "verdict": report.verdict,
                "flags": report.flags,
                "safe_left_f": report.safe_left_f,
                "bootstrap_ruin_prob_at_1x": report.bootstrap_ruin_prob_at_1x,
                "bootstrap_ruin_prob_at_safe": report.bootstrap_ruin_prob_at_safe,
                "bootstrap_block_length": report.bootstrap_block_length,
                "bootstrap_n_sims": report.bootstrap_n_sims,
            },
            "plan": {
                "deploy": plan.deploy,
                "start_in_canary": plan.start_in_canary,
                "note": plan.note,
                "config": asdict(plan.config),
            },
            "paths": paths,
            "policy_means": means,
            "paired_differences": differences,
        }
    return {
        "schema_version": 1,
        "study": "synthetic_closure",
        "environment": {
            "python_implementation": platform.python_implementation(),
            "python_version": platform.python_version(),
        },
        "input_sha256": _input_hashes(),
        "parameters": {
            "calibration_seed": CALIBRATION_SEED,
            "calibration_steps_per_scenario": CALIBRATION_STEPS,
            "evaluation_seeds": list(EVALUATION_SEEDS),
            "path_steps": PATH_STEPS,
            "initial_equity": INITIAL_EQUITY,
            "trials": {kind: trials for kind, title, trials in SCENARIOS},
            "ruin_dd": 0.25,
            "max_s_struct": 0.90,
            "holding_period_days": 1.0,
            "trend_volatility_multiplier": 1.8,
            "trend_volatility_index_inclusive": [90, 115],
            "trend_slippage_shock": 0.03,
            "trend_slippage_index": 100,
            "xray_bootstrap_seed": 42,
            "xray_bootstrap_n_sims": 2000,
            "xray_bootstrap_horizon_trades": 252,
            "paired_bootstrap_seed": BOOTSTRAP_SEED,
            "paired_bootstrap_resamples": BOOTSTRAP_RESAMPLES,
            "paired_bootstrap_sample_size": len(EVALUATION_SEEDS),
            "paired_bootstrap_percentiles": [0.025, 0.975],
            "percentile_method": "linear interpolation at (resamples - 1) * percentile",
        },
        "scenarios": scenarios,
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="new output JSON path; existing files are refused")
    args = parser.parse_args(argv)
    try:
        with args.output.open("x", encoding="utf-8") as output:
            json.dump(run_study(), output, indent=2, allow_nan=False)
            output.write("\n")
    except FileExistsError:
        parser.error(f"output already exists: {args.output}")


if __name__ == "__main__":
    main()
