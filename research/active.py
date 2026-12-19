"""Paired daily active-risk experiments. See ACTIVE_PROTOCOL.md."""

from __future__ import annotations

import argparse
import json
import math
import random
import statistics
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from inverse_fragility.deployment import DeploymentPlan, derive_deployment_plan
from inverse_fragility.risk_core import RiskConfig, RiskCore, TradeIntent
from inverse_fragility.xray import run_xray
from research.archive import canonical, digest, experiment, provenance, verify, write
from research.calibration import sensitivity
from research.economics import wealth_metrics

REGIMES = ("clustered", "positive", "zero", "negative", "jump", "transition",
           "loss_streak", "alternating", "decay", "recovery")
POLICIES = ("cash", "raw", "quarter", "half", "three_quarters", "matched",
            "volatility", "price", "kernel", "deployment")
COST = 0.0007
INITIAL = 10000.0
CONFIG = RiskConfig(initial_floor_ratio=0.75)


@dataclass(frozen=True)
class ExperimentSpec:
    stage: str
    regime: str
    seed: int
    groups: int
    paths: int = 100
    steps: int = 252
    resamples: int = 10000


def stream(spec: ExperimentSpec, *key: Any) -> int:
    return int(digest(canonical([spec.seed, spec.regime, *key]))[:16], 16)


def generate(regime: str, seed: int, steps: int) -> list[float]:
    if regime not in REGIMES:
        raise ValueError(regime)
    rng = random.Random(seed)
    turbulent = False
    returns = []
    for index in range(steps):
        drift, sigma = 0.0035, 0.018
        if regime == "clustered":
            if rng.random() < (0.16 if turbulent else 0.04):
                turbulent = not turbulent
            sigma = 0.085 if turbulent else 0.012
        elif regime == "zero":
            drift = 2 * COST / (1 - COST)
        elif regime == "negative":
            drift = -0.002
        elif regime == "transition" and index >= steps // 2:
            drift, sigma = -0.004, 0.05
        elif regime == "jump" and rng.random() < 0.015:
            drift = -0.35
        elif regime == "loss_streak" and steps // 3 <= index < steps // 3 + 12:
            drift, sigma = -0.03, 0.005
        elif regime == "alternating" and (index // 20) % 2:
            sigma = 0.07
        elif regime == "decay":
            drift = 0.009 - 0.015 * index / steps
        elif regime == "recovery":
            if index == steps // 2:
                drift = -0.45
            elif index > steps // 2:
                drift = 0.009
        returns.append(max(-1.0, rng.gauss(drift, sigma)))
    return returns


def replay(returns: list[float], policy: str, matched: float = 0.0,
           plan: DeploymentPlan | None = None) -> dict[str, Any]:
    fixed = dict(zip(POLICIES[:6], (0.0, 1.0, 0.25, 0.5, 0.75, matched)))
    if policy not in POLICIES or not returns or (policy == "deployment" and plan is None):
        raise ValueError("invalid policy or path")
    if policy == "deployment" and plan and not plan.deploy:
        fixed[policy] = 0.0
    core = None
    if policy not in fixed:
        core = RiskCore(plan.config if plan and policy == "deployment" else CONFIG)
        core.register_sleeve("daily", INITIAL)
        core.register_close_producer("study", "paired simulation")
        if plan and policy == "deployment" and plan.start_in_canary:
            core.start_canary("daily", 0.0)
    cash = INITIAL
    reference = INITIAL
    curve = []
    actions: Counter[str] = Counter()
    sequence = 0
    exposure = costs = missed = avoided = 0.0
    for index, movement in enumerate(returns):
        if not math.isfinite(movement) or movement < -1:
            raise ValueError("invalid daily movement")
        if cash <= 0:
            curve.append(cash)
            actions["INSOLVENT"] += 1
            continue
        now = (index + 1) * 86400.0
        order = None
        if core is None:
            amount = math.floor(cash * fixed[policy] * 100) / 100
            action = "STATIC" if amount else "CASH"
        else:
            prior = {"ASSET": returns[index - 1]} if index else None
            core.on_snapshot(now, cash, [], prior)
            if policy in ("volatility", "price"):
                cushion = 0.25 * cash if policy == "volatility" else max(0.0, cash - core.sleeves["daily"].floor)
                amount = math.floor(min(cash, cushion / (CONFIG.min_s_price * core.sigma_eff("ASSET"))) * 100) / 100
                action = "RESIZE" if amount else "REJECT"
            else:
                decision = core.evaluate(TradeIntent("daily", "ASSET", "synthetic", "USD", "long", cash), now + 1)
                amount, action, order = decision.approved_notional, decision.action, decision.order_id
        actions[action] += 1
        exposure += amount / cash
        net = movement - COST * (2 + movement)
        missed += (cash - amount) * max(net, 0.0)
        avoided += (cash - amount) * max(-net, 0.0)
        if amount:
            sequence += 1
            fee = COST * amount * (2 + movement)
            costs += fee
            pnl = amount * movement - fee
            cash += pnl
            reference = reference - amount * (1 + COST) + amount * (1 + movement) * (1 - COST)
            if core and order:
                core.on_fill(order, "daily", 0.0, 0.0, now + 2, is_close=False,
                             counts_for_canary=False, filled_notional=amount)
                core.on_fill(None, "daily", pnl, net, now + 86399, close_producer="study",
                             close_sequence=sequence, execution_id=f"trade-{sequence}")
                if core.in_flight or core.positions or not math.isclose(core.sleeves["daily"].equity, cash):
                    raise RuntimeError("unsettled kernel trade")
            elif core:
                sleeve = core.sleeves["daily"]
                sleeve.equity = cash
                sleeve.ema_equity = 0.97 * sleeve.ema_equity + 0.03 * cash
                sleeve.floor = max(sleeve.floor, CONFIG.initial_floor_ratio * sleeve.ema_equity)
        if not math.isclose(reference, cash, rel_tol=1e-11, abs_tol=1e-8):
            raise RuntimeError("synthetic wealth mismatch")
        curve.append(cash)
    return {**wealth_metrics(INITIAL, curve), "log_growth": math.log(cash / INITIAL) / len(curve) if cash > 0 else None,
            "trades": sequence, "mean_exposure": exposure / len(curve), "cost": costs,
            "missed_gains": missed, "avoided_losses": avoided, "actions": dict(actions)}


def group(job: tuple[ExperimentSpec, int]) -> dict[str, Any]:
    spec, index = job
    calibration = generate(spec.regime, stream(spec, index, "training"), spec.steps)
    matched = replay(calibration, "kernel")["mean_exposure"]
    net = [value - COST * (2 + value) for value in calibration]
    report = run_xray(spec.regime, net)
    plan = derive_deployment_plan(report, holding_period_days=1.0)
    checks = sensitivity(net, report, stream(spec, index, "validation"))
    paths = []
    for number in range(spec.paths):
        seed = stream(spec, index, "evaluation", number)
        returns = generate(spec.regime, seed, spec.steps)
        paths.append({"seed": seed, "policies": {name: replay(returns, name, matched, plan) for name in POLICIES}})
    return {"index": index, "training": stream(spec, index, "training"), "matched": matched,
            "validation": checks, "plan": asdict(plan), "xray": asdict(report), "paths": paths}


def interval(values: list[float]) -> list[float]:
    quantiles = statistics.quantiles(values, n=40, method="inclusive")
    return [quantiles[0], quantiles[-1]]


def analyze(groups: list[dict], spec: ExperimentSpec) -> dict[str, Any]:
    if len(groups) != spec.groups or spec.groups < 2 or spec.paths < 1 or spec.resamples < 2:
        raise ValueError("invalid group or resample count")
    pairs = []
    summaries = {}
    for name in POLICIES:
        records = [path["policies"][name] for batch in groups for path in batch["paths"]]
        finals = sorted(row["final_equity"] for row in records)
        tail = math.ceil(len(finals) * 0.05)
        summaries[name] = {
            **{key: statistics.fmean(row[key] for row in records) for key in
               ("final_equity", "max_drawdown", "mean_exposure", "trades", "cost", "avoided_losses",
                "missed_gains", "longest_drawdown_steps", "unrecovered_steps", "ruined")},
            "median_wealth": statistics.median(finals), "worst_5pct_mean": statistics.fmean(finals[:tail]),
            "actions": dict(sum((Counter(row["actions"]) for row in records), Counter())),
            "hit_rate": statistics.fmean(row["max_drawdown"] >= 0.25 for row in records),
            "log_growth": None if any(row["ruined"] for row in records) else statistics.fmean(row["log_growth"] for row in records),
        }
    ruined = False
    for batch in groups:
        if len(batch["paths"]) != spec.paths:
            raise ValueError("missing evaluation paths")
        comparisons = []
        for path in batch["paths"]:
            active, fixed = (path["policies"][key] for key in ("kernel", "matched"))
            ruined |= active["ruined"] or fixed["ruined"]
            comparisons.append((100 * (active["max_drawdown"] - fixed["max_drawdown"]),
                                (active["log_growth"] or 0) - (fixed["log_growth"] or 0)))
        pairs.append(comparisons)
    means = [statistics.fmean(pair[0] for pair in batch) for batch in pairs]
    rng = random.Random(stream(spec, "paired"))
    drawdowns, growth = [], []
    for _ in range(spec.resamples):
        dd_sum = growth_sum = 0.0
        for sample in rng.choices(pairs, k=spec.groups):
            for delta, change in rng.choices(sample, k=spec.paths):
                dd_sum += delta
                growth_sum += change
        drawdowns.append(dd_sum / (spec.groups * spec.paths))
        growth.append(growth_sum / (spec.groups * spec.paths))
    lower, upper = interval(drawdowns)
    growth_low, growth_high = interval(growth)
    decision = "INCONCLUSIVE"
    if not summaries["kernel"]["trades"]:
        decision = "ABSTENTION"
    elif ruined:
        decision = "RUIN_INCONCLUSIVE"
    elif upper - lower > 2:
        decision = "INSUFFICIENT_PRECISION"
    elif all(pair == (0, 0) for batch in pairs for pair in batch):
        decision = "IDENTICAL"
    elif upper < 0 and growth_low >= 0:
        decision = "INCREMENTAL_VALUE"
    elif upper < 0 and growth_high < 0:
        decision = "TRADEOFF"
    elif lower > 0 and growth_high < 0:
        decision = "ADVERSE"
    return {"policies": summaries, "deployments": sum(batch["plan"]["deploy"] for batch in groups),
            "drawdown_pp": statistics.fmean(means), "drawdown_ci": [lower, upper],
            "daily_log_delta": None if ruined else statistics.fmean(pair[1] for batch in pairs for pair in batch),
            "daily_log_ci": None if ruined else [growth_low, growth_high],
            "group_se_pp": statistics.stdev(means) / math.sqrt(spec.groups),
            "planned_groups": max(30, math.ceil((1.96 * statistics.stdev(means)) ** 2)),
            "stage": spec.stage, "classification": decision}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--pilot", type=Path, help="verified pilot used to size a confirmation")
    parser.add_argument("--regime", choices=REGIMES, default="clustered")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    spec = ExperimentSpec("pilot", args.regime, 90173, 30)
    origin = None
    if args.pilot:
        verify(args.pilot)
        origin = digest((args.pilot / "status.json").read_bytes())
        if (args.smoke or args.regime != "clustered"
                or json.loads((args.pilot / "specification.json").read_bytes())["spec"] != asdict(spec)
                or json.loads((args.pilot / "provenance.json").read_bytes()) != provenance(True)):
            parser.error("confirmation requires the frozen clustered pilot, same sources and interpreter")
        size = json.loads((args.pilot / "metrics.json").read_bytes())["planned_groups"]
        spec = ExperimentSpec("confirmation", args.regime, 90174, size)
    elif args.smoke:
        spec = ExperimentSpec("smoke", args.regime, 90172, 2, 3, 30, 200)
    with experiment(args.out_dir, {"spec": asdict(spec), "policies": POLICIES, "cost": COST,
                                   "initial": INITIAL, "pilot_digest": origin, "config": asdict(CONFIG)}):
        groups = []
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            for result in pool.map(group, [(spec, index) for index in range(spec.groups)]):
                write(args.out_dir / f"group-{result['index']:04d}.json", result)
                groups.append(result)
        result = analyze(groups, spec)
        write(args.out_dir / "metrics.json", result)
        print(json.dumps({key: value for key, value in result.items() if key != "policies"}))


if __name__ == "__main__":
    main()
