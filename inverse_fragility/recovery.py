"""Read-only reconciliation of stopped paper sessions. Never authorizes restart."""

import argparse
import hashlib
import json
import math
from pathlib import Path

from inverse_fragility.forensics import analyze_audit_log
from inverse_fragility.json_utils import reject_duplicate_keys, reject_nonfinite_constant
from inverse_fragility.sidecar import _state_digest


def evidence(directory: Path) -> dict:
    hashes = {}
    for name in ("ticks.jsonl", "execution.jsonl", "live_run_summary.json", "trades.jsonl"):
        path = directory / name
        if not path.exists() and name in ("execution.jsonl", "trades.jsonl"):
            continue
        digest = hashlib.sha256()
        with path.open("rb") as source:
            for block in iter(lambda: source.read(65536), b""):
                digest.update(block)
        hashes[name] = digest.hexdigest()
    return hashes


def read_record(path: Path) -> dict:
    return json.loads(path.read_bytes(), object_pairs_hook=reject_duplicate_keys,
                      parse_constant=reject_nonfinite_constant)


def reconcile(directory: Path) -> dict:
    checkpoint = read_record(directory / "broker.json")
    if checkpoint["phase"] != "finished" or checkpoint["error"] is not None:
        raise ValueError("interrupted or failed paper session")
    if checkpoint["evidence"] != evidence(directory):
        raise ValueError("paper evidence changed")
    audit = analyze_audit_log(directory / "audit.jsonl")
    state = read_record(directory / "state.json")
    head = state.pop("_sidecar")["last_audit_hash"]
    if (not audit.chain_valid or not audit.total_events or audit.numeric_errors
            or head != checkpoint["audit_head"] or head != audit.head_hash
            or audit.head_state_hash != _state_digest(state)):
        raise ValueError("audit and state disagree")
    broker = checkpoint["broker"]
    if (broker["position"] is not None or checkpoint["pending_action"] is not None
            or state["positions"] or state["in_flight"] or state["fault_halted"] or state["recon_mismatch"]):
        raise ValueError("unresolved paper risk")
    account = state["sleeves"][checkpoint["strategy_id"]]
    if not math.isclose(account["equity"], broker["cash"], rel_tol=0, abs_tol=1e-8):
        raise ValueError("broker cash differs from sleeve")
    if state["close_streams"][checkpoint["producer"]]["sequence"] != checkpoint["sequence"]:
        raise ValueError("close sequence mismatch")
    return {"status": "flat", "audit_head": head, "resume_allowed": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    try:
        print(json.dumps(reconcile(parser.parse_args().directory)))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError, OverflowError) as error:
        parser.exit(1, f"UNRESOLVED: {error}\n")
