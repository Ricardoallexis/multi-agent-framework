# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""ACP initialize probing stays bounded and never sends a session or prompt request."""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from multiagent.executors import process
from multiagent.executors import acp_probe
from multiagent.executors.acp_probe import (
    PROBE_OUTPUT_CAP_BYTES,
    PROBE_TIMEOUT_SECONDS,
    probe_codex_acp,
    resolve_codex_acp,
)

EXECUTABLE = r"C:\synthetic\codex-acp.exe"


def outcome(stdout="", *, timed_out=False, cancelled=False, stdout_truncated=False, stderr_truncated=False):
    return SimpleNamespace(stdout_tail=stdout, stderr_tail="", timed_out=timed_out, cancelled=cancelled,
                           stdout_truncated=stdout_truncated, stderr_truncated=stderr_truncated, exit_code=0)


def response(*, protocol_version=1, request_id=1):
    return json.dumps({
        "jsonrpc": "2.0",
        "id": request_id,
        "result": {
            "protocolVersion": protocol_version,
            "agentCapabilities": {"loadSession": True, "promptCapabilities": {"image": False}},
            "authMethods": [{"id": "test-auth", "name": "Synthetic"}],
            "agentInfo": {"name": "Synthetic ACP", "version": "1.2.3"},
            "untrustedExtra": "must not pass through",
        },
    }) + "\n"


def test_initialize_sends_only_one_fixed_request_and_returns_announced_facts(tmp_path):
    calls = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        return outcome(response())

    result = probe_codex_acp(EXECUTABLE, cwd=tmp_path, run=run)
    assert result == {
        "status": "compatible",
        "protocol_version": 1,
        "capabilities": {"loadSession": True, "promptCapabilities": {"image": False}},
        "auth_methods": [{"id": "test-auth", "name": "Synthetic"}],
        "agent_info": {"name": "Synthetic ACP", "version": "1.2.3"},
    }
    argv, kwargs = calls[0]
    request = json.loads(kwargs["stdin_text"])
    assert argv == [EXECUTABLE]
    assert request == {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": 1, "clientCapabilities": {}},
    }
    assert kwargs["timeout_seconds"] == PROBE_TIMEOUT_SECONDS
    assert kwargs["output_cap_bytes"] == PROBE_OUTPUT_CAP_BYTES
    assert kwargs["env_extra"]["PATH"] == os.pathsep.join(acp_probe._safe_path_entries(tmp_path))
    assert len(calls) == 1


def test_unsupported_protocol_is_incompatible_and_does_not_claim_capabilities(tmp_path):
    result = probe_codex_acp(EXECUTABLE, cwd=tmp_path, run=lambda *args, **kwargs: outcome(response(protocol_version=2)))
    assert result == {"status": "incompatible", "protocol_version": 2}


@pytest.mark.parametrize(("stdout", "expected"), [
    ("not json\n", "invalid_json"),
    (response(request_id=2), "unmatched_id"),
    ('{"jsonrpc":"1.0","id":1,"result":{}}\n', "invalid_jsonrpc"),
    ('{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":1}}\n', "invalid_capabilities"),
])
def test_malformed_or_uncorrelated_responses_are_rejected(tmp_path, stdout, expected):
    result = probe_codex_acp(EXECUTABLE, cwd=tmp_path, run=lambda *args, **kwargs: outcome(stdout))
    assert result == {"status": "invalid_response", "reason": expected}
    assert stdout.strip() not in json.dumps(result)


def test_timeout_and_excess_output_are_distinct_failures(tmp_path):
    timeout = probe_codex_acp(
        EXECUTABLE, cwd=tmp_path, run=lambda *args, **kwargs: outcome(timed_out=True))
    response_before_timeout = probe_codex_acp(
        EXECUTABLE, cwd=tmp_path,
        run=lambda *args, **kwargs: outcome(response(), timed_out=True))
    oversized = probe_codex_acp(
        EXECUTABLE, cwd=tmp_path,
        run=lambda *args, **kwargs: outcome("x" * (PROBE_OUTPUT_CAP_BYTES + 1)))
    truncated = probe_codex_acp(
        EXECUTABLE, cwd=tmp_path, run=lambda *args, **kwargs: outcome("{}", stdout_truncated=True))
    assert timeout == {"status": "no_response", "reason": "timeout"}
    assert response_before_timeout["status"] == "compatible"
    assert oversized == truncated == {"status": "invalid_response", "reason": "output_too_large"}


def test_missing_executable_is_not_launched(tmp_path):
    called = False

    def forbidden(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("an absent executable must not be launched")

    assert probe_codex_acp(None, cwd=tmp_path, run=forbidden) == {"status": "not_installed"}
    assert called is False


def test_executable_detection_skips_working_folder_and_worktree_before_installed_path(tmp_path, monkeypatch):
    working = tmp_path / "working"
    installed = tmp_path / "installed"
    working.mkdir()
    installed.mkdir()
    worktree = Path(acp_probe.__file__).resolve().parents[2]
    monkeypatch.setenv("PATH", os.pathsep.join((str(working), str(worktree), str(installed))))
    searched = []

    def which(name, *, path):
        assert name == "codex-acp"
        searched.append(path)
        return str(installed / "codex-acp.exe")

    monkeypatch.setattr(shutil, "which", which)
    monkeypatch.setattr(process, "resolve_executable", lambda name, cwd: name)
    assert resolve_codex_acp(working) == str(installed / "codex-acp.exe")
    assert searched == [str(installed)]


def test_probe_clears_inherited_secret_values_and_untrusted_path(tmp_path, monkeypatch):
    untrusted = tmp_path / "working"
    installed = tmp_path / "installed"
    untrusted.mkdir()
    installed.mkdir()
    monkeypatch.setenv("PATH", os.pathsep.join((str(untrusted), str(installed))))
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-secret")
    monkeypatch.setenv("CUSTOM_PRIVATE_CONTEXT", "synthetic-secret")
    monkeypatch.setenv("CLAUDE_API_KEY", "synthetic-secret")
    captured = {}

    def run(argv, **kwargs):
        captured.update(kwargs)
        return outcome(response())

    assert probe_codex_acp(EXECUTABLE, cwd=untrusted, run=run)["status"] == "compatible"
    assert captured["env_extra"]["OPENAI_API_KEY"] == ""
    assert captured["env_extra"]["CUSTOM_PRIVATE_CONTEXT"] == ""
    assert "CLAUDE_API_KEY" not in captured["env_extra"]  # process.build_environment removes it
    assert captured["env_extra"]["PATH"] == str(installed)


# --------------------------------------------------------------------------- EXA-T16: bounded known places

def executable(folder: Path, name: str) -> Path:
    """A synthetic adapter file; nothing here starts it."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text("synthetic executable\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def same(found, expected: Path) -> bool:
    return found is not None and os.path.normcase(found) == os.path.normcase(os.path.abspath(expected))


@pytest.fixture
def known(tmp_path, monkeypatch):
    """A synthetic Windows profile, an empty PATH and a working folder; nothing from this computer is visible."""
    root = tmp_path / "isolated-profile"
    for name, folder in (("APPDATA", "Roaming"), ("LOCALAPPDATA", "Local"), ("USERPROFILE", "home"), ("HOME", "home")):
        monkeypatch.setenv(name, str(root / folder))
    for name in ("NPM_CONFIG_PREFIX", "npm_config_prefix"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(acp_probe, "_windows", lambda: True)
    working = tmp_path / "working"
    working.mkdir()
    return SimpleNamespace(
        working=working, chosen=tmp_path / "chosen", npm_global=root / "Roaming" / "npm",
        user_local_bin=root / "home" / ".local" / "bin", packages=root / "Local" / "Packages",
        desktop_package_npm=root / "Local" / "Packages" / "Claude_synthetic" / "LocalCache" / "Roaming" / "npm")


def test_resolver_finds_npm_global_local_bin_and_the_desktop_npm_after_path(known):
    assert resolve_codex_acp(known.working) is None
    package = executable(known.desktop_package_npm, "codex-acp.cmd")
    assert same(resolve_codex_acp(known.working), package)
    local_bin = executable(known.user_local_bin, "codex-acp.exe")
    assert same(resolve_codex_acp(known.working), local_bin)
    npm = executable(known.npm_global, "codex-acp.cmd")
    assert same(resolve_codex_acp(known.working), npm)
    executable(known.packages / "OtherVendor.App_x" / "LocalCache" / "Roaming" / "npm", "codex-acp.exe")
    npm.unlink()
    local_bin.unlink()
    package.unlink()
    assert resolve_codex_acp(known.working) is None     # another vendor's package is never searched


def test_resolver_takes_the_configured_path_first_and_never_falls_back_from_an_invalid_one(known):
    executable(known.npm_global, "codex-acp.cmd")
    chosen = executable(known.chosen, "codex-acp.exe")
    assert same(resolve_codex_acp(known.working, configured_paths={"codex-acp": str(chosen)}), chosen)
    assert same(resolve_codex_acp(known.working, configured_paths={"claude": str(chosen)}),
                known.npm_global / "codex-acp.cmd")     # another app's entry is not this adapter's path
    wrong = executable(known.chosen, "other-adapter.exe")
    inside = executable(known.working / "tools", "codex-acp.exe")
    for declared in ("relative\\codex-acp.exe", str(wrong), str(known.chosen / "missing" / "codex-acp.exe"), str(inside)):
        assert resolve_codex_acp(known.working, configured_paths={"codex-acp": declared}) is None, declared


def test_a_declared_path_never_takes_another_suffix_from_pathext(known, monkeypatch):
    # On Windows ``shutil.which`` adds any PATHEXT suffix to a path declared without one: only the exact names count
    monkeypatch.setenv("PATHEXT", ".TXT;.EXE;.CMD;.BAT")
    other = executable(known.chosen, "codex-acp.txt")
    declared = {"codex-acp": str(known.chosen / "codex-acp")}
    assert resolve_codex_acp(known.working, configured_paths=declared) is None
    if os.name == "nt":
        other.unlink()
        chosen = executable(known.chosen, "codex-acp.exe")
        assert same(resolve_codex_acp(known.working, configured_paths=declared), chosen)


def test_a_declared_path_is_trimmed_and_a_blank_one_counts_as_not_declared(known):
    npm = executable(known.npm_global, "codex-acp.cmd")
    chosen = executable(known.chosen, "codex-acp.exe")
    assert same(resolve_codex_acp(known.working, configured_paths={"codex-acp": "   "}), npm)
    assert same(resolve_codex_acp(known.working, configured_paths={"codex-acp": f"  {chosen}  "}), chosen)


def test_known_places_keep_the_working_folder_and_framework_isolation(known, monkeypatch, tmp_path):
    monkeypatch.setenv("USERPROFILE", str(known.working))       # ~/.local/bin inside the working folder
    executable(known.working / ".local" / "bin", "codex-acp.exe")
    assert resolve_codex_acp(known.working) is None
    framework = tmp_path / "framework-checkout"
    monkeypatch.setattr(acp_probe, "_framework_root", lambda: framework)
    monkeypatch.setenv("APPDATA", str(framework / "Roaming"))   # npm global inside the framework checkout
    executable(framework / "Roaming" / "npm", "codex-acp.cmd")
    assert resolve_codex_acp(known.working) is None
    chosen = executable(framework / "bin", "codex-acp.exe")
    assert resolve_codex_acp(known.working, configured_paths={"codex-acp": str(chosen)}) is None


def test_known_place_lookup_lists_one_fixed_folder_and_never_walks(known, monkeypatch):
    executable(known.desktop_package_npm / "node_modules" / "codex-acp" / "bin", "codex-acp.exe")
    executable(known.npm_global / "node_modules" / "codex-acp", "codex-acp.exe")
    executable(known.user_local_bin.parent.parent / "Downloads", "codex-acp.exe")
    listed = []
    real_scandir = os.scandir

    def scandir(path="."):
        listed.append(os.path.normcase(os.path.abspath(path)))
        return real_scandir(path)

    def walk(*args, **kwargs):
        pytest.fail("a known-place lookup never walks a folder tree")

    with monkeypatch.context() as guard:
        guard.setattr(os, "scandir", scandir)
        guard.setattr(os, "walk", walk)
        guard.setattr(os, "listdir", walk)
        for name in ("rglob", "glob", "iterdir", "walk"):
            if hasattr(Path, name):
                guard.setattr(Path, name, walk)
        assert resolve_codex_acp(known.working) is None
    assert listed == [os.path.normcase(os.path.abspath(known.packages))]


@pytest.mark.skipif(os.name == "nt", reason="the POSIX layout needs an executable file without an extension")
def test_posix_layout_uses_the_npm_prefix_and_local_bin(known, monkeypatch, tmp_path):
    monkeypatch.setattr(acp_probe, "_windows", lambda: False)
    local_bin = executable(known.user_local_bin, "codex-acp")
    assert same(resolve_codex_acp(known.working), local_bin)
    monkeypatch.setenv("NPM_CONFIG_PREFIX", str(tmp_path / "npm-prefix"))
    prefixed = executable(tmp_path / "npm-prefix" / "bin", "codex-acp")
    assert same(resolve_codex_acp(known.working), prefixed)


def test_path_still_comes_before_the_known_places(known, monkeypatch, tmp_path):
    executable(known.npm_global, "codex-acp.cmd")
    installed = tmp_path / "installed"
    installed.mkdir()
    monkeypatch.setenv("PATH", str(installed))
    monkeypatch.setattr(shutil, "which", lambda name, *, path=None: str(installed / "codex-acp.exe") if path else None)
    monkeypatch.setattr(process, "resolve_executable", lambda name, cwd: name)
    assert resolve_codex_acp(known.working) == str(installed / "codex-acp.exe")


FAKE_ADAPTER = """
import json, sys, threading, time
line = sys.stdin.readline()
ended = threading.Event()
threading.Thread(target=lambda: (sys.stdin.read(), ended.set()), daemon=True).start()
if ended.wait(0.4):          # like codex-acp 2.12: it leaves without answering when its input is closed
    sys.exit(0)
if "silent" in sys.argv:
    time.sleep(60)
if "leaves" in sys.argv:
    sys.exit(0)
print(json.dumps({"jsonrpc": "2.0", "id": json.loads(line)["id"], "result": {"protocolVersion": 1, "agentCapabilities": {}}}), flush=True)
time.sleep(60)               # an ACP agent stays up until it is stopped
"""


def test_the_input_stays_open_until_the_adapter_answers(tmp_path, monkeypatch):
    script = tmp_path / "adapter.py"
    script.write_text(FAKE_ADAPTER, encoding="utf-8")
    started = time.monotonic()
    result = probe_codex_acp(sys.executable, cwd=tmp_path, args=[str(script)])
    assert result == {"status": "compatible", "protocol_version": 1, "capabilities": {}, "auth_methods": []}
    assert time.monotonic() - started < PROBE_TIMEOUT_SECONDS     # it is stopped once it answered, not left to the limit
    assert probe_codex_acp(sys.executable, cwd=tmp_path, args=[str(script), "leaves"]) == {
        "status": "no_response", "reason": "empty_output"}
    monkeypatch.setattr(acp_probe, "PROBE_TIMEOUT_SECONDS", 1.5)
    assert probe_codex_acp(sys.executable, cwd=tmp_path, args=[str(script), "silent"]) == {
        "status": "no_response", "reason": "timeout"}


def test_the_processor_mask_is_passed_as_it_is_and_the_rest_is_still_blanked(tmp_path, monkeypatch):
    # An empty mask is not the same as no mask: it says the processor can do nothing, and Codex stops with an error.
    monkeypatch.setenv("OPENSSL_IA32CAP", "~0x0")
    monkeypatch.setenv("SOME_PRIVATE_SETTING", "private")
    extra = {name.upper(): value for name, value in acp_probe._clean_env_extra(tmp_path).items()}
    assert "OPENSSL_IA32CAP" not in extra and extra["SOME_PRIVATE_SETTING"] == ""
