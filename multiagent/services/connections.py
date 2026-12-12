# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Cached connection facts for model providers and executor apps, and the program file the person chose for a CLI.

EXA-T17: the one thing written here besides settings is the program file the person chose for a CLI in the native file
dialog (``<LOCAL_DIR>/cli-rutas.json``). It is checked with ``--version`` before it is saved, detection and the executors
use it, and a change of it pauses an active executor until the person activates it again.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import threading
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from ..adapters.tls import effective_tls_trust, is_tls_failure, provider_ssl_context
from ..executors import acp_probe, effort_levels, process
from ..executors.antigravity import LAUNCH_FLOOR_PERCENT, NOTICE_ID, PAUSE_FLOOR_PERCENT
from ..executors.acp_probe import probe_codex_acp, resolve_codex_acp
from ..routing.executor_capabilities import CapabilityEvidence, SupportState, validate_executor_descriptor
from ..setup import detect as detect_module
from ..setup import guided
from ..setup.detect import COMMANDS, CONTRACT_DATE, detect
from .errors import INVALID_REQUEST, INVALID_STATE, NOT_FOUND, ServiceError
from .acp_agents import USER_ACTOR
from .acp_history import should_keep_history
from .limits import LIMIT_REASONS, limit_notice

IDS = ("gemini", "openai", "ollama", "claude_cli", "codex_cli", "codex_acp", "copilot_cli", "antigravity_cli")
APPS = {"claude_cli": "claude", "codex_cli": "codex", "copilot_cli": "copilot", "antigravity_cli": "agy"}
ACP_CONNECTION_ID = "codex_acp"
ACP_EXECUTOR_ID = "codex_cli"
# GUI5-T35: the name of each row in the snapshot of rows nobody measured yet (the page draws it while the row is checked).
LABELS = {"gemini": "Gemini", "openai": "OpenAI", "ollama": "Ollama", "claude_cli": "Claude Code", "codex_cli": "Codex CLI",
          "codex_acp": "Codex ACP", "copilot_cli": "GitHub Copilot CLI", "antigravity_cli": "Antigravity (agy)"}
# GUI5-T35: how old a measured row may be for the composer options to use the snapshot instead of measuring again.
SNAPSHOT_MAX_AGE_SECONDS = 30.0
# How a person installs the Codex ACP adapter. It is shown as read-only data (row ``install``); the product never runs it.
# Revalidated by the orchestrator on 2026-11-26 against registry.npmjs.org: 2.12.0 exists and is Apache-2.0;
# 2.12.1, published the same day, is not adopted yet.
CODEX_ACP_INSTALL = {
    "package": "@agentclientprotocol/codex-acp",
    "version": "2.12.0",
    "license": "Apache-2.0",
    "command": "npm install -g @agentclientprotocol/codex-acp@2.12.0",
    "source": "https://www.npmjs.com/package/@agentclientprotocol/codex-acp",
}
KEYS = {"gemini": "GEMINI_API_KEY", "openai": "OPENAI_API_KEY"}
KEY_FILE = ".local/.env"
PROVIDERS = ("gemini", "openai", "ollama")     # the rows with a model provider: they share the certificates setting
TLS_EVENT = "provider.tls_trust_changed"
TLS_SETTING = "provider_tls_trust"
TLS_FIX_LABELS = {"windows": "Usar los certificados de Windows", "other": "Usar los certificados del sistema"}
TLS_REVERT_LABEL = "Volver a los certificados de siempre"
# EXA-T05: until the person answers "Search for apps on this computer" with ``accepted``, no app is measured.
CONSENT_REQUIRED = "consent_required"
# What the consent releases, and what it does not (the GUI draws the fixed note from these ids).
DISCOVERY_RELEASES = ("version", "session_state")
DISCOVERY_NOT_RELEASED = ("install", "sign_in", "activate", "credentials", "quota")
DISCOVERY_PRESETS = ("claude", "codex", "copilot")
# EXA-T17: the program file the person chose for each of the five CLIs, saved per installation (``LOCAL_DIR``).
CLI_PATHS_FILE = "cli-rutas.json"
CLI_PATHS_SCHEMA = "maf.cli-paths/1"
CLI_PROGRAMS = {**APPS, ACP_CONNECTION_ID: acp_probe.CODEX_ACP_EXECUTABLE}
CLI_CHOSEN_EVENT = "connection.executable_chosen"
CLI_CLEARED_EVENT = "connection.executable_cleared"
# EXA-T20a: the separate yes to read ``--help`` of the apps whose adapter passes the effort, and the record of what it
# found: one event per executor and version, with only ``executor_id``, ``version``, ``levels``, ``outcome`` and ``at``.
HELP_READ_EVENT = "executor.effort_levels_read"
HELP_READ_ACTOR = "system:connections"
HELP_READ_COMMAND = ("--help",)
_HELP_VERSION = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+-]{0,63}")


def settings_notice(settings: Any) -> bool:
    return getattr(settings, "antigravity_notice_accepted", None) == NOTICE_ID


def _is_windows() -> bool:
    return sys.platform == "win32"


def _tls_failure(error: Any) -> bool:
    return is_tls_failure(error)


def program_file_names(program: str) -> tuple[str, ...]:
    """The file names a chosen program may have: ``name.exe``, ``name.cmd`` or ``name.bat`` on Windows, the bare name
    elsewhere (lower case, as compared)."""
    if _is_windows():
        return tuple(program + suffix for suffix in (".exe", *process.SHIM_SUFFIXES))
    return (program,)


def _reject(reason: str, message: str, *, status: int = 422, code: str = INVALID_REQUEST, **details: Any) -> ServiceError:
    return ServiceError(code, message, status=status, details={"reason": reason, **details})


class ConnectionServices:
    """Inspect fixed, non-generating signals; never return credentials or raw command output."""

    def __init__(self, services, *, detector: Callable[..., dict] = detect,
                 clock: Callable[[], datetime] | None = None,
                 acp_resolver: Callable[[Path], str | None] = resolve_codex_acp,
                 acp_probe: Callable[..., dict[str, Any]] = probe_codex_acp,
                 require_discovery_consent: bool | None = None):
        self._services = services
        self.detector = detector
        # ``None``: the consent guards the real detector (``setup.detect.detect``) and not a replaced one. A test that checks the
        # guard itself sets ``True``, which guards any detector.
        self.require_discovery_consent = require_discovery_consent
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        # EXA-T17: the resolver hears the program file the person chose for codex-acp; without one it is called as before.
        self._acp_base_resolver = acp_resolver
        self._acp_resolver = self._resolve_acp
        # ``(executable, cwd) -> (version or None, result)``: the ``--version`` check of a chosen file (a double in tests).
        self.version_check: Callable[[str, Path], tuple[str | None, str]] = (
            lambda executable, cwd: detect_module._version(executable, cwd))
        self._paths_lock = threading.Lock()
        # ``(stamp of cli-rutas.json, checked choices)``: see ``cli_paths``.
        self._paths_cache: tuple[tuple[Any, ...], dict[str, dict[str, Any]]] | None = None
        self._acp_probe = acp_probe
        self._last: dict[str, dict[str, Any]] = {}
        # Raw detector facts stay in process memory briefly so activation status can verify fingerprints without rerunning detection.
        self._detected_facts: dict[str, tuple[datetime, dict[str, Any]]] = {}
        # GUI5-T35: one ``list()`` at a time (two at once measured the same apps twice), and one ``check()`` per row at a
        # time. Checks of different rows run together: the page asks for them in parallel.
        self._list_lock = threading.Lock()
        self._row_locks: dict[str, threading.RLock] = {}
        self._row_locks_guard = threading.Lock()
        self._probed: dict[str, str] = {}      # the outcome of the last "Test connection" of each provider
        self._acp_probe_result: dict[str, Any] | None = None
        self._acp_probe_path: str | None = None
        self._agent_probe: Callable[..., dict[str, Any]] = probe_codex_acp    # EXA-T06: the probe of an own agent (doubles replace it)
        self._agent_probes: dict[str, dict[str, Any]] = {}

    # -------- EXA-T05: the consent to search for apps --------
    def discovery_guarded(self, detector: Callable[..., dict] | None = None) -> bool:
        """True when ``detector`` (this service's own by default) may run only after the person said yes."""
        if self.require_discovery_consent is not None:
            return bool(self.require_discovery_consent)
        return (detector or self.detector) is detect

    def discovery_answer(self) -> dict[str, Any] | None:
        gui_settings = getattr(self._services, "gui_settings", None)
        try:
            return gui_settings.app_discovery() if gui_settings is not None else None
        except Exception:  # noqa: BLE001 - an unreadable setting reads as "not answered"
            return None

    def discovery_allowed(self, detector: Callable[..., dict] | None = None) -> bool:
        """The one guard of the apps: ``False`` while the setting is not ``accepted`` (and the detector is guarded)."""
        if not self.discovery_guarded(detector):
            return True
        answer = self.discovery_answer()
        return bool(answer and answer.get("answer") == "accepted")

    # -------- EXA-T20a: the yes to read the apps' help, and what it found --------
    def help_read_answer(self) -> dict[str, Any] | None:
        gui_settings = getattr(self._services, "gui_settings", None)
        try:
            return gui_settings.app_help_read() if gui_settings is not None else None
        except Exception:  # noqa: BLE001 - an unreadable setting reads as "not answered"
            return None

    def help_read_allowed(self) -> bool:
        """``True`` only after the person answered ``accepted``. The search yes never stands for it."""
        answer = self.help_read_answer()
        return bool(answer and answer.get("answer") == "accepted")

    def help_records(self) -> list[dict[str, Any]]:
        """The recorded readings, oldest first, as ``{executor_id, version, levels, outcome, at}``. Never any help text."""
        store = getattr(getattr(self._services, "tasks", None), "store", None)
        if store is None:
            return []
        try:
            with store.db.connect() as conn:
                rows = conn.execute("SELECT ref, payload_json FROM team_events WHERE type=? ORDER BY seq",
                                    (HELP_READ_EVENT,)).fetchall()
        except Exception:  # noqa: BLE001 - no record reads as none
            return []
        records = []
        for ref, encoded in rows:
            try:
                payload = json.loads(encoded)
            except ValueError:
                continue
            if (isinstance(payload, dict) and payload.get("executor_id") == ref and ref in APPS
                    and isinstance(payload.get("version"), str) and payload.get("outcome") in effort_levels.OUTCOMES
                    and effort_levels.valid_levels(payload.get("levels")) is not None
                    and isinstance(payload.get("at"), str)):
                records.append({key: payload[key] for key in ("executor_id", "version", "levels", "outcome", "at")})
        return records

    def _help_recorded(self) -> dict[str, list[str]]:
        """The versions whose help is recorded, by app name (what the detection must not read again)."""
        recorded: dict[str, set[str]] = {}
        for record in self.help_records():
            recorded.setdefault(APPS[record["executor_id"]], set()).add(record["version"])
        return {app: sorted(versions) for app, versions in sorted(recorded.items())}

    def _detect_options(self) -> dict[str, Any]:
        """The chosen programs, plus the help reading only after the person's yes (without it, the call is as before)."""
        options = self._declared()
        if self.help_read_allowed():
            options.update(read_effort_help=True, effort_help_recorded=self._help_recorded())
        return options

    def _record_help(self, identifier: str, fact: Mapping[str, Any]) -> None:
        """Record once per executor and version what the help said. Only names and an outcome; a failed read is not
        recorded, so the next detection tries again."""
        outcome, version = fact.get("help_result"), fact.get("version")
        if (outcome not in effort_levels.OUTCOMES or not isinstance(version, str) or not _HELP_VERSION.fullmatch(version)
                or not self.help_read_allowed()):
            return
        levels = effort_levels.valid_levels(fact.get("effort_levels"))
        if levels is None:
            levels, outcome = (), effort_levels.HELP_UNREADABLE
        elif outcome != effort_levels.LISTED_IN_HELP:
            levels = ()
        elif not levels:
            outcome = effort_levels.NONE_FOUND
        store = getattr(getattr(self._services, "tasks", None), "store", None)
        if store is None:
            return
        payload = {"executor_id": identifier, "version": version, "levels": list(levels), "outcome": outcome,
                   "at": self.clock().astimezone(timezone.utc).isoformat()}
        try:
            with store.transaction() as conn:       # BEGIN IMMEDIATE: the check and the write are one step
                for (encoded,) in conn.execute("SELECT payload_json FROM team_events WHERE type=? AND ref=?",
                                               (HELP_READ_EVENT, identifier)).fetchall():
                    if json.loads(encoded).get("version") == version:
                        return
                store.append_event(conn, HELP_READ_EVENT, actor=HELP_READ_ACTOR, ref=identifier,
                                   cause=f"{identifier}: {version}", payload=payload)
        except Exception:  # noqa: BLE001 - a record that cannot be written never fails the row
            return

    def _help_read_view(self) -> dict[str, Any]:
        answer = self.help_read_answer()
        latest = {APPS[record["executor_id"]]: record for record in self.help_records()}
        return {"answer": answer["answer"] if answer else None, "at": answer["at"] if answer else None,
                "by": answer["by"] if answer else None, "allowed": self.help_read_allowed(),
                "reads": {app: [list(HELP_READ_COMMAND)] for app in effort_levels.help_apps()},
                "stored_in": "gui-settings.json",
                "records": {app: {"version": record["version"], "levels": list(record["levels"]),
                                  "outcome": record["outcome"], "at": record["at"],
                                  "provenance": effort_levels.PROVENANCE, "verification": effort_levels.VERIFICATION}
                            for app, record in latest.items()}}

    def set_help_read(self, answer: str, *, actor: str = "user:gui", channel: str = "gui") -> dict[str, Any]:
        """Save the person's answer to reading ``--help``. ``accepted`` measures the apps again now (reading the help of
        each version not recorded yet); ``declined`` (also a withdrawal) stops the reading. The search answer stays."""
        self._services.gui_settings.set_app_help_read(answer, actor=actor, channel=channel)
        if answer == "accepted":
            for identifier in APPS:
                self._last.pop(identifier, None)
        listed = self.list()
        return {"discovery": self.discovery(), **listed}

    def discovery(self) -> dict[str, Any]:
        """What the card needs before and after the answer: the saved answer, what is read and the fixed presets."""
        answer = self.discovery_answer()
        reads = {app: [list(step) for step in steps if step] for app, steps in COMMANDS.items()}
        presets = []
        for app in (*DISCOVERY_PRESETS, "agy"):
            plan = guided.step_plan(app, "install") if app in DISCOVERY_PRESETS else None
            presets.append({"app": app, "id": next(key for key, value in APPS.items() if value == app),
                            "install": ({"command": plan["command"], "source": plan["source"],
                                         "source_date": plan["source_date"]} if plan else None)})
        return {"answer": answer["answer"] if answer else None, "at": answer["at"] if answer else None,
                "by": answer["by"] if answer else None, "allowed": self.discovery_allowed(),
                "releases": list(DISCOVERY_RELEASES), "not_released": list(DISCOVERY_NOT_RELEASED),
                "reads": reads, "reads_source_date": CONTRACT_DATE, "stored_in": "gui-settings.json",
                "presets": presets, "help_read": self._help_read_view()}

    def set_discovery(self, answer: str, *, actor: str = "user:gui", channel: str = "gui") -> dict[str, Any]:
        """Save the person's answer. ``accepted`` makes the first measurement now; ``declined`` (also a withdrawal) stops them."""
        self._services.gui_settings.set_app_discovery(answer, actor=actor, channel=channel)
        for identifier in APPS:
            self._last.pop(identifier, None)       # the next list() measures again, or says "not searched yet"
        return {"discovery": self.discovery(), **self.list()}

    def _app_unmeasured(self, identifier: str) -> bool:
        row = self._last.get(identifier)
        if row is None:
            return True
        return (row.get("discovery") == CONSENT_REQUIRED) == self.discovery_allowed()

    def _detection_observed_at(self) -> str | None:
        return max(
            (self._last[identifier].get("detection_observed_at") for identifier in APPS
             if identifier in self._last and self._last[identifier].get("detection_observed_at")),
            default=None,
        )

    def snapshot(self) -> dict[str, Any]:
        """GUI5-T35: what is known now, at once. It detects nothing and reads no quota, with or without the consent.

        A row nobody measured yet comes as ``{id, kind, label, measured: false}``; a measured one as it was, plus
        ``measured: true``. It never waits for ``list()`` or ``check()``: it copies ``_last``.
        """
        known = dict(self._last)
        rows = []
        for identifier in IDS:
            row = known.get(identifier)
            if row is None:
                kind = "executor" if identifier in APPS or identifier == ACP_CONNECTION_ID else "model"
                rows.append({"id": identifier, "kind": kind, "label": LABELS[identifier], "measured": False})
            else:
                rows.append({**row, "measured": True})
        return {"connections": rows, "detection_cache": {"scope": "service_memory", "observed_at": self._detection_observed_at()}}

    def fresh_snapshot(self, max_age: float = SNAPSHOT_MAX_AGE_SECONDS) -> dict[str, Any] | None:
        """The snapshot when every row is measured (the apps as the consent says) and none is older than ``max_age`` seconds,
        else ``None`` and the caller uses ``list()``."""
        known = dict(self._last)
        now = self.clock().astimezone(timezone.utc)
        for identifier in IDS:
            row = known.get(identifier)
            if row is None or identifier in APPS and self._app_unmeasured(identifier):
                return None
            try:
                age = (now - datetime.fromisoformat(row["checked_at"])).total_seconds()
            except (KeyError, TypeError, ValueError):
                return None
            if age > max_age:
                return None
        return self.snapshot()

    def _read_plans(self) -> dict[str, Any]:
        """The plan usage of every app, read once; a failed read is an empty one (a row then shows no quota)."""
        try:
            return self._services.usage.plans()
        except Exception:
            return {"apps": []}

    def _row_lock(self, identifier: str) -> threading.RLock:
        with self._row_locks_guard:
            return self._row_locks.setdefault(identifier, threading.RLock())

    def list(self) -> dict[str, Any]:
        with self._list_lock:
            allowed = self.discovery_allowed()
            batch = plans = None
            if allowed and any(self._app_unmeasured(identifier) for identifier in APPS):
                try:
                    batch = self.detector(cwd=Path.cwd(), context="packaged_process",
                                          include_antigravity=True, parallel_apps=True,
                                          include_requirements=False, **self._detect_options())
                except Exception:
                    batch = {}
                plans = self._read_plans()      # once for every row, not once per app
            for identifier in IDS:
                if identifier in {"gemini", ACP_CONNECTION_ID} or identifier not in self._last or (
                        identifier in APPS and self._app_unmeasured(identifier)):
                    self.check(identifier, batch=batch, plans=plans)
            # A complete snapshot gives every limited row the same eligible alternatives.
            for identifier in IDS:
                row = self._last[identifier]
                if row.get("limit") or row.get("reason") in LIMIT_REASONS or any(
                    window.get("used_percent") is not None and window["used_percent"] >= 100
                    for window in (row.get("quota") or {}).get("windows") or []
                ):
                    row["limit"] = limit_notice(self._services, identifier, rows=self._last.values())
            return {"connections": [dict(self._last[identifier]) for identifier in IDS],
                    "detection_cache": {"scope": "service_memory", "observed_at": self._detection_observed_at()}}

    def check(self, identifier: str, *, batch: dict[str, Any] | None = None,
              plans: dict[str, Any] | None = None) -> dict[str, Any]:
        """Measure one row. ``batch`` and ``plans`` are what ``list()`` already measured and read for every row."""
        if identifier not in IDS:
            raise ServiceError(NOT_FOUND, "Connection not found", status=404, details={"id": identifier})
        with self._row_lock(identifier):
            return self._check(identifier, batch, plans)

    def _check(self, identifier: str, batch: dict[str, Any] | None, plans: dict[str, Any] | None) -> dict[str, Any]:
        now = self.clock().astimezone(timezone.utc).isoformat()
        row: dict[str, Any] = {"id": identifier,
                               "kind": "executor" if identifier in APPS or identifier == ACP_CONNECTION_ID else "model",
                               "installed": None, "version": None, "session": "not_applicable",
                               "key_configured": None, "key_setting": None, "key_file": None,
                               "reachable": None, "enabled": True, "quota": None,
                               "available": False, "reason": None, "missing_step": None,
                               "checked_at": now}
        if identifier in APPS or identifier == ACP_CONNECTION_ID:
            self._executor(row, batch, plans)
            row["chosen_executable"] = self._chosen_row(identifier)
        else:
            self._model(row)
            self._tls_fields(row)
        row["available"] = row["reason"] is None
        if row.get("limit") or row.get("reason") in LIMIT_REASONS or any(
            window.get("used_percent") is not None and window["used_percent"] >= 100
            for window in (row.get("quota") or {}).get("windows") or []
        ):
            row["limit"] = limit_notice(self._services, identifier, rows=[*self._last.values(), row])
        self._last[identifier] = row
        return dict(row)

    def acp_probe_state(self) -> tuple[str | None, bool, dict[str, Any]]:
        """``(resolved executable, probe is of that executable, the probe evidence that still applies)``.

        Evidence belongs to the executable that was probed; another executable shows none of it. One helper for the
        connection row and for the activation service, so both judge a stale probe the same way.
        """
        current = self._acp_resolver(Path.cwd())
        fresh = self._acp_probe_path == current
        return current, fresh, (dict(self._acp_probe_result or {}) if fresh else {})

    # -------- EXA-T17: the program file the person chose for a CLI --------
    def _resolve_acp(self, cwd: Path) -> str | None:
        """The codex-acp program: the person's chosen file when there is one (an invalid one is not replaced), else the
        usual search of the resolver."""
        chosen = self.configured_paths().get(acp_probe.CODEX_ACP_EXECUTABLE)
        if chosen:
            return self._acp_base_resolver(cwd, configured_paths={acp_probe.CODEX_ACP_EXECUTABLE: chosen})
        return self._acp_base_resolver(cwd)

    def _declared(self) -> dict[str, Any]:
        """``{"configured_paths": ...}`` for the detector when the person chose a file, else nothing (as before)."""
        paths = self.configured_paths()
        return {"configured_paths": paths} if paths else {}

    @property
    def _paths_file(self) -> Path:
        local_dir = getattr(getattr(self._services, "settings", None), "local_dir", None)
        if not local_dir:
            raise _reject("local_dir_missing", "This installation has no local folder to save the choice in",
                          status=409, code=INVALID_STATE)
        return Path(local_dir) / CLI_PATHS_FILE

    def _read_paths(self) -> dict[str, Any]:
        """The raw entries of ``cli-rutas.json``; a missing or broken file (or no local folder) reads as none."""
        try:
            raw = json.loads(self._paths_file.read_text(encoding="utf-8"))
        except (OSError, ValueError, ServiceError):
            return {}
        paths = raw.get("paths") if isinstance(raw, dict) and raw.get("schema") == CLI_PATHS_SCHEMA else None
        return {key: value for key, value in paths.items() if isinstance(value, dict)} if isinstance(paths, dict) else {}

    def _write_paths(self, entries: Mapping[str, Any]) -> None:
        """Atomic: a temporary file in the same folder, then ``os.replace``. No ``.tmp`` is left behind."""
        folder = self._paths_file.parent
        folder.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(prefix=CLI_PATHS_FILE + ".", suffix=".tmp", dir=folder)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump({"schema": CLI_PATHS_SCHEMA, "paths": dict(entries)}, stream, indent=2, sort_keys=True)
                stream.write("\n")
            os.replace(name, self._paths_file)
            self._paths_cache = None
        except BaseException:
            try:
                os.unlink(name)
            except OSError:
                pass
            raise

    def _forbidden_folders(self) -> list[Path]:
        """Where a chosen program may never sit: the working folder and every folder of the framework (its checkout,
        sibling worktrees, the token folder and the data folders), as the project folders see them."""
        folders = [Path.cwd()]
        project_folders = getattr(self._services, "project_folders", None)
        try:
            folders.extend(project_folders._framework_roots() if project_folders is not None else [])
        except Exception:  # noqa: BLE001 - the checkout below is always refused
            pass
        folders.append(Path(acp_probe.__file__).resolve().parents[2])
        return folders

    def _refusal(self, identifier: str, path: Any) -> ServiceError | None:
        """Why ``path`` cannot be the program of ``identifier`` (before anything runs), or ``None``."""
        program = CLI_PROGRAMS[identifier]
        if not isinstance(path, str) or not path.strip() or not Path(path).is_absolute() or (
                _is_windows() and not os.path.splitdrive(path)[0]):
            return _reject("executable_not_absolute", "The program must be an absolute path")
        names = program_file_names(program)
        if Path(path).name.lower() not in names:
            return _reject("executable_name_mismatch", f"That file is not the {program} program",
                           program=program, expected=list(names))
        for folder in self._forbidden_folders():
            try:
                inside = process.is_within(path, folder)
            except (OSError, ValueError):
                inside = False
            if inside:
                return _reject("executable_in_forbidden_folder",
                               "The program cannot sit in the working folder, a worktree or the framework's folders",
                               program=program)
        return None

    def _paths_stamp(self) -> tuple[Any, ...] | None:
        """The identity, size and date of ``cli-rutas.json`` and the working folder, or ``None`` without the file."""
        try:
            stat = self._paths_file.stat()
        except (OSError, ServiceError):
            return None
        return stat.st_ino, stat.st_size, stat.st_mtime_ns, str(Path.cwd())

    def cli_paths(self) -> dict[str, dict[str, Any]]:
        """The well-formed saved choices by connection id: ``{path, version, at, by}``. Anything else is ignored.

        The answer is kept until the file or the working folder changes: each choice is checked against every folder of
        the framework (each one resolved), which is slow in a checkout with many worktrees, and a list reads it often.
        """
        stamp = self._paths_stamp()          # before the read: a file replaced meanwhile is read again next time
        cached = self._paths_cache
        if stamp is not None and cached is not None and cached[0] == stamp:
            return {identifier: dict(entry) for identifier, entry in cached[1].items()}
        chosen = {}
        for identifier, entry in self._read_paths().items():
            if identifier in CLI_PROGRAMS and self._refusal(identifier, entry.get("path")) is None:
                chosen[identifier] = {"path": entry["path"],
                                      "version": entry.get("version") if isinstance(entry.get("version"), str) else None,
                                      "at": entry.get("at") if isinstance(entry.get("at"), str) else None,
                                      "by": entry.get("by") if isinstance(entry.get("by"), str) else None}
        if stamp is not None:
            self._paths_cache = (stamp, chosen)
        return {identifier: dict(entry) for identifier, entry in chosen.items()}

    def configured_paths(self) -> dict[str, str]:
        """The chosen programs by app name (``claude``, ``codex``, ``copilot``, ``agy``, ``codex-acp``), for the detector."""
        return {CLI_PROGRAMS[identifier]: entry["path"] for identifier, entry in self.cli_paths().items()}

    def chosen_executables(self) -> dict[str, str]:
        """The chosen programs of the four executor CLIs by executor id, for the adapters."""
        return {identifier: entry["path"] for identifier, entry in self.cli_paths().items() if identifier in APPS}

    def _chosen_row(self, identifier: str) -> dict[str, Any] | None:
        entry = self.cli_paths().get(identifier)
        return {"path": entry["path"], "version": entry["version"], "at": entry["at"]} if entry else None

    def _program_of(self, identifier: str, actor: str) -> str:
        if identifier not in CLI_PROGRAMS:
            raise ServiceError(NOT_FOUND, "Connection not found", status=404, details={"id": identifier})
        if actor != USER_ACTOR:
            raise _reject("person_required", "Only the person chooses a program file, in the GUI", status=409,
                          code=INVALID_STATE)
        return CLI_PROGRAMS[identifier]

    def _after_change(self, identifier: str, program: str, event: str, path: str | None, actor: str,
                      version: str | None = None) -> bool:
        """Record the change, measure again, rebuild the adapters on next use and pause an activation of it."""
        store = self._services.tasks.store
        with store.transaction() as conn:
            store.append_event(conn, event, actor=actor, ref=identifier, cause=f"{identifier}: {program}",
                               payload={"connection_id": identifier, "program": program, "version": version})
        self._last.pop(identifier, None)
        assignment = getattr(self._services, "assignment", None)
        if assignment is not None and hasattr(assignment, "reset_registry"):
            assignment.reset_registry()
        activations = getattr(self._services, "executor_activations", None)
        return bool(activations.pause_for_new_path(identifier, path)) if activations is not None else False

    def pick_executable(self, identifier: str, *, picker: Callable[..., Any] | None = None,
                        actor: str = USER_ACTOR) -> dict[str, Any]:
        """The person chooses the program of a CLI in the native file dialog; it is saved only if it answers ``--version``.

        No path comes from a request: only the dialog the person answers gives one. Nothing is activated.
        """
        from ..gui import desktop_picker      # here, not at the top: the GUI package imports this module

        program = self._program_of(identifier, actor)
        names = program_file_names(program)
        selected = desktop_picker.pick_file(picker, title=f"Select the {program} program",
                                            filters=[(program, ";".join(names))])
        if selected is None:
            return {"cancelled": True}
        refusal = self._refusal(identifier, selected)
        if refusal is not None:
            raise refusal
        cwd = Path.cwd()
        try:
            found = acp_probe.configured_executable(program, selected, cwd)
        except (process.ProcessLaunchError, OSError, ValueError):
            raise _reject("executable_not_found", "That file cannot be run as a program", program=program) from None
        refusal = self._refusal(identifier, found)
        if refusal is not None:
            raise refusal
        version, result = self.version_check(found, cwd)
        if not version:
            raise _reject("version_check_failed", f"The file did not answer --version as {program}; nothing was saved",
                          program=program, version_result=result)
        at = self.clock().astimezone(timezone.utc).isoformat()
        with self._paths_lock:
            entries = self._read_paths()
            entries[identifier] = {"path": found, "version": version, "at": at, "by": actor}
            self._write_paths(entries)
        paused = self._after_change(identifier, program, CLI_CHOSEN_EVENT, found, actor, version)
        return {"cancelled": False, "executable": {"path": found, "version": version, "at": at},
                "activation_paused": paused, "connection": self.check(identifier)}

    def clear_executable(self, identifier: str, *, actor: str = USER_ACTOR) -> dict[str, Any]:
        """Forget the chosen program: detection goes back to the usual places. An activation of it pauses."""
        program = self._program_of(identifier, actor)
        with self._paths_lock:
            entries = self._read_paths()
            cleared = entries.pop(identifier, None) is not None
            if cleared:
                self._write_paths(entries)
        paused = self._after_change(identifier, program, CLI_CLEARED_EVENT, None, actor) if cleared else False
        return {"cleared": cleared, "activation_paused": paused, "connection": self.check(identifier)}

    # -------- EXA-T06: the probe of each own ACP agent --------
    def _agent_key(self, agent_id: str) -> tuple[str | None, tuple[str, ...]]:
        """``(resolved executable or None, arguments)`` of the declaration today: what a probe belongs to."""
        agents = getattr(self._services, "acp_agents", None)
        try:
            record = agents.get(agent_id)
        except (ServiceError, AttributeError):
            return None, ()
        if not record.get("valid", True):      # a declaration the rules refuse today has no executable to probe
            return None, ()
        resolved = os.path.realpath(record["executable"])
        return (os.path.normcase(resolved) if os.path.isfile(resolved) else None), tuple(record["args"])

    def acp_agent_probe_state(self, agent_id: str) -> tuple[str | None, bool, dict[str, Any]]:
        """``(resolved executable, probe is of this executable and these arguments, the evidence that still applies)``.

        The same judgement as ``acp_probe_state``: evidence belongs to the declaration that was probed, and a restart
        of the server forgets it, so the person probes again.
        """
        path, args = self._agent_key(agent_id)
        saved = self._agent_probes.get(agent_id)
        fresh = bool(path and saved and saved["key"] == (path, args))
        return path, fresh, (dict(saved["result"]) if fresh else {})

    def clear_acp_agent_probe(self, agent_id: str) -> None:
        self._agent_probes.pop(agent_id, None)

    def probe_acp_agent(self, agent_id: str, *, actor: str = USER_ACTOR) -> dict[str, Any]:
        """Probe a declared agent with ``initialize`` only (no session, no request). Only the person's click; never on its own."""
        agents = self._services.acp_agents
        if actor != USER_ACTOR:
            raise ServiceError("invalid_state", "Probing an ACP agent needs a person: use the GUI", status=409,
                               details={"reason": "person_required"})
        record = agents.get(agent_id)
        if not record["valid"] and record["reason"] != "executable_not_found":
            agents.require_valid(agent_id)       # visible failure, with the reason the add would have given
        try:
            executable, args = agents.launch_target(agent_id)
        except ServiceError:
            result: dict[str, Any] = {"status": "not_installed"}
        else:
            result = self._agent_probe(executable, cwd=Path.cwd(), args=args)
        self._agent_probes[agent_id] = {"result": dict(result), "key": self._agent_key(agent_id),
                                        "at": self.clock().astimezone(timezone.utc).isoformat()}
        return agents.row(record)

    def _executor(self, row: dict[str, Any], batch: dict[str, Any] | None = None,
                  plans: dict[str, Any] | None = None) -> None:
        identifier = row["id"]
        if identifier == ACP_CONNECTION_ID:
            current, fresh, probe = self.acp_probe_state()
            installed = current is not None
            compatible = fresh and probe.get("status") == "compatible"
            activations = getattr(self._services, "executor_activations", None)
            activation = activations._read().get(ACP_CONNECTION_ID) if activations is not None else None
            activated = bool(activation and not activation.get("paused"))
            authenticated = getattr(self, "_acp_authenticated", None)
            row.update(installed=installed, compatible=bool(compatible), authenticated=authenticated,
                       activated=activated, selected=False, selected_transport="cli", enabled=activated,
                       protocol_version=probe.get("protocol_version"),
                       version=(probe.get("agent_info") or {}).get("version") if isinstance(probe.get("agent_info"), dict) else None,
                       session="signed_in" if authenticated is True else "not_applicable",
                       install=dict(CODEX_ACP_INSTALL),
                       reason="not_installed" if not installed else "acp_probe_required" if not compatible
                       else "disabled" if not activated else None,
                       missing_step="install" if not installed else "probe" if not compatible
                       else "enable" if not activated else None)
            if fresh and self._acp_probe_result is not None:
                row["acp_probe"] = dict(self._acp_probe_result)
            return
        app = APPS[identifier]
        settings = self._services.settings
        if not self.discovery_allowed():
            self._unsearched(row, app)
            return
        try:
            observed = batch if batch is not None else self.detector(
                cwd=Path.cwd(), context="packaged_process", include_antigravity=True, app=app,
                include_requirements=False, **self._detect_options())
            apps = observed["contexts"]["packaged_process"].get("apps", [])
            fact = next((item for item in apps if item.get("app") == app), {})
        except Exception:
            fact = {}
        if fact:
            self._detected_facts[app] = (self.clock().astimezone(timezone.utc), dict(fact))
            self._record_help(identifier, fact)
        row["executable_found"] = fact.get("executable_found", fact.get("detection") == "detected") if fact else None
        row["installed"] = row["executable_found"]
        row["version"] = fact.get("version")
        row["version_result"] = fact.get("version_result")
        row["detection_context"] = fact.get("context", "packaged_process") if fact else None
        row["windows_package_path"] = bool(fact.get("windows_package_path")) if fact else False
        row["detection_observed_at"] = (fact.get("version_observed_at") or
                                        fact.get("observed_at") or
                                        (observed.get("observed_at") if fact else None) or row["checked_at"])
        row["session"] = (fact.get("session") or {}).get("state", "unknown")
        if app == "copilot":
            row["session"] = "unknown"
            row["session_note"] = "Cannot check the Copilot session without spending model quota."
            row.update(verification="unverified", warning=None, limit=None)
        elif app == "agy":
            row["session"] = "unknown"
            row["session_note"] = "The /usage quota probe is the only safe session signal."
        try:
            state = next((item for item in self._services.executors.status()["executors"]
                          if item["executor_id"] == identifier), None)
        except Exception:
            state = None
        row["enabled"] = bool(state and state["enabled"])
        if app == "agy":
            row["notice_id"] = NOTICE_ID
            row["notice_accepted"] = settings.antigravity_notice_accepted == NOTICE_ID
        if row["installed"] is False:
            row.update(reason="not_installed", missing_step="install")
        elif not row["enabled"] or app == "agy" and not row["notice_accepted"]:
            row.update(reason="notice_not_accepted" if app == "agy" and not row["notice_accepted"] else "disabled",
                       missing_step="enable")
        elif row["session"] == "signed_out":
            row.update(reason="session_missing", missing_step="session")
        elif row["installed"] is None or row["session"] == "unknown" and app not in {"copilot", "agy"}:
            row["reason"] = "status_unknown"
        elif app == "copilot":
            row["reason"] = "session_unverifiable"
        if state and state.get("pause_reason"):
            row["reason"] = "quota_paused"
            row["paused_until"] = state.get("paused_until")
        if row["reason"] is None and row["version_result"] in {"probe_failed", "timed_out", "uninterpretable"}:
            row["reason"] = "version_check_failed"
        self._quota(row, app, plans)

    def _unsearched(self, row: dict[str, Any], app: str) -> None:
        """The row of an app nobody looked for yet: nothing was measured, and nothing is claimed.

        An executor the person activated stays available as before (the saved activation does not depend on a measurement).
        The only reads here are settings and files: no process starts and no quota is asked.
        """
        row.update(executable_found=None, installed=None, version=None, version_result=None, detection_context=None,
                   windows_package_path=False, detection_observed_at=None, session="unknown", discovery=CONSENT_REQUIRED)
        activations = getattr(self._services, "executor_activations", None)
        try:
            activated = row["id"] in activations.active_ids() if activations is not None else False
        except Exception:  # noqa: BLE001
            activated = False
        row["enabled"] = activated
        if app == "agy":
            row["notice_id"] = NOTICE_ID
            row["notice_accepted"] = settings_notice(self._services.settings)
        if not activated:
            row["reason"] = CONSENT_REQUIRED

    def _quota(self, row: dict[str, Any], app: str, plans: dict[str, Any] | None = None) -> None:
        try:
            entry = next((item for item in (plans if plans is not None else self._services.usage.plans())["apps"]
                          if item["app"] == ("antigravity" if app == "agy" else app)), None)
        except Exception:
            entry = None
        if not entry:
            return
        windows = [{"window": item.get("window"), "group": item.get("group"),
                    "used_percent": item.get("used_percent"), "resets_at": item.get("resets_at")}
                   for item in entry.get("windows", [])]
        row["quota"] = {"status": entry.get("status"), "windows": windows}
        if app in {"claude", "codex"} and row["reason"] is None and any(
            item.get("state") == "limit_reached" or
            isinstance(item.get("used_percent"), (float, int)) and item["used_percent"] >= 100
            for item in entry.get("windows", [])
        ):
            row["reason"] = "quota_paused"
        # CUO-T01: the cache is a session signal and a hard premium-interaction limit.
        if app == "copilot":
            cache = (entry.get("source") or {}).get("kind") == "copilot_cache"
            if cache:
                row["verification"] = "verified"
                row["session"] = "signed_in"
                row.pop("session_note", None)
                if row["reason"] == "session_unverifiable":
                    row["reason"] = None
                monthly = next((item for item in entry.get("windows", []) if item.get("window") == "monthly"), None)
                if monthly and monthly.get("state") == "limit_reached":
                    row["limit"] = {"code": "limit_reached", "resets_at": monthly.get("resets_at"),
                                    "target": "copilot_cli", "suggestions": []}
                    if row["reason"] is None:
                        row["reason"] = "limit_reached"
        if app == "agy":
            if windows and entry.get("status") in {"ok", "partial"}:
                row["session"] = "signed_in"
            elif row["reason"] is None:
                row["reason"] = "usage_unavailable"
            row["quota"]["launch_floor_remaining_percent"] = LAUNCH_FLOOR_PERCENT
            row["quota"]["pause_floor_remaining_percent"] = PAUSE_FLOOR_PERCENT
            measured = [item for item in windows if isinstance(item["used_percent"], (int, float))]
            if row["reason"] is None and measured:
                binding = max(measured, key=lambda item: item["used_percent"])
                remaining = 100 - binding["used_percent"]
                if remaining < LAUNCH_FLOOR_PERCENT:
                    reason = ("quota_below_pause_floor" if remaining < PAUSE_FLOOR_PERCENT
                              else "quota_below_launch_floor")
                    if remaining <= 0:
                        row["reason"] = reason
                    else:
                        row["warning"] = {"reason": reason, "remaining_percent": remaining,
                                          "resets_at": binding["resets_at"]}

    def _model(self, row: dict[str, Any]) -> None:
        identifier = row["id"]
        settings = self._services.settings
        if identifier in KEYS:
            row["key_setting"] = KEYS[identifier]
            row["key_file"] = KEY_FILE
            row["key_configured"] = bool(getattr(settings, f"{identifier}_api_key"))
            row["enabled"] = identifier != "openai" or settings.openai_enabled
            if not row["key_configured"]:
                row.update(reason="key_missing", missing_step="key")
            elif not row["enabled"]:
                row.update(reason="disabled", missing_step="enable")
            elif identifier == "openai" and self._probed.get("openai") == "tls_certificate":
                row["reason"] = "tls_certificate"      # the last "Test connection" failed on the certificate
            elif identifier == "gemini":
                from ..model_checks import gemini_verification
                check = gemini_verification()
                row["verification"] = check["verification"]
                row["verified_at"] = check["verified_at"]
                row["resets_at"] = check["resets_at"]
                if check["verification"] in {"key_invalid", "limit_reached", "no_access", "tls_certificate"}:
                    row["reason"] = check["verification"]
                if check["verification"] == "limit_reached" and not check["resets_at"]:
                    row["limit_note"] = "Reset time is unknown."
            return
        try:
            adapter = self._services.system.adapters["ollama"]
            from ..adapters.ollama import OllamaAdapter
            if isinstance(adapter, OllamaAdapter):
                import httpx
                context = provider_ssl_context(effective_tls_trust(settings))
                extra = {} if context is None else {"verify": context}
                with httpx.Client(base_url=settings.ollama_base_url, timeout=5, **extra) as client:
                    health = OllamaAdapter(settings, client=client).health()
            else:
                health = adapter.health()
            row["reachable"] = bool(health.get("available"))
            row["version"] = health.get("version")
            if not row["reachable"]:
                row["reason"] = "tls_certificate" if _tls_failure(health.get("error")) else "unreachable"
                row["diagnosis"] = ("The TLS certificate could not be verified; check the local trust chain."
                                    if row["reason"] == "tls_certificate" else "Ollama did not answer its health probe.")
        except Exception as exc:
            row["reason"] = "tls_certificate" if _tls_failure(exc) else "unreachable"
            row["diagnosis"] = ("The TLS certificate could not be verified; check the local trust chain."
                                if row["reason"] == "tls_certificate" else "Ollama did not answer its health probe.")

    # -------- ARR3-T07: certificates of the providers --------
    def _tls_fields(self, row: dict[str, Any]) -> None:
        """``tls_trust`` and the one button the card may offer: the system store, or the way back to certifi."""
        trust = effective_tls_trust(self._services.settings)
        row["tls_trust"] = trust
        row["tls_fix"] = None
        row["tls_revert"] = None
        if row["id"] in PROVIDERS and row.get("reason") == "tls_certificate" and trust != "system":
            label = TLS_FIX_LABELS["windows" if _is_windows() else "other"]
            row["tls_fix"] = {"trust": "system", "label": label}
        elif row["id"] in PROVIDERS and trust == "system":
            row["tls_revert"] = {"trust": "certifi", "label": TLS_REVERT_LABEL}

    def probe(self, identifier: str) -> dict[str, Any]:
        """The "Test connection" flow makes one request that generates nothing (the model list or Ollama's health). Only on request."""
        if identifier not in PROVIDERS:
            raise ServiceError(NOT_FOUND, "Connection not found", status=404, details={"id": identifier})
        row = self.check(identifier)
        if row["reason"] in {"key_missing", "disabled"}:
            outcome = "skipped"                       # nothing to try yet: the key or the switch is missing
        elif identifier == "ollama":
            outcome = "tls_certificate" if row["reason"] == "tls_certificate" else "ok" if row["reachable"] else "error"
        else:
            adapter = self._services.system.adapters.get(identifier)
            probe = getattr(adapter, "probe", None)
            try:
                outcome = probe() if callable(probe) else "skipped"
            except Exception:  # noqa: BLE001 - a probe never fails the route
                outcome = "error"
        self._probed[identifier] = outcome
        row = self.check(identifier)
        row["probe"] = outcome
        return row

    def probe_acp(self, identifier: str) -> dict[str, Any]:
        """Explicitly probe the installed Codex ACP adapter with initialize only; never activate or persist it."""
        if identifier != ACP_CONNECTION_ID:
            raise ServiceError(NOT_FOUND, "Connection not found", status=404, details={"id": identifier})
        row = self.check(identifier)
        executable = self._acp_resolver(Path.cwd())
        if executable is None:
            result = {"status": "not_installed"}
        else:
            result = self._acp_probe(executable, cwd=Path.cwd())
        if result.get("status") == "compatible":
            registry = getattr(self._services.executors, "registry", None)
            descriptor = registry.get(ACP_EXECUTOR_ID) if registry is not None else None
            if descriptor is None:
                result["descriptor_error"] = "executor_descriptor_unavailable"
            else:
                observed_at = self.clock().astimezone(timezone.utc).isoformat()
                evidence = CapabilityEvidence(
                    status=SupportState.SUPPORTED, source="codex-acp initialize",
                    provenance="runtime_probe", scope=ACP_EXECUTOR_ID, observed_at=observed_at,
                    values=frozenset({"acp"}))
                overlay = validate_executor_descriptor(replace(
                    descriptor, transports=tuple(dict.fromkeys((*descriptor.transports, "cli", "acp"))),
                    transport_evidence=evidence))
                result["observed_at"] = observed_at
                result["descriptor"] = overlay.to_dict()
        self._acp_probe_result = dict(result)
        self._acp_probe_path = executable
        return self.check(identifier)

    def acp_consent(self, bundle: str) -> dict[str, Any]:
        """Resolve the office area on the server; a client-supplied scope is never trusted."""
        self._services.bundle_path(bundle)
        located = self._services.offices.office_of(bundle)
        if located is None:
            raise ServiceError("invalid_state", "ACP requires a verified office area", status=409,
                               details={"reason": "acp_area_required"})
        scope = "/".join(located)
        setting = self._services.gui_settings.acp_consent(scope)
        keep_history = should_keep_history(self._services.offices, bundle, setting,
                                           self._services.gui_settings.acp_history_preference(scope))
        return {"bundle": bundle, "scope": scope, "configured": setting is not None,
                "allow_write": bool(setting and setting["allow_write"]), "allow_always": False,
                "keep_history": keep_history, "history_retention_days": 30}

    def set_acp_consent(self, bundle: str, allow_write: bool,
                        keep_history: bool | None = None) -> dict[str, Any]:
        current = self.acp_consent(bundle)
        self._services.gui_settings.set_acp_consent(current["scope"], allow_write=allow_write,
                                                    keep_history=keep_history)
        self._services.runs.acp.close_scope(current["scope"])
        return self.acp_consent(bundle)

    def set_acp_history(self, bundle: str, keep_history: bool) -> dict[str, Any]:
        """ACP-T07: save only the history choice of the area. It adds no consent and opens no permission."""
        current = self.acp_consent(bundle)
        self._services.gui_settings.set_acp_history_preference(current["scope"], keep_history)
        self._services.runs.acp.close_scope(current["scope"])
        return self.acp_consent(bundle)

    def set_tls_trust(self, identifier: str, trust: str, *, actor: str = "user:gui", channel: str = "gui") -> dict[str, Any]:
        """Write ``provider_tls_trust`` (``system`` or ``certifi``), record the change, drop the cached clients and probe again."""
        if identifier not in PROVIDERS:
            raise ServiceError(NOT_FOUND, "Connection not found", status=404, details={"id": identifier})
        before = effective_tls_trust(self._services.settings)
        self._services.gui_settings.set_value(TLS_SETTING, trust, actor=actor, channel=channel)    # 422 for anything else
        if before != trust:
            store = self._services.tasks.store
            with store.transaction() as conn:
                store.append_event(conn, TLS_EVENT, actor=actor, ref=identifier,
                                   cause=f"{identifier}: {before} -> {trust}",
                                   payload={"connection_id": identifier, "from": before, "to": trust})
        for adapter in getattr(self._services.system, "adapters", {}).values():
            reset = getattr(adapter, "reset_client", None)
            if callable(reset):
                reset()
        self._probed.clear()
        return self.probe(identifier)
