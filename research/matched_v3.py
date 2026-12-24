"""Matched V3: sequential spot, perpetual and settled funding observations."""

import json
from pathlib import Path

from research import matched, matched_v2
from research.archive import digest, experiment, filesystem_boundary, verify, write
from research.matched_common import incomplete_status as shared_incomplete_status
from research.matched_common import validate_specification
from research.observe import spot_symbol

STUDY = "matched_timing_v3"
PROTOCOL = "b49075e1a619433b689b796e335277c79b0ff889cda9a0bae321b99098aaf6b7"
STAGES = ("spot", "perp", "funding")


def specification(launch: int) -> dict:
    if digest(Path(__file__).with_name("MATCHED_PROTOCOL_V3.md").read_bytes()) != PROTOCOL:
        raise ValueError("matched V3 protocol changed")
    return {**matched_v2.specification(launch), "study": STUDY, "v3_protocol_sha256": PROTOCOL,
            "stages": list(STAGES)}


def schedule(spec: dict) -> list[int]:
    validate_specification(spec, specification, "matched V3 specification mismatch")
    return matched.schedule(matched.specification(spec["launch"]))


def load_slots(directory: Path, spec: dict) -> dict[int, dict]:
    return read_slots(directory, schedule(spec))


def read_slots(directory: Path, targets: list[int]) -> dict[int, dict]:
    records = {}
    for target in targets:
        record = json.loads((directory / f"slot-{target}.json").read_bytes())
        matched_v2.validate_slot(target, record, STAGES)
        if set(record) != {"started", "trace", "elapsed_ns", "sample" if "sample" in record else "error"}:
            raise ValueError("unexpected matched slot fields")
        for entry in record["trace"]:
            if set(entry) - {"stage", "elapsed_ns", "error"}:
                raise ValueError("unexpected matched trace fields")
        if "sample" in record:
            for response in record["sample"].values():
                if not isinstance(response, dict) or set(response) != {"sent", "received", "response"}:
                    raise ValueError("incomplete matched request record")
        records[target] = record
    return records


def analyze(directory: Path, spec: dict) -> dict:
    records = load_slots(directory, spec)
    symbol = spot_symbol(json.loads((directory / "metadata.json").read_bytes()))
    report = matched.comparisons(spec, records, symbol, include_context=False)
    return {**report, "timing": matched_v2.timing_summary(list(records.values()), STAGES)}


def capture(directory: Path) -> None:
    spec = specification(matched_v2.now_ms())
    with experiment(directory, spec):
        matched_v2.capture_targets(directory, schedule(spec), STAGES)
        write(directory / "matched.json", analyze(directory, spec))


def progress(directory: Path) -> dict:
    boundary = filesystem_boundary(directory)
    if boundary is not None:
        return boundary
    spec = json.loads((directory / "specification.json").read_bytes())
    targets = schedule(spec)
    if (directory / "status.json").exists():
        from research.matched_v2_audit import check_matched_v3

        verify(directory)
        return check_matched_v3(directory, spec)
    return shared_incomplete_status(directory, targets)


if __name__ == "__main__":
    args = matched_v2.arguments(__doc__)
    if args.status is not None:
        print(json.dumps(progress(args.status), indent=2))
    else:
        capture(args.out_dir)
