# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""A bounded ACP initialize-only probe for an already installed Codex adapter.

It also holds the bounded lookup of the five agent CLIs in their known places (EXA-T16), shared with
``setup/detect.py``: after ``PATH``, only fixed folders are checked (npm global, ``~/.local/bin``, the app-managed
Claude Code copy and the desktop app's virtualized npm). No drive, profile or ``%LOCALAPPDATA%`` is ever walked, and
nothing found is started here.
"""
from __future__ import annotations

import json
import os
import re
import shutil
from collections.abc import Iterator, Mapping
from dataclasses import replace
from itertools import islice
from pathlib import Path
from typing import Any, Callable, Sequence

from . import process

CODEX_ACP_EXECUTABLE = "codex-acp"
AGENT_EXECUTABLES = ("claude", "codex", "copilot", "agy", CODEX_ACP_EXECUTABLE)
WINDOWS_SUFFIXES = (".exe", *process.SHIM_SUFFIXES)
MAX_LISTED_ENTRIES = 4096          # entries read from one folder listing; a listing is never recursive
DESKTOP_PREFIX = "claude_"         # ``Claude-Data\claude_<id>`` and ``Packages\Claude_<id>`` (any letter case)
_SEMANTIC_VERSION = re.compile(
    r"v?(\d{1,6})\.(\d{1,6})\.(\d{1,6})(?:-([0-9A-Za-z-]{1,32}(?:\.[0-9A-Za-z-]{1,32}){0,7}))?(?:\+[0-9A-Za-z.-]{1,64})?")
PROTOCOL_VERSION = 1
PROBE_TIMEOUT_SECONDS = 8
PROBE_OUTPUT_CAP_BYTES = 16_384
_REQUEST = json.dumps({
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {"protocolVersion": PROTOCOL_VERSION, "clientCapabilities": {}},
}, separators=(",", ":")) + "\n"
_SAFE_KEY = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}\Z")
# OPENSSL_IA32CAP is the processor mask of OpenSSL: blank means «no capabilities», not «unset», and Codex would not start.
_ENV_KEEP = frozenset({
    "APPDATA", "COMSPEC", "HOMEDRIVE", "HOMEPATH", "HOME", "LOCALAPPDATA", "OPENSSL_IA32CAP", "OS",
    "PATHEXT", "PROGRAMFILES", "PROGRAMFILES(X86)", "SYSTEMROOT", "TEMP",
    "TMP", "USERPROFILE", "WINDIR",
})


def resolve_codex_acp(cwd: Path | str, *, configured_paths: Mapping[str, str] | None = None) -> str | None:
    """Find an installed adapter without letting a worktree or working folder shadow it.

    Order: the person's ``configured_paths["codex-acp"]`` (an invalid one is not replaced by another copy), the
    safe ``PATH`` entries, then the fixed known places of :func:`known_places`.
    """
    try:
        folder = process.validate_cwd(cwd)
    except (process.ProcessLaunchError, OSError, ValueError):
        return None
    declared = (configured_paths or {}).get(CODEX_ACP_EXECUTABLE)
    if isinstance(declared, str):
        declared = declared.strip()          # a blank entry counts as not declared, as in ``setup.detect``
    if declared:
        try:
            return configured_executable(CODEX_ACP_EXECUTABLE, declared, folder)
        except (process.ProcessLaunchError, OSError, ValueError):
            return None
    worktree = _framework_root()
    for entry in _safe_path_entries(folder):
        found = shutil.which(CODEX_ACP_EXECUTABLE, path=entry)
        if not found or any(process.is_within(found, root) for root in (folder, worktree)):
            continue
        try:
            return process.resolve_executable(found, folder)
        except (process.ProcessLaunchError, OSError, ValueError):
            continue
    for _origin, candidate in known_places(CODEX_ACP_EXECUTABLE):
        accepted = accept_candidate(candidate, folder)
        if accepted:
            return accepted
    return None


# --------------------------------------------------------------------------- bounded known places (EXA-T16)

def _framework_root() -> Path:
    """The framework checkout: a program found below it never stands in for an installed CLI."""
    return Path(__file__).resolve().parents[2]


def in_framework(path: str | os.PathLike[str]) -> bool:
    """True when ``path`` lies in the framework checkout (by its written form or after resolving links)."""
    return process.is_within(path, _framework_root())


def _windows() -> bool:
    return os.name == "nt"


def _absolute(value: str | None) -> Path | None:
    value = (value or "").strip().strip('"')
    path = Path(value) if value else None
    return path if path is not None and path.is_absolute() else None


def executable_names(name: str) -> frozenset[str]:
    """The file names (lower case) that a program called ``name`` may have: the bare name or ``.exe``/``.cmd``/``.bat``."""
    return frozenset({name, *(name + suffix for suffix in WINDOWS_SUFFIXES)})


def semantic_version_key(name: str) -> tuple | None:
    """A sort key for a ``MAJOR.MINOR.PATCH[-pre][+build]`` folder name (semantic precedence), or None for any other name."""
    match = _SEMANTIC_VERSION.fullmatch(name)
    if match is None:
        return None
    major, minor, patch, prerelease = match.groups()
    identifiers = tuple((0, int(part), "") if part.isdigit() else (1, 0, part)
                        for part in (prerelease.split(".") if prerelease else ()))
    return int(major), int(minor), int(patch), 0 if prerelease else 1, identifiers


def _subfolders(folder: Path) -> list[os.DirEntry]:
    """The sub-folders of one folder, from at most ``MAX_LISTED_ENTRIES`` entries; never recursive, links not followed."""
    try:
        with os.scandir(folder) as entries:
            return [entry for entry in islice(entries, MAX_LISTED_ENTRIES) if entry.is_dir(follow_symlinks=False)]
    except OSError:
        return []


def _program_in(folder: Path, name: str, *, windows: bool) -> Path | None:
    """``folder/name`` with the exact program name of the platform (``.exe``, ``.cmd``, ``.bat`` on Windows), or None."""
    for file_name in ([name + suffix for suffix in WINDOWS_SUFFIXES] if windows else [name]):
        candidate = folder / file_name
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def _npm_global_folders(windows: bool) -> list[Path]:
    prefix = _absolute(os.environ.get("NPM_CONFIG_PREFIX") or os.environ.get("npm_config_prefix"))
    if windows:
        appdata = _absolute(os.environ.get("APPDATA"))
        folders = [prefix, appdata / "npm" if appdata else None]
    else:
        home = _absolute(os.environ.get("HOME"))
        folders = [prefix / "bin" if prefix else None, home / ".npm-global" / "bin" if home else None,
                   Path("/usr/local/bin")]
    unique: list[Path] = []
    for folder in folders:
        if folder is not None and folder.is_absolute() and folder not in unique:
            unique.append(folder)
    return unique


def _claude_desktop_copies() -> Iterator[Path]:
    """``%LOCALAPPDATA%\\Claude-Data\\claude_<id>\\claude-code\\<version>\\<hash>\\claude.exe``, newest version first.

    Each level is one listing of one fixed folder; a version folder whose builds hold no ``claude.exe`` is skipped.
    """
    local = _absolute(os.environ.get("LOCALAPPDATA"))
    if local is None:
        return
    versions = []
    for profile in _subfolders(local / "Claude-Data"):
        if not profile.name.lower().startswith(DESKTOP_PREFIX):
            continue
        for version in _subfolders(Path(profile.path) / "claude-code"):
            key = semantic_version_key(version.name)
            if key is not None:
                versions.append((key, profile.name, version.name, Path(version.path)))
    for *_order, folder in sorted(versions, key=lambda item: item[:3], reverse=True):
        for build in sorted(_subfolders(folder), key=lambda entry: entry.name):
            program = Path(build.path) / "claude.exe"
            try:
                if program.is_file():
                    yield program
            except OSError:
                continue


def _desktop_package_npm_folders() -> list[Path]:
    """``%LOCALAPPDATA%\\Packages\\Claude_*\\LocalCache\\Roaming\\npm``: the desktop app's virtualized npm."""
    local = _absolute(os.environ.get("LOCALAPPDATA"))
    if local is None:
        return []
    packages = [entry for entry in _subfolders(local / "Packages") if entry.name.lower().startswith(DESKTOP_PREFIX)]
    return [Path(entry.path) / "LocalCache" / "Roaming" / "npm" for entry in sorted(packages, key=lambda e: e.name)]


def known_places(name: str, *, windows: bool | None = None) -> Iterator[tuple[str, Path]]:
    """``(origin, candidate file)`` for ``name`` in the fixed places after ``PATH``, in their fixed order.

    ``npm_global`` (``%APPDATA%\\npm`` or the npm prefix), ``user_local_bin`` (``~/.local/bin``), ``claude_desktop``
    (Claude only, Windows) and ``desktop_package_npm`` (Windows). Lazy: a later place is not looked at once the caller
    accepts a candidate. Candidates are not validated here: see :func:`accept_candidate`.
    """
    if name not in AGENT_EXECUTABLES:
        raise ValueError(f"name must be one of {', '.join(AGENT_EXECUTABLES)}")
    windows = _windows() if windows is None else windows
    for folder in _npm_global_folders(windows):
        found = _program_in(folder, name, windows=windows)
        if found is not None:
            yield "npm_global", found
    home = _absolute(os.environ.get("USERPROFILE" if windows else "HOME"))
    if home is not None:
        found = _program_in(home / ".local" / "bin", name, windows=windows)
        if found is not None:
            yield "user_local_bin", found
    if not windows:
        return
    if name == "claude":
        for found in _claude_desktop_copies():
            yield "claude_desktop", found
    for folder in _desktop_package_npm_folders():
        found = _program_in(folder, name, windows=True)
        if found is not None:
            yield "desktop_package_npm", found


def accept_candidate(candidate: str | os.PathLike[str], cwd: Path) -> str | None:
    """The validated absolute program, or None when it sits in the working folder or the framework or is not one."""
    roots = (cwd, _framework_root())
    if any(process.is_within(candidate, root) for root in roots):
        return None
    try:
        found = process.resolve_executable(os.fspath(candidate), cwd)
    except (process.ProcessLaunchError, OSError, ValueError):
        return None
    return None if any(process.is_within(found, root) for root in roots) else found


def configured_executable(name: str, path: str, cwd: Path) -> str:
    """Validate the path the person declared for ``name``; raise ``ValueError`` or ``ProcessLaunchError``.

    It must be absolute, carry the program's exact name and lie outside the working folder and the framework.
    """
    if name not in AGENT_EXECUTABLES:
        raise ValueError(f"name must be one of {', '.join(AGENT_EXECUTABLES)}")
    candidate = Path(path)
    if not candidate.is_absolute():
        raise ValueError("absolute path required")
    if candidate.name.lower() not in executable_names(name):
        raise ValueError(f"{name} executable name required")
    if in_framework(candidate):
        raise ValueError("a program inside the framework checkout is not an installed CLI")
    found = process.resolve_executable(path, cwd)
    if Path(found).name.lower() not in executable_names(name):
        # on Windows ``shutil.which`` adds any PATHEXT suffix (``.vbs``, ``.js``...) to a path declared without one
        raise ValueError(f"{name} executable name required")
    if in_framework(found):
        raise ValueError("a program inside the framework checkout is not an installed CLI")
    return found


def _safe_path_entries(folder: Path) -> list[str]:
    worktree = _framework_root()
    result = []
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        entry = entry.strip().strip('"')
        if not entry or not os.path.isabs(entry):
            continue
        if any(process.is_within(entry, root) for root in (folder, worktree)):
            continue
        result.append(entry)
    return result


def _clean_env_extra(folder: Path) -> dict[str, str]:
    """Clear inherited values other than the paths a locally installed adapter needs."""
    extra = {name: "" for name in os.environ
            if name.upper() not in _ENV_KEEP and not process.is_scrubbed_name(name)
            and name.upper() != process.NO_CURRENT_DIR_VARIABLE.upper()}
    extra["PATH"] = os.pathsep.join(_safe_path_entries(folder))
    return extra


def _bounded_value(value: Any, *, depth: int = 0, budget: list[int] | None = None) -> Any:
    """Keep only small JSON values from the process response; never pass through raw output."""
    if budget is None:
        budget = [128]
    budget[0] -= 1
    if budget[0] < 0:
        return None
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return value if -(2**31) <= value <= 2**31 - 1 else None
    if isinstance(value, str):
        return value[:256]
    if depth >= 3:
        return None
    if isinstance(value, dict):
        result = {}
        for key, item in list(value.items())[:32]:
            if isinstance(key, str) and _SAFE_KEY.fullmatch(key):
                result[key] = _bounded_value(item, depth=depth + 1, budget=budget)
        return result
    if isinstance(value, list):
        return [_bounded_value(item, depth=depth + 1, budget=budget) for item in value[:16]]
    return None


def _invalid(reason: str) -> dict[str, Any]:
    return {"status": "invalid_response", "reason": reason}


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-standard JSON constant: {value}")


def _ask_and_stop(argv: list[str], *, cwd: Path, stdin_text: str, timeout_seconds: float, output_cap_bytes: int,
                  env_extra: Mapping[str, str]) -> process.ProcessOutcome:
    """Send one line, wait for the first line of the answer and stop the program.

    The input stays open until then: an ACP agent takes a closed input as the end of the conversation and leaves
    without answering (codex-acp 2.12 does), and one that did answer would stay up until the time limit.
    """
    handle = process.start(argv, cwd=cwd, stdin_text=None, timeout_seconds=timeout_seconds,
                           output_cap_bytes=output_cap_bytes, env_extra=env_extra, duplex=True)
    answer, too_large = "", False
    try:
        try:
            handle.write_line(stdin_text.rstrip("\n"))
        except OSError:
            pass  # it has already left: what it printed, if anything, is still read below
        while (line := handle.read_line()) is not None:  # ends with the program, which has its own time limit
            if line.strip():
                answer = line
                break
    except UnicodeDecodeError:
        answer = "\ufffd"  # not text, so not JSON either
    except ValueError:
        too_large = True
    finally:
        handle.cancel()
        outcome = handle.wait()
    return replace(outcome, stdout_tail=answer, stdout_truncated=too_large, cancelled=False)


def probe_codex_acp(executable: str | None, *, cwd: Path | str,
                    run: Callable[..., Any] | None = None, args: Sequence[str] = ()) -> dict[str, Any]:
    """Send exactly one fixed ACP initialize request and return bounded, parsed facts.

    ``args`` (EXA-T06) are the fixed, literal arguments of an executable the person declared; the default keeps Codex ACP as it was.
    """
    if executable is None:
        return {"status": "not_installed"}
    runner = run or _ask_and_stop
    try:
        folder = process.validate_cwd(cwd)
        outcome = runner([executable, *args], cwd=folder, stdin_text=_REQUEST,
                         timeout_seconds=PROBE_TIMEOUT_SECONDS, output_cap_bytes=PROBE_OUTPUT_CAP_BYTES,
                         env_extra=_clean_env_extra(folder))
    except (process.ProcessLaunchError, OSError, ValueError):
        return {"status": "no_response", "reason": "launch_failed"}
    if outcome.cancelled:
        return {"status": "no_response", "reason": "cancelled"}
    if outcome.stdout_truncated or outcome.stderr_truncated:
        return _invalid("output_too_large")
    output = outcome.stdout_tail
    if not isinstance(output, str) or len(output.encode("utf-8", errors="replace")) > PROBE_OUTPUT_CAP_BYTES:
        return _invalid("output_too_large")
    lines = [line for line in output.splitlines() if line.strip()]
    if not lines:
        return {"status": "no_response", "reason": "timeout" if outcome.timed_out else "empty_output"}
    if len(lines) != 1:
        return _invalid("unexpected_message_count")
    try:
        response = json.loads(lines[0], parse_constant=_reject_json_constant)
    except (ValueError, RecursionError):
        return _invalid("invalid_json")
    if not isinstance(response, dict) or response.get("jsonrpc") != "2.0":
        return _invalid("invalid_jsonrpc")
    if type(response.get("id")) is not int or response["id"] != 1:
        return _invalid("unmatched_id")
    if "error" in response or not isinstance(response.get("result"), dict):
        return _invalid("invalid_result")
    result = response["result"]
    version = result.get("protocolVersion")
    if type(version) is not int or version < 1:
        return _invalid("invalid_protocol_version")
    if not isinstance(result.get("agentCapabilities"), dict):
        return _invalid("invalid_capabilities")
    auth_methods = result.get("authMethods", [])
    if not isinstance(auth_methods, list):
        return _invalid("invalid_auth_methods")
    if version != PROTOCOL_VERSION:
        return {"status": "incompatible", "protocol_version": version}
    safe_result = {
        "status": "compatible",
        "protocol_version": version,
        "capabilities": _bounded_value(result["agentCapabilities"]),
        "auth_methods": _bounded_value(auth_methods),
    }
    if isinstance(result.get("agentInfo"), dict):
        safe_result["agent_info"] = _bounded_value(result["agentInfo"])
    return safe_result
