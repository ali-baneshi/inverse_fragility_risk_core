"""Verify stored evidence and independently reconstruct paired point estimates."""

import argparse
import json
import math
import statistics
from pathlib import Path

from research.active import POLICIES, ExperimentSpec, analyze, stream
from research.archive import verify
from research.boundaries import STUDY as BOUNDARY_STUDY, check_boundaries
from research.clock_rehearsal import STUDY as CLOCK_STUDY, check_clock
from research.historical_verify import check_history
from research.matched import STUDY as MATCHED_STUDY, check_matched
from research.matched_v2 import STUDY as MATCHED_V2_STUDY
from research.matched_v2_audit import check_matched_v2, check_matched_v3
from research.matched_v3 import STUDY as MATCHED_V3_STUDY
from research.matched_v4 import STUDY as MATCHED_V4_STUDY
from research.matched_v4_audit import check_matched_v4
from research.matched_v4_24h import STUDY as MATCHED_V4_24H_STUDY
from research.matched_v4_24h_audit import check_matched_v4_24h
from research.observe import STUDY, check_observations
from research.settlements import STUDY as SETTLEMENT_STUDY, check_settlements


def check(directory: Path) -> dict:
    verify(directory)
    specification = json.loads((directory / "specification.json").read_bytes())
    if specification.get("study") == CLOCK_STUDY or "suspend_limit_ns" in specification:
        return check_clock(directory, specification)
    if (specification.get("study") == MATCHED_V4_24H_STUDY
            or "v4_24h_protocol_sha256" in specification):
        return check_matched_v4_24h(directory, specification)
    if specification.get("study") == MATCHED_V4_STUDY or "v4_protocol_sha256" in specification:
        return check_matched_v4(directory, specification)
    if specification.get("study") == MATCHED_V3_STUDY or "v3_protocol_sha256" in specification:
        return check_matched_v3(directory, specification)
    if specification.get("study") == MATCHED_STUDY:
        return check_matched(directory, specification)
    if specification.get("study") == MATCHED_V2_STUDY:
        return check_matched_v2(directory, specification)
    if specification.get("study") == BOUNDARY_STUDY:
        return check_boundaries(directory, specification)
    if specification.get("study") == SETTLEMENT_STUDY:
        return check_settlements(directory, specification)
    if specification.get("study") == STUDY:
        return check_observations(directory, specification)
    if specification.get("study") == "expanding_v2":
        return check_history(directory, specification)
    if "spec" not in specification:
        return {"status": "verified artifacts"}
    spec = ExperimentSpec(**specification["spec"])
    groups = []
    differences = []
    for number in range(spec.groups):
        group = json.loads((directory / f"group-{number:04d}.json").read_bytes())
        if group["index"] != number or group["training"] != stream(spec, number, "training"):
            raise ValueError("group identity mismatch")
        for index, path in enumerate(group["paths"]):
            if path["seed"] != stream(spec, number, "evaluation", index):
                raise ValueError("path identity mismatch")
            policies = path["policies"]
            if set(policies) != set(POLICIES) or policies["cash"]["final_equity"] != specification["initial"]:
                raise ValueError("policy coverage mismatch")
            if not group["plan"]["deploy"] and policies["deployment"] != policies["cash"]:
                raise ValueError("blocked policy participated")
            for row in policies.values():
                if sum(row["actions"].values()) != spec.steps:
                    raise ValueError("incomplete decisions")
            differences.append(policies["kernel"]["max_drawdown"] - policies["matched"]["max_drawdown"])
        groups.append(group)
    recorded = json.loads((directory / "metrics.json").read_bytes())
    if not math.isclose(recorded["drawdown_pp"], 100 * statistics.fmean(differences), abs_tol=1e-10):
        raise ValueError("paired mean mismatch")
    if recorded != analyze(groups, spec):
        raise ValueError("stored summary differs from reconstructed outcomes")
    return {"status": "verified", "paths": len(differences), "drawdown_pp": recorded["drawdown_pp"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    print(json.dumps(check(parser.parse_args().directory)))
