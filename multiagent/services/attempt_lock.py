# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Whether the framework that launched an attempt is still there (EXA-T28).

A task stays ``running`` in the database however the process that launched its program ended. So, while an attempt goes on,
that process holds the operating-system lock of a file of its own, beside the database. The system frees the lock however
the process ends, and then any other process (the next start, a second window, the CLI) tells an attempt that goes on from
one that a forced close cut, without guessing from a date.

The name of the file is new for each launch, so a file is never locked twice and can be removed when its attempt ended. What
a forced close, or a launch that could not be closed, leaves is a file that nobody locks: that is the evidence.
"""
from __future__ import annotations

import hashlib
import logging
import os
import time
import uuid
from pathlib import Path

from ..executors.antigravity import lock_file, unlock_file
from .watcher import pid_alive

__all__ = ["ALIVE", "GONE", "UNKNOWN", "AttemptLock", "forget", "look", "take"]

_logger = logging.getLogger(__name__)

ALIVE = "alive"          # its launcher holds the lock, or the file cannot be checked
GONE = "gone"            # there is a file and nobody holds it
UNKNOWN = "unknown"      # no file (a version before this one, or a folder that cannot be written), or only its program is left
FOLDER = "attempt-locks"
# A program of Windows dies with the process that launched it (its Job Object); one of POSIX leads a session of its own.
PROGRAM_OUTLIVES_LAUNCHER = os.name != "nt"


def _files(db_path: Path | str, task_id: str) -> tuple[Path, str]:
    return Path(db_path).parent / FOLDER, hashlib.sha256(task_id.encode("utf-8")).hexdigest()[:32]


class AttemptLock:
    """The lock of one attempt, held by the process that launched it."""

    def __init__(self, path: Path, descriptor: int):
        self.path = path
        self._descriptor: int | None = descriptor

    def program(self, pid: int) -> None:
        """Keep the process id of the program: where it outlives its launcher, a free lock does not say that it ended."""
        if self._descriptor is None:
            return
        try:
            os.lseek(self._descriptor, 0, os.SEEK_SET)
            os.write(self._descriptor, f"{pid:<20}".encode("ascii"))
        except OSError:
            _logger.warning("the program of an attempt could not be noted beside its lock", exc_info=True)

    def release(self, *, ended: bool) -> None:
        """Free the lock; with ``ended`` the file goes too. Without it the file stays as the evidence of what was left."""
        descriptor, self._descriptor = self._descriptor, None
        if descriptor is None:
            return
        unlock_file(descriptor)
        os.close(descriptor)
        if ended:
            _remove(self.path)


def _remove(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:          # somebody is looking at it: the next launch of the task removes it
        _logger.info("the lock file of an attempt that ended could not be removed")


def take(db_path: Path | str, task_id: str) -> AttemptLock:
    """Lock a new file for the attempt that begins now; ``OSError`` when it cannot be made or locked."""
    folder, key = _files(db_path, task_id)
    folder.mkdir(parents=True, exist_ok=True)
    forget(db_path, task_id)
    path = folder / f"{key}-{uuid.uuid4().hex}.lock"
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
    for _ in range(5):
        if lock_file(descriptor):
            return AttemptLock(path, descriptor)
        time.sleep(0.02)     # another process that looks at it holds it for an instant
    os.close(descriptor)
    _remove(path)
    raise OSError("the lock of the attempt could not be taken")


def _check(path: Path) -> str | None:
    """What one file says; ``None`` when it went meanwhile."""
    try:
        descriptor = os.open(path, os.O_RDWR)
    except FileNotFoundError:
        return None
    except OSError:
        return ALIVE
    try:
        if not lock_file(descriptor):
            return ALIVE
        try:
            os.lseek(descriptor, 0, os.SEEK_SET)
            noted = os.read(descriptor, 20).strip()
        finally:
            unlock_file(descriptor)
    except OSError:
        return ALIVE
    finally:
        os.close(descriptor)
    if PROGRAM_OUTLIVES_LAUNCHER and noted.isdigit() and pid_alive(int(noted)):
        return UNKNOWN       # its program, or another one that got its number since
    return GONE


def look(db_path: Path | str, task_id: str) -> str:
    """``ALIVE``, ``GONE`` or ``UNKNOWN`` for the launches of this task that left a file. Any doubt is not ``GONE``."""
    folder, key = _files(db_path, task_id)
    found = {_check(path) for path in folder.glob(f"{key}-*.lock")}
    return next((state for state in (ALIVE, UNKNOWN, GONE) if state in found), UNKNOWN)


def forget(db_path: Path | str, task_id: str) -> None:
    """Remove the files of this task that nobody holds."""
    folder, key = _files(db_path, task_id)
    for path in folder.glob(f"{key}-*.lock"):
        if _check(path) not in (ALIVE, None):
            _remove(path)
