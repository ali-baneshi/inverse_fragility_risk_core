"""Continuous 24-hour measurement-window replication of the matched study."""

import json
from pathlib import Path

from research import matched_v2, matched_v3, matched_v4
from research.archive import digest, experiment, filesystem_boundary, verify, write
from research.matched_common import incomplete_status as shared_incomplete_status

STUDY = "matched_timing_v4_24h"
PROTOCOL = "55424bdc10b54afbb5e21d66a9c70684ef483202f61e781cce4a7938d4259113"
BLOCKS = 4
BLOCK_HOURS = 6
MIN_PAIRS = 5
TARGETS = 241


def specification(launch: int) -> dict:
    if digest(Path(__file__).with_name("MATCHED_PROTOCOL_V4_24H.md").read_bytes()) != PROTOCOL:
        raise ValueError("matched V4-24h protocol changed")
    return {
        **matched_v3.specification(launch),
        "study": STUDY,
        "v4_protocol_sha256": matched_v4.PROTOCOL,
        "v4_24h_protocol_sha256": PROTOCOL,
        "hours": BLOCKS * BLOCK_HOURS,
        "blocks": BLOCKS,
        "block_hours": BLOCK_HOURS,
        "min_primary_pairs_per_block": MIN_PAIRS,
    }


def schedule(spec: dict) -> list[int]:
    return matched_v4._schedule(
        spec, specification, TARGETS, "matched V4-24h specification mismatch"
    )


def analyze(directory: Path, spec: dict) -> dict:
    return matched_v4._analyze(directory, spec, schedule, BLOCKS, BLOCK_HOURS, MIN_PAIRS)


def capture(directory: Path) -> None:
    spec = specification(matched_v2.now_ms())
    with experiment(directory, spec):
        matched_v2.capture_targets(directory, schedule(spec), matched_v3.STAGES)
        write(directory / "matched.json", analyze(directory, spec))


def progress(directory: Path) -> dict:
    boundary = filesystem_boundary(directory)
    if boundary is not None:
        return boundary
    spec = json.loads((directory / "specification.json").read_bytes())
    targets = schedule(spec)
    if (directory / "status.json").exists():
        from research.matched_v4_24h_audit import check_matched_v4_24h

        verify(directory)
        return check_matched_v4_24h(directory, spec)
    return shared_incomplete_status(directory, targets)


if __name__ == "__main__":
    args = matched_v2.arguments(__doc__)
    if args.status is not None:
        print(json.dumps(progress(args.status), indent=2))
    else:
        capture(args.out_dir)
