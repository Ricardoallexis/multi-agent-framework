"""INS-T02: synthetic executables/status only; no real agent CLI is launched."""
from __future__ import annotations

import builtins
import importlib
import io
import json
import os
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from multiagent import cli
from multiagent.executors import acp_probe, process

detection = importlib.import_module("multiagent.setup.detect")

FIVE = ("claude", "codex", "copilot", "agy", "codex-acp")


def outcome(text="1.2.3", *, code=0, stderr="", **kw):
    values = dict(stdout_tail=text, stderr_tail=stderr, exit_code=code, timed_out=False,
                  cancelled=False, stdout_truncated=False, stderr_truncated=False)
    values.update(kw)
    return SimpleNamespace(**values)


@pytest.fixture(autouse=True)
def _isolated_known_places(monkeypatch, tmp_path):
    """Every known place points into an empty synthetic profile: no test sees what this computer has installed."""
    root = tmp_path / "isolated-profile"
    for name, folder in (("APPDATA", "Roaming"), ("LOCALAPPDATA", "Local"), ("USERPROFILE", "home"), ("HOME", "home")):
        monkeypatch.setenv(name, str(root / folder))
    for name in ("NPM_CONFIG_PREFIX", "npm_config_prefix"):
        monkeypatch.delenv(name, raising=False)
    return root


@pytest.fixture
def probes(monkeypatch, tmp_path):
    calls = []
    binaries = tmp_path / "bin"
    binaries.mkdir()
    cwd = tmp_path / "work"
    cwd.mkdir()
    responses = {}

    def resolve(name, folder):
        if os.path.isabs(name) and os.path.isfile(name):
            return name
        if name not in (*detection.COMMANDS, "codex-acp") and name not in {"node", "npm", "pwsh", "winget"}:
            raise process.ProcessLaunchError("missing", "synthetic failure")
        return str(binaries / name)

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        key = (Path(argv[0]).name, *argv[1:])
        if key in responses:
            value = responses[key]
            if isinstance(value, Exception):
                raise value
            return value
        if key[1:] == ("--version",):
            return outcome("22.1.0" if key[0] == "node" else "7.4.1" if key[0] == "pwsh" else "1.2.3")
        return outcome('{"loggedIn": true, "email": "person@example.invalid", "token": "SYNTHETIC_SECRET"}') if key[0] == "claude" else outcome("", stderr="Logged in using an API key - SYNTHETIC_SECRET")

    monkeypatch.setattr(process, "resolve_executable", resolve)
    monkeypatch.setattr(process, "run", run)
    return cwd, calls, responses


def measure(probes, **kw):
    return detection.detect(cwd=probes[0], system="Windows", **kw)


def apps(report, context="user_console"):
    return {item["app"]: item for item in report["contexts"][context]["apps"]}


def test_fixed_commands_no_raw_output_or_readiness(probes):
    report = measure(probes)
    found = apps(report)
    assert set(found) == {"claude", "codex", "copilot"}
    assert all(row["detection"] == "detected" for row in found.values())
    assert found["claude"]["session"]["state"] == "signed_in"
    assert found["codex"]["session"]["state"] == "signed_in"
    assert found["copilot"]["session"]["message"] == "cannot be checked without spending credits"
    assert found["copilot"]["version_status"] == "version not checked"
    assert all(row["compatibility"] == "compatibility not declared" for row in found.values())
    text = json.dumps(report)
    assert "SYNTHETIC_SECRET" not in text and "person@example.invalid" not in text
    assert "ready" not in text and "enabled" not in text
    called = [(Path(argv[0]).name, *argv[1:]) for argv, _ in probes[1]]
    assert set(called) == {("claude", "--version"), ("codex", "--version"), ("copilot", "--version"),
                           ("claude", "auth", "status"), ("codex", "login", "status"),
                           ("node", "--version"), ("pwsh", "--version")}
    for _, kwargs in probes[1]:
        assert kwargs["stdin_text"] is None and kwargs["timeout_seconds"] == 8
        assert kwargs["output_cap_bytes"] == 16384


@pytest.mark.parametrize("app,reply,state", [
    ("claude", outcome('{"loggedIn": false}', code=1), "signed_out"),
    ("claude", outcome('{"loggedIn": true}', code=1), "unknown"),
    ("claude", outcome("[" * 15000), "unknown"),
    ("claude", outcome('{"loggedIn": false}'), "unknown"),
    ("claude", outcome('{"loggedIn": "true"}'), "unknown"),
    ("claude", outcome('[]'), "unknown"),
    ("claude", outcome('not json'), "unknown"),
    ("claude", outcome('{"loggedIn": true}', stdout_truncated=True), "unknown"),
    ("codex", outcome("Not logged in", code=17), "signed_out"),
    ("codex", outcome("Logged in using ChatGPT", code=17), "signed_in"),
    ("codex", outcome("Logged in using ChatGPT\nNot logged in"), "unknown"),
    ("codex", outcome("unknown format SYNTHETIC_SECRET"), "unknown"),
    ("codex", outcome("Logged in using ChatGPT", timed_out=True), "unknown"),
])
def test_session_interpretation(probes, app, reply, state):
    probes[2][(app, *detection.COMMANDS[app][1])] = reply
    assert apps(measure(probes))[app]["session"]["state"] == state


@pytest.mark.parametrize("reply,reason", [
    (outcome("bad SYNTHETIC_SECRET"), "uninterpretable"),
    (outcome("1.2.3 4.5.6"), "uninterpretable"),
    (outcome("1.2.3", code=1), "probe_failed"),
    (outcome("1.2.3", timed_out=True), "timed_out"),
    (outcome("1.2.3", stderr_truncated=True), "probe_failed"),
    (OSError("SYNTHETIC_SECRET"), "probe_failed"),
])
def test_version_failures_discard_output(probes, reply, reason):
    probes[2][("codex", "--version")] = reply
    row = apps(measure(probes))["codex"]
    assert row["detection"] == "detected" and row["executable_found"] is True
    assert row["version"] is None and row["version_result"] == reason and row["next_step"]
    assert "SYNTHETIC_SECRET" not in json.dumps(row)


def test_timed_out_version_skips_session(probes):
    probes[2][("claude", "--version")] = outcome("", timed_out=True)
    row = apps(measure(probes))["claude"]
    assert row["session"]["state"] == "unknown"
    assert ("claude", "auth", "status") not in [(Path(argv[0]).name, *argv[1:]) for argv, _ in probes[1]]


def test_version_punctuation_and_bounded_suffix(probes):
    probes[2][("copilot", "--version")] = outcome("GitHub Copilot CLI 1.0.2.")
    probes[2][("codex", "--version")] = outcome("2.1.0-sk-ant-oat01-" + "X" * 100)
    found = apps(measure(probes))
    assert found["copilot"]["version"] == "1.0.2"
    assert found["codex"]["version"] == "2.1.0"
    assert "sk-ant" not in json.dumps(found)


def test_long_version_suffix_is_not_reported(probes):
    probes[2][("codex", "--version")] = outcome("2.1.0-sk-ant-oat01-" + "X" * 100)
    row = apps(measure(probes))["codex"]
    assert row["version"] == "2.1.0"


def test_declared_path_requires_claude_name(probes, monkeypatch):
    resolver = process.resolve_executable
    path = str(probes[0].parent / "bin" / "other.cmd")
    monkeypatch.setattr(process, "resolve_executable", lambda name, cwd: path if name == path else resolver(name, cwd))
    row = apps(measure(probes, claude_path=path))["claude"]
    assert row["detection"] == "invalid_declared_path"
    assert ("other.cmd", "--version") not in [(Path(argv[0]).name, *argv[1:]) for argv, _ in probes[1]]


def test_signed_out_describes_clean_measurement_environment(probes):
    probes[2][("claude", "auth", "status")] = outcome('{"loggedIn": false}', code=1)
    session = apps(measure(probes))["claude"]["session"]
    assert session["state"] == "signed_out"
    assert session["measured_with"] == "without CLAUDE*/ANTHROPIC* variables"


def test_package_detect_name_is_submodule():
    import multiagent.setup.detect as module
    assert module is detection


def test_setup_import_failure_is_local(monkeypatch):
    import sys
    with monkeypatch.context() as guard:
        guard.setitem(sys.modules, "multiagent.setup.cli", None)
        parser = cli.build_parser()
        assert parser.parse_args(["doctor"]).func is cli.cmd_doctor
        with pytest.raises(SystemExit, match="0"):
            parser.parse_args(["--version"])
        with pytest.raises(RuntimeError, match="setup"):
            parser.parse_args(["setup"]).func(None)


def test_contexts_are_separate_not_invented(probes):
    console = measure(probes)
    probes[2][("codex", "--version")] = outcome("2.0.0")
    packaged = measure(probes, context="packaged_process")
    assert console["reference_context"] == packaged["reference_context"] == "user_console"
    assert console["contexts"]["packaged_process"]["state"] == "not_measured"
    assert packaged["contexts"]["user_console"]["state"] == "not_measured"
    assert apps(console)["codex"]["version"] == "1.2.3"
    assert apps(packaged, "packaged_process")["codex"]["version"] == "2.0.0"
    assert apps(console)["codex"]["context"] == "user_console"
    assert apps(packaged, "packaged_process")["codex"]["context"] == "packaged_process"


def test_packaged_app_location_requires_resolved_path(probes, monkeypatch):
    local_app_data = probes[0].parent / "local"
    package_bin = local_app_data / "Packages" / "SyntheticPackage" / "bin"
    package_bin.mkdir(parents=True)
    binary = package_bin / "codex.exe"
    binary.write_text("synthetic executable", encoding="utf-8")
    monkeypatch.setenv("LOCALAPPDATA", str(local_app_data))
    monkeypatch.setattr(process, "resolve_executable", lambda name, cwd: str(binary))

    row = apps(measure(probes, context="packaged_process"), "packaged_process")["codex"]
    assert row["executable_found"] is True and row["windows_package_path"] is True
    assert row["version_result"] == "observed" and row["version_observed_at"]

    monkeypatch.setattr(process, "resolve_executable", lambda name, cwd: str(probes[0].parent / "bin" / name))
    row = apps(measure(probes, context="packaged_process"), "packaged_process")["codex"]
    assert row["windows_package_path"] is False


def test_antigravity_is_optional_detection_only(probes):
    report = measure(probes, include_antigravity=True)
    row = apps(report)["agy"]
    assert row["informational_only"] is True and "FAQ" in row["warning"]
    assert row["session"]["state"] == "unknown"
    assert [(Path(argv[0]).name, *argv[1:]) for argv, _ in probes[1] if Path(argv[0]).name == "agy"] == [("agy", "--version")]


def test_missing_and_invalid_paths_are_not_installation_verdicts(monkeypatch, tmp_path):
    # Real resolver, isolated empty PATH: no CLI lookup can escape to the host.
    monkeypatch.setenv("PATH", "")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(process, "run", lambda *a, **kw: pytest.fail("unexpected execution"))
    row = apps(detection.detect(cwd=tmp_path, system="Windows"))["claude"]
    assert row["detection"] == "not_detected" and "app-managed" in row["next_step"]
    for declared in ("relative/claude.exe", str(tmp_path / "missing.exe")):
        row = apps(detection.detect(cwd=tmp_path, system="Windows", claude_path=declared))["claude"]
        assert row["detection"] == "invalid_declared_path"


def test_real_resolver_rejects_workdir_binary(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    binary = tmp_path / ("claude.cmd" if os.name == "nt" else "claude")
    binary.write_text("@echo off\necho 1.2.3\n" if os.name == "nt" else "#!/bin/sh\necho 1.2.3\n")
    binary.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(process, "run", lambda *a, **kw: pytest.fail("unsafe execution"))
    report = detection.detect(cwd=tmp_path, system="Windows", claude_path=str(binary))
    assert apps(report)["claude"]["detection"] == "invalid_declared_path"


def test_fake_binary_on_path_and_declared_app_copy(monkeypatch, tmp_path):
    cwd = tmp_path / "work"
    cwd.mkdir()
    binaries = tmp_path / "bin"
    binaries.mkdir()
    binary = binaries / ("claude.cmd" if os.name == "nt" else "claude")
    binary.write_text('@echo off\nif "%1"=="--version" (echo 1.2.3) else (echo {"loggedIn":true})\n' if os.name == "nt"
                      else '#!/bin/sh\nif [ "$1" = "--version" ]; then echo 1.2.3; else echo \'{"loggedIn":true}\'; fi\n')
    binary.chmod(0o755)
    monkeypatch.chdir(cwd)
    monkeypatch.setenv("PATH", str(binaries))
    row = apps(detection.detect(cwd=cwd, system="Windows"))["claude"]
    assert row["version"] == "1.2.3" and row["session"]["state"] == "signed_in"
    monkeypatch.setenv("PATH", "")
    row = apps(detection.detect(cwd=cwd, system="Windows", claude_path=str(binary)))["claude"]
    assert row["origin"] == "declared_path" and row["version"] == "1.2.3"


def test_requirements_report_missing_and_minimums(probes):
    probes[2][("node", "--version")] = outcome("v21.0.0")
    probes[2][("pwsh", "--version")] = outcome("bad")
    rows = {row["name"]: row for row in measure(probes)["contexts"]["user_console"]["requirements"]}
    assert rows["node"]["state"] == "too_old" and rows["node"]["next_step"]
    assert rows["pwsh"]["state"] == "unknown" and rows["pwsh"]["next_step"]
    assert rows["npm"]["state"] == "present"


@pytest.mark.parametrize("system", ["Darwin", "Linux"])
def test_non_windows_never_probes(probes, system):
    result = detection.detect(cwd=probes[0], system=system)
    assert result["contexts"]["user_console"]["message"] == "no verified source"
    assert probes[1] == []


def test_never_opens_credentials_or_stores(probes, monkeypatch):
    # Fail on all file reads and writes in INS, including alternative open APIs,
    # not only the six forbidden credential paths. Resolution/probes are fake.
    def forbidden(*args, **kwargs):
        pytest.fail("INS must not open any file or credential store")

    with monkeypatch.context() as guard:
        guard.setattr(builtins, "open", forbidden)
        guard.setattr(io, "open", forbidden)
        guard.setattr(os, "open", forbidden)
        report = measure(probes, include_antigravity=True)
    assert apps(report)["claude"]["session"]["state"] == "signed_in"


def test_cli_wiring_only_setup(monkeypatch, capsys, probes):
    module = importlib.import_module("multiagent.setup.cli")
    monkeypatch.setenv("LOCAL_DIR", str(probes[0] / "local"))
    monkeypatch.setattr(module, "detect", lambda **kwargs: detection.detect(cwd=probes[0], system="Windows", **kwargs))
    args = cli.build_parser().parse_args(["setup", "--context", "packaged_process", "--include-antigravity"])
    original_open = io.open
    def write_only(path, mode="r", *a, **kw):
        assert mode == "x", "setup must not read any local file, including .env or credentials"
        return original_open(path, mode, *a, **kw)

    with monkeypatch.context() as guard:
        guard.setattr(io, "open", write_only)
        args.func(args)
    captured = capsys.readouterr()
    result = json.loads(captured.out)
    assert apps(result, "packaged_process")["agy"]["informational_only"] is True
    plans = [json.loads(line)["before_action"] for line in captured.err.splitlines()]
    files = list((probes[0] / "local" / "setup-evidence").glob("*.jsonl"))
    assert len(files) == 1
    events = [json.loads(line) for line in files[0].read_text(encoding="utf-8").splitlines()]
    assert len(plans) == len(events) == 18
    assert all(event["context"] == "packaged_process" and event["source_date"] == detection.CONTRACT_DATE
               and event["human_acceptance"] == "not_required_read_only" for event in events)
    assert "SYNTHETIC_SECRET" not in files[0].read_text(encoding="utf-8")
    assert "person@example.invalid" not in files[0].read_text(encoding="utf-8")
    assert cli.build_parser().parse_args(["doctor"]).func is cli.cmd_doctor


def test_pre_notice_precedes_every_probe_and_evidence_is_sanitized(probes, monkeypatch):
    timeline = []
    run = process.run

    def execute(argv, **kwargs):
        assert timeline[-1][0] == "before"
        plan = timeline[-1][1]
        assert plan["command"] == [Path(argv[0]).name, *argv[1:]]
        timeline.append(("probe", argv))
        return run(argv, **kwargs)

    monkeypatch.setattr(process, "run", execute)
    measure(probes, before_step=lambda p: timeline.append(("before", p)),
            after_step=lambda e: timeline.append(("after", e)))
    events = [value for kind, value in timeline if kind == "after"]
    assert {e["action"] for e in events} == {"detection", "version", "session", "requirement"}
    assert all(e["purpose"] and e["source"] == "INS-T01" and e["observed_at"] for e in events)
    assert "SYNTHETIC_SECRET" not in json.dumps(events)


@pytest.mark.parametrize("app,expected", [("claude", 1), ("node", 6)])
def test_evidence_failure_stops_further_probes(probes, app, expected):
    def fail(event):
        if event["app"] == app:
            raise OSError("synthetic evidence failure")

    with pytest.raises(OSError, match="synthetic evidence failure"):
        measure(probes, after_step=fail)
    assert len(probes[1]) == expected


def test_missing_app_and_requirement_record_next_steps(probes, monkeypatch):
    events = []
    def missing(*args):
        raise process.ProcessLaunchError("missing", "synthetic failure")

    monkeypatch.setattr(process, "resolve_executable", missing)
    measure(probes, after_step=events.append)
    assert len(events) == 7
    assert all(event["result"]["next_step"] for event in events)


def test_invalid_context_fails_before_probe(probes):
    with pytest.raises(ValueError, match="context"):
        measure(probes, context="invented")
    assert not probes[1]


# --------------------------------------------------------------------------- EXA-T16: bounded search for the five CLIs

def executable(folder: Path, name: str) -> Path:
    """A synthetic program file; it is never started (``process.run`` is replaced)."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text("synthetic executable\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def on_path_name(app: str) -> str:
    return app + (".exe" if os.name == "nt" else "")


@pytest.fixture
def places(monkeypatch, tmp_path, _isolated_known_places):
    """The synthetic Windows profile of ``_isolated_known_places`` with each known place named, all empty."""
    root = _isolated_known_places
    spots = SimpleNamespace(
        cwd=tmp_path / "work", declared=tmp_path / "chosen", path=tmp_path / "on-path",
        npm_global=root / "Roaming" / "npm", user_local_bin=root / "home" / ".local" / "bin",
        claude_data=root / "Local" / "Claude-Data", packages=root / "Local" / "Packages",
        desktop_package_npm=root / "Local" / "Packages" / "Claude_synthetic" / "LocalCache" / "Roaming" / "npm",
        runs=[])
    spots.cwd.mkdir()
    monkeypatch.chdir(spots.cwd)
    monkeypatch.setenv("PATH", "")

    def run(argv, **kwargs):
        spots.runs.append(list(argv))
        program = Path(argv[0])
        if argv[1:] == ["--version"]:
            # an app-managed copy answers with the version of its folder, so the test sees which copy ran
            return outcome(program.parent.parent.name if "Claude-Data" in program.parts else "1.2.3")
        return outcome('{"loggedIn": true}') if program.stem == "claude" else outcome("Logged in using ChatGPT")

    monkeypatch.setattr(process, "run", run)
    return spots


def five(spots, **kwargs):
    report = detection.detect(cwd=spots.cwd, system="Windows", include_antigravity=True, include_codex_acp=True,
                              include_requirements=False, **kwargs)
    return apps(report)


@pytest.mark.parametrize("origin", ["declared_path", "PATH", "npm_global", "user_local_bin", "desktop_package_npm"])
@pytest.mark.parametrize("app", FIVE)
def test_each_of_the_five_clis_is_found_in_each_known_place(places, monkeypatch, app, origin):
    configured = None
    if origin == "declared_path":
        configured = {app: str(executable(places.declared, app + ".exe"))}
    elif origin == "PATH":
        executable(places.path, on_path_name(app))
        monkeypatch.setenv("PATH", str(places.path))
    else:
        executable(getattr(places, origin), app + (".exe" if origin == "user_local_bin" else ".cmd"))

    row = five(places, configured_paths=configured)[app]

    assert row["detection"] == "detected" and row["executable_found"] is True
    assert row["origin"] == origin
    assert row["windows_package_path"] is (origin == "desktop_package_npm")
    launched = [[Path(argv[0]).stem, *argv[1:]] for argv in places.runs]
    if app == "codex-acp":
        # located only: its compatibility is the ACP initialize probe, never a command run by detection
        assert launched == [] and row["version_command"] is None
        assert row["version_status"] == "version not checked" and "ACP" in row["next_step"]
    else:
        assert [app, "--version"] in launched and row["version"] == "1.2.3"


def test_claude_app_managed_copy_prefers_the_newest_semantic_version(places):
    versions = places.claude_data / "claude_abc" / "claude-code"
    executable(versions / "2.1.9" / "aaa111", "claude.exe")        # v1: first by text order, older by version
    newest = executable(versions / "2.1.10" / "bbb222", "claude.exe")  # v2
    (versions / "2.1.12" / "ccc333").mkdir(parents=True)             # a newer folder without a copy is skipped
    executable(versions / "2.1.11-beta.1" / "ddd444" / "nested", "claude.exe")  # deeper than the fixed level
    executable(versions / "latest" / "eee555", "claude.exe")         # not a version: ignored
    executable(places.claude_data / "claude_def" / "claude-code" / "2.0.99" / "fff666", "claude.exe")
    executable(places.claude_data / "other_xyz" / "claude-code" / "9.9.9" / "ggg777", "claude.exe")  # not claude_<id>

    row = five(places)["claude"]

    assert row["detection"] == "detected" and row["origin"] == "claude_desktop"
    assert row["version"] == "2.1.10"
    found, origin = detection.locate("claude", places.cwd)
    assert origin == "claude_desktop" and os.path.normcase(found) == os.path.normcase(os.path.abspath(newest))
    # only Claude has an app-managed copy
    for app in ("codex", "copilot", "agy", "codex-acp"):
        executable(versions / "3.0.0" / "hhh888", app + ".exe")
    assert all(five(places)[app]["detection"] == "not_detected" for app in ("codex", "copilot", "agy", "codex-acp"))


def test_semantic_version_order_is_numeric_and_puts_releases_after_their_prereleases():
    names = ["2.1.9", "latest", "2.1.10", "2.1.10-beta.2", "2.1.10-beta.11", "v3.0.0", "10.0.0", "1.2", "2.1.10-rc"]
    keyed = sorted((name for name in names if acp_probe.semantic_version_key(name) is not None),
                   key=acp_probe.semantic_version_key, reverse=True)
    assert keyed == ["10.0.0", "v3.0.0", "2.1.10", "2.1.10-rc", "2.1.10-beta.11", "2.1.10-beta.2", "2.1.9"]


def test_known_places_follow_the_fixed_order(places, monkeypatch):
    package = executable(places.desktop_package_npm, "claude.cmd")
    managed = executable(places.claude_data / "claude_abc" / "claude-code" / "1.0.0" / "h1", "claude.exe")
    local_bin = executable(places.user_local_bin, "claude.exe")
    npm = executable(places.npm_global, "claude.cmd")
    on_path = executable(places.path, on_path_name("claude"))
    declared = executable(places.declared, "claude.exe")
    monkeypatch.setenv("PATH", str(places.path))

    found, origin = detection.locate("claude", places.cwd, str(declared))
    assert origin == "declared_path" and os.path.normcase(found) == os.path.normcase(os.path.abspath(declared))
    order =[("PATH", on_path), ("npm_global", npm), ("user_local_bin", local_bin),
             ("claude_desktop", managed), ("desktop_package_npm", package)]
    for origin, winner in order:
        found, where = detection.locate("claude", places.cwd)
        assert where == origin and os.path.normcase(found) == os.path.normcase(os.path.abspath(winner))
        winner.unlink()
    with pytest.raises(process.ProcessLaunchError):
        detection.locate("claude", places.cwd)
    assert five(places)["claude"]["searched"] == ["PATH", "npm_global", "user_local_bin", "claude_desktop",
                                                  "desktop_package_npm"]


def test_bounded_search_lists_only_fixed_folders_and_never_walks_the_disk(places, monkeypatch):
    local = places.claude_data.parent
    executable(local / "Programs" / "Claude", "claude.exe")                        # elsewhere in %LOCALAPPDATA%
    executable(places.user_local_bin.parent.parent / "Downloads", "codex.exe")    # elsewhere in the profile
    executable(places.claude_data / "claude_abc" / "claude-code" / "2.0.0" / "h1" / "deeper", "claude.exe")
    executable(places.claude_data / "claude_abc" / "nested" / "claude-code" / "3.0.0" / "h2", "claude.exe")
    executable(places.packages / "OtherVendor.App_x" / "LocalCache" / "Roaming" / "npm", "copilot.cmd")
    executable(places.desktop_package_npm / "node_modules" / "codex-acp" / "bin", "codex-acp.exe")
    executable(places.npm_global / "node_modules" / "agy", "agy.exe")
    executable(places.cwd, "claude.exe")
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
        found = five(places)

    assert {row["detection"] for row in found.values()} == {"not_detected"}
    allowed = {os.path.normcase(os.path.abspath(folder)) for folder in (
        places.claude_data, places.claude_data / "claude_abc" / "claude-code",
        places.claude_data / "claude_abc" / "claude-code" / "2.0.0", places.packages)}
    assert listed and set(listed) <= allowed
    assert not places.runs


def test_known_places_in_the_working_folder_or_the_framework_are_rejected(places, monkeypatch, tmp_path):
    monkeypatch.setenv("USERPROFILE", str(places.cwd))                 # ~/.local/bin inside the working folder
    executable(places.cwd / ".local" / "bin", "codex.exe")
    framework = tmp_path / "framework-checkout"
    monkeypatch.setattr(acp_probe, "_framework_root", lambda: framework)
    monkeypatch.setenv("APPDATA", str(framework / "Roaming"))           # npm global inside the framework
    executable(framework / "Roaming" / "npm", "copilot.cmd")
    executable(framework / "chosen", "agy.exe")

    found = five(places, configured_paths={"agy": str(framework / "chosen" / "agy.exe")})

    assert found["codex"]["detection"] == "not_detected"
    assert found["copilot"]["detection"] == "not_detected"
    assert found["agy"]["detection"] == "invalid_declared_path"
    assert not places.runs


def test_configured_paths_are_validated_before_any_probe(places):
    for bad in ({"invented": "C:\\tool.exe"}, {"codex": 7}):
        with pytest.raises(ValueError, match="configured_paths"):
            five(places, configured_paths=bad)
    with pytest.raises(ValueError, match="claude_path"):
        five(places, claude_path=str(places.declared / "claude.exe"),
             configured_paths={"claude": str(places.declared / "other" / "claude.exe")})
    wrong_name = executable(places.declared, "other.exe")
    row = five(places, configured_paths={"codex": str(wrong_name)})["codex"]
    assert row["detection"] == "invalid_declared_path" and row["origin"] == "declared_path"
    executable(places.npm_global, "codex.cmd")   # an invalid declared path never falls back to a known place
    assert five(places, configured_paths={"codex": "relative\\codex.exe"})["codex"]["detection"] == "invalid_declared_path"
    assert five(places, configured_paths={"codex": ""})["codex"]["origin"] == "npm_global"   # empty: not declared
    assert not places.runs or all(Path(argv[0]).stem == "codex" for argv in places.runs)


def test_a_declared_path_never_takes_another_suffix_from_pathext(places, monkeypatch):
    # On Windows ``shutil.which`` adds any PATHEXT suffix to a path declared without one: only the exact names count
    monkeypatch.setenv("PATHEXT", ".TXT;.EXE;.CMD;.BAT")
    executable(places.declared, "codex.txt")
    row = five(places, configured_paths={"codex": str(places.declared / "codex")})["codex"]
    assert row["detection"] == "invalid_declared_path" and not places.runs


def test_declared_paths_are_trimmed_and_blank_ones_are_not_declared(places):
    chosen = executable(places.declared, "codex.exe")
    rows = five(places, configured_paths={"codex": f"  {chosen}  "}, claude_path="   ")
    assert rows["codex"]["detection"] == "detected" and rows["codex"]["origin"] == "declared_path"
    assert rows["claude"]["detection"] == "not_detected" and rows["claude"]["origin"] is None


def test_a_failed_parallel_probe_names_no_place_it_did_not_find(places, monkeypatch):
    measure_app = detection._app

    def failing(app, cwd, declared_path, steps):
        if app in {"codex", "agy"}:
            raise RuntimeError("synthetic failure")
        return measure_app(app, cwd, declared_path, steps)

    monkeypatch.setattr(detection, "_app", failing)
    rows = five(places, parallel_apps=True, configured_paths={"agy": str(places.declared / "agy.exe")})
    assert rows["codex"]["detection"] == "probe_failed" and rows["codex"]["origin"] is None
    assert rows["codex"]["searched"] == detection.searched_places("codex")
    assert rows["agy"]["origin"] == "declared_path" and rows["agy"]["searched"] == ["declared_path"]


def test_codex_acp_and_agy_stay_opt_in(probes):
    assert set(apps(measure(probes))) == {"claude", "codex", "copilot"}
    with pytest.raises(ValueError, match="app"):
        measure(probes, app="codex-acp")
    row = apps(measure(probes, app="codex-acp", include_codex_acp=True))["codex-acp"]
    assert row["detection"] == "detected" and row["origin"] == "PATH"
    assert all(Path(argv[0]).name != "codex-acp" for argv, _ in probes[1])


def setup_args(*arguments):
    return cli.build_parser().parse_args(["setup", "detect", *arguments])


def test_setup_detect_reports_the_five_clis_readable_and_json(monkeypatch, capsys, probes):
    module = importlib.import_module("multiagent.setup.cli")
    monkeypatch.setenv("LOCAL_DIR", str(probes[0] / "local"))
    seen = []

    def measure_with(**kwargs):
        seen.append(kwargs)
        return detection.detect(cwd=probes[0], system="Windows", **kwargs)

    monkeypatch.setattr(module, "detect", measure_with)
    chosen = executable(probes[0].parent / "chosen", "codex-acp.exe")

    args = setup_args("--path", f"codex-acp={chosen}")
    args.func(args)
    readable = capsys.readouterr()
    for name in FIVE:
        assert re.search(rf"^\s+{re.escape(name)}\s+detected; found in ", readable.out, re.M), name
    assert re.search(r"^\s+codex-acp\s+detected; found in declared path", readable.out, re.M)
    assert re.search(r"^\s+claude\s+detected; found in PATH; version 1\.2\.3; session signed_in", readable.out, re.M)
    assert "SYNTHETIC_SECRET" not in readable.out and "person@example.invalid" not in readable.out
    assert seen[-1]["include_antigravity"] is True and seen[-1]["include_codex_acp"] is True
    assert seen[-1]["configured_paths"] == {"codex-acp": str(chosen)}
    evidence = probes[0] / "local" / "setup-evidence"
    earlier = set(evidence.glob("*.jsonl"))
    assert len(earlier) == 1

    args = setup_args("--json", "--context", "packaged_process")
    args.func(args)
    captured = capsys.readouterr()
    result = json.loads(captured.out)
    rows = apps(result, "packaged_process")
    assert tuple(rows) == FIVE
    assert {row["origin"] for row in rows.values()} == {"PATH"}
    assert rows["codex-acp"]["version_command"] is None
    plans = [json.loads(line)["before_action"] for line in captured.err.splitlines()]
    files = set(evidence.glob("*.jsonl")) - earlier
    assert len(files) == 1
    events = [json.loads(line) for line in files.pop().read_text(encoding="utf-8").splitlines()]
    assert len(plans) == len(events) == 19    # the legacy 18 steps plus the codex-acp location
    assert all(event["context"] == "packaged_process" for event in events)


def test_setup_detect_readable_output_names_the_places_searched(monkeypatch, capsys, places):
    module = importlib.import_module("multiagent.setup.cli")
    monkeypatch.setenv("LOCAL_DIR", str(places.cwd.parent / "local"))
    monkeypatch.setattr(module, "detect", lambda **kwargs: detection.detect(cwd=places.cwd, system="Windows", **kwargs))
    monkeypatch.setattr(detection, "_requirements", lambda cwd, steps: [])
    executable(places.claude_data / "claude_abc" / "claude-code" / "2.1.10" / "h1", "claude.exe")

    args = setup_args()
    args.func(args)
    out = capsys.readouterr().out

    assert re.search(r"^\s+claude\s+detected; found in the app-managed Claude Code copy; version 2\.1\.10", out, re.M)
    assert re.search(r"^\s+copilot\s+not detected; searched PATH, npm global, ~/\.local/bin, desktop app npm$", out, re.M)
    assert re.search(r"^\s+next step: .*declare its absolute path", out, re.M)


@pytest.mark.parametrize("bad", ["invented=C:\\tool.exe", "codex", "codex="])
def test_setup_detect_rejects_a_malformed_path_option(bad, capsys):
    with pytest.raises(SystemExit) as stopped:
        setup_args("--path", bad)
    assert stopped.value.code == 2
    assert "APP=ABSOLUTE_PATH" in capsys.readouterr().err


def test_legacy_setup_command_is_unchanged_by_the_detect_subcommand():
    args = cli.build_parser().parse_args(["setup", "--context", "packaged_process"])
    assert args.func.__name__ == "command" and args.setup_action is None


# === EXA-T20a: «--help» is read only with the person's yes, once per version, and only for an adapter that passes the effort ===

HELP_TEXT = ("Options:\n  --reasoning-effort <level>  Reasoning effort (possible values: none, minimal, low, medium, high, xhigh, max)\n"
             "  --notes  SYNTHETIC_HELP_MARK appears here only\n")


def help_calls(probes):
    return [(Path(argv[0]).name, *argv[1:]) for argv, _ in probes[1] if list(argv[1:]) == ["--help"]]


def test_without_the_yes_no_help_is_read(probes):
    probes[2][("copilot", "--help")] = outcome(HELP_TEXT)
    for kwargs in ({}, {"read_effort_help": False}, {"read_effort_help": False, "effort_help_recorded": {}}):
        found = apps(measure(probes, include_antigravity=True, **kwargs))
        assert all("help_result" not in row and "effort_levels" not in row for row in found.values())
    assert help_calls(probes) == []


def test_with_the_yes_the_help_of_a_new_version_is_read_once_and_only_its_levels_come_back(probes):
    probes[2][("copilot", "--help")] = outcome(HELP_TEXT)
    plans = []
    report = measure(probes, read_effort_help=True, effort_help_recorded={"copilot": ["1.0.0"]}, before_step=plans.append)
    found = apps(report)
    assert help_calls(probes) == [("codex", "--help"), ("copilot", "--help")]
    assert found["copilot"]["effort_levels"] == ["none", "minimal", "low", "medium", "high", "xhigh", "max"]
    assert found["copilot"]["help_result"] == "listed_in_help"
    assert found["codex"]["effort_levels"] == [] and found["codex"]["help_result"] in ("none_found", "help_unreadable")
    assert "SYNTHETIC_HELP_MARK" not in json.dumps(report)
    step = next(plan for plan in plans if plan["action"] == "effort_help" and plan["app"] == "copilot")
    assert step["command"] == ["copilot", "--help"] and step["human_acceptance"] == "accepted_app_help_read"
    help_kwargs = [kwargs for argv, kwargs in probes[1] if list(argv[1:]) == ["--help"]]
    assert all(kwargs["stdin_text"] is None and kwargs["timeout_seconds"] == 8 and
               kwargs["output_cap_bytes"] == detection.HELP_OUTPUT_CAP_BYTES for kwargs in help_kwargs)


def test_with_the_yes_and_the_same_version_recorded_the_help_is_not_read_again(probes):
    measure(probes, read_effort_help=True, effort_help_recorded={"copilot": ["1.2.3"], "codex": ["0.9.0", "1.2.3"]})
    assert help_calls(probes) == []


def test_without_a_version_the_help_is_not_read(probes):
    probes[2][("copilot", "--version")] = outcome("no version here")
    probes[2][("codex", "--version")] = outcome("1.2.3", timed_out=True)
    found = apps(measure(probes, read_effort_help=True))
    assert help_calls(probes) == []
    assert found["copilot"]["version"] is None and "help_result" not in found["copilot"]


def test_claude_and_agy_never_receive_help(probes):
    measure(probes, include_antigravity=True, read_effort_help=True, parallel_apps=True, effort_help_recorded={})
    called = help_calls(probes)
    assert ("claude", "--help") not in called and ("agy", "--help") not in called
    assert sorted(called) == [("codex", "--help"), ("copilot", "--help")]


@pytest.mark.parametrize("reply, result", [
    (outcome(HELP_TEXT, timed_out=True), "probe_failed"),
    (outcome(HELP_TEXT, stdout_truncated=True), "probe_failed"),
    (OSError("SYNTHETIC_SECRET"), "probe_failed"),
    (outcome(HELP_TEXT, code=2), "help_unreadable"),
])
def test_a_help_that_cannot_be_used_keeps_no_level(probes, reply, result):
    probes[2][("copilot", "--help")] = reply
    row = apps(measure(probes, read_effort_help=True))["copilot"]
    assert row["effort_levels"] == [] and row["help_result"] == result
    assert "SYNTHETIC" not in json.dumps(row)


# A real help can pass 16 KB: the help step has its own cap, and a help over that cap is still not used.

SYNTHETIC_EFFORT = ("      --reasoning-effort <level>\n"
                    "          Synthetic effort option; the model decides which apply "
                    "[possible values: none, minimal, low, medium, high, xhigh, max]\n")


def long_help(bytes_before_effort):
    lines, number = ["Usage: synthetic [options]\n", "\n", "Options:\n"], 0
    while len("".join(lines).encode("utf-8")) <= bytes_before_effort:
        lines.append(f"      --synthetic-option-{number:04d} <value>\n          Filler line {number:04d} of a long synthetic help\n")
        number += 1
    return "".join(lines) + SYNTHETIC_EFFORT + "      --synthetic-last <value>\n          The last option\n"


def serve_help_with_its_cap(monkeypatch, text):
    """Copilot's help as the process layer returns it: only the last ``output_cap_bytes`` and the truncation flag."""
    fake = process.run

    def run(argv, **kwargs):
        reply = fake(argv, **kwargs)
        if Path(argv[0]).name != "copilot" or list(argv[1:]) != ["--help"]:
            return reply
        data, cap = text.encode("utf-8"), kwargs["output_cap_bytes"]
        return outcome(data[-cap:].decode("utf-8", "replace"), stdout_truncated=len(data) > cap)

    monkeypatch.setattr(process, "run", run)


def test_a_help_longer_than_16_kb_is_read_when_it_fits_the_cap_of_the_help_step(probes, monkeypatch):
    from multiagent.executors import effort_levels

    text = long_help(17_000)
    data = text.encode("utf-8")
    assert data.index(b"--reasoning-effort") > 16384 and len(data) > 16384
    serve_help_with_its_cap(monkeypatch, text)
    row = apps(measure(probes, read_effort_help=True))["copilot"]
    assert row["effort_levels"] == ["none", "minimal", "low", "medium", "high", "xhigh", "max"]
    assert row["help_result"] == "listed_in_help"
    assert len(data) < detection.HELP_OUTPUT_CAP_BYTES == 65536 <= effort_levels.MAX_HELP_CHARS
    assert detection.OUTPUT_CAP_BYTES == 16384      # the other steps keep their cap


def test_a_help_over_the_cap_of_the_help_step_is_still_not_used(probes, monkeypatch):
    text = long_help(detection.HELP_OUTPUT_CAP_BYTES + 1000)
    assert len(text.encode("utf-8")) > detection.HELP_OUTPUT_CAP_BYTES
    serve_help_with_its_cap(monkeypatch, text)
    row = apps(measure(probes, read_effort_help=True))["copilot"]
    assert row["effort_levels"] == [] and row["help_result"] == "probe_failed"
