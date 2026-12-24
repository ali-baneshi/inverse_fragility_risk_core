"""Exclusive experiment directories, source provenance and evidence digests."""

from __future__ import annotations

import hashlib
import json
import platform
import subprocess
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from inverse_fragility.json_utils import json_safe

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT / "research_store"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def write(path: Path, value: Any) -> None:
    with path.open("xb") as stream:
        stream.write(canonical(json_safe(value)) + b"\n")


def failure_record(directory: Path) -> dict[str, Any]:
    """Read a failure manifest without leaking parser or shape errors."""
    try:
        record = json.loads((Path(directory) / "failed.json").read_bytes())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {"status": "failed", "error": "invalid failure manifest"}
    if not isinstance(record, dict) or not isinstance(record.get("error"), str):
        return {"status": "failed", "error": "invalid failure manifest"}
    return {**record, "status": "failed"}


def filesystem_boundary(directory: Path) -> dict[str, Any] | None:
    """Reject archive roots and entries that could escape ordinary files."""
    directory = Path(directory)
    if directory.is_symlink():
        return {"status": "missing", "reason": "path is a symbolic link"}
    if not directory.exists():
        return {"status": "missing", "reason": "directory does not exist"}
    if not directory.is_dir():
        return {"status": "missing", "reason": "path is not a directory"}
    for path in directory.rglob("*"):
        if path.is_symlink():
            return {"status": "incomplete", "reason": "symbolic links are not supported"}
        if not path.is_dir() and not path.is_file():
            return {"status": "incomplete", "reason": "non-regular archive entry"}
    return None


def classify(directory: Path) -> dict[str, Any]:
    """Classify an experiment without treating a missing manifest as success."""
    directory = Path(directory)
    boundary = filesystem_boundary(directory)
    if boundary is not None:
        return boundary
    failed = directory / "failed.json"
    if failed.exists():
        return {"status": "failed", "manifest": "failed.json"}
    status = directory / "status.json"
    if status.exists():
        try:
            record = json.loads(status.read_bytes())
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return {"status": "incomplete", "reason": "invalid status manifest"}
        if (isinstance(record, dict) and record.get("status") == "complete"
                and isinstance(record.get("sha256"), dict)):
            return {"status": "complete", "manifest": "status.json"}
        return {"status": "incomplete", "manifest": "status.json"}
    if any(directory.iterdir()):
        return {
            "status": "incomplete",
            "reason": "completion manifest missing; likely interrupted",
        }
    return {"status": "empty", "reason": "directory has no artifacts"}


def provenance(active: bool = False) -> dict[str, Any]:
    try:
        revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT,
                                           stderr=subprocess.DEVNULL, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        revision = None
    files = [path for name in ("inverse_fragility", "research", "examples")
             for path in (ROOT / name).glob("*.py")]
    files.extend((ROOT / "research").glob("*.md"))
    if active:
        files = [path for path in files if path.name in {
            "active.py", "archive.py", "calibration.py", "economics.py", "ACTIVE_PROTOCOL.md",
            "risk_core.py", "deployment.py", "json_utils.py", "xray.py", "__init__.py",
        }]
    return {"revision": revision, "python": platform.python_version(),
            "implementation": platform.python_implementation(),
            "source_sha256": {str(path.relative_to(ROOT)): digest(path.read_bytes()) for path in files}}


@contextmanager
def experiment(directory: Path, spec: dict[str, Any], *, allow_empty: bool = False) -> Iterator[Path]:
    directory.mkdir(parents=True, exist_ok=allow_empty)
    if any(directory.iterdir()):
        raise FileExistsError(f"experiment directory is not empty: {directory}")
    write(directory / "specification.json", spec)
    try:
        active = 'spec' in spec
        origin = provenance(active)
        write(directory / "provenance.json", origin)
        yield directory
        if provenance(active) != origin:
            raise RuntimeError("source changed during experiment")
        outputs = {str(path.relative_to(directory)): digest(path.read_bytes())
                   for path in directory.rglob("*") if path.is_file() and not path.name.endswith(".lock")}
        write(directory / "status.json", {"status": "complete", "sha256": outputs})
    except BaseException as error:
        write(directory / "failed.json", {"status": "failed", "error": type(error).__name__, "detail": str(error)})
        raise


def verify(directory: Path) -> None:
    classification = classify(directory)
    if classification["status"] != "complete":
        reason = classification.get("reason", classification["status"])
        raise ValueError(f"incomplete experiment: {reason}")
    record = json.loads((directory / "status.json").read_bytes())
    if (not isinstance(record, dict) or record.get("status") != "complete"
            or not isinstance(record.get("sha256"), dict)
            or (directory / "failed.json").exists()):
        raise ValueError("incomplete experiment")
    actual = {str(path.relative_to(directory)): digest(path.read_bytes())
              for path in directory.rglob("*") if path.is_file() and path != directory / "status.json"
              and not path.name.endswith(".lock")}
    if not actual or actual != record["sha256"]:
        raise ValueError("experiment artifact mismatch")
