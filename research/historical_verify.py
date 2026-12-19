"""Reconstruct historical metrics from retained marks and reconcile sidecar balances."""

import json
import math
from datetime import date, timedelta
from pathlib import Path

from inverse_fragility.forensics import analyze_audit_log
from inverse_fragility.sidecar import _state_digest
from research.archive import canonical, digest

INITIAL = 5000.0


def check_curve(row: dict, days: int, blocked: bool = False) -> None:
    marks = row["equity_curve"]
    if len(marks) != days or row["valuation"] != "daily_close" or not all(map(math.isfinite, marks)):
        raise ValueError("invalid daily marks")
    if blocked and (row["trades"] or any(value != INITIAL for value in marks)):
        raise ValueError("blocked sleeve participated")
    if row["trades"] != len(row["trade_returns"]) or not all(map(math.isfinite, row["trade_returns"])):
        raise ValueError("invalid trade record")
    high = INITIAL
    last_high = longest = 0
    minimum_ratio = 1.0
    for index, value in enumerate(marks, 1):
        if value >= high:
            high, last_high = value, index
        minimum_ratio = min(minimum_ratio, value / high)
        longest = max(longest, index - last_high)
    if (row["final_equity"] != marks[-1] or row["longest_drawdown_steps"] != longest
            or row["unrecovered_steps"] != days - last_high or row["ruined"] != (min(marks) <= 0)
            or not math.isclose(row["total_return"], (marks[-1] - INITIAL) / INITIAL, abs_tol=1e-12)
            or not math.isclose(row["max_drawdown"], 1 - minimum_ratio, abs_tol=1e-12)):
        raise ValueError("daily wealth metrics disagree")


def check_account(directory: Path, section: dict) -> str:
    evidence = section["forensics"]
    name = evidence["audit_name"]
    if Path(name).name != name or not name.endswith("_audit.jsonl"):
        raise ValueError("unexpected audit name")
    audit = analyze_audit_log(directory / name)
    state = json.loads((directory / name.replace("_audit.jsonl", "_state.json")).read_bytes())
    head = state.pop("_sidecar")["last_audit_hash"]
    if (not audit.chain_valid or audit.numeric_errors or audit.head_hash != head
            or head != evidence["head_hash"] or audit.total_events != evidence["events"]
            or audit.head_state_hash != _state_digest(state) or state["positions"] or state["in_flight"]):
        raise ValueError("historical checkpoint mismatch")
    accounts = math.fsum(sleeve["equity"] for sleeve in state["sleeves"].values())
    rows = [section["protected"]] if "protected" in section else [section["trend"], section["carry"]]
    if not math.isclose(accounts + section["vault_total"], math.fsum(row["final_equity"] for row in rows),
                        rel_tol=1e-11, abs_tol=1e-8):
        raise ValueError("final wealth does not reconcile")
    return name


def check_history(directory: Path, spec: dict) -> dict:
    development = json.loads((directory / "development.json").read_bytes())
    days = spec["days"]
    if days < 1 or spec["folds"] < 1 or len(development["folds"]) != spec["folds"]:
        raise ValueError("invalid fold coverage")
    boundary = date.fromisoformat(development["reserved_start"])
    audits = curves = 0
    for number, fold in reversed(list(enumerate(development["folds"]))):
        if date.fromisoformat(fold["end"]) != boundary - timedelta(days=1):
            raise ValueError("gap or overlap in evaluation windows")
        boundary -= timedelta(days=days)
        if fold["start"] != boundary.isoformat():
            raise ValueError("wrong fold length")
        folder = directory / f"fold-{number}"
        document = json.loads((folder / "path_a_summary.json").read_bytes())
        recorded = document.pop("metrics_sha256")
        stage = document["stage5_replay"]
        seen = set()
        for section in stage.values():
            if "forensics" in section:
                seen.add(check_account(folder, section))
                section["forensics"].pop("head_hash")
            for row in [section, *section.values()]:
                if isinstance(row, dict) and "equity_curve" in row:
                    check_curve(row, days)
                    curves += 1
        if not seen or seen != {path.name for path in folder.glob("*_audit.jsonl")}:
            raise ValueError("missing historical audit")
        audits += len(seen)
        if recorded != fold["digest"] or recorded != digest(canonical(document)):
            raise ValueError("fold digest mismatch")
        for kind in ("trend", "carry"):
            deployment = stage[kind + "_deployment"]
            metrics = deployment["metrics"]
            status = deployment["status"]
            if status not in ("BLOCKED", "ACTIVE", "NO_OPPORTUNITIES"):
                raise ValueError("unknown deployment status")
            check_curve(metrics, days, status != "ACTIVE")
            expected = {key: metrics[key] for key in ("total_return", "max_drawdown", "trades")}
            if fold[kind] != dict(expected, status=status):
                raise ValueError("deployment summary mismatch")
            window = stage[kind + "_window"]
            if window != {"oos_start": fold["start"], "oos_end": fold["end"], "oos_days": days}:
                raise ValueError("evaluation window mismatch")
    return {"status": "verified historical accounting", "folds": spec["folds"],
            "audits": audits, "curves": curves}
