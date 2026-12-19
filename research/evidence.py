"""Check the registered December studies against the local experiment store."""

import argparse
import json
from pathlib import Path

from research.archive import ROOT, STORE, digest, verify
from research.fetch_public_data import verify_snapshot

STUDIES = ("pilot-v1", "confirmation-v1", "history-v1", "history-v2")
SOURCE = "5a61d46c3ac8778b3d16a41ebdb7d40f3aab58ca"


def validate_run(directory: Path, summary: dict) -> None:
    for key in ("specification", "provenance", "metrics", "development", "failed"):
        if key in summary:
            actual = json.loads((directory / f"{key}.json").read_bytes())
            if actual != summary[key]:
                raise ValueError(f"{directory.name}: {key} differs from publication")
    status = directory / "status.json"
    if "failed" in summary:
        if status.exists():
            raise ValueError("failed run also marked complete")
        return
    if digest(status.read_bytes()) != summary["status_sha256"]:
        raise ValueError(f"{directory.name}: unregistered status manifest")
    verify(directory)


def validate(store: Path, reports: Path = ROOT / "reports") -> dict:
    studies = json.loads((reports / "registry.json").read_bytes())["studies"]
    records = {}
    for name in STUDIES:
        entry, = [row for row in studies if row["id"] == name]
        payload = (reports / f"{name}.json").read_bytes()
        if digest(payload) != entry["sha256"]:
            raise ValueError(f"{name}: summary hash mismatch")
        records[name] = json.loads(payload)
        validate_run(store / "experiments" / name, records[name])
    if records["confirmation-v1"]["specification"]["pilot_digest"] != records["pilot-v1"]["status_sha256"]:
        raise ValueError("wrong pilot for confirmation")
    identity = records["history-v2"]["dataset_id"]
    snapshot = verify_snapshot(store / "datasets" / identity)
    for name in ("history-v1", "history-v2"):
        metadata = json.loads((store / "experiments" / name / "dataset.json").read_bytes())
        if (metadata["dataset_id"] != identity or records[name]["dataset_id"] != identity
                or snapshot["dataset_id"] != identity or metadata["datasets"] != snapshot["datasets"]):
            raise ValueError(f"{name}: dataset mismatch")
    return records


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", type=Path, default=STORE)
    print("Verified registered records:", *validate(parser.parse_args().store))
