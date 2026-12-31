# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Open a Claude session in the Claude app from the GUI (GUI-T06).

Codex and Copilot sessions open through a ``codex://`` / ``ghapp://`` link that the browser follows
(the client validates it). Claude has no such link: ``POST /gui/api/sessions/{id}/open`` launches
``claude --desktop --resume <uuid>`` in a new, visible console. It lives in the token-protected GUI router.

The request carries nothing the server uses: it looks the session up itself, takes the UUID from its own
``SessionSummary`` and checks it again before building the argument list. The process is started with an
argument list (never a shell), in a new console, with an environment that has no ``CLAUDE*`` or
``ANTHROPIC*`` variable (the viewer may itself have been started from a Claude session) and with
``NoDefaultCurrentDirectoryInExePath=1``, always in the user's home folder: never in a folder taken from a
transcript, because an npm shim (``claude.cmd``) runs under ``cmd.exe``, which looks in the current folder first
for the ``node`` it calls. ``claude`` is looked up only in absolute ``PATH`` entries other than the server's own
current folder, and launches are at least 2 seconds apart. Nothing controls windows and nothing reads or writes
the apps' data. ``gui_allow_launch = False`` turns the launch off.

Errors (``ServiceError``): ``not_found`` (404, unknown session), ``invalid_session_id`` (400),
``unsupported_source`` (400, not a Claude session), ``invalid_open_target`` (400, the session has no
valid UUID to resume), ``launch_disabled`` (403), ``claude_not_found`` (409, ``claude`` is not on PATH),
``launch_unsupported`` (409, not Windows), ``too_many_launches`` (429, another launch less than 2 seconds ago),
``effect_not_authorized`` (403, a document policy is active and nothing approves this open; BDI-T04) and
``launch_failed`` (409).

Document barrier (BDI-T04): while no document policy is active (``executors.document_policy`` is ``None``, the default)
nothing changes. With one active, opening the app is an ``open_application`` effect and ``launch_safety.require_effect``
checks it before anything starts. The confirmation the person gives in the screen (the second step of "Abrir en Claude",
which is what sends this request) is the user's own approval, limited to this one session: the route builds it from the
request, never from anything read out of a transcript.

This gate is nominal on purpose: the evidence is the request that reaches the route, so a request that gets past the
token of the GUI router is always approved. What it adds is the record of where the approval comes from and a refusal
for every other way of opening an app (``executors.open_target``, an attempt's result, automatic resumptions), which
bring no such request. It does not tell a person from a local process that holds the token (BDI-T07).

Every Claude launch is also recorded in the team event log (``executors.record_app_open``, ORQ-T51): the framework does
not resume a session the app opened in the last 12 hours. Codex and Copilot sessions open through a link that the
browser follows, so the server never sees that open and cannot record it (Codex blocks writes by itself).
"""
from __future__ import annotations

import logging
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request

from ..document_actions import Action, ActionKind, Approval
from ..document_trust import Provenance, SourceKind
from ..executors import launch_safety
from ..services.errors import ServiceError
from ..services.app_ways import APP_OPEN_COMMANDS
from ..services.sessions import SessionServices
from ..sessions import is_uuid

CREATE_NEW_CONSOLE = 0x00000010  # the Windows process-creation flag (``subprocess.CREATE_NEW_CONSOLE``)
SCRUBBED_PREFIXES = launch_safety.SCRUBBED_PREFIXES
COMMAND_PREFIX = ("claude", "--desktop", "--resume")
NO_CURRENT_DIR_VARIABLE = launch_safety.NO_CURRENT_DIR_VARIABLE
MIN_LAUNCH_INTERVAL = 2.0  # seconds between two launches by this process

UNSUPPORTED_SOURCE = "unsupported_source"
INVALID_OPEN_TARGET = "invalid_open_target"
LAUNCH_DISABLED = "launch_disabled"
CLAUDE_NOT_FOUND = "claude_not_found"
LAUNCH_UNSUPPORTED = "launch_unsupported"
LAUNCH_FAILED = "launch_failed"
TOO_MANY_LAUNCHES = "too_many_launches"

_logger = logging.getLogger(__name__)
_launch_lock = threading.Lock()
_last_launch: float | None = None  # ``time.monotonic()`` of the last launch attempt of this process


def launch_supported() -> bool:
    """A visible console exists only on Windows (``CREATE_NEW_CONSOLE``)."""
    return sys.platform == "win32"


def claude_resume_uuid(summary: dict[str, Any]) -> str:
    """The UUID to resume, taken from the server's own summary of a Claude session, or an error."""
    if summary.get("source") != "claude":
        raise ServiceError(UNSUPPORTED_SOURCE, "Only Claude sessions are opened by launching a command; "
                           "Codex and Copilot sessions open through their own link", status=400)
    native = summary.get("native_id")
    open_in = summary.get("open_in_app")
    expected = [*COMMAND_PREFIX, native]
    if (not is_uuid(native) or summary.get("id") != f"claude:{native}" or not isinstance(open_in, dict)
            or open_in.get("kind") != "command" or open_in.get("value") != expected):
        raise ServiceError(INVALID_OPEN_TARGET, "This session has no valid identifier to resume "
                           "(subagent sessions cannot be opened on their own)", status=400)
    return str(native)


def scrubbed_environment() -> dict[str, str]:
    """A copy of the environment without any ``CLAUDE*`` or ``ANTHROPIC*`` variable."""
    return launch_safety.scrubbed_environment()


def launch_environment() -> dict[str, str]:
    """The scrubbed environment plus ``NoDefaultCurrentDirectoryInExePath=1`` (the current folder is not searched)."""
    return launch_safety.launch_environment()


def working_folder() -> tuple[str, str]:
    """``(folder, "home")``: the user's home, always (a folder from a transcript is never used to run a program)."""
    return str(Path.home()), "home"


_normal = launch_safety.normal_path


def find_claude() -> str | None:
    """The ``claude`` program from the absolute ``PATH`` entries that are not the server's current folder, or None."""
    return launch_safety.find_executable("claude", which=shutil.which)


def reserve_launch() -> None:
    """Record a launch now, or fail with 429 when the previous one was less than ``MIN_LAUNCH_INTERVAL`` ago."""
    global _last_launch
    with _launch_lock:
        now = time.monotonic()
        if _last_launch is not None and now - _last_launch < MIN_LAUNCH_INTERVAL:
            raise ServiceError(TOO_MANY_LAUNCHES, "Another launch just happened; wait a couple of seconds and try "
                               "again", status=429)
        _last_launch = now


def confirmed_open_approval(summary: dict[str, Any]) -> tuple[Approval, ...]:
    """The user's confirmation of this open as evidence: an approval of ``open_application`` for this session only.

    Called by the route that receives the confirmed request. A summary that cannot name a safe reference gives no
    evidence (and so no approval).
    """
    target = summary.get("id") if isinstance(summary, dict) else None
    if not isinstance(target, str) or not target:
        return ()
    try:
        provenance = Provenance(SourceKind.USER.value, ref=f"gui:open-in-app:{target}")
    except ValueError:
        return ()
    return (Approval(provenance, frozenset({ActionKind.OPEN_APPLICATION}), frozenset({target})),)


def launch_claude_desktop(summary: dict[str, Any], *, allow: bool, policy: Any = None,
                          evidence: Any = None) -> dict[str, Any]:
    """Start ``claude --desktop --resume <uuid>`` for a Claude session summary; returns what was started.

    ``policy`` is the document policy in force (``None``: the barrier is off and the launch is as it always was);
    with one, ``evidence`` (approvals) must cover opening this session or the launch is refused
    (``effect_not_authorized``).
    """
    uuid = claude_resume_uuid(summary)
    if not allow:
        raise ServiceError(LAUNCH_DISABLED, "Launching is turned off (gui_allow_launch); copy the command and "
                           "run it yourself", status=403)
    try:
        launch_safety.require_effect(Action(ActionKind.OPEN_APPLICATION, summary["id"]), evidence, policy=policy)
    except launch_safety.EffectNotAuthorized as exc:
        raise ServiceError(launch_safety.EFFECT_NOT_AUTHORIZED, f"Opening the app is not authorized: "
                           f"{exc.result.reason}", status=403) from None
    if not launch_supported():
        raise ServiceError(LAUNCH_UNSUPPORTED, "Opening a Claude session needs a new console, which is only "
                           "available on Windows; copy the command and run it yourself", status=409)
    executable = find_claude()
    if not executable:
        raise ServiceError(CLAUDE_NOT_FOUND, "The 'claude' command was not found on PATH; install Claude Code or "
                           "add it to PATH, then try again", status=409)
    folder, folder_kind = working_folder()
    argv = [executable, *COMMAND_PREFIX[1:], uuid]
    reserve_launch()
    try:
        subprocess.Popen(argv, cwd=folder, env=launch_environment(), creationflags=CREATE_NEW_CONSOLE, shell=False)
    except (OSError, ValueError) as exc:
        raise ServiceError(LAUNCH_FAILED, "The 'claude' command could not be started", status=409) from exc
    return {"launched": True, "session_id": summary["id"], "command": [*COMMAND_PREFIX, uuid], "cwd": folder_kind}


def record_open(services: Any, summary: dict[str, Any]) -> None:
    """Record that the app was just opened on this Claude session (the framework will not resume it for 12 hours).

    The app is already open at this point, so a failure to write the record is logged, never turned into an error.
    """
    executors = getattr(services, "executors", None)
    if executors is None:
        return
    try:
        executors.record_app_open(str(summary.get("native_id")), source="claude", actor="gui")
    except Exception:  # noqa: BLE001 - the launch happened; only the safety record is missing
        _logger.warning("could not record the app open of a Claude session", exc_info=True)


def confirmed_app_open_approval(agent_id: str) -> tuple[Approval, ...]:
    """The click on this app's own button approves opening this app only."""
    if agent_id not in APP_OPEN_COMMANDS:
        return ()
    provenance = Provenance(SourceKind.USER.value, ref=f"gui:open-app:{agent_id}")
    return (Approval(provenance, frozenset({ActionKind.OPEN_APPLICATION}), frozenset({agent_id})),)


def launch_own_app(agent_id: str, *, allow: bool, policy: Any = None, evidence: Any = None) -> dict[str, Any]:
    """Launch a fixed app command without a session, job, folder argument or browser-provided argv."""
    command = APP_OPEN_COMMANDS.get(agent_id)
    if command is None:
        raise ServiceError("not_found", "This app cannot be opened from here", status=404)
    if not allow:
        raise ServiceError(LAUNCH_DISABLED, "Launching is turned off (gui_allow_launch)", status=403)
    try:
        launch_safety.require_effect(Action(ActionKind.OPEN_APPLICATION, agent_id), evidence, policy=policy)
    except launch_safety.EffectNotAuthorized as exc:
        raise ServiceError(launch_safety.EFFECT_NOT_AUTHORIZED, f"Opening the app is not authorized: "
                           f"{exc.result.reason}", status=403) from None
    if not launch_supported():
        raise ServiceError(LAUNCH_UNSUPPORTED, "Opening an app here is only available on Windows", status=409)
    executable = launch_safety.find_executable(command[0], which=shutil.which)
    if not executable:
        raise ServiceError("app_not_found", "The app command was not found on PATH", status=409)
    folder, _ = working_folder()
    reserve_launch()
    try:
        subprocess.Popen([executable, *command[1:]], cwd=folder, env=launch_environment(),
                         creationflags=CREATE_NEW_CONSOLE, shell=False)
    except (OSError, ValueError) as exc:
        raise ServiceError(LAUNCH_FAILED, "The app could not be started", status=409) from exc
    return {"launched": True, "agent_id": agent_id}


def record_app_open(services: Any, agent_id: str) -> None:
    """Record the open without a session or command; a log failure does not undo the launch."""
    store = getattr(getattr(services, "tasks", None), "store", None)
    if store is None:
        return
    try:
        with store.transaction() as conn:
            store.append_event(conn, "app.opened", actor="user:gui", ref=agent_id, payload={})
    except Exception:  # noqa: BLE001 - the app is already open
        _logger.warning("could not record an app open", exc_info=True)


def add_open_routes(api: APIRouter, sessions: SessionServices) -> None:
    def allow_launch(request: Request) -> bool:
        return bool(request.app.state.services.system.settings.gui_allow_launch)

    @api.get("/open-in-app")
    def open_in_app_options(request: Request):
        """What the screen needs to choose between the launch button and the command to copy."""
        return {"allow_launch": allow_launch(request) and launch_supported()}

    @api.post("/sessions/{session_id}/open")
    def open_session(session_id: str, request: Request):
        """Launch the Claude app on this session. The body is not read: the id in the path is only a key."""
        summary = sessions.get_session(session_id)  # 400 for a malformed id, 404 for an unknown one
        services = request.app.state.services
        policy = getattr(getattr(services, "executors", None), "document_policy", None)
        launched = launch_claude_desktop(summary, allow=allow_launch(request), policy=policy,
                                         evidence=confirmed_open_approval(summary))
        record_open(services, summary)
        return launched

    @api.post("/apps/{agent_id}/open")
    def open_app(agent_id: str, request: Request):
        """Open the person's app. The path id is the only input; the body is ignored."""
        services = request.app.state.services
        policy = getattr(getattr(services, "executors", None), "document_policy", None)
        launched = launch_own_app(agent_id, allow=allow_launch(request), policy=policy,
                                  evidence=confirmed_app_open_approval(agent_id))
        record_app_open(services, agent_id)
        return launched
