# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Activate an executor from the GUI, on the server (EJE-T01): the fingerprint, the local setting and the pause.

Only a person turns an executor on, one at a time, after reading a fixed note and with the one-use code of the
approvals (``executor_activate``). The setting is a local file, ``<local_dir>/executors-activados.json``; the catalog
keeps every executor off and ``apply_to_config`` turns on the active ones when the registry loads. Nothing here starts,
detects on its own or enables an application: ``fingerprint`` asks the same detector as "Connections" (a fixed
``--version`` and the status command of each CLI) and never reads a token.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .errors import INVALID_STATE, NOT_FOUND, ServiceError

if TYPE_CHECKING:
    from . import ApplicationServices

ACTIVATIONS_FILE = "executors-activados.json"
ACTIVATIONS_SCHEMA = "maf.executor-activations/1"
KILL_MARKER = "maf.kill-switch/1"
NOTICE_IDS = {"antigravity_cli": "agy-third-party-notice/1"}
EXECUTOR_IDS = ("codex_cli", "claude_cli", "copilot_cli", "antigravity_cli", "codex_acp")
STATES = ("not_installed", "no_session", "ready", "active", "paused")
APPROVAL_KIND = "executor_activate"
NOTE_ID = "executor-activation-note/1"
ACTIVATED_EVENT = "executor.activated"
DEACTIVATED_EVENT = "executor.deactivated"
USER_ACTOR = "user:gui"
SYSTEM_ACTOR = "system:executor-activations"
CHANNEL = "gui"
# the executor ids and the app names of the detector (``setup/detect.py``)
_APPS = {"codex_cli": "codex", "claude_cli": "claude", "copilot_cli": "copilot", "antigravity_cli": "agy"}
_LABELS = {"codex_cli": "Codex", "claude_cli": "Claude", "copilot_cli": "Copilot", "antigravity_cli": "Antigravity", "codex_acp": "Codex ACP"}
_MAJOR = re.compile(r"v?(\d+)")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _conflict(reason: str, message: str, **details: Any) -> ServiceError:
    return ServiceError(INVALID_STATE, message, status=409, details={"reason": reason, **details})


def _unknown(executor_id: str) -> ServiceError:
    return ServiceError(NOT_FOUND, f"Executor not found: {executor_id}", status=404, details={"executor": executor_id})


def _major(version: Any) -> str | None:
    match = _MAJOR.match(version.strip()) if isinstance(version, str) else None
    return match.group(1) if match else None


def _same_path(path: str | None) -> str | None:
    return os.path.normcase(os.path.realpath(path)) if path else None


def _digest(path: str | None, major: str | None, account: str | None) -> str:
    return hashlib.sha256(json.dumps({"path": path, "major": major, "account": account}, sort_keys=True,
                                     ensure_ascii=True).encode("utf-8")).hexdigest()


def _agent_digest(path: str | None, args: list[str], major: str | None, version: str | None,
                  size: int | None = None, mtime_ns: int | None = None) -> str:
    """EXA-T06: the fingerprint of an own ACP agent covers its executable (and its size and date), its arguments and what it announces."""
    return hashlib.sha256(json.dumps({"path": path, "args": args, "major": major, "version": version,
                                      "size": size, "mtime_ns": mtime_ns}, sort_keys=True,
                                     ensure_ascii=True).encode("utf-8")).hexdigest()


def compare(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[dict[str, Any]]:
    """What changed from the activated fingerprint to the current one (rule 5), as ``[{"field", "from", "to"}]``.

    Only a different ``path``, a different ``major`` or a different ``account`` counts, the last two only when both
    sides have a value: a new minor version does not, nor an account the CLI stops reporting (Review focus 5).
    """
    changes: list[dict[str, Any]] = []
    if old.get("path") != new.get("path"):
        changes.append({"field": "path", "from": old.get("path"), "to": new.get("path")})
    if old.get("args") != new.get("args"):       # own ACP agents only (EXA-T06): the other fingerprints have none
        changes.append({"field": "args", "from": old.get("args"), "to": new.get("args")})
    if old.get("recipe_sha256") != new.get("recipe_sha256"):
        changes.append({"field": "recipe", "from": old.get("recipe_sha256"), "to": new.get("recipe_sha256")})
    old_file, new_file = (old.get("size"), old.get("mtime_ns")), (new.get("size"), new.get("mtime_ns"))
    if None not in (*old_file, *new_file) and old_file != new_file:     # own ACP agents only: the file itself was replaced
        changes.append({"field": "file", "from": {"size": old_file[0], "mtime_ns": old_file[1]},
                        "to": {"size": new_file[0], "mtime_ns": new_file[1]}})
    for field in ("major", "account", "version"):
        before, after = old.get(field), new.get(field)
        if before is not None and after is not None and before != after:
            changes.append({"field": field, "from": before, "to": after})
    return changes


def note_text(executor_id: str, fingerprint: Mapping[str, Any], name: str | None = None) -> str:
    """The fixed note the person reads before "Activate" (rule 3). Only the application and the account vary."""
    if executor_id.startswith("recipe_"):
        arguments = " ".join(json.dumps(item, ensure_ascii=False) if isinstance(item, dict) else str(item)
                             for item in fingerprint.get("argv", []))
        return (f"You are about to activate the CLI recipe {name or executor_id} at {fingerprint.get('path')} "
                f"with argv: {arguments}.\n"
                "You chose this program and wrote the recipe. The framework did not write the program and cannot "
                "vouch for it. It runs with your user permissions in each task's working directory.\n"
                "Read-only cannot be enforced for an unknown program: the framework asks in the prompt and adds "
                "the recipe's read flags. Each launch uses the program's own account and quota.\n"
                "If the program file or recipe changes, activation pauses and you are asked again. A launcher may "
                "hide a changed package; use Check to read its help again. You can deactivate at any time or "
                "turn off all executors at once.")
    if name is not None:      # EXA-T06: an ACP agent the person declared
        arguments = " ".join(fingerprint.get("args") or []) or "none"
        return (f"You are about to activate the ACP agent {name} at {fingerprint.get('path') or 'your computer'} "
                f"with arguments: {arguments}. Protocol version {fingerprint.get('major')}.\n"
                "You chose this program: the framework did not write it and cannot vouch for what it does. "
                "ACP is a protocol, not isolation: the program runs with your user permissions.\n"
                "The framework gives it a clean environment and no terminal. It may read and write only inside "
                "an area's working folder, and only what the area's consent allows; without that consent every "
                "permission is denied.\n"
                "It serves conversations in the GUI only, never workflow steps. Activation does not allow paid usage "
                "or expand the working directory. Provider terms and quota still apply.\n"
                "If the executable, its arguments or the version it announces change, activation is paused and "
                "you will be asked again. You can deactivate it at any time.")
    if executor_id == "codex_acp":
        return ("You are about to activate the live conversation with Codex (the codex-acp program) at "
                f"{fingerprint.get('path') or 'your computer'} "
                f"with protocol version {fingerprint.get('major')}.\n"
                "This enables a live conversation with Codex, not the Codex that does your tasks. "
                "An office or area consent must be configured separately before file permissions are granted.\n"
                "Activation does not allow paid usage or expand the working directory. "
                "Provider terms and quota still apply. You can deactivate it at any time.")
    label = _LABELS[executor_id]
    account = fingerprint.get("account")
    who = (f"the account {account}" if account else "the account you signed in with in that application")
    lines = [
        f"You are about to activate {label}: the framework will be able to launch "
        f"the application installed on {fingerprint.get('path') or 'your computer'} with {who}.",
        "Each launch uses your subscription and quota, not the framework's.",
        "The agent reads and writes in each task's working directory.",
        "The application's provider terms apply.",
        "Usage limits, permissions and privacy do not change.",
        "If the path, major version or account changes, activation is paused and you will be asked again. "
        "A provider's change to where it stores data cannot be detected.",
        "You can deactivate it at any time, or turn off all executors at once.",
    ]
    if executor_id == "antigravity_cli":
        lines.insert(4, "You accept Antigravity's third-party notice (" + NOTICE_IDS[executor_id] + "): it is an "
                        "application from another provider, and its use from other programs may be limited. "
                        "AI credits are never used.")
    return "\n".join(lines)


class ExecutorActivationServices:
    """``services.executor_activations``: the local setting of the executors a person turned on."""

    def __init__(self, services: ApplicationServices, *, detector: Callable[..., dict] | None = None):
        self._services = services
        self._detector = detector
        self._lock = threading.RLock()

    # -------- inputs --------
    @property
    def detector(self) -> Callable[..., dict]:
        """The detector of "Connections" (``setup/detect.py``); tests replace it with a fake one."""
        if self._detector is not None:
            return self._detector
        return self._services.connections.detector

    @detector.setter
    def detector(self, value: Callable[..., dict] | None) -> None:
        self._detector = value

    def _discovery_allowed(self) -> bool:
        """EXA-T05: the one guard of this service. The detector runs only when the person accepted "Search for apps"."""
        return self._services.connections.discovery_allowed(self.detector)

    def _chosen(self) -> dict[str, str]:
        """EXA-T17: the program files the person chose, by app name (none when they cannot be read)."""
        try:
            return dict(self._services.connections.configured_paths())
        except Exception:  # noqa: BLE001 - no choice read means the usual places, as before
            return {}

    def _detect(self, chosen: Mapping[str, str]) -> dict:
        """The detector, told of the chosen files only when there are some (so it is called as before otherwise).

        GUI5-T35: the four apps are measured together and without the machine requirements. The fingerprint reads only the
        facts of each app (file, version, account, session), so it sees the same changes as before.
        """
        extra = {"configured_paths": dict(chosen)} if chosen else {}
        return self.detector(cwd=Path.cwd(), context="packaged_process", include_antigravity=True,
                             parallel_apps=True, include_requirements=False, **extra)

    @property
    def _dir(self) -> Path:
        return Path(self._services.settings.local_dir)

    @property
    def _file(self) -> Path:
        return self._dir / ACTIVATIONS_FILE

    @property
    def _store(self):
        return self._services.tasks.store

    # -------- EXA-T06: own ACP agents are executors of this service too --------
    def _agent_ids(self) -> list[str]:
        agents = getattr(self._services, "acp_agents", None)
        try:
            return agents.ids() if agents is not None else []
        except Exception:  # noqa: BLE001 - an unreadable declaration reads as no agents
            return []

    def _recipe_ids(self) -> list[str]:
        recipes = getattr(self._services, "cli_recipes", None)
        try:
            return recipes.ids() if recipes is not None else []
        except Exception:
            return []

    def _ids(self) -> list[str]:
        return [*EXECUTOR_IDS, *self._agent_ids(), *self._recipe_ids()]

    def _is_agent(self, executor_id: str) -> bool:
        return executor_id not in EXECUTOR_IDS and executor_id in self._agent_ids()

    def _is_recipe(self, executor_id: str) -> bool:
        return executor_id in self._recipe_ids()

    def _is_acp(self, executor_id: str) -> bool:
        """Codex ACP or an own ACP agent: both are probed by the person and open GUI conversations only."""
        return executor_id == "codex_acp" or self._is_agent(executor_id)

    def _label(self, executor_id: str) -> str:
        if executor_id in _LABELS:
            return _LABELS[executor_id]
        if self._is_recipe(executor_id):
            return self._services.cli_recipes.name_of(executor_id)
        agents = getattr(self._services, "acp_agents", None)
        return agents.name_of(executor_id) if agents is not None else executor_id

    def _check(self, executor_id: str) -> str:
        if executor_id not in EXECUTOR_IDS and not self._is_agent(executor_id) and not self._is_recipe(executor_id):
            raise _unknown(executor_id)
        return executor_id

    # -------- the local file --------
    def _read(self, ids: list[str] | None = None) -> dict[str, dict[str, Any]]:
        """The valid entries of the file; a missing or broken file reads as nothing activated.

        ``ids`` defaults to the executors of the catalog plus the own agents declared now: the entry of an agent that
        was removed is ignored.
        """
        try:
            raw = json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        entries = raw.get("executors") if isinstance(raw, dict) else None
        if not isinstance(entries, dict):
            return {}
        result: dict[str, dict[str, Any]] = {}
        for executor_id in (self._ids() if ids is None else ids):
            entry = entries.get(executor_id)
            if isinstance(entry, dict) and isinstance(entry.get("fingerprint"), dict):
                paused = entry.get("paused")
                result[executor_id] = {**entry, "paused": paused if isinstance(paused, dict) else None}
        return result

    def _write(self, entries: Mapping[str, Mapping[str, Any]]) -> None:
        """Atomic: a temporary file in the same folder, then ``os.replace``. No ``.tmp`` is left behind."""
        folder = self._dir
        folder.mkdir(parents=True, exist_ok=True)
        content = {"schema": ACTIVATIONS_SCHEMA, "executors": {key: dict(value) for key, value in entries.items()}}
        handle, name = tempfile.mkstemp(prefix=ACTIVATIONS_FILE + ".", suffix=".tmp", dir=folder)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(content, stream, indent=2, sort_keys=True)
                stream.write("\n")
            os.replace(name, self._file)
        except BaseException:
            try:
                os.unlink(name)
            except OSError:
                pass
            raise

    def _changed(self) -> None:
        """Every change reloads the registry on its next use, so the catalog setting takes effect at once."""
        self._services.assignment.reset_registry()

    def _event(self, event_type: str, executor_id: str, fingerprint: Mapping[str, Any], *, actor: str, reason: str) -> None:
        payload = {"executor_id": executor_id, "major": fingerprint.get("major"), "account": fingerprint.get("account"),
                   "channel": CHANNEL, "reason": reason}
        with self._store.transaction() as conn:
            self._store.append_event(conn, event_type, actor=actor, ref=executor_id, payload=payload)

    # -------- the fingerprint --------
    def _observe(self, executor_id: str, report: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """``{fingerprint, installed, session}`` from the detector. A detector that fails reads as not installed."""
        if self._is_recipe(executor_id):
            row = self._services.cli_recipes.get(executor_id)
            path = row.get("program")
            size = mtime_ns = None
            try:
                stat = os.stat(path)
                size, mtime_ns = stat.st_size, stat.st_mtime_ns
            except (OSError, TypeError, ValueError):
                pass
            digest = row.get("recipe_sha256")
            body = json.dumps([path, size, mtime_ns, digest], sort_keys=True).encode("utf-8")
            fingerprint = {"path": path, "size": size, "mtime_ns": mtime_ns,
                           "recipe_sha256": digest, "major": None, "account": None, "version": None,
                           "argv": row.get("argv", []), "sha256": hashlib.sha256(body).hexdigest()}
            return {"fingerprint": fingerprint, "installed": size is not None, "session": "unknown"}
        if self._is_agent(executor_id):
            # The path and the arguments are the person's declaration, read without a process. Only a fresh compatible
            # probe adds the protocol version and the version the agent announced (both ignored by ``compare`` without them).
            path, fresh, probe = self._services.connections.acp_agent_probe_state(executor_id)
            compatible = bool(path and fresh and probe.get("status") == "compatible")
            major = str(probe.get("protocol_version")) if compatible else None
            info = probe.get("agent_info") if compatible else None
            version = info.get("version") if isinstance(info, dict) and isinstance(info.get("version"), str) else None
            args = list(self._services.acp_agents.get(executor_id)["args"])
            size = mtime_ns = None
            if path:        # the file itself, read with os.stat and no process: a binary replaced in place changes these
                try:
                    stat = os.stat(path)
                    size, mtime_ns = stat.st_size, stat.st_mtime_ns
                except OSError:
                    pass
            return {"fingerprint": {"path": path, "major": major, "account": None, "args": args, "version": version,
                                    "size": size, "mtime_ns": mtime_ns,
                                    "sha256": _agent_digest(path, args, major, version, size, mtime_ns)},
                    "installed": bool(path), "probed": compatible, "session": "unknown"}
        if executor_id == "codex_acp":
            connections = self._services.connections
            path, fresh, probe = connections.acp_probe_state()
            compatible = bool(path and fresh and probe.get("status") == "compatible")
            major = str(probe.get("protocol_version")) if compatible else None
            normalized = _same_path(path) if compatible else None
            return {"fingerprint": {"path": normalized, "major": major, "account": None,
                                    "sha256": _digest(normalized, major, None)},
                    "installed": bool(path), "probed": compatible, "session": "unknown"}
        app = _APPS[executor_id]
        if not self._discovery_allowed():     # before any read: nothing is measured without the person's answer
            raise _conflict("consent_required", "Search for apps on this computer first", executor_id=executor_id)
        chosen = self._chosen()
        try:
            observed = report if report is not None else self._detect(chosen)
            apps = observed["contexts"]["packaged_process"].get("apps", [])
            fact = next((item for item in apps if item.get("app") == app), {})
        except Exception:  # noqa: BLE001 - nothing about the failure leaves this method
            fact = {}
        installed = fact.get("detection") == "detected"
        path = account = major = None
        if installed:
            # EXA-T17: the file the person chose is the program; otherwise the one the detector found, or the PATH one
            found = chosen.get(app) or (fact.get("path") if isinstance(fact.get("path"), str) else shutil.which(app))
            path = _same_path(found)
            major = _major(fact.get("version"))
            reported = fact.get("account")
            account = reported if isinstance(reported, str) and reported.strip() else None
        session = (fact.get("session") or {}).get("state", "unknown") if installed else "unknown"
        return {"fingerprint": {"path": path, "major": major, "account": account,
                                "sha256": _digest(path, major, account)},
                "installed": installed, "session": session}

    def fingerprint(self, executor_id: str) -> dict[str, Any]:
        """``{path, major, account, sha256}`` of the application today. Nothing reads a token."""
        return self._observe(self._check(executor_id))["fingerprint"]

    # -------- reading --------
    def _kill_path(self) -> Path | None:
        path = getattr(self._services.settings, "antigravity_kill_switch", None)
        return Path(path) if path else None

    def _kill_state(self) -> str:
        """``none``, ``marked`` (the framework wrote it) or ``foreign`` (a person did, or it is not a plain file)."""
        path = self._kill_path()
        if path is None or not os.path.lexists(path):
            return "none"
        try:
            with open(path, encoding="utf-8") as stream:
                first = stream.readline().strip()
        except (OSError, UnicodeDecodeError):
            return "foreign"
        return "marked" if first == KILL_MARKER else "foreign"

    def _acp_probe_required(self, executor_id: str = "codex_acp") -> bool:
        """True when the probe in memory is missing or is of another executable than the one resolved now.

        A resolved executable that is gone is not this case: that stays a change in the fingerprint.
        For an own agent the probe also belongs to its arguments.
        """
        connections = self._services.connections
        if executor_id != "codex_acp":
            path, fresh, probe = connections.acp_agent_probe_state(executor_id)
            return path is not None and not (fresh and probe.get("status") == "compatible")
        current, fresh, _ = connections.acp_probe_state()
        if current is None:
            return False
        return (connections._acp_probe_result or {}).get("status") != "compatible" or not fresh

    def _recent_connection_report(self, *, require_fingerprints: bool = False) -> Mapping[str, Any] | None:
        """Reuse recent detection facts; inactive apps can also use the summarized connection rows."""
        connections = self._services.connections
        now = connections.clock().astimezone(timezone.utc)   # same clock that stamped the rows and the facts
        facts = []
        for executor_id, app in _APPS.items():
            row = connections._last.get(executor_id)
            if not row or row.get("installed") is None:
                return None
            try:
                age = (now - datetime.fromisoformat(row["checked_at"])).total_seconds()
            except (KeyError, TypeError, ValueError):
                return None
            if age < 0 or age >= 60:
                return None
            cached = connections._detected_facts.get(app)
            if cached and 0 <= (now - cached[0]).total_seconds() < 60:
                facts.append(dict(cached[1]))
            elif require_fingerprints:
                return None
            else:
                facts.append({"app": app, "detection": "detected" if row["installed"] else "not_detected",
                              "version": row.get("version"), "session": {"state": row.get("session", "unknown")}})
        return {"contexts": {"packaged_process": {"apps": facts}}}

    def status(self) -> list[dict[str, Any]]:
        entries = self._read()
        searched = self._discovery_allowed()
        # GUI5-T35: one detection serves every check below (before, each active app and the missing ones measured again).
        report: Mapping[str, Any] | None = None
        if searched and any(executor_id not in entries or entries[executor_id]["paused"] is None for executor_id in _APPS):
            # Active fingerprints need raw path/account facts. Inactive cards only need installed/session.
            active_app = any(app in entries and entries[app]["paused"] is None for app in _APPS)
            report = self._recent_connection_report(require_fingerprints=active_app)
            if report is None:
                try:
                    report = self._detect(self._chosen())
                except Exception:  # noqa: BLE001
                    report = {}
        # A status refresh must expose drift even when no new launch was attempted.
        for executor_id, entry in entries.items():
            if entry["paused"] is None:
                if executor_id == "codex_acp" and self._acp_probe_required(executor_id):
                    continue  # evidence is process-local; a restart requires a new probe, not a new activation
                try:
                    self.check_launch(executor_id, report)
                except ServiceError as exc:
                    if exc.details.get("reason") not in {"executor_paused_changed", "executor_stopped_by_person",
                                                         "acp_probe_required"}:
                        raise
        entries = self._read()
        foreign = self._kill_state() == "foreign"
        rows = []
        for executor_id in EXECUTOR_IDS:
            entry = entries.get(executor_id)
            session = "unknown"
            if entry is not None:
                state = "paused" if entry["paused"] else "active"
            elif executor_id in _APPS and not searched:
                state = "not_installed"       # one of the five states; ``consent_required`` says nothing was measured
            else:
                seen = self._observe(executor_id, report)
                session = seen["session"]
                state = ("not_installed" if not seen["installed"] else "no_session" if session == "signed_out"
                         else "ready")
            paused = entry["paused"] if entry else None
            rows.append({"id": executor_id, "state": state, "session": session,
                         "activated_at": entry.get("at") if entry else None,
                         "activated_by": entry.get("by") if entry else None,
                         "paused": paused, "changes": list(paused.get("changes", [])) if paused else [],
                         "kill_switch_foreign": foreign and executor_id == "antigravity_cli"})
            if entry is None and executor_id in _APPS and not searched:
                rows[-1]["consent_required"] = True
            if executor_id == "codex_acp":
                # the state stays one of the five of the contract; this flag says the next step is to probe
                rows[-1].update(self._probe_flag(executor_id))
        return rows

    def active_ids(self) -> list[str]:
        """The executors of the house (and ``codex_acp``) turned on and not paused, in the fixed order.

        Own ACP agents are not here, so no caller changes behavior: they come out of ``active_agent_ids``.
        """
        entries = self._read()
        return [executor_id for executor_id in EXECUTOR_IDS if executor_id in entries and not entries[executor_id]["paused"]]

    def active_agent_ids(self) -> list[str]:
        """EXA-T06: the person's own ACP agents turned on, valid and not paused."""
        entries = self._read()
        agents = getattr(self._services, "acp_agents", None)
        return [agent_id for agent_id in self._agent_ids() if agent_id in entries and not entries[agent_id]["paused"]
                and agents is not None and agents.is_valid(agent_id)]

    def active_recipe_ids(self) -> list[str]:
        """Valid CLI recipes activated by the person and not paused."""
        entries = self._read()
        recipes = getattr(self._services, "cli_recipes", None)
        return [identifier for identifier in self._recipe_ids()
                if identifier in entries and not entries[identifier]["paused"]
                and recipes is not None and recipes.is_valid(identifier)]

    def notice_accepted(self, executor_id: str) -> str | None:
        """The notice the person accepted in "Activate" (agy), only while the executor is active."""
        if executor_id in self.active_ids():
            return self._read()[executor_id].get("notice") or None
        return None

    def apply_to_config(self, config: Any) -> Any:
        """A copy of the executor routing config with ``enabled: true`` for the active executors; the catalog is not touched."""
        if not isinstance(config, Mapping):
            return config
        result = copy.deepcopy(dict(config))
        declared = result.get("executors")
        if isinstance(declared, dict):
            for executor_id in self.active_ids():
                if isinstance(declared.get(executor_id), dict):
                    declared[executor_id]["enabled"] = True
            self._declare_recipes(declared)
        return result

    def _declare_recipes(self, declared: dict[str, Any]) -> None:
        """EXA-T21c: each valid CLI recipe is declared (``recipe_cli``), ``enabled`` only while the person's activation stands.

        An id the catalog already declares is never replaced. A failure here leaves the catalog's own executors as they are.
        """
        recipes = getattr(self._services, "cli_recipes", None)
        if recipes is None:
            return
        try:
            found = recipes.declarations(self.active_recipe_ids())
        except Exception:  # noqa: BLE001 - recipes never keep the apps of the house from loading
            return
        for identifier, entry in found.items():
            declared.setdefault(identifier, entry)

    # -------- Activate --------
    def request(self, executor_id: str) -> dict[str, Any]:
        """Create, or reuse when one is pending for the same fingerprint, the ``executor_activate`` approval."""
        self._check(executor_id)
        if self._is_agent(executor_id):
            self._services.acp_agents.require_valid(executor_id)      # a declaration the rules refuse today is not activated
        if self._is_recipe(executor_id):
            self._services.cli_recipes.require_valid(executor_id)
        seen = self._observe(executor_id)
        if not seen["installed"]:
            raise _conflict("not_installed", f"{self._label(executor_id)} is not installed", executor_id=executor_id)
        if seen.get("probed") is False:     # the executable exists, but no compatible probe has run in this process
            raise _conflict("acp_probe_required", f"Probe {self._label(executor_id)} before activating it",
                            executor_id=executor_id)
        if seen["session"] == "signed_out":
            raise _conflict("no_session", f"{self._label(executor_id)} has no open session", executor_id=executor_id)
        fingerprint = seen["fingerprint"]
        destination = {"executor": executor_id}
        approvals = self._services.user_approvals
        with self._lock:
            found = approvals.pending_like(APPROVAL_KIND, sha256=fingerprint["sha256"], destination=destination)
            if found is None:
                found = approvals.request(kind=APPROVAL_KIND, destination=destination,
                                          location={"source": "executor_activation", "executor": executor_id},
                                          sha256=fingerprint["sha256"])
        return {"approval_id": found["id"], "sha256": fingerprint["sha256"], "note_id": NOTE_ID,
                "note": note_text(executor_id, fingerprint,
                                  self._label(executor_id) if self._is_agent(executor_id) or self._is_recipe(executor_id)
                                  else None),
                "fingerprint": {key: fingerprint[key] for key in ("path", "major", "account", "args", "version")
                                if key in fingerprint}}

    def activate(self, executor_id: str, approval_id: str) -> dict[str, Any]:
        """Turn the executor on. Without an approved, unspent approval of this note it is ``person_required``."""
        self._check(executor_id)
        if self._is_agent(executor_id):
            self._services.acp_agents.require_valid(executor_id)
        if self._is_recipe(executor_id):
            self._services.cli_recipes.require_valid(executor_id)
        approvals = self._services.user_approvals
        destination = {"executor": executor_id}
        item = approvals.peek(approval_id) if isinstance(approval_id, str) and approval_id else None
        if (item is None or item.get("kind") != APPROVAL_KIND or item.get("state") != "approved"
                or not approvals.consume(approval_id, sha256=item["sha256"], destination=destination)):
            raise _conflict("person_required", 'Activating an executor needs a person: use "Activate" in the GUI',
                            executor_id=executor_id)
        fingerprint = self.fingerprint(executor_id)
        if fingerprint["sha256"] != item["sha256"]:      # the application changed between the note and the click
            raise _conflict("executor_paused_changed", f"{self._label(executor_id)} changed after the note was shown",
                            executor_id=executor_id)
        with self._lock:
            entries = self._read()
            entries[executor_id] = {"fingerprint": fingerprint, "by": USER_ACTOR, "at": _now(), "channel": CHANNEL,
                                    "notice": NOTICE_IDS.get(executor_id), "paused": None}
            self._write(entries)
            if executor_id == "antigravity_cli" and self._kill_state() == "marked":
                try:      # only a switch the framework wrote; one a person made by hand stays
                    os.unlink(self._kill_path())
                except OSError:
                    pass
        self._changed()
        self._event(ACTIVATED_EVENT, executor_id, fingerprint, actor=USER_ACTOR, reason="by_person")
        return self._row(executor_id)

    def deactivate(self, executor_id: str) -> dict[str, Any]:
        """Remove the activation at once. Turning off is the safe direction: the GUI token is enough."""
        self._check(executor_id)
        with self._lock:
            entries = self._read()
            entry = entries.pop(executor_id, None)
            if entry is None:
                raise _conflict("not_active", f"{self._label(executor_id)} is not activated", executor_id=executor_id)
            self._write(entries)
        self._changed()
        if executor_id == "codex_acp":
            self._close_acp_sessions()
        elif self._is_agent(executor_id):
            self._services.acp_agents.close_sessions(executor_id)
        self._event(DEACTIVATED_EVENT, executor_id, entry["fingerprint"], actor=USER_ACTOR, reason="by_person")
        return self._row(executor_id)

    def pause_agent(self, executor_id: str, changes: list[dict[str, Any]]) -> None:
        """EXA-T06: editing an own agent starts over. Its activation, if any, pauses until the person reviews it again."""
        with self._lock:
            entries = self._read()
            entry = entries.get(executor_id)
            if entry is None:
                return
            before = entry["paused"]
            entry["paused"] = {"reason": "changed", "changes": changes, "at": _now()}    # a paused one gets the new change too
            self._write(entries)
            same = bool(before and before.get("reason") == "changed" and before.get("changes") == changes)
        self._changed()
        if not same:
            self._event(DEACTIVATED_EVENT, executor_id, entry["fingerprint"], actor=USER_ACTOR, reason="edited")

    def pause_for_new_path(self, executor_id: str, path: str | None) -> bool:
        """EXA-T17: the person chose (or removed) the program file of an executor. Its activation, if any, pauses with a
        ``path`` change until the person activates it again; it is never turned on here.

        True when an activation of it is paused now."""
        with self._lock:
            entry = self._read().get(executor_id)
        if entry is None:
            return False
        before = entry["fingerprint"].get("path")
        after = _same_path(path)
        if after is not None and after == before:
            return entry["paused"] is not None   # the file that was activated: nothing new, and a paused one stays paused
        self.pause_agent(executor_id, [{"field": "path", "from": before, "to": after}])
        return True

    def forget_agent(self, executor_id: str) -> None:
        """EXA-T06: removing an own agent deletes its activation, so a later agent with the same id starts disabled."""
        with self._lock:
            try:
                raw = json.loads(self._file.read_text(encoding="utf-8"))
                kept = raw["executors"]
            except (OSError, ValueError, KeyError, TypeError):
                return
            if not isinstance(kept, dict) or executor_id not in kept:
                return
            entry = kept.pop(executor_id)
            self._write({key: value for key, value in kept.items() if isinstance(value, dict)})
        self._changed()
        if isinstance(entry, dict) and isinstance(entry.get("fingerprint"), dict):
            self._event(DEACTIVATED_EVENT, executor_id, entry["fingerprint"], actor=USER_ACTOR, reason="removed")

    def _close_acp_sessions(self) -> None:
        """Interactive ACP sessions never outlive the activation or "Turn all off"."""
        acp = getattr(getattr(self._services, "runs", None), "acp", None)
        close_all = getattr(acp, "close_all", None)
        if callable(close_all):
            close_all()

    def stop_one(self, task_id: str) -> dict[str, bool]:
        """Stop one active attempt, leaving its app activation and kill switch alone."""
        return {"stopped": self._services.executors.background.cancel(task_id)}

    def stop_all(self) -> dict[str, Any]:
        """"Turn all off": stop what runs, pause every activation and write the agy kill switch."""
        paused: list[str] = []
        with self._lock:
            entries = self._read()
            for executor_id, entry in entries.items():
                if entry["paused"] is None:
                    entry["paused"] = {"reason": "stopped_by_person", "changes": [], "at": _now()}
                    paused.append(executor_id)
            if paused:
                self._write(entries)
        self._changed()
        for executor_id in paused:
            self._event(DEACTIVATED_EVENT, executor_id, entries[executor_id]["fingerprint"], actor=USER_ACTOR,
                        reason="stopped_by_person")
        self._close_acp_sessions()
        background = self._services.executors.background
        stopped = [item["task_id"] for item in background.active() if self.stop_one(item["task_id"])["stopped"]]
        kill = self._write_kill_switch()
        return {"stopped_tasks": stopped, "paused": paused, "kill_switch": kill}

    def _write_kill_switch(self) -> str:
        """``written``, ``foreign`` (a person's own switch stays as it is) or ``failed``."""
        path = self._kill_path()
        if path is None:
            return "failed"
        state = self._kill_state()
        if state == "foreign":
            return "foreign"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(KILL_MARKER + "\n", encoding="utf-8")
        except OSError:
            return "failed"
        return "written"

    def _row(self, executor_id: str) -> dict[str, Any]:
        entries = self._read()
        entry = entries.get(executor_id)
        paused = entry["paused"] if entry else None
        return {"id": executor_id, "state": ("paused" if paused else "active") if entry else "ready",
                "activated_at": entry.get("at") if entry else None, "activated_by": entry.get("by") if entry else None,
                "paused": paused, "changes": list(paused.get("changes", [])) if paused else [],
                "kill_switch_foreign": self._kill_state() == "foreign" and executor_id == "antigravity_cli",
                **self._probe_flag(executor_id)}

    def _probe_flag(self, executor_id: str) -> dict[str, bool]:
        """``probe_required`` (an ACP executor only): installed, but no compatible probe of the executable resolved now."""
        if not self._is_acp(executor_id):
            return {}
        seen = self._observe(executor_id)
        return {"probe_required": bool(seen["installed"] and seen.get("probed") is False)}

    # -------- every launch (rule 5) --------
    def check_launch(self, executor_id: str, report: Mapping[str, Any] | None = None) -> None:
        """Called before a launch. An executor the person did not activate here is not this service's business.

        ``report`` is a detection the caller just made for every app (``status`` shares one); without it the app is measured.
        """
        with self._lock:
            entry = self._read().get(executor_id)
        if entry is None:
            return
        if (self._is_agent(executor_id) or self._is_recipe(executor_id)) and entry["paused"] is None:
            # what the person declared and the file itself are read without a process: drift shows even with no probe
            self._pause_if_changed(executor_id, entry)
        if self._is_acp(executor_id) and self._acp_probe_required(executor_id):
            raise _conflict("acp_probe_required", f"Probe {self._label(executor_id)} before opening a session",
                            executor_id=executor_id)
        paused = entry["paused"]
        if paused is not None:
            reason = "executor_paused_changed" if paused.get("reason") == "changed" else "executor_stopped_by_person"
            raise _conflict(reason, f"{self._label(executor_id)} is paused: activate it again in the GUI",
                            executor_id=executor_id, changes=paused.get("changes", []))
        if executor_id in _APPS and not self._discovery_allowed():
            # EXA-T05: without the person's answer nothing is measured, so no change can be seen: the activation stays as it is.
            return
        self._pause_if_changed(executor_id, entry, report)

    def _pause_if_changed(self, executor_id: str, entry: Mapping[str, Any],
                          report: Mapping[str, Any] | None = None) -> None:
        """Compare the activated fingerprint with today's; a change pauses the activation and raises."""
        current = self._observe(self._check(executor_id), report)["fingerprint"]
        changes = compare(entry["fingerprint"], current)
        if not changes:
            return
        with self._lock:
            entries = self._read()
            if executor_id in entries and entries[executor_id]["paused"] is None:
                entries[executor_id]["paused"] = {"reason": "changed", "changes": changes, "at": _now()}
                self._write(entries)
        self._changed()
        self._event(DEACTIVATED_EVENT, executor_id, current, actor=SYSTEM_ACTOR, reason="changed")
        raise _conflict("executor_paused_changed", f"{self._label(executor_id)} changed: activate it again in the GUI",
                        executor_id=executor_id, changes=changes)
