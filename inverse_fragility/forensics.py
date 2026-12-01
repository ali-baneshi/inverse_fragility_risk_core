"""Post-Flight Forensics: analyzes append-only audit.jsonl logs from SidecarEngine."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional

from inverse_fragility.json_utils import reject_duplicate_keys


def _is_sha256(value: object) -> bool:
    return (isinstance(value, str) and len(value) == 64
            and all(character in "0123456789abcdef" for character in value))


def _finite_number(value: object) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _reject_nonfinite(value: str) -> object:
    raise ValueError(f"non-finite JSON constant: {value}")


@dataclass(frozen=True)
class ForensicsReport:
    total_events: int
    total_evaluations: int
    actions: Dict[str, int]
    reasons: Dict[str, int]
    total_desired_notional: float
    total_approved_notional: float
    risk_shaved_pct: float
    realized_pnl_total: float
    canary_triggers: int
    recon_halts: int
    stale_rejects: int
    config_loosen_attempts: int
    config_tighten_count: int
    chain_valid: bool
    head_hash: str
    tamper_line: Optional[int] = None
    rejected_events: int = 0
    clock_skew_rejects: int = 0
    blank_lines: int = 0
    canary_fill_entries: int = 0
    sizing_shaved_pct: float = 0.0
    total_rejected_notional: float = 0.0
    fault_halts: int = 0
    fault_acknowledgements: int = 0
    capital_flows: int = 0
    config_activations: int = 0
    head_state_hash: Optional[str] = None
    numeric_errors: int = 0


def analyze_audit_log(audit_path: Path) -> ForensicsReport:
    actions: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    total_events = 0
    total_evals = 0
    desired_sum = 0.0
    approved_sum = 0.0
    pnl_sum = 0.0
    canary_triggers = 0
    recon_halts = 0
    stale_rejects = 0
    loosen_attempts = 0
    tighten_count = 0
    rejected_events = 0
    clock_skew_rejects = 0
    blank_lines = 0
    canary_fill_entries = 0
    sizing_desired = 0.0
    sizing_approved = 0.0
    rejected_notional = 0.0
    fault_halts = 0
    fault_acknowledgements = 0
    capital_flows = 0
    config_activations = 0
    last_canary: Dict[str, bool] = {}
    canary_observed: set[str] = set()
    expected_prev = "0" * 64
    chain_valid = True
    tamper_line: Optional[int] = None
    head_state_hash: Optional[str] = None
    numeric_errors = 0

    def add_finite(total: float, amount: float) -> float:
        nonlocal numeric_errors
        result = total + amount
        if not math.isfinite(result):
            numeric_errors += 1
            return total
        return result

    def shaved_percent(desired: float, approved: float) -> float:
        nonlocal numeric_errors
        if desired <= 0:
            return 0.0
        result = (desired - approved) / desired * 100.0
        if not math.isfinite(result):
            numeric_errors += 1
            return 0.0
        return result

    with open(audit_path, "r", encoding="utf-8") as f:
        for idx, line in enumerate(f, start=1):
            raw_line = line.rstrip("\r\n")
            line = raw_line.strip()
            if not line:
                blank_lines += 1
                if chain_valid:
                    chain_valid = False
                    tamper_line = idx
                continue
            total_events += 1
            try:
                rec = json.loads(
                    line,
                    object_pairs_hook=reject_duplicate_keys,
                    parse_constant=_reject_nonfinite,
                )
            except (json.JSONDecodeError, ValueError):
                if chain_valid:
                    chain_valid = False
                    tamper_line = idx
                continue
            if not isinstance(rec, dict):
                if chain_valid:
                    chain_valid = False
                    tamper_line = idx
                continue

            if chain_valid:
                try:
                    canonical_line = json.dumps(
                        rec,
                        sort_keys=True,
                        ensure_ascii=False,
                        allow_nan=False,
                    )
                except (TypeError, ValueError):
                    chain_valid = False
                    tamper_line = idx
                else:
                    if canonical_line != raw_line:
                        chain_valid = False
                        tamper_line = idx

            # Verify SHA-256 tamper-evident hash chain
            rec_hash = rec.get("hash")
            rec_prev = rec.get("prev_hash")
            if not _is_sha256(rec_hash) or not _is_sha256(rec_prev):
                if chain_valid:
                    chain_valid = False
                    tamper_line = idx
            elif chain_valid:
                body_copy = {k: v for k, v in rec.items() if k != "hash"}
                try:
                    canonical = json.dumps(
                        body_copy,
                        sort_keys=True,
                        ensure_ascii=False,
                        allow_nan=False,
                    ).encode("utf-8")
                except (TypeError, ValueError):
                    chain_valid = False
                    tamper_line = idx
                else:
                    recomputed = hashlib.sha256(canonical).hexdigest()
                    if rec_prev != expected_prev or recomputed != rec_hash:
                        chain_valid = False
                        tamper_line = idx
            if _is_sha256(rec_hash):
                expected_prev = rec_hash
            state_hash = rec.get("state_hash")
            head_state_hash = state_hash if _is_sha256(state_hash) else None

            ev = rec.get("event")
            if isinstance(ev, str) and ev.endswith("_rejected"):
                rejected_events += 1
            if ev == "fault_marked" or rec.get("fault_entered") is True:
                fault_halts += 1
            activation = rec.get("config_activation")
            if ev in ("config", "snapshot") and isinstance(activation, dict):
                previous, new = activation.get("previous"), activation.get("new")
                if isinstance(previous, dict) and isinstance(new, dict) and previous != new:
                    config_activations += 1

            if ev == "evaluate":
                total_evals += 1
                intent = rec.get("intent")
                dec = rec.get("decision")
                act = dec.get("action") if isinstance(dec, dict) else None
                rsn = dec.get("reason") if isinstance(dec, dict) else None
                if act == "CANARY" and isinstance(intent, dict):
                    eval_sid = intent.get("strategy_id")
                    if isinstance(eval_sid, str):
                        canary_observed.add(eval_sid)
                        last_canary[eval_sid] = True
                if isinstance(act, str):
                    actions[act] += 1
                if isinstance(rsn, str):
                    reasons[rsn] += 1
                if isinstance(intent, dict) and isinstance(dec, dict):
                    reduce_only = intent.get("reduce_only", False)
                    if isinstance(reduce_only, bool) and not reduce_only:
                        desired = _finite_number(intent.get("desired_notional"))
                        approved = _finite_number(dec.get("approved_notional"))
                        if (desired is not None and desired > 0 and approved is not None
                                and 0 <= approved <= desired and (approved == 0) == (act == "REJECT")
                                and act in ("REJECT", "ALLOW", "RESIZE", "CANARY")):
                            desired_sum = add_finite(desired_sum, desired)
                            approved_sum = add_finite(approved_sum, approved)
                            if act == "REJECT":
                                rejected_notional = add_finite(rejected_notional, desired)
                            else:
                                sizing_desired = add_finite(sizing_desired, desired)
                                sizing_approved = add_finite(sizing_approved, approved)
                        else:
                            numeric_errors += 1
                    elif not isinstance(reduce_only, bool):
                        numeric_errors += 1
                else:
                    numeric_errors += 1
                if rsn == "RECONCILIATION_MISMATCH_HALT":
                    recon_halts += 1
                elif rsn == "STALE_TELEMETRY_LEASE_EXPIRED":
                    stale_rejects += 1
                elif rsn == "CLOCK_SKEW_DETECTED":
                    clock_skew_rejects += 1
                elif act == "CANARY":
                    canary_triggers += 1

            elif ev == "fill":
                pnl = _finite_number(rec.get("realized_pnl"))
                if pnl is not None:
                    pnl_sum = add_finite(pnl_sum, pnl)
                else:
                    numeric_errors += 1
                sid = rec.get("strategy_id")
                in_canary = rec.get("in_canary")
                if isinstance(sid, str) and isinstance(in_canary, bool):
                    previous = last_canary.get(sid)
                    # A sleeve registered in this log starts outside Canary, so
                    # the first fill that flips it counts as an entry.  Without
                    # a register event (log started mid-life) a fill is only an
                    # entry if no earlier CANARY evaluation already showed the
                    # sleeve inside probation.
                    if in_canary and (previous is False or rec.get("canary_entered_by") == "fill"):
                        canary_fill_entries += 1
                    last_canary[sid] = in_canary

            elif ev == "snapshot":
                sleeve_canary = rec.get("sleeve_canary")
                if isinstance(sleeve_canary, dict):
                    for sid, in_canary in sleeve_canary.items():
                        if isinstance(sid, str) and isinstance(in_canary, bool):
                            last_canary[sid] = in_canary

            elif ev == "register_sleeve":
                sid = rec.get("strategy_id")
                if isinstance(sid, str):
                    last_canary[sid] = False
                    canary_observed.discard(sid)

            elif ev == "config":
                raw_status = rec.get("status")
                status = raw_status if isinstance(raw_status, str) else ""
                if status.startswith("TIMELOCKED_"):
                    loosen_attempts += 1
                elif (status == "APPLIED_IMMEDIATELY" and rec.get("updates") != {}
                      and rec.get("config_changed") is not False):
                    tighten_count += 1

            elif ev == "acknowledge_fault":
                fault_acknowledgements += 1

            elif ev == "capital_flow":
                capital_flows += 1

    shaved = shaved_percent(desired_sum, approved_sum)
    sizing_shaved = shaved_percent(sizing_desired, sizing_approved)
    return ForensicsReport(
        total_events=total_events,
        total_evaluations=total_evals,
        actions=dict(actions),
        reasons=dict(reasons),
        total_desired_notional=round(desired_sum, 2),
        total_approved_notional=round(approved_sum, 2),
        risk_shaved_pct=round(shaved, 1),
        realized_pnl_total=round(pnl_sum, 2),
        canary_triggers=canary_triggers,
        recon_halts=recon_halts,
        stale_rejects=stale_rejects,
        config_loosen_attempts=loosen_attempts,
        config_tighten_count=tighten_count,
        chain_valid=chain_valid,
        head_hash=expected_prev,
        tamper_line=tamper_line,
        rejected_events=rejected_events,
        clock_skew_rejects=clock_skew_rejects,
        blank_lines=blank_lines,
        canary_fill_entries=canary_fill_entries,
        sizing_shaved_pct=round(sizing_shaved, 1),
        total_rejected_notional=round(rejected_notional, 2),
        fault_halts=fault_halts,
        fault_acknowledgements=fault_acknowledgements,
        capital_flows=capital_flows,
        config_activations=config_activations,
        head_state_hash=head_state_hash,
        numeric_errors=numeric_errors,
    )


def print_report(rep: ForensicsReport) -> None:
    print("=== POST-FLIGHT RISK FORENSICS ===")
    chain_msg = (f"TAMPERED at line #{rep.tamper_line}!" if not rep.chain_valid else
                 f"VERIFIED (head={rep.head_hash[:12]}...)" if rep.total_events else "EMPTY (no audit events)")
    print(f"Audit Hash Chain        : {chain_msg}")
    print(f"Head State Hash         : {rep.head_state_hash or 'unavailable'}")
    print(f"Total Audit Events      : {rep.total_events} ({rep.total_evaluations} trade evaluations)")
    print(f"Action Breakdown        : {rep.actions}")
    print(f"Top Gate Reasons        : {rep.reasons}")
    if rep.numeric_errors:
        print(f"Numeric Metrics         : INCOMPLETE ({rep.numeric_errors} invalid values or overflows)")
    else:
        print(f"Notional Requested/Appr : ${rep.total_desired_notional:,.2f} -> ${rep.total_approved_notional:,.2f} ({rep.risk_shaved_pct:.1f}% risk shaved)")
        print(
            f"Sizing Shave / Rejects  : {rep.sizing_shaved_pct:.1f}% sizing shaved; "
            f"${rep.total_rejected_notional:,.2f} rejected notional"
        )
        print(f"Net Realized PnL        : ${rep.realized_pnl_total:+,.2f}")
    print(
        "Infra / Health Alerts   : "
        f"stale_rejects={rep.stale_rejects}, recon_halts={rep.recon_halts}, "
        f"clock_skew_rejects={rep.clock_skew_rejects}, "
        f"canary_evals={rep.canary_triggers}, "
        f"canary_fill_entries={rep.canary_fill_entries}, "
        f"blank_lines={rep.blank_lines}"
    )
    print(f"Rejected Requests       : {rep.rejected_events}")
    print(f"Operator Discipline     : loosen_attempts(timelocked)={rep.config_loosen_attempts}, tighten_applied={rep.config_tighten_count}")
    print(
        "Operational Accounting  : "
        f"fault_halts={rep.fault_halts}, "
        f"fault_acknowledgements={rep.fault_acknowledgements}, "
        f"capital_flows={rep.capital_flows}, "
        f"config_activations={rep.config_activations}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Post-Flight Forensics analyzer for RiskCore audit.jsonl")
    parser.add_argument("audit_log", help="Path to audit.jsonl")
    args = parser.parse_args()
    rep = analyze_audit_log(Path(args.audit_log))
    print_report(rep)
    if not rep.chain_valid or rep.numeric_errors:
        sys.exit(1)
    if not rep.total_events:
        sys.exit(2)


if __name__ == "__main__":
    main()
