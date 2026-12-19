"""Zero-dependency CLI for Pre-Flight X-Ray & Ex-Ante RiskCore (usable from any language/bot)."""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys
import tempfile
import time
from dataclasses import asdict
from pathlib import Path
from typing import List

from inverse_fragility.forensics import analyze_audit_log, print_report
from inverse_fragility.file_ownership import OwnershipError, acquire_file_ownership
from inverse_fragility.json_utils import json_safe as _json_safe
from inverse_fragility.json_utils import reject_duplicate_keys
from inverse_fragility.deployment import DeploymentPlan, derive_deployment_plan
from inverse_fragility.risk_core import Position, RiskConfig, RiskCore, TradeIntent
from inverse_fragility.xray import run_xray


def _atomic_write(path: Path, text: str, *, create_only: bool = False) -> None:
    """Write through a same-directory temp file and publish atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if create_only:
            try:
                os.link(tmp_name, path)
            except FileExistsError as exc:
                raise FileExistsError(
                    f"state already exists: {path}; choose a new --state path"
                ) from exc
            os.unlink(tmp_name)
        else:
            os.replace(tmp_name, path)
        dir_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def _load_returns_from_csv(path: str, column: str) -> List[float]:
    returns: List[float] = []
    with open(path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames or column not in reader.fieldnames:
            raise ValueError(f"Column '{column}' not found. Available: {reader.fieldnames}")
        for row in reader:
            val = row[column].strip()
            if val:
                returns.append(float(val))
    return returns


def _risk_roots_tuple(payload: dict, label: str) -> tuple[str, ...]:
    roots = payload.get("risk_roots", ())
    if not isinstance(roots, (list, tuple)):
        raise ValueError(f"{label}.risk_roots must be a list")
    return tuple(roots)


def _reject_nonfinite_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON constant is not allowed: {value}")


def _strict_json_loads(text: str, label: str) -> object:
    try:
        return json.loads(
            text, parse_constant=_reject_nonfinite_constant,
            object_pairs_hook=reject_duplicate_keys,
        )
    except json.JSONDecodeError as exc:
        raise ValueError(f"{label} is not valid JSON: {exc}") from exc


def _require_finite_now(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("--now must be a finite number")
    if not math.isfinite(float(value)):
        raise ValueError("--now must be a finite number")
    return float(value)


def cmd_xray(args: argparse.Namespace) -> None:
    rets = _load_returns_from_csv(args.csv, args.column)
    rep = run_xray(Path(args.csv).stem, rets, ruin_dd=args.ruin_dd, num_trials=args.trials)
    if args.holding_period_days is None:
        plan = DeploymentPlan(False, True, RiskConfig(), "BLOCKED_HOLDING_PERIOD_REQUIRED")
    else:
        plan = derive_deployment_plan(rep, ruin_dd=args.ruin_dd,
                                      holding_period_days=args.holding_period_days)

    print(f"=== X-RAY REPORT: {rep.name} ===")
    print(f"Verdict          : {rep.verdict}")
    print(f"Trades / WinRate : {rep.n_trades} trades | {rep.win_rate:.1%} wins")
    print(f"Mean / Std / Skew: {rep.mean_ret:+.2%} | {rep.std_ret:.2%} | {rep.skewness:+.2f}")
    print(f"Worst Trade      : {rep.worst_trade:+.2%} ({rep.tail_to_win_ratio:.1f}x avg win)")
    print(f"Mean w/o Top 3   : {rep.mean_without_top3:+.2%}")
    print(f"Friction BreakEv : +{rep.friction_break_even:.2%} extra round-trip cost kills edge")
    print(
        f"Geometric BreakEv: +{rep.friction_break_even_geometric:.2%} "
        "extra cost zeroes compounded growth"
    )
    print(f"95% normal-approx. threshold: {rep.trades_for_95pct_proof:.0f} trades")
    print(f"Modeled left-of-K allocation: {rep.safe_left_f:.2f}x (EmpKelly={rep.empirical_kelly_f:.2f}x)")
    print(f"Bootstrap DD-hit estimate (>={args.ruin_dd:.0%}): at 1.0x = {rep.bootstrap_ruin_prob_at_1x:.1%} -> at modeled allocation = {rep.bootstrap_ruin_prob_at_safe:.1%}")
    print(
        f"Deflated Sharpe  : P={rep.deflated_sharpe_prob:.1%} "
        f"(M={args.trials}, block={rep.bootstrap_block_length}, sims={rep.bootstrap_n_sims})"
    )
    print(f"Flags            : {rep.flags or ['NONE']}")
    print(f"Deployment Plan  : {plan.note}")

    if args.out:
        payload = {
            "report": asdict(rep),
            "deploy": plan.deploy,
            "start_in_canary": plan.start_in_canary,
            "config": asdict(plan.config),
            "holding_period_days": args.holding_period_days,
        }
        # ``trades_for_95pct_proof`` is +inf for negative-edge strategies, so the
        # payload must be normalized before strict (allow_nan=False) serialization.
        _atomic_write(Path(args.out), json.dumps(_json_safe(payload), indent=2, allow_nan=False))
        print(f"Saved plan to {args.out}")


def cmd_init(args: argparse.Namespace) -> None:
    cfg = RiskConfig()
    start_canary = False
    if args.plan:
        pdata = _strict_json_loads(Path(args.plan).read_text(encoding="utf-8"), "plan")
        if not isinstance(pdata, dict):
            raise ValueError("plan must be a JSON object")
        if not isinstance(pdata.get("config"), dict):
            raise ValueError("plan.config must be a JSON object")
        deploy = pdata.get("deploy")
        if not isinstance(deploy, bool):
            raise ValueError("plan.deploy must be a boolean")
        start_canary = pdata.get("start_in_canary", False)
        if not isinstance(start_canary, bool):
            raise ValueError("plan.start_in_canary must be a boolean")
        if not deploy:
            print("REFUSED: Pre-flight plan is not deployable (deploy=false).", file=sys.stderr)
            sys.exit(2)
        cfg = RiskConfig(**pdata["config"])

    core = RiskCore(cfg)
    now = _require_finite_now(args.now if args.now is not None else time.time())
    for spec in args.sleeve:
        if ":" not in spec:
            raise ValueError(f"sleeve spec must be 'id:equity', got {spec!r}")
        sid, eq_str = spec.split(":", 1)
        try:
            equity = float(eq_str)
        except ValueError as exc:
            raise ValueError(f"sleeve equity must be numeric, got {eq_str!r}") from exc
        if not math.isfinite(equity):
            raise ValueError("sleeve equity must be finite")
        core.register_sleeve(sid, equity)
        if start_canary:
            core.start_canary(sid, now)

    with acquire_file_ownership([Path(args.state)]):
        _atomic_write(Path(args.state), core.dump_state(), create_only=True)
    print(f"Initialized RiskCore state at {args.state} with {len(core.sleeves)} sleeve(s).")


def cmd_eval(args: argparse.Namespace) -> None:
    """Evaluate one intent against persisted state.

    Approved entry reservations persist in the state file across invocations.
    The CLI has no fill or cancellation command; use the audited sidecar for
    an actual order lifecycle.
    """
    state_path = Path(args.state).resolve()
    now = _require_finite_now(args.now if args.now is not None else time.time())

    intent_data = _strict_json_loads(args.intent, "intent")
    if not isinstance(intent_data, dict):
        raise ValueError("intent must be a JSON object")
    intent = TradeIntent(
        **{**intent_data, "risk_roots": _risk_roots_tuple(intent_data, "intent")}
    )

    with acquire_file_ownership([state_path]):
        raw_state = state_path.read_text(encoding="utf-8")
        state_payload = _strict_json_loads(raw_state, "state")
        if isinstance(state_payload, dict) and "_sidecar" in state_payload:
            raise ValueError(
                "state is managed by sidecar.py; use the audited sidecar routes "
                "instead of cli.py eval"
            )
        core = RiskCore.load_state(raw_state)
        if args.snapshot is not None:
            try:
                snapshot_payload = _strict_json_loads(args.snapshot, "snapshot")
                if not isinstance(snapshot_payload, dict):
                    raise ValueError("snapshot must be a JSON object")
                if "positions" not in snapshot_payload:
                    raise ValueError("snapshot.positions is required; use an empty list to report flat")
                raw_positions = snapshot_payload["positions"]
                if not isinstance(raw_positions, list):
                    raise ValueError("snapshot.positions must be a list")
                parsed_positions = []
                for raw_position in raw_positions:
                    if not isinstance(raw_position, dict):
                        raise ValueError("each snapshot position must be an object")
                    parsed_positions.append(
                        Position(**{**raw_position, "risk_roots": _risk_roots_tuple(raw_position, "position")})
                    )
                snap_ts = _require_finite_now(snapshot_payload.get("timestamp", now))
                if snap_ts > now:
                    raise ValueError("snapshot timestamp may not be later than --now")
                core.on_snapshot(
                    timestamp=snap_ts,
                    confirmed_total_equity=snapshot_payload["total_equity"],
                    positions=parsed_positions,
                    asset_daily_returns=snapshot_payload.get("asset_daily_returns"),
                    sleeve_unrealized_pnl=snapshot_payload.get("sleeve_unrealized_pnl"),
                    market_stress_mult=snapshot_payload.get("market_stress_mult", core.market_stress_mult),
                )
            except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
                if not core.fault_halted:
                    core.mark_fault("CLI_SNAPSHOT_REJECTED")
                _atomic_write(state_path, core.dump_state())
                raise
        dec = core.evaluate(intent, now=now)
        _atomic_write(state_path, core.dump_state())
        print(json.dumps(_json_safe(asdict(dec)), indent=2, allow_nan=False))


def cmd_forensics(args: argparse.Namespace) -> None:
    report = analyze_audit_log(Path(args.audit_log))
    print_report(report)
    if not report.chain_valid or report.numeric_errors:
        sys.exit(1)
    if not report.total_events:
        sys.exit(2)


def main() -> None:
    parser = argparse.ArgumentParser(description="Market-Agnostic Ex-Ante Risk Core & Pre-Flight X-Ray")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_x = sub.add_parser("xray", help="Run Pre-Flight X-Ray on a CSV of trade returns")
    p_x.add_argument("csv", help="Path to CSV file")
    p_x.add_argument("--column", default="return", help="Return column name (decimal, e.g. 0.02 means +2 percent)")
    p_x.add_argument("--ruin-dd", type=float, default=0.25, help="Personal ruin drawdown boundary (e.g. 0.25)")
    p_x.add_argument("--trials", type=int, default=1, help="Number of backtest trials tested before picking this one")
    p_x.add_argument("--holding-period-days", type=float,
                     help="Mean trade holding period in days; required for a deployable plan")
    p_x.add_argument("--out", help="Optional JSON path to save derived RiskCore plan")
    p_x.set_defaults(func=cmd_xray)

    p_i = sub.add_parser("init", help="Initialize persistent RiskCore state JSON")
    p_i.add_argument("--state", required=True, help="Path to state JSON file")
    p_i.add_argument("--sleeve", action="append", required=True, help="Sleeve spec id:equity (repeatable)")
    p_i.add_argument("--plan", help="Optional plan JSON produced by `xray --out`")
    p_i.add_argument("--now", type=float, help="Optional Unix timestamp override for deterministic initialization")
    p_i.set_defaults(func=cmd_init)

    p_e = sub.add_parser("eval", help="Evaluate a TradeIntent JSON against persisted RiskCore state")
    p_e.add_argument("--state", required=True, help="Path to state JSON file")
    p_e.add_argument("--intent", required=True, help="TradeIntent as JSON string")
    p_e.add_argument("--snapshot", help="Optional live snapshot JSON to renew Dead-Man's Lease")
    p_e.add_argument("--now", type=float, help="Optional Unix timestamp override (for deterministic replay)")
    p_e.set_defaults(func=cmd_eval)

    p_f = sub.add_parser("forensics", help="Run Post-Flight Forensics & SHA-256 chain check on audit.jsonl")
    p_f.add_argument("audit_log", help="Path to audit.jsonl")
    p_f.set_defaults(func=cmd_forensics)

    args = parser.parse_args()
    try:
        args.func(args)
    except (OSError, ValueError, OwnershipError, KeyError, TypeError, AttributeError, OverflowError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
