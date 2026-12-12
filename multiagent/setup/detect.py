# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""INS detection using only fixed version/status commands from the approved contract.

EXA-T20a adds one more fixed command, ``<app> --help``, and only when the caller says the person agreed to it on the
Apps card (``read_effort_help``). It runs for an app whose adapter passes the effort (``EFFORT_HELP_FLAGS``), after its
version was read, and once per version (``effort_help_recorded``). Only the level names and an outcome come back: the
text of the help never leaves the step.

Output is an allowlist of parsed facts. In particular, command output, account names,
authentication methods containing keys, and exception text never enter the report.
The existing catalog has capability evidence, but no CLI version compatibility
evidence: descriptor/adapter versions must not be treated as CLI versions.

Each app is looked for in a fixed order (EXA-T16): the declared path, the safe ``PATH``,
then the bounded known places of ``executors.acp_probe.known_places``. The report names the
kind of place (``origin``) and the places searched, never the path itself.

GUI5-T54b (speed only): every step reports how long it took (``elapsed_seconds`` in the evidence of ``after_step``), an
app can be given a time limit (``app_timeout_seconds``: an app that does not finish in time is reported as ``timed_out``
and the others are not held back) and ``on_app_done`` is told about each app as soon as its own measurement ends.
"""
from __future__ import annotations

import json
import os
import platform
import re
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from ..executors import acp_probe, effort_levels, process

CONTRACT_DATE = "2026-10-29"
CONTEXTS = ("user_console", "packaged_process")
APPS = ("claude", "codex", "copilot")
CODEX_ACP = acp_probe.CODEX_ACP_EXECUTABLE
ALL_APPS = (*APPS, "agy", CODEX_ACP)
COMMANDS = {
    "claude": (("--version",), ("auth", "status")),
    "codex": (("--version",), ("login", "status")),
    "copilot": (("--version",), None),
    "agy": (("--version",), None),
}
ORIGINS = ("declared_path", "PATH", "npm_global", "user_local_bin", "claude_desktop", "desktop_package_npm")
VERSION = re.compile(r"(?<![\w.])v?(\d{1,6}\.\d{1,6}\.\d{1,6}(?:-(?:alpha|beta|rc|preview|dev)(?:[.-]?\d{1,6})?)?)(?!\w|\.\d)")
OUTPUT_CAP_BYTES = 16384
# EXA-T20a: the cap of the help step only. A real `copilot --help` is about 17 KB (checked 2026-12-10), more than
# OUTPUT_CAP_BYTES, so this step keeps up to 64 KB, at most effort_levels.MAX_HELP_CHARS. A longer help is cut, not
# used and not recorded (``probe_failed``), so the next detection tries again.
HELP_OUTPUT_CAP_BYTES = 65536
HELP_SOURCE = "EXA-T20a"
HELP_SOURCE_DATE = "2026-12-10"


class _Steps:
    """Publish a plan before an action and only parsed facts afterwards."""

    def __init__(self, context, before, after, *, read_effort_help=False, effort_help_recorded=None):
        self.context, self.before, self.after = context, before, after
        # EXA-T20a: the person's yes to read ``--help`` and the versions whose help is already recorded, by app.
        self.read_effort_help = read_effort_help is True
        self.effort_help_recorded = {app: frozenset(str(version) for version in versions)
                                     for app, versions in (effort_help_recorded or {}).items()}

    def run(self, app, action, command, purpose, operation, **plan_fields):
        plan = {"app": app, "action": action, "command": command, "purpose": purpose,
                "source": "INS-T01", "source_date": CONTRACT_DATE, "context": self.context,
                "human_acceptance": "not_required_read_only", **plan_fields}
        if self.before:
            self.before(dict(plan))
        started = time.perf_counter()
        result = operation()
        if self.after:
            self.after({**plan, "observed_at": datetime.now(timezone.utc).isoformat(),
                        "elapsed_seconds": round(time.perf_counter() - started, 3), "result": result})
        return result


def _probe(executable: str, arguments: tuple[str, ...], cwd: Path, *, output_cap_bytes: int = OUTPUT_CAP_BYTES) -> Any:
    # Existing process layer: validated absolute program outside cwd, clean
    # environment, no shell, bounded output/time and process-tree cleanup.
    return process.run([executable, *arguments], cwd=cwd, stdin_text=None,
                       timeout_seconds=8, output_cap_bytes=output_cap_bytes)


def _usable(outcome: Any) -> bool:
    return not (outcome.timed_out or outcome.cancelled or
                outcome.stdout_truncated or outcome.stderr_truncated)


def _version(executable: str, cwd: Path) -> tuple[str | None, str]:
    try:
        outcome = _probe(executable, ("--version",), cwd)
    except (process.ProcessLaunchError, OSError, ValueError):
        return None, "probe_failed"
    if outcome.timed_out:
        return None, "timed_out"
    if not _usable(outcome) or outcome.exit_code != 0:
        return None, "probe_failed"
    matches = VERSION.findall(outcome.stdout_tail)
    return (matches[0], "observed") if len(matches) == 1 else (None, "uninterpretable")


def _version_fact(executable: str, cwd: Path) -> dict[str, Any]:
    version, reason = _version(executable, cwd)
    return {"version": version, "version_result": reason,
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "next_step": None if version else "Check the version in the application's official console."}


def _effort_help(executable: str, cwd: Path, source: effort_levels.HelpSource) -> dict[str, Any]:
    """EXA-T20a: ``{effort_levels, help_result}`` from ``<app> --help``. The text is read here and dropped here.

    ``help_result`` is one of ``effort_levels.OUTCOMES``, or ``probe_failed`` when the help could not be used (it did not
    start, timed out or was cut): that one is not recorded, so the next detection tries again.
    """
    failed = {"effort_levels": [], "help_result": "probe_failed"}
    try:
        outcome = _probe(executable, ("--help",), cwd, output_cap_bytes=HELP_OUTPUT_CAP_BYTES)
    except (process.ProcessLaunchError, OSError, ValueError):
        return failed
    if not _usable(outcome):
        return failed
    if outcome.exit_code != 0:
        return {"effort_levels": [], "help_result": effort_levels.HELP_UNREADABLE}
    reading = effort_levels.read_help_levels(outcome.stdout_tail or outcome.stderr_tail, source.flags, source.accepted)
    return {"effort_levels": list(reading.levels), "help_result": reading.outcome}


def _reads_help(app: str, version: str | None, steps: _Steps) -> effort_levels.HelpSource | None:
    """The help source of ``app`` when all four hold: the person's yes, an adapter that passes the effort, a version
    read now and no record for that version yet. Otherwise ``None`` and nothing runs."""
    if not steps.read_effort_help or not version or version in steps.effort_help_recorded.get(app, ()):
        return None
    return effort_levels.help_source(app)


def _is_windows_package_path(executable: str) -> bool:
    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        return False
    try:
        resolved = os.path.normcase(os.path.realpath(executable))
        packages = os.path.normcase(os.path.realpath(str(Path(local_app_data) / "Packages")))
        return os.path.commonpath((packages, resolved)) == packages and resolved != packages
    except (OSError, ValueError):
        return False


def _session(app: str, executable: str, cwd: Path) -> dict[str, Any]:
    arguments = COMMANDS[app][1]
    unknown = {"state": "unknown", "message": "cannot be checked",
               "command": list(arguments) if arguments else None,
               "next_step": "Check the session in the application's official console."}
    if app == "copilot":
        return {**unknown, "message": "cannot be checked without spending credits"}
    if arguments is None:
        return unknown
    try:
        outcome = _probe(executable, arguments, cwd)
        if not _usable(outcome):
            return unknown
        if app == "claude":
            payload = json.loads(outcome.stdout_tail)
            # Require agreement with both documented signals; never infer from
            # a credential file, a method name or an account identifier.
            value = payload.get("loggedIn") if isinstance(payload, dict) else None
            state = ("signed_in" if value is True and outcome.exit_code == 0 else
                     "signed_out" if value is False and outcome.exit_code == 1 else "unknown")
        else:
            # Exit code is not documented for Codex. Match only known status
            # messages; discard the rest (API-key status can include a key).
            lines = (outcome.stdout_tail + "\n" + outcome.stderr_tail).splitlines()
            active = any(re.fullmatch(r"Logged in using (?:ChatGPT|an API key(?: - .+)?)", line.strip())
                         for line in lines)
            inactive = any(line.strip() == "Not logged in" for line in lines)
            state = "signed_in" if active and not inactive else "signed_out" if inactive and not active else "unknown"
        if state == "unknown":
            return unknown
        return {"state": state, "message": "signed in" if state == "signed_in" else "not signed in in this measurement environment",
                "command": list(arguments),
                "next_step": None if state == "signed_in" else unknown["next_step"],
                "measured_with": "without CLAUDE*/ANTHROPIC* variables" if app == "claude" else None}
    except (process.ProcessLaunchError, OSError, ValueError, RecursionError):
        return unknown


def searched_places(app: str) -> list[str]:
    """The kinds of place looked at for ``app`` when nothing was declared, in their fixed order."""
    return ["PATH", "npm_global", "user_local_bin", *(("claude_desktop",) if app == "claude" else ()),
            "desktop_package_npm"]


def locate(app: str, cwd: Path, declared_path: str | None = None) -> tuple[str, str]:
    """``(absolute program, origin)`` for ``app`` from a bounded search; ``ProcessLaunchError``/``ValueError`` if none.

    A declared path is the only place looked at when given (an invalid one is never replaced by another copy).
    Otherwise: the safe ``PATH`` (absolute entries, not the working folder), then the fixed known places. Every
    result lies outside the working folder and the framework checkout. Nothing is started here.
    """
    if app not in ALL_APPS:
        raise ValueError(f"app must be one of {', '.join(ALL_APPS)}")
    if declared_path:
        return acp_probe.configured_executable(app, declared_path, cwd), "declared_path"
    try:
        found = process.resolve_executable(app, cwd)
    except (process.ProcessLaunchError, OSError, ValueError):
        found = None
    if found and not acp_probe.in_framework(found):
        return found, "PATH"
    # detection only measures on Windows, so the Windows layout of the known places applies
    for origin, candidate in acp_probe.known_places(app, windows=True):
        accepted = acp_probe.accept_candidate(candidate, cwd)
        if accepted:
            return accepted, origin
    raise process.ProcessLaunchError(process.EXECUTABLE_NOT_FOUND, f"{app} was not found in a known place")


def _app(app: str, cwd: Path, declared_path: str | None, steps: _Steps) -> dict[str, Any]:
    result: dict[str, Any] = {
        "app": app, "detection": "not_detected", "executable_found": False,
        "context": steps.context, "windows_package_path": False,
        "origin": "declared_path" if declared_path else None,
        "searched": ["declared_path"] if declared_path else searched_places(app),
        "version": None, "version_status": "version not checked",
        "version_command": [app, "--version"] if app in COMMANDS else None,
        "compatibility": "compatibility not declared",
        "session": {"state": "unknown", "message": "cannot be checked"},
        "next_step": ("Not found in the known places (PATH, npm global, ~/.local/bin, app-managed copies); "
                      "install it or declare its absolute path."),
    }
    if app == "agy":
        result["informational_only"] = True
        result["warning"] = "Review the limited-use notice in the Antigravity FAQ; this does not enable an executor."
    try:
        executable, origin = locate(app, cwd, declared_path)
    except (process.ProcessLaunchError, OSError, ValueError):
        if declared_path:
            result.update(detection="invalid_declared_path", next_step="Declare an existing absolute path outside the working directory.")
        return result
    result["origin"] = origin
    if app == CODEX_ACP:
        # Located only: compatibility is the ACP initialize probe of "Apps and agents", never a command run here.
        result.update(detection="detected", executable_found=True,
                      windows_package_path=_is_windows_package_path(executable),
                      next_step="Check ACP compatibility with the initialize probe in Apps and agents.")
        return result
    observation = steps.run(app, "version", [app, "--version"], "Check the version without modifying the app.",
                            lambda: _version_fact(executable, cwd))
    version, reason = observation["version"], observation["version_result"]
    result["version_observed_at"] = observation["observed_at"]
    arguments = COMMANDS[app][1]
    session = ({"state": "unknown", "message": "cannot be checked",
                "next_step": "Check the session in the application's official console."}
               if reason == "timed_out" else
               steps.run(app, "session", [app, *arguments] if arguments else None,
                         "Check the session with the fixed command; without a command, report without probing.",
                         lambda: _session(app, executable, cwd)))
    result.update(detection="detected", executable_found=True,
                  windows_package_path=_is_windows_package_path(executable), version=version,
                  version_status="checked" if version and app in {"claude", "codex"} else "version not checked",
                  version_result=reason, session=session,
                  next_step=None if version else "Check the version in the application's official console.")
    source = _reads_help(app, version, steps)
    if source is not None:
        result.update(steps.run(app, "effort_help", [app, "--help"],
                                "Read which effort levels the app lists in its help; the help text is not kept.",
                                lambda: _effort_help(executable, cwd, source),
                                source=HELP_SOURCE, source_date=HELP_SOURCE_DATE,
                                human_acceptance="accepted_app_help_read"))
    return result


def _failed_app(app: str, context: str, declared_path: str | None = None) -> dict[str, Any]:
    return {
        "app": app,
        "detection": "probe_failed",
        "executable_found": None,
        "context": context,
        "windows_package_path": False,
        "origin": "declared_path" if declared_path else None,
        "searched": ["declared_path"] if declared_path else searched_places(app),
        "version": None,
        "version_status": "version not checked",
        "version_result": "probe_failed",
        "session": {"state": "unknown", "message": "cannot be checked"},
        "next_step": "Check the app in its official console.",
    }


_RUNNING_AFTER_LIMIT: dict[str, int] = {}
_RUNNING_GUARD = threading.Lock()


def timed_out_probes_running() -> frozenset[str]:
    """GUI5-T54b: the apps whose probe was cut off by a time limit and is still running (a new measurement of one of them
    should wait for it to end, so probes of a hung app never pile up). Thread-safe."""
    with _RUNNING_GUARD:
        return frozenset(name for name, count in _RUNNING_AFTER_LIMIT.items() if count > 0)


def _left_running(name: str, future: Any) -> None:
    with _RUNNING_GUARD:
        _RUNNING_AFTER_LIMIT[name] = _RUNNING_AFTER_LIMIT.get(name, 0) + 1

    def ended(_finished: Any) -> None:
        with _RUNNING_GUARD:
            left = _RUNNING_AFTER_LIMIT.get(name, 0) - 1
            if left > 0:
                _RUNNING_AFTER_LIMIT[name] = left
            else:
                _RUNNING_AFTER_LIMIT.pop(name, None)

    future.add_done_callback(ended)        # runs at once when it already ended


def _timed_out_app(app: str, context: str, declared_path: str | None = None, limit: float | None = None) -> dict[str, Any]:
    """GUI5-T54b: the answer for an app that did not finish within its time limit. Nothing is claimed about the app."""
    return {**_failed_app(app, context, declared_path), "detection": "timed_out", "version_result": "timed_out",
            "time_limit_seconds": limit, "next_step": "The app did not answer in time; check it again."}


def _announce(on_app_done: Callable[[dict[str, Any]], None] | None, fact: dict[str, Any]) -> None:
    """GUI5-T54b: tell the caller that one app is done. A failing listener never changes the measurement."""
    if on_app_done is None:
        return
    try:
        on_app_done(dict(fact))
    except Exception:  # noqa: BLE001
        pass


def _requirements(cwd: Path, steps: _Steps) -> list[dict[str, Any]]:
    def check(name, minimum):
        requirement: dict[str, Any] = {"name": name, "minimum_major": minimum, "state": "missing",
                                      "next_step": f"Install {name} or make it available on PATH; it is not installed automatically."}
        try:
            executable = process.resolve_executable(name, cwd)
        except (process.ProcessLaunchError, OSError, ValueError):
            executable = None
        if executable is not None:
            requirement["state"] = "present"
            requirement["next_step"] = None
            if minimum is not None:
                observation = steps.run(name, "version", [name, "--version"], "Check the requirement version.",
                                        lambda: _version_fact(executable, cwd))
                version = observation["version"]
                requirement["version"] = version
                requirement["state"] = "unknown" if version is None else "satisfied" if int(version.split(".")[0]) >= minimum else "too_old"
                if requirement["state"] != "satisfied":
                    requirement["next_step"] = f"Check or install {name} >= {minimum} in the user's console."
        requirement["applies_to"] = "npm installations" if name in {"node", "npm"} else "Copilot CLI" if name == "pwsh" else "winget installations"
        return requirement

    return [steps.run(name, "requirement", None, "Check for presence and the minimum requirement without installing.",
                      lambda name=name, minimum=minimum: check(name, minimum))
            for name, minimum in (("node", 22), ("npm", None), ("pwsh", 6), ("winget", None))]


def _configured(configured_paths: Mapping[str, str] | None, claude_path: str | None) -> dict[str, str]:
    """The declared paths by app name; empty values count as not declared."""
    paths: dict[str, str] = {}
    for name, value in (configured_paths or {}).items():
        if name not in ALL_APPS or not isinstance(value, str):
            raise ValueError(f"configured_paths maps one of {', '.join(ALL_APPS)} to a path")
        if value.strip():
            paths[name] = value.strip()
    claude_path = claude_path.strip() if isinstance(claude_path, str) else claude_path
    if claude_path:
        if paths.get("claude", claude_path) != claude_path:
            raise ValueError("claude_path and configured_paths['claude'] declare different programs")
        paths["claude"] = claude_path
    return paths


def detect(*, cwd: Path | str | None = None, context: str = "user_console",
           claude_path: str | None = None, include_antigravity: bool = False,
           app: str | None = None, parallel_apps: bool = False, include_requirements: bool = True,
           system: str | None = None, before_step: Callable | None = None,
           after_step: Callable | None = None, include_codex_acp: bool = False,
           configured_paths: Mapping[str, str] | None = None, read_effort_help: bool = False,
           effort_help_recorded: Mapping[str, Iterable[str]] | None = None,
           app_timeout_seconds: float | None = None,
           on_app_done: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    """Measure one explicitly identified context; never claim to have measured another.

    No credential store, account usage reader, catalog writer or executor-enabling
    action is called. Returned evidence can be consumed by a local GUI without
    exposing subprocess output. A version observation is not a readiness verdict.
    App probes stay serial unless requested, and hook-enabled measurements always
    stay serial so configuration evidence retains its established order.

    ``configured_paths`` maps an app name of ``ALL_APPS`` to the absolute program the
    person declared (``claude_path`` is the older form for Claude). ``include_codex_acp``
    adds ``codex-acp``, which is located only: no command of it is run here.

    EXA-T20a: ``read_effort_help`` is ``True`` only when the person agreed, on the Apps card, to read the help of the
    apps; ``effort_help_recorded`` maps an app name to the versions whose help is already recorded (read once each).

    GUI5-T54b: ``app_timeout_seconds`` is the time one app may take (all apps start together, so it counts from the start);
    an app that is not done by then is reported with ``detection`` ``timed_out`` and its work is left to end by itself (each
    command has its own bounded time). A limit runs the apps on threads and only applies when no step hook is given.
    ``on_app_done(fact)`` is called from the calling thread with the fact of each app as soon as it is done, in the order
    they finish; an exception in it is ignored.
    """
    if context not in CONTEXTS:
        raise ValueError("context must be user_console or packaged_process")
    declared = _configured(configured_paths, claude_path)
    available_apps = (*APPS, *(("agy",) if include_antigravity else ()), *((CODEX_ACP,) if include_codex_acp else ()))
    if app is not None and app not in available_apps:
        raise ValueError("app must be one of the selected apps")
    folder = process.validate_cwd(Path.cwd() if cwd is None else cwd)
    operating_system = platform.system() if system is None else system
    contexts: dict[str, Any] = {name: {"state": "not_measured"} for name in CONTEXTS}
    report = {"source": "INS-T01", "source_date": CONTRACT_DATE,
              "observed_at": datetime.now(timezone.utc).isoformat(), "platform": operating_system,
              "reference_context": "user_console", "contexts": contexts}
    steps = _Steps(context, before_step, after_step, read_effort_help=read_effort_help,
                   effort_help_recorded=effort_help_recorded)
    if operating_system != "Windows":
        contexts[context] = steps.run("platform", "detection", None, "Check whether a verified source exists for the system.",
            lambda: {"state": "unsupported", "message": "no verified source",
                     "apps": [], "requirements": [],
                     "next_step": "Use a Windows console; no verified source is available for other platforms."})
        return report
    apps = (app,) if app is not None else available_apps

    def measure_app(app_name: str) -> dict[str, Any]:
        return steps.run(
            app_name,
            "detection",
            None,
            "Resolve the declared path, PATH or a fixed known place; do not open credential stores.",
            lambda: _app(app_name, folder, declared.get(app_name), steps),
        )

    limit = app_timeout_seconds if isinstance(app_timeout_seconds, (int, float)) and app_timeout_seconds > 0 else None
    if before_step is None and after_step is None and ((parallel_apps and len(apps) > 1) or limit is not None):
        workers = ThreadPoolExecutor(max_workers=len(apps), thread_name_prefix="setup-detect")
        by_name: dict[str, dict[str, Any]] = {}
        try:
            futures = {name: workers.submit(measure_app, name) for name in apps}
            pending = list(apps)
            started = time.monotonic()
            while pending:
                remaining = None if limit is None else limit - (time.monotonic() - started)
                if remaining is not None and remaining <= 0:
                    break
                done, _ = wait([futures[name] for name in pending], timeout=remaining, return_when=FIRST_COMPLETED)
                if not done:
                    break
                for name in [name for name in pending if futures[name] in done]:
                    pending.remove(name)
                    try:
                        by_name[name] = futures[name].result()
                    except Exception:
                        by_name[name] = _failed_app(name, context, declared.get(name))
                    _announce(on_app_done, by_name[name])
            for name in pending:      # not done within the limit: reported as such, the others were not held back
                _left_running(name, futures[name])
                by_name[name] = _timed_out_app(name, context, declared.get(name), limit)
                _announce(on_app_done, by_name[name])
        finally:
            # Never wait for a slow app: each of its commands ends by itself within its own bounded time.
            workers.shutdown(wait=False, cancel_futures=True)
        app_results = [by_name[name] for name in apps]
    else:
        app_results = []
        for name in apps:
            app_results.append(measure_app(name))
            _announce(on_app_done, app_results[-1])
    requirements = _requirements(folder, steps) if include_requirements and app is None else []
    contexts[context] = {"state": "measured", "apps": app_results, "requirements": requirements}
    return report
