"""Independent verification for the fixed 24-hour matched V4 protocol."""

from pathlib import Path

from research import matched_v4_24h
from research.matched_v4_audit import _check_matched, _reconcile


def reconcile(directory: Path, spec: dict, report: dict) -> None:
    _reconcile(
        directory,
        spec,
        report,
        matched_v4_24h,
        matched_v4_24h.schedule,
        matched_v4_24h.BLOCKS,
        matched_v4_24h.BLOCK_HOURS,
        matched_v4_24h.MIN_PAIRS,
        matched_v4_24h.TARGETS,
        "matched V4-24h",
    )


def check_matched_v4_24h(directory: Path, spec: dict) -> dict:
    return _check_matched(
        directory,
        spec,
        matched_v4_24h,
        matched_v4_24h.schedule,
        matched_v4_24h.BLOCKS,
        matched_v4_24h.BLOCK_HOURS,
        matched_v4_24h.MIN_PAIRS,
        matched_v4_24h.TARGETS,
        "matched V4-24h",
    )
