# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""CI-T05: close the headless Edge that the browser tests start, and never leave one behind.

On Windows the ``msedge.exe`` that node starts exits at once and leaves the real browser under another PID, so
``browser.kill()`` closes nothing. The scripts now close Edge over DevTools (``EDGE_CLOSE_JS`` in ``edge_gate.py``);
this module is the Python safety net for a test that fails, times out or is stopped:

* a sweep per test closes the headless Edge whose profile is inside that test's ``tmp_path``;
* a sweep per session closes the Edge of runs that are gone (their folder holds an owner file whose process is dead)
  and, at the end, the Edge of the session itself.

It never touches an Edge without ``--headless``, an Edge whose profile has no owner file, or an Edge that belongs to
another run that is still alive. All of it is active only with ``MAF_EDGE=1`` on Windows.
"""
from __future__ import annotations

import json
import ntpath
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable, Iterable

OWNER_FILE = ".maf-edge-owner"
_PROFILE = re.compile(r'--user-data-dir=(?:"([^"]+)"|(\S+))')
_MAX_PARENTS = 8


def active() -> bool:
    return sys.platform == "win32" and os.environ.get("MAF_EDGE") == "1"


# ---- pure selection (tested with fake process lists) -------------------------------------------------------------

def _norm(path: str | os.PathLike) -> str:
    return ntpath.normcase(ntpath.normpath(str(path)))  # Windows rules on any platform, so the selection is testable everywhere


def profile_of(command_line: str | None) -> str | None:
    match = _PROFILE.search(command_line or "")
    if not match:
        return None
    return _norm(match.group(1) or match.group(2))


def is_headless(command_line: str | None) -> bool:
    return "--headless" in (command_line or "")


def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip("\\") + "\\")


def select_in_folder(processes: Iterable[dict], folder: str | os.PathLike) -> list[int]:
    """PIDs of the headless Edge whose profile is inside ``folder``."""
    root = _norm(folder)
    found = []
    for proc in processes:
        command = proc.get("CommandLine")
        profile = profile_of(command)
        if profile and is_headless(command) and _inside(profile, root):
            found.append(int(proc["ProcessId"]))
    return found


def find_owner_file(profile: str, read: Callable[[str], dict | None]) -> tuple[str, dict] | None:
    """Walk up from a profile folder to the nearest folder that holds an owner file."""
    folder = profile
    for _ in range(_MAX_PARENTS):
        owner = read(ntpath.join(folder, OWNER_FILE))
        if owner is not None:
            return folder, owner
        parent = ntpath.dirname(folder)
        if not parent or parent == folder:
            return None
        folder = parent
    return None


def select_orphans(processes: Iterable[dict], read: Callable[[str], dict | None],
                   is_alive: Callable[[int, int], bool]) -> list[int]:
    """PIDs of the headless Edge under a folder whose owner file names a process that no longer lives.

    ``is_alive(pid, start)`` compares the start time too, so a reused PID counts as dead."""
    found = []
    for proc in processes:
        command = proc.get("CommandLine")
        profile = profile_of(command)
        if not profile or not is_headless(command):
            continue
        located = find_owner_file(profile, read)
        if located is None:
            continue
        owner = located[1]
        try:
            alive = is_alive(int(owner["pid"]), int(owner["start"]))
        except (KeyError, TypeError, ValueError):
            continue  # an owner file we cannot read is not ours to judge
        if not alive:
            found.append(int(proc["ProcessId"]))
    return found


# ---- Windows plumbing ---------------------------------------------------------------------------------------------

def process_start(pid: int) -> int | None:
    """Creation time of a live process as a FILETIME integer, or None when it does not live."""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        code = wintypes.DWORD()
        if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != 259:  # STILL_ACTIVE
            return None
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
            return None
        return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
    finally:
        kernel.CloseHandle(handle)


def list_edge_processes() -> list[dict]:
    """Every ``msedge.exe`` with its command line (one PowerShell call, about 0.8 s)."""
    script = ("Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | "
              "Select-Object ProcessId,ParentProcessId,CommandLine | ConvertTo-Json -Compress")
    try:
        result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                                capture_output=True, text=True, timeout=60)
        data = json.loads(result.stdout) if result.stdout.strip() else []
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    return [data] if isinstance(data, dict) else list(data)


def kill_tree(pids: Iterable[int]) -> None:
    pids = sorted(set(pids))
    if not pids:
        return
    args = ["taskkill", "/F", "/T"]
    for pid in pids:
        args += ["/PID", str(pid)]
    subprocess.run(args, capture_output=True, timeout=60)


def read_owner(path: str) -> dict | None:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_owner(folder: str | os.PathLike) -> None:
    pid = os.getpid()
    Path(folder, OWNER_FILE).write_text(json.dumps({"pid": pid, "start": process_start(pid)}), encoding="utf-8")


def owner_alive(pid: int, start: int) -> bool:
    return process_start(pid) == start


def profile_locked(folder: str | os.PathLike) -> bool:
    """True when a ``lockfile`` of an Edge profile inside ``folder`` is still held (the browser is still open)."""
    root = Path(folder)
    for pattern in ("lockfile", "*/lockfile", "*/*/lockfile"):
        for lock in root.glob(pattern):
            try:
                with open(lock, "rb"):
                    pass
            except PermissionError:
                return True
            except OSError:
                continue
    return False


def sweep_folder(folder: str | os.PathLike) -> list[int]:
    """Close the headless Edge whose profile is inside ``folder``. It asks the system only when a profile is still locked."""
    if not profile_locked(folder):
        return []
    pids = select_in_folder(list_edge_processes(), folder)
    kill_tree(pids)
    return pids


def sweep_orphans() -> list[int]:
    """Close the headless Edge of runs that are gone (owner file whose process no longer lives)."""
    pids = select_orphans(list_edge_processes(), read_owner, owner_alive)
    kill_tree(pids)
    return pids
