"""Exclusive ownership of persistent risk state and audit files."""

from __future__ import annotations

import errno
import fcntl
import os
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
            try:
                fd = os.open(
                    path,
                    os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
                    0o600,
                )
            except OSError as exc:
                if exc.errno == errno.ELOOP:
                    raise OwnershipError(
                        f"ownership lock must not be a symbolic link: {path}"
                    ) from exc
                raise
            try:
                handle = os.fdopen(fd, "a+", encoding="utf-8")
            except BaseException:
                os.close(fd)
                raise
            stack.enter_context(handle)
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise OwnershipError(f"risk state or audit is locked: {path}") from exc
    except BaseException:
        stack.close()
        raise
    return stack
