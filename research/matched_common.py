"""Shared plumbing for versioned matched research protocols."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from research.archive import canonical, failure_record, filesystem_boundary


SpecificationFactory = Callable[[int], dict]


def validate_specification(spec: dict, factory: SpecificationFactory, message: str) -> None:
    """Require a versioned protocol wrapper to match its canonical factory."""
    launch = spec.get("launch")
    if type(launch) is not int or canonical(spec) != canonical(factory(launch)):
        raise ValueError(message)


def incomplete_status(directory: Path, targets: list[int]) -> dict:
    """Report progress without treating an unverified archive as complete."""
    boundary = filesystem_boundary(directory)
    if boundary is not None:
        return boundary
    failed = directory / "failed.json"
    if failed.exists():
        record = failure_record(directory)
        return {"status": "failed", "error": record["error"]}
    pending = [
        target
        for target in targets
        if not (
            (slot := directory / f"slot-{target}.json").is_file()
            and not slot.is_symlink()
        )
    ]
    return {
        "status": "incomplete",
        "recorded_unverified": len(targets) - len(pending),
        "scheduled": len(targets),
        "next_missing_utc": datetime.fromtimestamp(
            pending[0] / 1000, timezone.utc
        ).isoformat() if pending else None,
    }
