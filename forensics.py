"""Post-Flight Forensics: analyzes append-only audit.jsonl logs from SidecarEngine."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional


def _is_sha256(value: object) -> bool:
    if not isinstance(value, str) or len(value) != 64:
        return False
    try:
        int(value, 16)
    except ValueError:
        return False
    return True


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
    expected_prev = "0" * 64
    chain_valid = True
    tamper_line: Optional[int] = None

    with open(audit_path, "r", encoding="utf-8") as f:
        for idx, line in enumerate(f, start=1):
            line = line.strip()
            if not line:
                continue
            total_events += 1
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                if chain_valid:
                    chain_valid = False
                    tamper_line = idx
                continue
            if not isinstance(rec, dict):
                if chain_valid:
                    chain_valid = False
                    tamper_line = idx
                continue

            # Verify SHA-256 tamper-evident hash chain
            rec_hash = rec.get("hash")
            rec_prev = rec.get("prev_hash")
            if not _is_sha256(rec_hash) or not _is_sha256(rec_prev):
                if chain_valid:
                    chain_valid = False
                    tamper_line = idx
            elif chain_valid:
                body_copy = {k: v for k, v in rec.items() if k != "hash"}
                recomputed = hashlib.sha256(
                    json.dumps(body_copy, sort_keys=True, ensure_ascii=False).encode("utf-8")
                ).hexdigest()
                if rec_prev != expected_prev or recomputed != rec_hash:
                    chain_valid = False
                    tamper_line = idx
            if _is_sha256(rec_hash):
                expected_prev = rec_hash

            ev = rec.get("event")

            if ev == "evaluate":
                total_evals += 1
                intent = rec["intent"]
                dec = rec["decision"]
                act = dec["action"]
                rsn = dec["reason"]
                actions[act] += 1
                reasons[rsn] += 1
                if not intent.get("reduce_only", False):
                    desired_sum += float(intent.get("desired_notional", 0.0))
                    approved_sum += float(dec.get("approved_notional", 0.0))
                if rsn == "RECONCILIATION_MISMATCH_HALT":
                    recon_halts += 1
                elif rsn == "STALE_TELEMETRY_LEASE_EXPIRED":
                    stale_rejects += 1
                elif act == "CANARY":
                    canary_triggers += 1

            elif ev == "fill":
                pnl_sum += float(rec.get("realized_pnl", 0.0))

            elif ev == "config":
                status = str(rec.get("status", ""))
                if status.startswith("TIMELOCKED_"):
                    loosen_attempts += 1
                elif status == "APPLIED_IMMEDIATELY":
                    tighten_count += 1

    shaved = ((desired_sum - approved_sum) / desired_sum * 100.0) if desired_sum > 0 else 0.0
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
    )


def print_report(rep: ForensicsReport) -> None:
    print("=== POST-FLIGHT RISK FORENSICS ===")
    chain_msg = f"VERIFIED (head={rep.head_hash[:12]}...)" if rep.chain_valid else f"TAMPERED at line #{rep.tamper_line}!"
    print(f"Audit Hash Chain        : {chain_msg}")
    print(f"Total Audit Events      : {rep.total_events} ({rep.total_evaluations} trade evaluations)")
    print(f"Action Breakdown        : {rep.actions}")
    print(f"Top Gate Reasons        : {rep.reasons}")
    print(f"Notional Requested/Appr : ${rep.total_desired_notional:,.2f} -> ${rep.total_approved_notional:,.2f} ({rep.risk_shaved_pct:.1f}% risk shaved)")
    print(f"Net Realized PnL        : ${rep.realized_pnl_total:+,.2f}")
    print(f"Infra / Health Alerts   : stale_rejects={rep.stale_rejects}, recon_halts={rep.recon_halts}, canary_evals={rep.canary_triggers}")
    print(f"Operator Discipline     : loosen_attempts(timelocked)={rep.config_loosen_attempts}, tighten_applied={rep.config_tighten_count}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Post-Flight Forensics analyzer for RiskCore audit.jsonl")
    parser.add_argument("audit_log", help="Path to audit.jsonl")
    args = parser.parse_args()
    rep = analyze_audit_log(Path(args.audit_log))
    print_report(rep)


if __name__ == "__main__":
    main()
