"""Export and rehearse restoration of the pinned December matched V3 run."""

import argparse
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from research.archive import STORE, digest, verify

MANIFEST = "094979c43ad1f35fff5e9bf76c0f1c2646a41605136408d2b775ef57fb3fe9a4"


def collect(store: Path) -> dict[str, bytes]:
    directory = store / "experiments" / "matched-v3"
    status = (directory / "status.json").read_bytes()
    if digest(status) != MANIFEST:
        raise ValueError("unexpected V3 completion manifest")
    verify(directory)
    members = {"experiments/matched-v3/status.json": status}
    for name, checksum in json.loads(status)["sha256"].items():
        payload = (directory / name).read_bytes()
        if digest(payload) != checksum:
            raise ValueError(f"V3 evidence changed: {name}")
        members[f"experiments/matched-v3/{name}"] = payload
    origin = json.loads(members["experiments/matched-v3/provenance.json"])
    for name, checksum in origin["source_sha256"].items():
        payload = (store / "source-0f4a4e9" / name).read_bytes()
        if digest(payload) != checksum:
            raise ValueError(f"V3 source mismatch: {name}")
        members[f"source-0f4a4e9/{name}"] = payload
    return members


def export(store: Path, output: Path) -> str:
    if output.resolve().is_relative_to((store / "experiments").resolve()) or output.resolve().is_relative_to(
            (store / "source-0f4a4e9").resolve()):
        raise ValueError("keep the recovery bundle outside evidence and frozen source")
    members = collect(store)
    with TemporaryDirectory(dir=output.parent) as temporary:
        staging = Path(temporary)
        archive = staging / "matched-v3.zip"
        with ZipFile(archive, "x") as bundle:
            for name, payload in sorted(members.items()):
                bundle.writestr(ZipInfo(name), payload, compress_type=ZIP_DEFLATED)
        with ZipFile(archive) as bundle:
            bundle.extractall(staging)
        if collect(staging) != members:
            raise ValueError("V3 restore mismatch")
        result = subprocess.check_output(
            [sys.executable, "-E", "-s", "-B", "-m", "research.verify", "../experiments/matched-v3"],
            cwd=staging / "source-0f4a4e9")
        if json.loads(result)["status"] != "verified matched V3 windows":
            raise ValueError("V3 restore verification failed")
        checksum = digest(archive.read_bytes())
        output.hardlink_to(archive)
        return checksum


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", type=Path, default=STORE)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(export(args.store, args.output), args.output)
