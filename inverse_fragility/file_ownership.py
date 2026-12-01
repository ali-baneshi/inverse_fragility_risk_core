"""Exclusive ownership of persistent risk state and audit files."""

from __future__ import annotations

import fcntl
from contextlib import ExitStack
from pathlib import Path
from typing import Iterable


class OwnershipError(RuntimeError):
    """A risk file is already owned by another engine or command."""


def acquire_file_ownership(paths: Iterable[Path]) -> ExitStack:
    resources = {Path(path).resolve() for path in paths}
    if any(path.name.endswith(".lock") for path in resources):
        raise ValueError("risk state and audit paths must not end in .lock")
    lock_paths = {path.with_name(path.name + ".lock") for path in resources}
    if resources & lock_paths:
        raise ValueError("state and audit paths cannot also be ownership lock paths")
    stack = ExitStack()
    try:
        for path in sorted(lock_paths):
            path.parent.mkdir(parents=True, exist_ok=True)
            handle = stack.enter_context(path.open("a+", encoding="utf-8"))
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise OwnershipError(f"risk state or audit is locked: {path}") from exc
    except BaseException:
        stack.close()
        raise
    return stack
