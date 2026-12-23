# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""CI-T05: the browser tests close their Edge, and the sweep finds only the Edge it must close."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time

import pytest

from edge_gate import EDGE, EDGE_CLOSE_JS, needs_edge
from edge_sweep import (OWNER_FILE, is_headless, list_edge_processes, owner_alive, process_start, profile_locked,
                        profile_of, select_in_folder, select_orphans, sweep_folder)

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
needs_windows = pytest.mark.skipif(sys.platform != "win32", reason="Windows processes")


def _proc(pid, profile, headless=True, quote=False):
    shown = f'"{profile}"' if quote else profile
    command = f'"msedge.exe" {"--headless=new " if headless else ""}--remote-debugging-port=1 --user-data-dir={shown} about:blank'
    return {"ProcessId": pid, "ParentProcessId": 1, "CommandLine": command}


# ---- selection with fake process lists (no Edge) ------------------------------------------------------------------

def test_profile_and_headless_are_read_from_the_command_line():
    assert profile_of(_proc(1, r"D:\Work\Run 1\edge-profile", quote=True)["CommandLine"]) == r"d:\work\run 1\edge-profile"
    assert profile_of(_proc(1, "D:/work/x")["CommandLine"]) == r"d:\work\x"
    assert profile_of("msedge.exe --type=renderer") is None
    assert profile_of(None) is None
    assert is_headless(_proc(1, "d:\\a")["CommandLine"]) and not is_headless(_proc(1, "d:\\a", headless=False)["CommandLine"])
    assert not is_headless(None)


def test_folder_sweep_selects_only_headless_edge_inside_the_folder():
    folder = r"D:\bt\run\test_a0"
    processes = [
        _proc(10, folder + r"\edge-profile"),                      # headless, inside: yes
        _proc(11, folder + r"\edge-profile"),                      # its child: yes
        _proc(12, folder.upper() + r"\Sub\p", quote=True),         # case and quotes do not matter: yes
        _proc(20, folder + r"\edge-profile", headless=False),      # a normal Edge: never
        _proc(21, r"D:\bt\run\test_a01\edge-profile"),             # a sibling that shares the prefix: never
        _proc(22, r"D:\bt\run\test_b0\edge-profile"),              # another test's profile: never
        _proc(23, r"C:\Users\someone\AppData\Local\Edge\User Data"),  # the person's own profile: never
        {"ProcessId": 24, "ParentProcessId": 1, "CommandLine": None},  # no command line readable: never
        {"ProcessId": 25, "ParentProcessId": 1, "CommandLine": '"msedge.exe" --headless --type=gpu-process'},  # no profile: never
    ]
    assert select_in_folder(processes, folder) == [10, 11, 12]


def _owners(table):
    lookup = {key.lower(): value for key, value in table.items()}
    return lambda path: lookup.get(path.lower())


def test_orphan_sweep_closes_only_headless_edge_of_a_dead_owner():
    dead = r"D:\bt\dead"
    alive = r"D:\bt\alive"
    owners = _owners({
        dead + "\\" + OWNER_FILE: {"pid": 100, "start": 5},
        alive + "\\" + OWNER_FILE: {"pid": 200, "start": 7},
        r"d:\bt\reused" + "\\" + OWNER_FILE: {"pid": 200, "start": 6},   # pid 200 lives, but it started later: a reused PID
        r"d:\bt\broken" + "\\" + OWNER_FILE: {"nope": 1},
    })
    living = {200: 7}
    is_alive = lambda pid, start: living.get(pid) == start
    processes = [
        _proc(1, dead + r"\test_a0\edge-profile"),                  # owner dead, two levels down: yes
        _proc(2, dead + r"\edge-profile"),                          # owner dead: yes
        _proc(3, r"D:\bt\reused\test_a0\p"),                         # reused PID: yes
        _proc(4, alive + r"\test_a0\edge-profile"),                 # owner alive, a parallel run: never
        _proc(5, dead + r"\edge-profile", headless=False),          # not headless: never
        _proc(6, r"D:\bt\no-owner\edge-profile"),                   # no owner file: never
        _proc(7, r"D:\bt\broken\p"),                                # owner file we cannot read: never
        _proc(8, r"C:\Users\someone\AppData\Local\Edge\User Data"),  # the person's own Edge: never
    ]
    assert select_orphans(processes, owners, is_alive) == [1, 2, 3]


def test_orphan_search_stops_at_the_drive_root():
    seen = []
    def read(path):
        seen.append(path)
        return None
    assert select_orphans([_proc(1, r"D:\a\b\c")], read, lambda pid, start: False) == []
    assert len(seen) <= 6


@needs_windows
def test_owner_alive_compares_the_start_time():
    import os

    start = process_start(os.getpid())
    assert start and owner_alive(os.getpid(), start)
    assert not owner_alive(os.getpid(), start + 10_000_000)   # same PID, another start: reused
    assert process_start(0x7FFFFFF0) is None


def test_a_folder_without_a_profile_lock_costs_no_process_query(tmp_path, monkeypatch):
    (tmp_path / "edge-profile").mkdir()
    calls = []
    monkeypatch.setattr("edge_sweep.list_edge_processes", lambda: calls.append(1) or [])
    assert not profile_locked(tmp_path)
    assert sweep_folder(tmp_path) == [] and calls == []


def test_sweep_closes_a_living_edge_in_its_folder(tmp_path, monkeypatch):
    profile = tmp_path / "edge-profile"
    profile.mkdir()
    living = [_proc(1234, str(profile))]
    killed = []
    monkeypatch.setattr("edge_sweep.profile_locked", lambda folder: bool(living))
    monkeypatch.setattr("edge_sweep.list_edge_processes", lambda: living[:])

    def kill(pids):
        killed.extend(pids)
        living[:] = [proc for proc in living if proc["ProcessId"] not in pids]

    monkeypatch.setattr("edge_sweep.kill_tree", kill)
    assert sweep_folder(tmp_path) == [1234]
    assert killed == [1234] and living == []


def test_cleanup_waits_for_both_the_edge_and_the_profile_lock(tmp_path, monkeypatch):
    states = [(True, True), (False, True), (False, False)]
    monkeypatch.setattr(__name__ + "._edge_in", lambda folder: [1] if states[0][0] else [])
    monkeypatch.setattr(__name__ + ".profile_locked", lambda folder: states[0][1])
    monkeypatch.setattr(time, "sleep", lambda seconds: states.pop(0))
    _wait_for_edge_cleanup(tmp_path)
    assert states == [(False, False)]


# ---- with Edge ---------------------------------------------------------------------------------------------------

_LAUNCH = EDGE_CLOSE_JS + r"""
      import { spawn } from "node:child_process";
      import { createServer } from "node:net";
      import { writeFileSync } from "node:fs";
      const [edge, profile, ready, mode] = process.argv.slice(1);
      const port = await new Promise((resolve) => {
        const server = createServer();
        server.listen(0, "127.0.0.1", () => { const value = server.address().port; server.close(() => resolve(value)); });
      });
      const browser = spawn(edge, ["--headless=new", "--disable-gpu", "--no-first-run",
        `--remote-debugging-port=${port}`, "--remote-debugging-address=127.0.0.1",
        `--user-data-dir=${profile}`, "about:blank"], {stdio: "ignore"});
      try {
        let version;
        for (let i = 0; i < 150 && !version; i++) {
          try { version = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json(); }
          catch { await new Promise((resolve) => setTimeout(resolve, 100)); }
        }
        if (!version) throw new Error("Edge did not open its debugging port");
        await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, {method: "PUT"});
        writeFileSync(ready, "ready");
        if (mode === "hang") await new Promise(() => setInterval(() => {}, 1000));  // a script stuck on something else
      } finally {
        if (mode === "close") await closeEdge(browser, port);
      }
"""


def _edge_in(folder):
    return select_in_folder(list_edge_processes(), folder)


def _wait_for(path, seconds=30):
    deadline = time.time() + seconds
    while not path.exists() and time.time() < deadline:
        time.sleep(0.1)
    assert path.exists(), "Edge did not become ready"


def _wait_for_edge_cleanup(folder, seconds=5):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not _edge_in(folder) and not profile_locked(folder):
            return
        time.sleep(0.2)
    assert _edge_in(folder) == [], "headless Edge still owns the test profile"
    assert not profile_locked(folder), "the Edge profile is still locked"


@needs_edge
@needs_node
def test_a_timed_out_script_leaves_no_edge_after_the_sweep(tmp_path):
    ready = tmp_path / "ready"
    process = subprocess.Popen([NODE, "--input-type=module", "-e", _LAUNCH, str(EDGE), str(tmp_path / "edge-profile"),
                                str(ready), "hang"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        _wait_for(ready)
        assert _edge_in(tmp_path), "the browser should be running before the timeout"
        with pytest.raises(subprocess.TimeoutExpired):
            process.wait(timeout=1)
    finally:
        process.kill()  # what subprocess.run(timeout=...) does: node dies, its finally never runs
        process.wait()
    sweep_folder(tmp_path)
    _wait_for_edge_cleanup(tmp_path)


@needs_edge
@needs_node
def test_the_devtools_close_leaves_no_edge_without_any_sweep(tmp_path):
    ready = tmp_path / "ready"
    result = subprocess.run([NODE, "--input-type=module", "-e", _LAUNCH, str(EDGE), str(tmp_path / "edge-profile"),
                             str(ready), "close"], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stderr
    assert ready.exists()
    deadline = time.time() + 5
    while _edge_in(tmp_path) and time.time() < deadline:
        time.sleep(0.2)
    assert _edge_in(tmp_path) == []
