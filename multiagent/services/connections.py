# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Cached connection facts for model providers and executor apps, and the program file the person chose for a CLI.

EXA-T17: the one thing written here besides settings is the program file the person chose for a CLI in the native file
dialog (``<LOCAL_DIR>/cli-rutas.json``). It is checked with ``--version`` before it is saved, detection and the executors
use it, and a change of it pauses an active executor until the person activates it again.

GUI5-T54b: the apps are measured once at server start in the background (``start_background_check``), each app is complete
as soon as its own measurement ends, a request for an app that is being measured waits for that measurement instead of
starting another one, and the last result is saved (``apps-last-result.json``, the rows the GUI already shows) so the
page can draw it at once, with its age, while the new measurement runs.

USO-T18: while the server stays open ``list()`` reads the quota of the measured apps again (it detects nothing): in the background
when it is old, and before it answers when a limit it shows has already ended, so that app can be chosen again.

AGE-T01: ``list()`` and ``snapshot()`` also say which rows are ways to use the same app (``agents``, from ``app_ways.py``). The rows
do not change, and ``agents`` repeats nothing of them.

MOD-T10: in the GUI, ``list()`` also asks, in the background and at most once a day, which models each installed app offers
(``app_models.py`` has the table of the apps that can say it). ``app_models`` in both answers is when each list was read, the models
and what changed.
"""
from __future__ import annotations

import copy
import inspect
import json
import os
import re
import sys
import tempfile
import threading
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from ..adapters.tls import effective_tls_trust, is_tls_failure, provider_ssl_context
from ..executors import acp_probe, effort_levels, process
from ..executors.antigravity import LAUNCH_FLOOR_PERCENT, NOTICE_ID, PAUSE_FLOOR_PERCENT
from ..executors.acp_probe import probe_codex_acp, resolve_codex_acp
from ..routing.executor_capabilities import CapabilityEvidence, SupportState, validate_executor_descriptor
from ..sessions.usage_sources import parse_instant
from ..setup import detect as detect_module
from ..setup import guided
from ..setup.detect import COMMANDS, CONTRACT_DATE, detect
from . import app_ways, quota_groups
from .app_models import READERS, AppModels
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
# USO-T18: the apps are measured once, but their quota moves while the server stays open. ``list()`` reads it again when the last
# reading is this old, and sooner when a limit it shows has already ended (then at most once in ``QUOTA_ENDED_SECONDS``).
QUOTA_MAX_AGE_SECONDS = 300.0
QUOTA_ENDED_SECONDS = 60.0
# GUI5-T54b: the time one app may take to be measured (measured on 2026-12-12: the slowest app took 2.2 s, a hung command is
# cut by the process layer at 8 s, so two of them in a row take 16 s): after this, that app reads «did not respond in time»
# and the others are not held back. A request for an app already being measured waits at most the limit plus a margin.
APP_TIME_LIMIT_SECONDS = 12.0
FLIGHT_WAIT_SECONDS = APP_TIME_LIMIT_SECONDS + 5.0
# A check that arrives this soon after the automatic measurement of that same app takes its row instead of measuring again
# (the page asked for the row a moment before the measurement ended).
JOIN_GRACE_SECONDS = 5.0
# How long the raw facts of a measurement may be reused by the activation (the same 60 s it applies to the connection rows).
SHARED_REPORT_SECONDS = 60.0
# The last result, saved in the local folder: only the rows the GUI already shows (never the raw facts of the detector).
LAST_RESULT_FILE = "apps-last-result.json"
LAST_RESULT_SCHEMA = "maf.apps-last-result/1"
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
DISCOVERY_RELEASES = ("version", "session_state", "models")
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


def settings_notice(settings: Any, activations: Any = None) -> bool:
    """True when Antigravity's third-party notice is accepted in settings or in an active GUI activation."""
    if getattr(settings, "antigravity_notice_accepted", None) == NOTICE_ID:
        return True
    if activations is None:
        return False
    try:
        return activations.notice_accepted("antigravity_cli") == NOTICE_ID
    except Exception:  # noqa: BLE001 - unreadable activation state counts as not accepted
        return False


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


def _accepts(function: Callable[..., Any], *names: str) -> bool:
    """True when ``function`` takes every keyword in ``names`` (a ``**kwargs`` takes any)."""
    try:
        parameters = inspect.signature(function).parameters
    except (TypeError, ValueError):
        return False
    return (any(item.kind is inspect.Parameter.VAR_KEYWORD for item in parameters.values())
            or all(name in parameters for name in names))


class _Flight:
    """GUI5-T54b: one measurement of the apps that is running (or just ended): who is done, with which row, and the report."""

    def __init__(self, options: Mapping[str, Any], generation: int = 0):
        self.generation = generation        # the consent generation it started under: a result of an older one is dropped
        self.events = {identifier: threading.Event() for identifier in APPS}
        self.rows: dict[str, tuple[float, dict[str, Any]]] = {}     # identifier -> (when, row), set before the event
        self.finished = threading.Event()
        self.finished_at: float | None = None
        self.report: dict[str, Any] | None = None
        self.paths = dict(options.get("configured_paths") or {})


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
        self._probed: dict[str, str] = {}      # the outcome of the last "Test connection" of each provider
        self._acp_probe_result: dict[str, Any] | None = None
        self._acp_probe_path: str | None = None
        self._agent_probe: Callable[..., dict[str, Any]] = probe_codex_acp    # EXA-T06: the probe of an own agent (doubles replace it)
        self._agent_probes: dict[str, dict[str, Any]] = {}
        # GUI5-T54b: the measurement at server start. ``None``: it starts only with the real detector (a test that replaced the
        # detector is not measured behind its back); a test that wants it with its own detector sets ``True``.
        self.background_check_on_start: bool | None = None
        self._flight: _Flight | None = None
        self._saved_rows: dict[str, dict[str, Any]] | None = None     # the rows of the last result, read once from the file
        # GUI5-T54b, two locks only, never held together:
        #  * ``_state_lock``: ALL in-memory state (the consent and its generation, the flights, the probes that run, the rows,
        #    the saved rows, ``_closing`` and the save sequence). It is held to decide and to publish, never while waiting
        #    on a flight, an event or a probe, never during a detection, and never during a file read or a serialization.
        #    The one file access under it is the small settings file (the consent), so «read the consent, then publish» is
        #    one step; nothing in it ever calls back into this class.
        #  * ``_commit_lock``: only «check closing and the sequence, then ``os.replace``» of the saved file; the end of the
        #    server takes it once as a barrier, so no write lands after it.
        # Every answer to the consent (and the end of the server) starts a new generation. A measurement that began under an
        # older one is never stored, saved or shown.
        self._generation = 0
        self._row_generation: dict[str, int] = {}      # the generation each stored app row was measured under
        self._state_lock = threading.RLock()
        self._commit_lock = threading.Lock()
        self._closing = False
        self._probing: dict[str, threading.Event] = {}  # apps one check (or one inline measurement) is probing right now
        self._save_seq = 0                             # the n-th result to save; the file takes only newer ones than it has
        self._written_seq = 0
        # The last real fact of each app (never a timed-out one): what an activation compares with when an app does not answer.
        self._known_facts: dict[str, dict[str, Any]] = {}
        # USO-T18: the quota readings that run now (app row -> its end) and when each row's quota was last asked, and last asked
        # because a limit had ended.
        self._quota_reads: dict[str, threading.Event] = {}
        self._quota_asked: dict[str, datetime] = {}
        self._quota_ended_asked: dict[str, datetime] = {}
        # MOD-T10: the readings of models that run now (executor -> its end): one per app at a time.
        self._models_reads: dict[str, threading.Event] = {}
        # Only a program that stays asks by itself (the routes of the GUI turn it on): a console command ends before the answer.
        self.renews_models = False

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
        for reader in READERS.values():            # MOD-T10: the person sees every command before the yes that lets it run
            reads.setdefault(reader.program, []).append(list(reader.command))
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

    def set_discovery(self, answer: str, *, actor: str = "user:gui", channel: str = "gui", measure: bool = True) -> dict[str, Any]:
        """Save the person's answer. ``accepted`` makes the first measurement now; ``declined`` (also a withdrawal) stops them.

        UX-T23: with ``measure=False`` nothing is measured here. The rows come as ``snapshot()`` knows them, and the page checks
        each one with its own call, so the person sees how the search goes."""
        self._read_saved()                         # (the file is read before the lock: nothing below reads it)
        # The settings file is written FIRST, with no lock held (the end of the server never waits for it). Then, in one hold of
        # the lock, the new generation and the rows that fall are published from what the file says now: two answers that race
        # leave the last write in the file, and the state published by each is read from that file.
        for attempt in range(50):                  # (on Windows the replace fails while another thread is reading that file)
            try:
                self._services.gui_settings.set_app_discovery(answer, actor=actor, channel=channel)
                break
            except PermissionError:
                if attempt == 49:
                    raise
                time.sleep(0.02)
        with self._state_lock:
            self._generation += 1                  # (a measurement that began before this answer is dropped when it ends)
            allowed = self.discovery_allowed()
            for identifier in APPS:
                row = self._last.get(identifier)
                # every app is measured again after an answer (or shows «not searched yet»); only a row measured after the
                # answer began (a check that came in meanwhile, under the new generation) stays
                if row is not None and (not allowed or row.get("discovery") == CONSENT_REQUIRED
                                        or self._row_generation.get(identifier, -1) < self._generation):
                    self._last.pop(identifier, None)
            self._forget_saved_apps()              # GUI5-T54b: a saved row of an app is never shown without the person's yes
        self._save_last()                          # (the file is written outside the lock)
        store = self._model_store
        if store is not None and not allowed:      # MOD-T10: without the yes nothing that an app said about its models stays
            store.forget()
        return {"discovery": self.discovery(), **(self.list() if measure else self.snapshot())}

    def _app_unmeasured(self, identifier: str, allowed: bool | None = None) -> bool:
        row = self._last.get(identifier)
        if row is None:
            return True
        return (row.get("discovery") == CONSENT_REQUIRED) == (self.discovery_allowed() if allowed is None else allowed)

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
        saved_rows = self._read_saved()        # (read once from the file, never under the state lock)
        with self._state_lock:                 # the consent is read once, and every branch below uses that same value
            allowed = self.discovery_allowed()
            known = dict(self._last)
        saved = {identifier: row for identifier, row in saved_rows.items() if allowed or identifier not in APPS}
        rows = []
        for identifier in IDS:
            row = known.get(identifier)
            if row is not None and identifier in APPS and not allowed and row.get("discovery") != CONSENT_REQUIRED:
                row = None                       # the yes was withdrawn: what was measured is not shown any more
            if row is None and identifier in saved:
                # GUI5-T54b: the result of the last run, with its own age (``checked_at``); the page measures it again.
                rows.append({**saved[identifier], "measured": True, "saved": True})
            elif row is None:
                kind = "executor" if identifier in APPS or identifier == ACP_CONNECTION_ID else "model"
                rows.append({"id": identifier, "kind": kind, "label": LABELS[identifier], "measured": False})
            else:
                rows.append({**row, "measured": True})
        return {"connections": rows, "agents": app_ways.agents_view(), "app_models": self._models_view(),
                "detection_cache": {"scope": "service_memory", "observed_at": self._detection_observed_at()}}

    def fresh_snapshot(self, max_age: float = SNAPSHOT_MAX_AGE_SECONDS) -> dict[str, Any] | None:
        """The snapshot when every row is measured (the apps as the consent says), none is older than ``max_age`` seconds and
        none shows a limit that has already ended (USO-T18), else ``None`` and the caller uses ``list()``."""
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
            if age > max_age or self._limit_ended(row, now):
                return None
        return self.snapshot()

    # -------- GUI5-T54b: the last result, saved so the page can draw it at once --------
    @property
    def _last_file(self) -> Path | None:
        local_dir = getattr(getattr(self._services, "settings", None), "local_dir", None)
        return Path(local_dir) / LAST_RESULT_FILE if local_dir else None

    def _read_saved(self) -> dict[str, dict[str, Any]]:
        """The rows of the saved result by id (read once). A missing, broken or foreign file reads as none.

        The file is read with no lock held, so a stuck read never holds anything up but the caller. Callers that take
        ``_state_lock`` call this first."""
        with self._state_lock:
            if self._saved_rows is not None:
                return dict(self._saved_rows)
        rows = self._load_saved_file()
        with self._state_lock:
            if self._saved_rows is None:
                self._saved_rows = rows
            return dict(self._saved_rows)

    def _load_saved_file(self) -> dict[str, dict[str, Any]]:
        rows: dict[str, dict[str, Any]] = {}
        try:
            raw = json.loads(self._last_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and raw.get("schema") == LAST_RESULT_SCHEMA and isinstance(raw.get("rows"), list):
                for row in raw["rows"]:
                    if (isinstance(row, dict) and row.get("id") in IDS and isinstance(row.get("checked_at"), str)
                            and row.get("discovery") != CONSENT_REQUIRED):
                        rows[row["id"]] = row
        except (OSError, ValueError, AttributeError):
            rows = {}
        return rows

    def _save_last(self) -> None:
        """Write the rows measured now (what the GUI already shows, no raw detector facts). Atomic; a failure is ignored."""
        target = self._last_file
        if target is None or self._closing:
            return
        self._read_saved()                         # the file is read first, with no lock held (memory only below)
        with self._state_lock:
            if self._closing:
                return
            allowed = self.discovery_allowed()
            merged = self._read_saved()            # (in memory now) what was saved stays until the new measurement of that row replaces it
            for identifier in IDS:
                row = self._last.get(identifier)
                if identifier in APPS and not allowed:
                    merged.pop(identifier, None)   # without the person's yes no app row is written
                elif row is not None and row.get("discovery") != CONSENT_REQUIRED:
                    merged[identifier] = dict(row)
                elif row is not None:
                    merged.pop(identifier, None)   # «not searched yet» is not a result
            rows = [merged[identifier] for identifier in IDS if identifier in merged]
            self._saved_rows = {row["id"]: row for row in rows}
            self._save_seq += 1
            sequence = self._save_seq
        self._write_saved(target, rows, sequence)    # the file I/O is outside the lock: the end of the server never waits for it

    def _write_saved(self, target: Path, rows: list[dict[str, Any]], sequence: int) -> None:
        """Serialize to a temporary file with no lock held, then commit it: under ``_commit_lock`` (only the check and the
        ``os.replace``) it is dropped when the server ended or a newer result was written meanwhile."""
        name = None
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            handle, name = tempfile.mkstemp(prefix=LAST_RESULT_FILE + ".", suffix=".tmp", dir=target.parent)
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump({"schema": LAST_RESULT_SCHEMA, "saved_at": self.clock().astimezone(timezone.utc).isoformat(),
                           "rows": rows}, stream, indent=1, sort_keys=True, default=str)
                stream.write("\n")
            with self._commit_lock:
                if self._closing or sequence <= self._written_seq:
                    return                           # the server ended, or a newer result is in the file already
                os.replace(name, target)
                self._written_seq = sequence
                name = None
        except Exception:  # noqa: BLE001 - a result that cannot be saved never fails a check
            return
        finally:
            if name is not None:
                try:
                    os.unlink(name)
                except OSError:
                    pass

    def _forget_saved_apps(self) -> None:
        """The consent changed: no saved app row stays (the file is written again from the rows measured now). Called with
        ``_state_lock`` held."""
        self._saved_rows = {identifier: row for identifier, row in (self._saved_rows or {}).items() if identifier not in APPS}

    # -------- GUI5-T54b: the measurement at server start, and who waits for it --------
    def background_check_wanted(self) -> bool:
        if self.background_check_on_start is not None:
            return bool(self.background_check_on_start)
        return self.detector is detect

    def _detector_events(self, on_app_done: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
        """The extra keywords of the detector for the notice per app and the time limit (only when it takes them)."""
        extra: dict[str, Any] = {}
        if _accepts(self.detector, "on_app_done"):
            extra["on_app_done"] = on_app_done
        extra.update(self._time_limit())
        return extra

    def _time_limit(self) -> dict[str, Any]:
        return {"app_timeout_seconds": APP_TIME_LIMIT_SECONDS} if _accepts(self.detector, "app_timeout_seconds") else {}

    def start_background_check(self) -> bool:
        """Measure the apps once, in a thread of its own, and return at once. ``True`` when a measurement was started.

        Nothing starts without the person's yes to the search, while one is running, or when every app is measured already.
        Each app gets its row (``_last``) as soon as its own measurement ends.
        """
        return self._begin_flight(wait=False)[1]      # server start never waits for anything

    # The one gate to start a probe. Every path that measures (server start, check, retry, list, the activation) decides here,
    # in one hold of ``_state_lock``: the consent, the generation, ``_closing``, the flight that runs, the checks that run and
    # the cut-off probes that still run (read from the detector). Waiting for a blocker happens outside the lock.
    _POLL = object()

    def _blocker(self, identifiers: Iterable[str]) -> Any:
        """Called with ``_state_lock`` held: what keeps these apps from being probed now. ``None``: nothing; an ``Event``: wait
        for it; ``_POLL``: a cut-off probe still runs (the detector has no event for it)."""
        flight = self._flight
        live = flight is not None and not flight.finished.is_set()
        old = self._old_probes()
        for identifier in identifiers:
            event = self._probing.get(identifier)
            if event is not None:
                return event
            if live and not flight.events[identifier].is_set():
                return flight.events[identifier]
            if APPS[identifier] in old:
                return self._POLL
        return None

    def _wait_blocker(self, blocker: Any, deadline: float) -> bool:
        """Outside the lock. ``False``: the time is up (or the server ended); ``True``: look again."""
        remaining = deadline - time.monotonic()
        if remaining <= 0 or self._closing:
            return False
        if blocker is self._POLL:
            time.sleep(min(0.02, remaining))
        else:
            blocker.wait(min(remaining, 0.5))
        return True

    def _begin_flight(self, only: str | None = None, wait: bool = True) -> tuple[_Flight | None, bool]:
        """The one measurement of the apps: ``(flight, started)``. Every path that needs the apps measured (server start, the
        answer to the consent, a check of an app nobody measured, the composer options, the activation) comes here, so a
        running measurement is joined and never repeated. ``flight`` is ``None`` when there is nothing to measure (or the
        apps cannot be probed yet: a cut-off probe still runs and ``wait`` ran out). ``only``: the app that needs it."""
        options = self._detect_options()           # the chosen files are read here, before the lock
        deadline = time.monotonic() + FLIGHT_WAIT_SECONDS
        while True:
            with self._state_lock:
                if self._closing:
                    return None, False
                running = self._flight
                live = running is not None and not running.finished.is_set()
                if live and running.generation == self._generation:
                    return running, False
                allowed = self.discovery_allowed()
                if not allowed or not any(self._app_unmeasured(identifier, allowed)
                                          for identifier in ((only,) if only else APPS)):
                    return None, False
                blocker = running.finished if live else self._blocker(APPS)     # (a flight of an older answer ends first)
                if blocker is None:
                    flight = _Flight(options, self._generation)
                    self._flight = flight
                    threading.Thread(target=self._run_flight, args=(flight, options), name="connections-first-check",
                                     daemon=True).start()
                    return flight, True
            if not wait or not self._wait_blocker(blocker, deadline):
                return None, False

    def _claim_probe(self, identifiers: tuple[str, ...], needed: Callable[[bool], bool] | None = None) -> threading.Event | None:
        """Admit one direct probe of these apps (a check, or the inline measurement of all): ``None`` when it must not run (the
        server ended, no yes, ``needed`` says no, or a blocker did not end in time). The caller ends it with ``_release_probe``."""
        deadline = time.monotonic() + FLIGHT_WAIT_SECONDS
        while True:
            with self._state_lock:
                if self._closing:
                    return None
                allowed = self.discovery_allowed()
                if not allowed or (needed is not None and not needed(allowed)):
                    return None
                blocker = self._blocker(identifiers)
                if blocker is None:
                    token = threading.Event()
                    token.generation = self._generation          # what this probe began under (it is dropped if that changes)
                    for identifier in identifiers:
                        self._probing[identifier] = token
                    return token
            if not self._wait_blocker(blocker, deadline):
                return None

    def _release_probe(self, identifiers: tuple[str, ...], token: threading.Event) -> None:
        with self._state_lock:
            for identifier in identifiers:
                if self._probing.get(identifier) is token:
                    del self._probing[identifier]
        token.set()

    def cancel_background_check(self, timeout: float = 1.0) -> None:
        """The server ends: nothing new starts, what is running is dropped when it ends (never stored or saved), and this
        waits for it at most ``timeout`` seconds. The measuring thread is a daemon: it never holds the process."""
        with self._state_lock:                     # decided in the same step that every gate reads
            self._closing = True
            self._generation += 1
            flight = self._flight
        with self._commit_lock:                    # barrier: a write that already checked finishes; none starts after this
            pass
        if self._model_store is not None:
            self._model_store.close()
        if flight is not None and not flight.finished.is_set():
            flight.finished.wait(max(0.0, timeout))

    def _run_flight(self, flight: _Flight, options: Mapping[str, Any]) -> None:
        if self._closing:                           # the server ended before this thread began: nothing is measured
            for event in flight.events.values():
                event.set()
            flight.finished_at = time.monotonic()
            flight.finished.set()
            return
        plans_box: dict[str, Any] = {}
        reader = threading.Thread(target=lambda: plans_box.update(plans=self._read_plans()), name="connections-plans", daemon=True)
        reader.start()                      # the quota files are read while the apps are measured, once for every row
        builders: list[threading.Thread] = []

        def plans_now() -> dict[str, Any]:
            reader.join(APP_TIME_LIMIT_SECONDS)
            return plans_box.get("plans") or {"apps": []}

        def build(identifier: str, batch: dict[str, Any]) -> None:
            try:
                row = self._check_row(identifier, batch, plans_now(), flight.generation)
                flight.rows[identifier] = (time.monotonic(), row)
            except Exception:  # noqa: BLE001 - one row never stops the others
                pass
            finally:
                flight.events[identifier].set()

        def one_done(fact: dict[str, Any]) -> None:
            identifier = next((key for key, value in APPS.items() if value == fact.get("app")), None)
            if identifier is None or flight.events[identifier].is_set():
                return
            batch = {"observed_at": self.clock().astimezone(timezone.utc).isoformat(),
                     "contexts": {"packaged_process": {"apps": [fact]}}}
            worker = threading.Thread(target=build, args=(identifier, batch), name="connections-row", daemon=True)
            builders.append(worker)         # a slow quota read of one app never holds back the notice of the next
            worker.start()

        try:
            try:
                report = self.detector(cwd=Path.cwd(), context="packaged_process", include_antigravity=True,
                                       parallel_apps=True, include_requirements=False,
                                       **self._detector_events(one_done), **options)
            except Exception:  # noqa: BLE001
                report = {}
            for worker in list(builders):
                worker.join(FLIGHT_WAIT_SECONDS)
            for identifier in APPS:         # a detector that does not tell app by app: every row from its one report
                if not flight.events[identifier].is_set():
                    build(identifier, report if isinstance(report, dict) else {})
            flight.report = report if self._shareable(report) else None
            self._remember_facts(report, flight.generation)
        finally:
            for event in flight.events.values():
                event.set()
            flight.finished_at = time.monotonic()
            self._save_last()
            flight.finished.set()

    def _join_flight(self, identifier: str, retry: bool = False) -> dict[str, Any] | None:
        """The row of an app that is being measured by the background check (waiting for it), or one it made a moment ago.

        ``None`` when nothing runs for it: the caller measures it itself, as before. An explicit check later than
        ``JOIN_GRACE_SECONDS`` after the automatic one is a new measurement. ``retry`` (the person pressed «Retry» or
        «Check again») joins a measurement that is still running but never takes the row of one that ended: it measures.
        """
        with self._state_lock:
            flight = self._flight
            if flight is None or identifier not in flight.events or flight.generation != self._generation:
                return None
        entry = flight.rows.get(identifier)
        if retry and (entry is not None or flight.finished.is_set()):
            return None                        # that app already answered (or the measurement ended): a retry measures again
        if entry is None and not flight.finished.is_set():
            flight.events[identifier].wait(FLIGHT_WAIT_SECONDS)
            entry = flight.rows.get(identifier)
        if entry is None or time.monotonic() - entry[0] >= JOIN_GRACE_SECONDS:
            return None
        with self._state_lock:                 # the wait may have crossed a path change or a withdrawal: the row is of an old answer
            if flight.generation != self._generation or self._closing:
                return None
        return dict(entry[1])

    @staticmethod
    def _shareable(report: Any) -> bool:
        """A report the activation may reuse: it has the facts of the apps. A fact of an app that did not answer in time is
        in it as ``timed_out`` and is replaced when the activation takes the report (``_known_for_unknown``)."""
        try:
            facts = report["contexts"]["packaged_process"]["apps"]
        except (KeyError, TypeError):
            return False
        return bool(facts) and all(isinstance(fact, dict) for fact in facts)

    def _remember_facts(self, report: Any, generation: int | None = None) -> None:
        """Keep the last real fact of each app (a timed-out one is not a fact about the app). ``generation``: the one the
        measurement began under; the facts are published under ``_state_lock`` only while it is still the current one."""
        try:
            facts = report["contexts"]["packaged_process"]["apps"]
        except (KeyError, TypeError):
            return
        with self._state_lock:
            if self._closing or (generation is not None and generation != self._generation):
                return
            for fact in facts:
                if isinstance(fact, dict) and fact.get("app") and fact.get("detection") in {"detected", "not_detected"}:
                    self._known_facts[fact["app"]] = dict(fact)

    def _previous_fact(self, app: str) -> dict[str, Any] | None:
        """What was known of an app before it did not answer: its last real fact, else (cold process) the file, major version
        and account of the active executor's own activation. Its session reads ``unknown``."""
        known = self._known_facts.get(app)
        if known is not None:
            return {**known, "session": {"state": "unknown"}}
        activations = getattr(self._services, "executor_activations", None)
        try:
            for identifier, name in APPS.items():
                entry = activations._read().get(identifier) if name == app else None
                fingerprint = entry.get("fingerprint") if isinstance(entry, dict) and entry.get("paused") is None else None
                if isinstance(fingerprint, dict) and isinstance(fingerprint.get("path"), str):
                    major = fingerprint.get("major")
                    return {"app": app, "detection": "detected", "path": fingerprint["path"],
                            "version": major if isinstance(major, str) else None,
                            "account": fingerprint.get("account"), "session": {"state": "unknown"}}
        except Exception:  # noqa: BLE001 - nothing known reads as nothing known
            return None
        return None

    def _known_for_unknown(self, report: Any, generation: int | None = None) -> Any:
        """The report for the activation: an app that did not answer in time is replaced by what was known of it before, so
        a slow app never changes a fingerprint (it keeps its activation as it was and never pauses it). An app with no
        previous knowledge stays as measured."""
        try:
            facts = report["contexts"]["packaged_process"]["apps"]
        except (KeyError, TypeError):
            return report
        self._remember_facts(report, generation)
        for index, fact in enumerate(facts):
            if isinstance(fact, dict) and fact.get("detection") == "timed_out":
                previous = self._previous_fact(fact.get("app"))
                if previous is not None:
                    facts[index] = previous
        return report

    def _join_whole_flight(self) -> None:
        with self._state_lock:
            flight = self._flight
            allowed = self.discovery_allowed()
        if flight is not None and not flight.finished.is_set() and allowed:     # a withdrawal never waits
            flight.finished.wait(FLIGHT_WAIT_SECONDS)

    def shared_detector(self, original: Callable[..., dict]) -> Callable[..., dict]:
        """A detector for the activation: the same call, but a full measurement of the apps that the background check is
        making (or made less than 60 s ago, with the same chosen files) is reused, so the apps are not measured twice.

        The report is the detector's own raw one (files, versions, accounts, sessions): the fingerprint of an activation still
        reads real facts of this run, never the saved rows. Any other call goes to ``original``.
        """
        def not_measured(identifiers: tuple[str, ...], context: Any) -> dict:
            skipped = [detect_module._timed_out_app(APPS[identifier], context or "packaged_process") for identifier in identifiers]
            return self._known_for_unknown({"contexts": {"packaged_process": {"state": "not_measured", "apps": skipped}}})

        def stale(generation: int) -> bool:
            with self._state_lock:
                return generation != self._generation or self._closing

        def detector(**kwargs: Any) -> dict:
            if "app" not in kwargs and kwargs.get("parallel_apps"):
                with self._state_lock:
                    flight = self._flight
                if flight is None or flight.finished.is_set():
                    flight = self._begin_flight()[0] or flight       # apps nobody measured: one measurement, shared with the rest
                with self._state_lock:
                    current = flight is not None and flight.generation == self._generation
                if current and dict(kwargs.get("configured_paths") or {}) == flight.paths:
                    if not flight.finished.is_set():
                        flight.finished.wait(FLIGHT_WAIT_SECONDS)
                    if (flight.report is not None and flight.finished_at is not None
                            and time.monotonic() - flight.finished_at < SHARED_REPORT_SECONDS):
                        if stale(flight.generation):           # the answer changed while this waited: nothing of it is handed on
                            return not_measured(tuple(APPS), kwargs.get("context"))
                        return self._known_for_unknown(copy.deepcopy(flight.report), flight.generation)
            # The activation measures by itself: through the one gate like everything else. If the gate says no (no yes, the
            # server ended, or a probe of these apps still runs), nothing is probed: the apps read «did not answer» and
            # ``_known_for_unknown`` gives back what the activation knew, so nothing is paused or changed.
            identifiers = tuple(key for key, value in APPS.items() if value == kwargs["app"]) if kwargs.get("app") else ()
            identifiers = identifiers or tuple(APPS)
            token = self._claim_probe(identifiers)
            if token is None:
                return not_measured(identifiers, kwargs.get("context"))
            try:
                if "app_timeout_seconds" not in kwargs and _accepts(original, "app_timeout_seconds"):
                    kwargs["app_timeout_seconds"] = APP_TIME_LIMIT_SECONDS
                report = original(**kwargs)
                if stale(token.generation):                    # withdrawn or the path changed while it measured: not handed on
                    return not_measured(identifiers, kwargs.get("context"))
                return self._known_for_unknown(report, token.generation)
            finally:
                self._release_probe(identifiers, token)

        return detector

    def _read_plans(self) -> dict[str, Any]:
        """The plan usage of every app, read once; a failed read is an empty one (a row then shows no quota)."""
        try:
            return self._services.usage.plans()
        except Exception:
            return {"apps": []}

    def _read_plan(self, app: str) -> dict[str, Any]:
        """The plan usage of one app, as ``plans()`` gives it (the others are not read)."""
        reader = getattr(self._services.usage, "plan", None)
        if not callable(reader):
            return self._read_plans()
        try:
            return {"apps": [reader("antigravity" if app == "agy" else app)]}
        except Exception:
            return {"apps": []}

    # -------- USO-T18: the quota is read again while the server stays open --------
    @staticmethod
    def _limit_ended_at(row: Mapping[str, Any], now: datetime) -> datetime | None:
        """Latest passed reset instant of a row that still says «limit reached», or ``None``."""
        windows = (row.get("quota") or {}).get("windows") or []
        times = [window.get("resets_at") for window in windows if quota_groups.used_up(window)]
        times += [row.get("paused_until"), (row.get("limit") or {}).get("resets_at")]
        ended = [moment for moment in (parse_instant(value) for value in times) if moment is not None and moment <= now]
        return max(ended, default=None)

    @staticmethod
    def _limit_ended(row: Mapping[str, Any], now: datetime) -> bool:
        """The row still says «limit reached», and the time it gave for the reset has passed."""
        return ConnectionServices._limit_ended_at(row, now) is not None

    def _quota_target(self, identifier: str) -> dict[str, Any] | None:
        """Current row of an installed, measured app whose quota may be read again; ``None`` otherwise.
        Called with ``_state_lock`` held."""
        app = APPS[identifier]
        row = self._last.get(identifier)
        if row is None or self._app_unmeasured(identifier, True) or not row.get("installed") or app not in self._detected_facts:
            return None
        return row

    def _start_quota_read(self, identifier: str, row: Mapping[str, Any], ended_at: datetime | None,
                          now: datetime, again: bool = False) -> threading.Event | None:
        """Start one quota reading for ``identifier`` when its known age has expired; ``None`` if still recent. ``again``: the
        reading just waited for began before the limit ended, so nothing holds this one back.
        Called with ``_state_lock`` held."""
        ended = ended_at is not None
        asked = self._quota_asked.get(identifier)
        if ended and asked is not None and asked < ended_at:
            # An ask before the limit ended says nothing about now. The last one made because a limit had ended still counts: an
            # app whose reset time keeps moving forward is not read, and waited for, on every visit.
            asked = None if again else self._quota_ended_asked.get(identifier)
        measured = None if ended else parse_instant(row.get("checked_at"))   # a limit that ended does not wait for its age
        known = [moment for moment in (measured, asked) if moment]
        if known and (now - max(known)).total_seconds() < (QUOTA_ENDED_SECONDS if ended else QUOTA_MAX_AGE_SECONDS):
            return None
        running = threading.Event()
        self._quota_asked[identifier] = now
        if ended:
            self._quota_ended_asked[identifier] = now
        self._quota_reads[identifier] = running
        threading.Thread(target=self._renew_quota, args=(identifier, row, ended, self._generation, running),
                         name="connections-quota", daemon=True).start()
        return running

    def _renew_quotas(self) -> bool:
        """Read again the quota of the measured apps that need it, each in a thread of its own. It detects nothing.

        It waits only for the apps whose limit has ended: until their quota is read they cannot be chosen. If a reading that
        began before the limit ended was still running, this waits for it and reads once more in the same answer. For the
        others what is known goes out at once. ``True`` while some reading still runs, so the page asks again in a moment.
        """
        waits: list[tuple[str, threading.Event, bool]] = []
        with self._state_lock:
            now = self.clock().astimezone(timezone.utc)
            if self._closing or not self.discovery_allowed():
                return False
            for identifier in APPS:
                row = self._quota_target(identifier)
                if row is None:
                    continue
                ended_at = self._limit_ended_at(row, now)
                running = self._quota_reads.get(identifier)
                stale = False
                if running is None:
                    running = self._start_quota_read(identifier, row, ended_at, now)
                    if running is None:
                        continue
                elif ended_at is not None:
                    asked = self._quota_asked.get(identifier)
                    stale = asked is None or asked < ended_at
                if ended_at is not None:
                    waits.append((identifier, running, stale))
        deadline = time.monotonic() + APP_TIME_LIMIT_SECONDS
        for _, running, _ in waits:
            running.wait(max(0.0, deadline - time.monotonic()))
        recheck = [identifier for identifier, running, stale in waits if stale and running.is_set()]
        if recheck:
            second_waits: list[threading.Event] = []
            with self._state_lock:
                if not self._closing and self.discovery_allowed():
                    now = self.clock().astimezone(timezone.utc)
                    for identifier in recheck:
                        row = self._quota_target(identifier)
                        if row is None:
                            continue
                        ended_at = self._limit_ended_at(row, now)
                        if ended_at is None:
                            continue
                        running = (self._quota_reads.get(identifier)
                                   or self._start_quota_read(identifier, row, ended_at, now, again=True))
                        if running is not None:
                            second_waits.append(running)
            for running in second_waits:
                running.wait(max(0.0, deadline - time.monotonic()))
        with self._state_lock:
            return bool(self._quota_reads)

    def _renew_quota(self, identifier: str, before: dict[str, Any], ended: bool, generation: int, done: threading.Event) -> None:
        """The same row with a new quota, from the facts it was measured with. A reading with no data changes nothing, but for a
        limit that ended in an app that can be used without one."""
        app = APPS[identifier]
        try:
            plans = self._read_plan(app)
            entry = next((item for item in plans["apps"] if item.get("app") == ("antigravity" if app == "agy" else app)), {})
            if entry.get("status") not in {"ok", "partial"} and not (ended and app in {"claude", "codex"}):
                return
            with self._state_lock:
                fact = dict(self._detected_facts[app][1])
            batch = {"observed_at": before.get("detection_observed_at"), "contexts": {"packaged_process": {"apps": [fact]}}}
            row = self._check(identifier, batch, plans)
            row.pop("_effects", None)
            # the app itself was not measured again: its times stay, and the quota carries the time of its own reading
            row.update(checked_at=before["checked_at"], detection_observed_at=before.get("detection_observed_at"))
            with self._state_lock:
                if self._closing or generation != self._generation or self._last.get(identifier) is not before:
                    return                         # the answer changed, or somebody measured the app meanwhile
                self._last[identifier] = row
            self._save_last()
        except Exception:  # noqa: BLE001 - a reading that fails leaves what was known
            return
        finally:
            with self._state_lock:
                if self._quota_reads.get(identifier) is done:
                    del self._quota_reads[identifier]
            done.set()

    # -------- MOD-T10: which models each app offers --------
    @property
    def _model_store(self) -> AppModels | None:
        return getattr(getattr(self._services, "usage", None), "app_models", None)

    def app_version(self, identifier: str) -> str | None:
        """The version of an app as it was last measured, or ``None``."""
        with self._state_lock:
            return (self._last.get(identifier) or {}).get("version")

    def _models_view(self, identifiers: Iterable[str] = READERS, blocked: Mapping[str, str] | None = None) -> dict[str, Any]:
        """``{executor: {read_at, models, new, retired, reason, reading}}`` as it is known now. Nothing is asked here.
        ``blocked``: why the app was not asked just now, which goes before the reason of its last reading."""
        store = self._model_store
        if store is None:
            return {}
        now = self.clock()
        with self._state_lock:
            reading = set(self._models_reads)
        return {identifier: {**store.view(identifier, now), "reading": identifier in reading,
                             **({"reason": blocked[identifier]} if blocked and identifier in blocked else {})}
                for identifier in identifiers}

    def _models_blocked(self, identifier: str) -> str | None:
        """Why this app cannot be asked for its models now, or ``None``: the same conditions as its other read-only commands, and a
        session. Called with ``_state_lock`` held."""
        if self._closing:
            return "closing"
        if not self.discovery_allowed():
            return CONSENT_REQUIRED
        if not self._services.usage._live_allowed():
            return "mock_mode"
        if self._app_unmeasured(identifier, True):
            return "not_measured"
        row = self._last[identifier]
        if not row.get("installed"):
            return "not_installed"
        return None if row.get("session") == "signed_in" else "no_session"

    def _start_models_read(self, identifier: str) -> threading.Event:
        """Ask one app in a thread of its own. Called with ``_state_lock`` held and no reading of this app running."""
        running = threading.Event()
        self._models_reads[identifier] = running
        threading.Thread(target=self._read_models, args=(identifier, self._last[identifier].get("version"), self._generation, running),
                         name="connections-models", daemon=True).start()
        return running

    def _read_models(self, identifier: str, version: str | None, generation: int, done: threading.Event) -> None:
        store = self._model_store
        try:
            try:
                models, reason = self._services.usage.read_app_models(
                    READERS[identifier], self.chosen_executables().get(identifier))
            except Exception:  # noqa: BLE001 - whatever happens, it is a reading that failed: it is not repeated at once
                models, reason = {}, "failed"
            with self._state_lock:
                if self._closing or generation != self._generation:
                    return                         # the answer or the program file changed meanwhile, or the server ended
                if models and reason is None:
                    store.keep(identifier, models, now=self.clock(), version=version)
                else:
                    store.failed(identifier, reason or "empty", now=self.clock())
            store.save(identifier)                 # (the file is written outside the lock)
        finally:
            with self._state_lock:
                if self._models_reads.get(identifier) is done:
                    del self._models_reads[identifier]
            done.set()

    def _renew_models(self) -> bool:
        """Ask the apps whose list is a day old, or was given by another version, without waiting for any. ``True`` while some
        reading still runs, so the page asks again in a moment."""
        store = self._model_store
        if store is None:
            return False
        with self._state_lock:
            now = self.clock()
            for identifier in READERS if self.renews_models else ():
                if identifier not in self._models_reads and self._models_blocked(identifier) is None and store.due(
                        identifier, self._last[identifier].get("version"), now):
                    self._start_models_read(identifier)
            return bool(self._models_reads)

    def refresh_models(self, app: str | None = None) -> dict[str, Any]:
        """The person pressed «Update»: ask one app, or every app that can say its models, whatever the age of its list.

        It waits for the answers, and takes the reading that already runs instead of starting another. An app that cannot be asked
        keeps the list it had and says why (``reason``)."""
        if app is not None and app not in IDS:
            raise ServiceError(NOT_FOUND, "Connection not found", status=404, details={"id": app})
        if app is not None and app not in READERS:
            raise _reject("no_reader", "This app does not say which models it offers", id=app)
        wanted = tuple(READERS) if app is None else (app,)
        if self._model_store is None:
            return {"apps": {}}
        self._join_whole_flight()
        for identifier in wanted:                  # an app nobody measured since the start is measured first, as «Check again» does
            with self._state_lock:
                measure = self._models_blocked(identifier) == "not_measured"
            if measure:
                self.check(identifier)
        blocked: dict[str, str] = {}
        waits: list[threading.Event] = []
        with self._state_lock:
            for identifier in wanted:
                why = self._models_blocked(identifier)
                if why is not None:
                    blocked[identifier] = why
                else:
                    waits.append(self._models_reads.get(identifier) or self._start_models_read(identifier))
        deadline = time.monotonic() + APP_TIME_LIMIT_SECONDS
        for running in waits:
            running.wait(max(0.0, deadline - time.monotonic()))
        return {"apps": self._models_view(wanted, blocked)}

    def list(self) -> dict[str, Any]:
        self._join_whole_flight()           # GUI5-T54b: the apps are being measured already: wait for that, do not measure again
        # Nothing below holds a lock while it waits or measures; ``_state_lock`` is taken only to decide and to publish.
        with self._state_lock:
            wanted = self.discovery_allowed() and any(self._app_unmeasured(identifier) for identifier in APPS)
        if wanted:
            if self.background_check_wanted():
                flight = self._begin_flight()[0]     # one measurement for everybody: join the running one, or make it
                if flight is not None:
                    flight.finished.wait(FLIGHT_WAIT_SECONDS)
            else:
                # one inline measurement of every app at a time (two lists at once measure them once: the second one is
                # not admitted because the first still probes, and by then the rows are there)
                token = self._claim_probe(tuple(APPS), lambda allowed: any(self._app_unmeasured(i, allowed) for i in APPS))
                if token is not None:
                    try:
                        try:
                            batch = self.detector(cwd=Path.cwd(), context="packaged_process",
                                                  include_antigravity=True, parallel_apps=True,
                                                  include_requirements=False, **self._time_limit(), **self._detect_options())
                        except Exception:
                            batch = {}
                        plans = self._read_plans()      # once for every row, not once per app
                        for identifier in IDS:
                            if identifier in APPS and self._app_unmeasured(identifier):
                                self._check_row(identifier, batch, plans, token.generation, remeasure=False)
                    finally:
                        self._release_probe(tuple(APPS), token)
        for identifier in IDS:
            if identifier in {"gemini", ACP_CONNECTION_ID} or identifier not in self._last or (
                    identifier in APPS and self._app_unmeasured(identifier)):
                self.check(identifier)
        renewing = self._renew_quotas()
        renewing = self._renew_models() or renewing      # the page asks again in a moment for both, and then reads the menus
        with self._state_lock:
            originals = dict(self._last)
        rows = {identifier: dict(row) for identifier, row in originals.items()}
        for identifier in IDS:
            if identifier not in rows:                # the consent changed while this ran, or a probe still runs: not measured
                rows[identifier] = {"id": identifier, "measured": False}
        # A complete snapshot gives every limited row the same eligible alternatives.
        for identifier in IDS:
            row = rows[identifier]
            if row.get("limit") or row.get("reason") in LIMIT_REASONS or quota_groups.app_limit((row.get("quota") or {}).get("windows")):
                row["limit"] = limit_notice(self._services, identifier, rows=rows.values())
                if identifier in originals:
                    originals[identifier]["limit"] = row["limit"]
        return {"connections": [rows[identifier] for identifier in IDS], "agents": app_ways.agents_view(),
                "app_models": self._models_view(), "quota_renewing": renewing,
                "detection_cache": {"scope": "service_memory", "observed_at": self._detection_observed_at()}}

    def check(self, identifier: str, *, batch: dict[str, Any] | None = None,
              plans: dict[str, Any] | None = None, retry: bool = False) -> dict[str, Any]:
        """Measure one row. ``batch`` and ``plans`` are what ``list()`` already measured and read for every row.
        ``retry``: the person asked for this app again, so a measurement that already ended is never taken for the answer."""
        if identifier not in IDS:
            raise ServiceError(NOT_FOUND, "Connection not found", status=404, details={"id": identifier})
        if identifier not in APPS or batch is not None:
            return self._check_row(identifier, batch, plans, None)
        if self.background_check_wanted():
            self._begin_flight(only=identifier)         # nobody measured it: the apps are measured once, for this check too
        joined = self._join_flight(identifier, retry)    # GUI5-T54b: being measured by the background check: take its row
        if joined is not None:
            return joined
        if not self.discovery_allowed():
            return self._check_row(identifier, batch, plans, None)      # «not searched yet»: nothing to wait for
        token = self._claim_probe((identifier,))
        if token is None:
            # a cut-off probe, another check or a flight still probes this app (or the server ended): no second probe starts
            with self._state_lock:
                known = self._last.get(identifier)
            return dict(known) if known is not None else {**self._blank_row(identifier), "measured": False}
        try:
            if retry:
                forget = getattr(self._services.usage, "forget_failed_plan", None)
                if callable(forget):
                    forget(APPS[identifier])
            return self._check_row(identifier, batch, plans, token.generation, remeasure=True)
        finally:
            self._release_probe((identifier,), token)

    def _old_probes(self) -> frozenset[str]:
        """The apps whose probe was cut off by the time limit and still runs (the detector tells; none that does not)."""
        reader = getattr(self.detector, "timed_out_probes_running", None)
        if reader is None and self.detector is detect:
            reader = detect_module.timed_out_probes_running
        try:
            return frozenset(reader()) if reader is not None else frozenset()
        except Exception:  # noqa: BLE001
            return frozenset()

    def _check_row(self, identifier: str, batch: dict[str, Any] | None, plans: dict[str, Any] | None,
                   generation: int | None, remeasure: bool | None = None) -> dict[str, Any]:
        """Measure one row and store it, unless the consent changed while it ran (then it is dropped: what is stored, saved
        or shown never outlives the person's answer). ``generation`` is the one the measurement began under (a flight's own, or
        the one the probe was admitted under). ``remeasure``: when it is dropped because the answer changed and stands, ask the
        one measurement again (default: only a check that fixed no generation)."""
        fixed = (generation is not None) if remeasure is None else not remeasure
        began = generation if generation is not None else self._generation
        row = self._check(identifier, batch, plans)
        effects = row.pop("_effects", None)          # what the measurement learned: published with the row, or dropped with it
        with self._state_lock:
            # the generation and the person's yes are read again here, in the same step that stores the row
            stored = identifier not in APPS or (began == self._generation and not self._closing and (
                row.get("discovery") == CONSENT_REQUIRED or self.discovery_allowed()))
            if stored:
                self._last[identifier] = row
                self._row_generation[identifier] = began
                if effects is not None:
                    effect_id, effect_app, effect_fact = effects
                    self._detected_facts[effect_app] = (self.clock().astimezone(timezone.utc), effect_fact)
                    for key in ("detected", "not_detected"):
                        if effect_fact.get("detection") == key:
                            self._known_facts[effect_app] = dict(effect_fact)
        if stored:
            if effects is not None:
                self._record_help(effects[0], effects[2])    # (the record is a database write: after the lock, only if stored)
            self._save_last()
            return dict(row)
        if not self.discovery_allowed():
            return self._unsearched_row(identifier)      # withdrawn meanwhile: nothing measured is returned or kept
        if fixed or self._closing:
            return dict(row)                             # a flight of an older answer (or the end of the server): not stored
        return self.check(identifier)                    # the answer changed and stands: through the one measurement again

    def _unsearched_row(self, identifier: str) -> dict[str, Any]:
        row = self._blank_row(identifier)
        self._unsearched(row, APPS[identifier])
        row["available"] = row["reason"] is None
        return row

    def _blank_row(self, identifier: str) -> dict[str, Any]:
        now = self.clock().astimezone(timezone.utc).isoformat()
        return {"id": identifier,
                "kind": "executor" if identifier in APPS or identifier == ACP_CONNECTION_ID else "model",
                "installed": None, "version": None, "session": "not_applicable",
                "key_configured": None, "key_setting": None, "key_file": None,
                "reachable": None, "enabled": True, "quota": None,
                "available": False, "reason": None, "missing_step": None,
                "checked_at": now}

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
        if row.get("limit") or row.get("reason") in LIMIT_REASONS or quota_groups.app_limit((row.get("quota") or {}).get("windows")):
            row["limit"] = limit_notice(self._services, identifier, rows=[*self._last.values(), row])
        return row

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
        with self._state_lock:                     # a measurement that began under the old path is dropped when it ends
            self._generation += 1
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
        if not self.discovery_allowed():
            self._unsearched(row, app)
            return
        try:
            observed = batch if batch is not None else self.detector(
                cwd=Path.cwd(), context="packaged_process", include_antigravity=True, app=app,
                include_requirements=False, **self._time_limit(), **self._detect_options())
            apps = observed["contexts"]["packaged_process"].get("apps", [])
            fact = next((item for item in apps if item.get("app") == app), {})
        except Exception:
            fact = {}
        if fact and fact.get("detection") != "timed_out":
            # A fact of an app that did not answer in time is not a fact about the app: the fingerprint of an activation is
            # never compared with it (that would pause an active app for being slow), so it is not kept for that use.
            row["_effects"] = (identifier, app, dict(fact))      # ``_check_row`` publishes it with the row, or drops it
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
        if fact.get("detection") == "timed_out":
            row["detection_timed_out"] = True       # GUI5-T54b: «did not respond in time · retry»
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
            row["notice_accepted"] = self._agy_notice_accepted()
        if fact.get("detection") == "timed_out":
            row["reason"] = "detection_timed_out"       # GUI5-T54b: nothing is known about the app: not «disabled», not «missing»
        elif row["installed"] is False:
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
            row["pause"] = {"until": state.get("paused_until")}      # USO-T20: a saved pause, not a quota that ran out by itself
        if row["reason"] is None and row["version_result"] in {"probe_failed", "timed_out", "uninterpretable"}:
            row["reason"] = "version_check_failed"
        self._quota(row, app, plans)

    def _agy_notice_accepted(self) -> bool:
        """One check for agy notice acceptance across measured and unsearched connection rows."""
        return settings_notice(self._services.settings, getattr(self._services, "executor_activations", None))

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
            row["notice_accepted"] = self._agy_notice_accepted()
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
        windows = quota_groups.row_windows(entry.get("windows"))
        ended = quota_groups.app_limit(windows)      # USO-T20: only when no model has quota; one group or one model does not stop the app
        # GUI5-T55: the time the usage reading itself was taken (its source), so the chat can say how old the quota is;
        # None when the reading has no time. Never `checked_at`, which is when this row was built.
        row["quota"] = {"status": entry.get("status"), "windows": windows,
                        "observed_at": (entry.get("source") or {}).get("observed_at")}
        if app in {"claude", "codex"} and row["reason"] is None and ended:
            row["reason"] = "quota_paused"
        # CUO-T01 / USO-T16: live account quota or fresh cache proves the Copilot session and hard limit.
        if app == "copilot":
            source_kind = (entry.get("source") or {}).get("kind")
            monthly = next((item for item in entry.get("windows", []) if item.get("window") == "monthly"), None)
            quota_verified = (
                source_kind in {"copilot_cache", "copilot_account_quota"}
                and entry.get("status") in {"ok", "partial"}
                and (monthly is None or monthly.get("state") != "window_reset")
            )
            if quota_verified:
                row["verification"] = "verified"
                row["session"] = "signed_in"
                row.pop("session_note", None)
                if row["reason"] == "session_unverifiable":
                    row["reason"] = None
                if ended:
                    row["limit"] = {"code": "limit_reached", "resets_at": ended["resets_at"],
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
            binding = quota_groups.app_binding(windows)
            if row["reason"] is None and ended:
                row["reason"] = "quota_below_pause_floor"
            elif row["reason"] is None and binding is not None:
                # The app as a whole: what its group with the most room has left. Each model has its own answer (models_quota).
                remaining = 100 - binding["used_percent"]
                if remaining < LAUNCH_FLOOR_PERCENT:
                    row["warning"] = {"reason": ("quota_below_pause_floor" if remaining < PAUSE_FLOOR_PERCENT
                                                 else "quota_below_launch_floor"),
                                      "remaining_percent": remaining, "resets_at": binding["resets_at"]}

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
