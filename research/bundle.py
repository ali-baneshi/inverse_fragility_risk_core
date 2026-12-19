"""Export the December evidence and matching completed-study sources."""

import argparse
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from research.archive import ROOT, STORE, digest
from research.evidence import SOURCE, STUDIES, validate


def collect(store: Path) -> dict[str, bytes]:
    records = validate(store)
    members = {"reports/registry.json": (ROOT / "reports/registry.json").read_bytes()}
    for name in STUDIES:
        members[f"reports/{name}.json"] = (ROOT / "reports" / f"{name}.json").read_bytes()
        directory = store / "experiments" / name
        if "failed" in records[name]:
            files = ["specification.json", "provenance.json", "dataset.json", "failed.json"]
        else:
            manifest = json.loads((directory / "status.json").read_bytes())
            files = ["status.json", *manifest["sha256"]]
            for path, expected in records[name]["provenance"]["source_sha256"].items():
                key = f"source/{path}"
                if key not in members:
                    members[key] = subprocess.check_output(["git", "show", f"{SOURCE}:{path}"], cwd=ROOT)
                if digest(members[key]) != expected:
                    raise ValueError(f"source mismatch: {name} {path}")
        for filename in files:
            members[f"experiments/{name}/{filename}"] = (directory / filename).read_bytes()
    dataset = store / "datasets" / records["history-v2"]["dataset_id"]
    manifest = json.loads((dataset / "manifest.json").read_bytes())
    for filename in ["manifest.json", *manifest["datasets"]]:
        members[f"datasets/{dataset.name}/{filename}"] = (dataset / filename).read_bytes()
    return members


def export(store: Path, output: Path) -> str:
    members = collect(store)
    with TemporaryDirectory(dir=output.parent) as temporary:
        staging = Path(temporary)
        archive = staging / "evidence.zip"
        with ZipFile(archive, "x") as bundle:
            for name, payload in sorted(members.items()):
                bundle.writestr(ZipInfo(name), payload, compress_type=ZIP_DEFLATED)
        with ZipFile(archive) as bundle:
            bundle.extractall(staging)
        validate(staging, staging / "reports")
        checksum = digest(archive.read_bytes())
        output.hardlink_to(archive)
        return checksum


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", type=Path, default=STORE)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(export(args.store, args.output), args.output)
