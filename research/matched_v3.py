"""Matched V3: sequential spot, perpetual and settled funding observations."""

import json
from pathlib import Path

from research import matched, matched_v2
from research.archive import canonical, digest, experiment, write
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
    if canonical(spec) != canonical(specification(spec["launch"])):
        raise ValueError("matched V3 specification mismatch")
    return matched.schedule(matched.specification(spec["launch"]))


def load_slots(directory: Path, spec: dict) -> dict[int, dict]:
    records = {}
    for target in schedule(spec):
        record = json.loads((directory / f"slot-{target}.json").read_bytes())
        matched_v2.validate_slot(target, record, STAGES)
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
