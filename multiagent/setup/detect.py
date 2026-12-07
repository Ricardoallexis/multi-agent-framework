# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""INS detection using only fixed version/status commands from the approved contract.

Output is an allowlist of parsed facts. In particular, command output, account names,
authentication methods containing keys, and exception text never enter the report.
The existing catalog has capability evidence, but no CLI version compatibility
evidence: descriptor/adapter versions must not be treated as CLI versions.

Each app is looked for in a fixed order (EXA-T16): the declared path, the safe ``PATH``,
then the bounded known places of ``executors.acp_probe.known_places``. The report names the
kind of place (``origin``) and the places searched, never the path itself.
"""
from __future__ import annotations

import json
import os
import platform
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from ..executors import acp_probe, process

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


class _Steps:
    """Publish a plan before an action and only parsed facts afterwards."""

    def __init__(self, context, before, after):
        self.context, self.before, self.after = context, before, after

    def run(self, app, action, command, purpose, operation):
        plan = {"app": app, "action": action, "command": command, "purpose": purpose,
                "source": "INS-T01", "source_date": CONTRACT_DATE, "context": self.context,
                "human_acceptance": "not_required_read_only"}
        if self.before:
            self.before(dict(plan))
        result = operation()
        if self.after:
            self.after({**plan, "observed_at": datetime.now(timezone.utc).isoformat(), "result": result})
        return result


def _probe(executable: str, arguments: tuple[str, ...], cwd: Path) -> Any:
    # Existing process layer: validated absolute program outside cwd, clean
    # environment, no shell, bounded output/time and process-tree cleanup.
    return process.run([executable, *arguments], cwd=cwd, stdin_text=None,
                       timeout_seconds=8, output_cap_bytes=16384)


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
           configured_paths: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Measure one explicitly identified context; never claim to have measured another.

    No credential store, account usage reader, catalog writer or executor-enabling
    action is called. Returned evidence can be consumed by a local GUI without
    exposing subprocess output. A version observation is not a readiness verdict.
    App probes stay serial unless requested, and hook-enabled measurements always
    stay serial so configuration evidence retains its established order.

    ``configured_paths`` maps an app name of ``ALL_APPS`` to the absolute program the
    person declared (``claude_path`` is the older form for Claude). ``include_codex_acp``
    adds ``codex-acp``, which is located only: no command of it is run here.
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
    steps = _Steps(context, before_step, after_step)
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

    if parallel_apps and before_step is None and after_step is None and len(apps) > 1:
        with ThreadPoolExecutor(max_workers=len(apps), thread_name_prefix="setup-detect") as workers:
            futures = {name: workers.submit(measure_app, name) for name in apps}
            app_results = []
            for name in apps:
                try:
                    app_results.append(futures[name].result())
                except Exception:
                    app_results.append(_failed_app(name, context, declared.get(name)))
    else:
        app_results = [measure_app(name) for name in apps]
    requirements = _requirements(folder, steps) if include_requirements and app is None else []
    contexts[context] = {"state": "measured", "apps": app_results, "requirements": requirements}
    return report
