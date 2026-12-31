# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""MOD-T10: the models each installed app offers, as the app itself says, kept between runs.

* ``READERS`` is the one table: a row says which program is asked, with which read-only command, which function of
  ``sessions/live_quota.py`` understands the answer and which model a new chat starts with. An app without a row shows what the
  catalog declares; a new app is one more row.
* ``AppModels`` keeps the last good list of each app in ``<LOCAL_DIR>/app-models.json``: names, levels and times, nothing else of
  the answer. A reading that failed, came empty or could not be understood never replaces the list before it.

Nothing is run here. ``services/connections.py`` decides when an app may be asked (the person's permission, an app that is installed
and signed in, not in mock mode) and ``services/usage.py`` asks it."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ..executors import effort_levels
from ..executors.copilot import is_claude_model
from ..sessions.usage_sources import parse_instant

FILE_NAME = "app-models.json"
SCHEMA = "maf.app-models/1"
READ_EVERY = timedelta(hours=24)      # a list this old is read again when the page opens (sooner if the version of the app changed)
RETRY_AFTER = timedelta(hours=1)      # after a reading that failed, only the person asks before this
NEW_FOR = timedelta(days=7)
RETIRED_FOR = timedelta(days=30)      # how long the page shows that a model left; the menus leave it out for good
MAX_MODELS = 200
MAX_RETIRED = 400
MAX_VERSION_CHARS = 64
MAX_FILE_BYTES = 1024 * 1024
# Why there is no newer list. The first ones come from the reading; the others say why nothing was asked.
READING_REASONS = ("failed", "timed_out", "oversized", "unreadable", "empty", "not_found")

Models = Mapping[str, tuple[str, ...]]


@dataclass(frozen=True)
class Reader:
    """How one app is asked for its models."""

    executor_id: str
    program: str                      # the name of the program in PATH, as the search for apps names it
    command: tuple[str, ...]          # its arguments, shown to the person before the permission: read-only and without a model call
    read: str                         # the function of ``sessions.live_quota``: ``(executable, now) -> (models, reason)``
    marks_start: bool = False         # the app says which model is its own; its list already begins with that one
    start_with: tuple[str, ...] = ()  # else the models tried in this framework, the preferred one first
    by_hand: Callable[[str], bool] | None = None      # models that only the person picks: last in the menu, never the starting one


READERS: dict[str, Reader] = {row.executor_id: row for row in (
    Reader("codex_cli", "codex", ("app-server",), "read_codex_models", marks_start=True),
    Reader("copilot_cli", "copilot", ("--headless", "--stdio", "--no-auto-update", "--log-level", "error"), "read_copilot_models",
           start_with=("gpt-6-luna",), by_hand=is_claude_model),
    Reader("antigravity_cli", "agy", ("models",), "read_agy_models",
           start_with=("gemini-4-hydrogen-high", "gemini-4-hydrogen-xhigh", "gemini-4-hydrogen-medium", "gemini-4-hydrogen-low")),
)}


class ModelList(dict):
    """``{model: levels}`` in the app's order; ``retired`` are the models that it had before and no longer lists."""

    def __init__(self, models: Models = (), retired: Iterable[str] = ()):
        super().__init__(models)
        self.retired = tuple(retired)


def _arranged(executor_id: str, names: Iterable[str], tried: Iterable[str]) -> tuple[list[str], list[str]]:
    """``(the models an app may start with, the starting one first; the ones only the person picks)``."""
    names = list(names)
    reader = READERS.get(executor_id)
    if reader is None:
        return names, []
    by_hand = [name for name in names if reader.by_hand is not None and reader.by_hand(name)]
    others = [name for name in names if name not in by_hand]
    start = None if reader.marks_start else next((name for name in (*reader.start_with, *tried) if name in others), None)
    return ([start, *(name for name in others if name != start)] if start else others), by_hand


def order_models(executor_id: str, names: Iterable[str], tried: Iterable[str] = ()) -> list[str]:
    """The models of an app as a menu shows them. The page starts with the first one: the one the app marks as its own, else one
    tried in this framework (``tried``: the ones a run already used), else the first of the order that was given.

    The models that only the person picks come last. With no other model to start with there is no list."""
    first, by_hand = _arranged(executor_id, names, tried)
    return [*first, *by_hand] if first else []


@dataclass
class _Entry:
    models: dict[str, tuple[str, ...]] = field(default_factory=dict)
    read_at: datetime | None = None
    version: str | None = None                         # the version of the app that gave the list
    new: dict[str, datetime] = field(default_factory=dict)
    retired: dict[str, datetime] = field(default_factory=dict)
    failed_at: datetime | None = None                  # the last reading, when it failed
    reason: str | None = None


def _within(moment: datetime | None, now: datetime, span: timedelta) -> bool:
    """``moment`` is less than ``span`` ago. A time that has not come yet (the clock was moved) says nothing."""
    return moment is not None and timedelta(0) <= now - moment < span


def _utc(moment: datetime) -> datetime:
    return moment.astimezone(timezone.utc)


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment is not None else None


def _dated(rows: object, limit: int) -> dict[str, datetime]:
    found: dict[str, datetime] = {}
    for row in rows if isinstance(rows, list) else ():
        name, at = (row.get("model"), parse_instant(row.get("at"))) if isinstance(row, Mapping) else (None, None)
        if effort_levels.valid_model_shape(name) and at is not None and len(found) < limit:
            found[name] = at
    return found


def _read_entry(raw: object) -> _Entry | None:
    """One app of the saved file, checked as if anybody had written it. ``None`` when it says nothing."""
    if not isinstance(raw, Mapping):
        return None
    models: dict[str, tuple[str, ...]] = {}
    for row in raw.get("models") if isinstance(raw.get("models"), list) else ():
        name = row.get("model") if isinstance(row, Mapping) else None
        if effort_levels.valid_model_shape(name) and len(models) < MAX_MODELS:
            models[name] = effort_levels.valid_levels(row.get("levels")) or ()
    read_at, failed_at = parse_instant(raw.get("read_at")), parse_instant(raw.get("failed_at"))
    reason = raw.get("reason") if raw.get("reason") in READING_REASONS else None
    entry = _Entry(failed_at=failed_at if reason else None, reason=reason if failed_at else None)
    if models and read_at is not None:
        version = raw.get("version")
        entry.models, entry.read_at = models, read_at
        entry.version = version if isinstance(version, str) and 0 < len(version) <= MAX_VERSION_CHARS else None
        entry.new = {name: at for name, at in _dated(raw.get("new"), MAX_MODELS).items() if name in models}
        entry.retired = {name: at for name, at in _dated(raw.get("retired"), MAX_RETIRED).items() if name not in models}
    return entry if entry.models or entry.failed_at else None


def _dated_json(rows: Mapping[str, datetime]) -> list[dict[str, Any]]:
    return [{"model": name, "at": _iso(at)} for name, at in rows.items()]


def _entry_json(entry: _Entry) -> dict[str, Any]:
    return {"read_at": _iso(entry.read_at), "version": entry.version,
            "models": [{"model": name, "levels": list(levels)} for name, levels in entry.models.items()],
            "new": _dated_json(entry.new), "retired": _dated_json(entry.retired),
            "failed_at": _iso(entry.failed_at), "reason": entry.reason}


class AppModels:
    """The last good list of each app, in memory and in one file of the local folder.

    ``_lock`` guards the memory and is never held during a file access. ``_file_lock`` makes each write, the removal and the end
    of the server happen one after the other."""

    def __init__(self, folder: Path | str | None):
        self._path = Path(folder) / FILE_NAME if folder else None
        self._lock = threading.RLock()
        self._file_lock = threading.Lock()
        self._closed = False
        self._entries = self._saved()

    # -------- what is known --------
    def models(self, executor_id: str) -> Models:
        with self._lock:
            entry = self._entries.get(executor_id)
            return entry.models if entry is not None else {}

    def hold(self, executor_id: str, models: dict[str, tuple[str, ...]]) -> None:
        """Take ``models`` as the list of now, with no time and no changes to tell."""
        with self._lock:
            self._entries[executor_id] = _Entry(models=models)

    def listed(self) -> dict[str, ModelList]:
        """The list of every app that gave one."""
        with self._lock:
            return {app: ModelList(entry.models, sorted(entry.retired)) for app, entry in self._entries.items() if entry.models}

    def view(self, executor_id: str, now: datetime) -> dict[str, Any]:
        """What the page tells of an app: when its list was read, the models, what changed, and why there is no newer one."""
        now = _utc(now)
        with self._lock:
            entry = self._entries.get(executor_id) or _Entry()
            first, by_hand = _arranged(executor_id, entry.models, ())
            return {"read_at": _iso(entry.read_at), "models": [*first, *by_hand],
                    "new": sorted(name for name, at in entry.new.items() if _within(at, now, NEW_FOR)),
                    "retired": sorted(name for name, at in entry.retired.items() if _within(at, now, RETIRED_FOR)),
                    "reason": entry.reason}

    def due(self, executor_id: str, version: str | None, now: datetime) -> bool:
        """Whether the app should be asked again without the person asking for it."""
        now = _utc(now)
        with self._lock:
            entry = self._entries.get(executor_id)
            if entry is None:
                return True
            if _within(entry.failed_at, now, RETRY_AFTER):
                return False
            if version and entry.version and version != entry.version:
                return True
            return not _within(entry.read_at, now, READ_EVERY)

    # -------- what a reading brings --------
    def keep(self, executor_id: str, models: Models, *, now: datetime, version: str | None = None) -> None:
        """A good list. The first one marks nothing as new; an empty one is not a list."""
        if not models:
            return
        now, models = _utc(now), dict(list(models.items())[:MAX_MODELS])
        with self._lock:
            before = self._entries.get(executor_id) or _Entry()
            new, retired = dict(before.new), dict(before.retired)
            if before.read_at is not None:
                new.update({name: now for name in models if name not in before.models and name not in retired})
                retired.update({name: now for name in before.models if name not in models})
            retired = {name: at for name, at in retired.items() if name not in models}
            self._entries[executor_id] = _Entry(
                models=models, read_at=now, version=version[:MAX_VERSION_CHARS] if version else None,
                new={name: at for name, at in new.items() if name in models and _within(at, now, NEW_FOR)},
                retired=dict(sorted(retired.items(), key=lambda row: row[1])[-MAX_RETIRED:]))

    def failed(self, executor_id: str, reason: str, *, now: datetime) -> None:
        """A reading that gave no list: what was known stays, with its own time."""
        with self._lock:
            entry = self._entries.setdefault(executor_id, _Entry())
            entry.failed_at, entry.reason = _utc(now), reason if reason in READING_REASONS else READING_REASONS[0]

    # -------- the file --------
    def _saved(self) -> dict[str, _Entry]:
        """The saved lists. A missing, broken, foreign or very large file reads as none."""
        try:
            if self._path is None or self._path.stat().st_size > MAX_FILE_BYTES:
                return {}
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            return {}
        apps = raw.get("apps") if isinstance(raw, Mapping) and raw.get("schema") == SCHEMA else None
        found = {app: _read_entry(entry) for app, entry in apps.items()} if isinstance(apps, Mapping) else {}
        return {app: entry for app, entry in found.items() if entry is not None}

    def save(self, executor_id: str) -> None:
        """Write what is known of one app. The others stay as they are in the file: another program may have read them. A list that
        cannot be written is still there until the server ends."""
        with self._file_lock:
            with self._lock:
                entry = self._entries.get(executor_id)
                mine = _entry_json(entry) if entry is not None and (entry.read_at or entry.failed_at) else None
            if mine is None or self._path is None or self._closed:
                return
            apps = {app: _entry_json(other) for app, other in self._saved().items()}
            name = None
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                handle, name = tempfile.mkstemp(prefix=FILE_NAME + ".", suffix=".tmp", dir=self._path.parent)
                with os.fdopen(handle, "w", encoding="utf-8") as stream:
                    json.dump({"schema": SCHEMA, "apps": {**apps, executor_id: mine}}, stream, indent=1)
                    stream.write("\n")
                os.replace(name, self._path)
                name = None
            except OSError:
                return
            finally:
                if name is not None:
                    Path(name).unlink(missing_ok=True)

    def forget(self) -> None:
        """The person withdrew the permission: nothing that was read stays, in memory or in the file."""
        with self._file_lock:
            with self._lock:
                self._entries = {}
            for _attempt in range(25 if self._path is not None else 0):      # (on Windows it fails while something reads the file)
                try:
                    self._path.unlink(missing_ok=True)
                    break
                except OSError:
                    time.sleep(0.02)

    def close(self) -> None:
        """The server ends: no write starts after this."""
        with self._file_lock:
            self._closed = True
