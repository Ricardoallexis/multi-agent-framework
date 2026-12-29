"""Live plan readers use synthetic protocol replies and never start installed apps."""
from __future__ import annotations

import json
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from session_fixtures import make_services, make_stores
from multiagent.sessions import live_quota
from multiagent.services import usage as usage_module


NOW = datetime(2026, 12, 26, 12, tzinfo=UTC)
CLAUDE_NOW = datetime(2026, 12, 29, 3, 49, 45, tzinfo=UTC)


def _claude_reply(*, session: str | None = "82% used · 3h 20m of 5h · resets Dec 28, 11:30pm (America/Mexico_City)",
                  weekly: str | None = "36% used · day 6 of 7 · resets Dec 30, 7am (America/Mexico_City)",
                  fable: str | None = "0% used · resets Dec 30, 7am (America/Mexico_City)",
                  local_command: str | None = "usage", num_turns: int = 0, is_error: bool = False):
    lines = ["You are currently using your subscription to power your Claude Code usage", ""]
    if session is not None:
        lines.append(f"Current session: {session}")
    if weekly is not None:
        lines.append(f"Current week (all models): {weekly}")
    if fable is not None:
        lines.append(f"Current week (Fable): {fable}")
    lines.extend([
        "",
        "What's contributing to your usage?",
        "  26%  Save workflows for big tasks · 50 agents ran, mostly in D:\\SECRET_PROJECT\\worktree",
        "  Top skills: /secret-skill 1%, /other 1%",
    ])
    payload = {
        "is_error": is_error,
        "duration_api_ms": 0,
        "num_turns": num_turns,
        "total_cost_usd": 0,
        "subtype": "success",
        "type": "result",
        "session_id": "SECRET-SESSION",
        "result": "\n".join(lines),
    }
    if local_command is not None:
        payload["local_command"] = local_command
    return json.dumps(payload)


def _codex_reply():
    return {"id": 2, "result": {"accountId": "SECRET", "rateLimits": {
        "planType": "plus", "primary": {"usedPercent": 12, "windowDurationMins": 300,
                                    "resetsAt": 1798363088},
        "secondary": {"usedPercent": 4, "windowDurationMins": 10080, "resetsAt": 1798949888},
        "credits": {"hasCredits": False, "unlimited": False, "balance": "0"}}}}


def test_codex_protocol_keeps_only_allowlisted_quota_fields():
    observed, note = live_quota.parse_codex_response(_codex_reply(), NOW)
    assert note is None
    assert observed.source == "codex_app_server" and observed.observed_at == NOW
    assert observed.plan == "plus" and [w.used_percent for w in observed.windows] == [12, 4]
    assert observed.credits == {"has_credits": False, "unlimited": False, "balance": "0"}
    assert "SECRET" not in repr(observed)
    bad = _codex_reply()
    bad["result"]["rateLimits"]["primary"]["usedPercent"] = float("inf")
    assert live_quota.parse_codex_response(bad, NOW)[0] is None


def test_copilot_framing_counts_utf8_bytes_and_skips_other_messages():
    quota = {"jsonrpc": "2.0", "id": 1, "result": {"login": "SECRET", "quotaSnapshots": {
        "premium_interactions": {"isUnlimitedEntitlement": False, "entitlementRequests": 1500,
                                 "usedRequests": 941, "remainingPercentage": 37.3,
                                 "resetDate": "2027-01-01T00:00:00.000Z", "hasQuota": True}}}}
    def frame(value):
        raw = json.dumps(value, ensure_ascii=False).encode("utf-8")
        return b"Content-Length: " + str(len(raw)).encode() + b"\r\n\r\n" + raw
    payload = frame({"jsonrpc": "2.0", "method": "notice", "params": {"text": "ñ"}}) + frame(quota)
    observed, note = live_quota.parse_copilot_output(payload, NOW)
    assert note is None and observed.entitlement == 1500 and observed.remaining == 559
    assert observed.percent_remaining == 37.3
    assert observed.resets_at == datetime(2027, 1, 1, tzinfo=UTC)
    assert "SECRET" not in repr(observed)
    assert live_quota.parse_copilot_output(payload[:30], NOW)[0] is None


def test_copilot_no_quota_entitlement_is_not_shown_as_a_number():
    body = {"jsonrpc": "2.0", "id": 1, "result": {"quotaSnapshots": {"premium_interactions": {
        "hasQuota": False, "entitlementRequests": 1500, "usedRequests": 941,
        "remainingPercentage": 37.3, "resetDate": "2027-01-01T00:00:00Z"}}}}
    raw = json.dumps(body).encode("utf-8")
    wire = b"Content-Length: " + str(len(raw)).encode() + b"\r\n\r\n" + raw
    assert live_quota.parse_copilot_output(wire, NOW)[0] is None


def test_codex_protocol_skips_malformed_notifications_and_closes_child(tmp_path, monkeypatch):
    from multiagent.executors import process
    class Handle:
        def __init__(self):
            self.written = []
            self.lines = iter(['not json', '{"method":"notice"}', '{"id":1,"result":{}}',
                               json.dumps(_codex_reply())])
            self.cancelled = False
        def write_line(self, line):
            self.written.append(json.loads(line))
        def read_line(self, timeout):
            return next(self.lines)
        def cancel(self):
            self.cancelled = True
        def wait(self, timeout):
            return None
    handle = Handle()
    calls = []
    monkeypatch.setattr(process, "start", lambda argv, **kwargs: (calls.append((argv, kwargs)) or handle))
    observed, note = live_quota.read_codex_live(str(tmp_path / "codex"), NOW)
    assert note is None and observed.source == "codex_app_server"
    assert [message.get("method") for message in handle.written] == ["initialize", "initialized", "account/rateLimits/read"]
    assert calls[0][1]["duplex"] is True and calls[0][1]["stdin_text"] is None
    assert calls[0][1]["timeout_seconds"] == live_quota.TIMEOUT_SECONDS
    assert not Path(calls[0][1]["cwd"]).exists() and handle.cancelled


def test_copilot_runner_uses_framed_one_shot_request_in_empty_folder(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from multiagent.executors import process
    body = {"jsonrpc": "2.0", "id": 1, "result": {"quotaSnapshots": {"premium_interactions": {
        "hasQuota": True, "isUnlimitedEntitlement": False, "entitlementRequests": 100,
        "usedRequests": 40, "remainingPercentage": 60,
        "resetDate": "2027-01-01T00:00:00Z"}}}}
    raw = json.dumps(body).encode("utf-8")
    wire = b"Content-Length: " + str(len(raw)).encode() + b"\r\n\r\n" + raw
    calls = []
    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        assert list(Path(kwargs["cwd"]).iterdir()) == []
        return SimpleNamespace(exit_code=0, timed_out=False, stdout_truncated=False, stdout_tail=wire.decode("utf-8"))
    monkeypatch.setattr(process, "run", run)
    observed, note = live_quota.read_copilot_live(str(tmp_path / "copilot"), NOW)
    assert note is None and observed.remaining == 60
    argv, kwargs = calls[0]
    assert argv[1:] == ["--headless", "--stdio", "--no-auto-update", "--log-level", "error"]
    assert kwargs["stdin_text"].startswith("Content-Length: ")
    assert json.loads(kwargs["stdin_text"].split("\r\n\r\n", 1)[1])["method"] == "account.getQuota"
    assert not Path(kwargs["cwd"]).exists()


def test_live_result_is_cached_and_shared_between_threads(tmp_path, monkeypatch):
    stores = make_stores(tmp_path)
    services = make_services(stores, mock_mode=False, gui_session_sources=["codex"])
    services.usage.clock = lambda: NOW
    monkeypatch.setattr(usage_module.shutil, "which", lambda name: str(tmp_path / "bin" / name))
    calls = []
    entered = threading.Event()
    release = threading.Event()
    def runner(exe, now):
        calls.append(exe)
        entered.set()
        assert release.wait(2)
        return live_quota.parse_codex_response(_codex_reply(), now)
    services.usage.codex_runner = runner
    results = []
    def read():
        results.append(next(row for row in services.usage.plans()["apps"] if row["app"] == "codex"))
    first = threading.Thread(target=read)
    second = threading.Thread(target=read)
    first.start()
    assert entered.wait(2)
    second.start()
    time.sleep(0.05)
    release.set()
    first.join(2)
    second.join(2)
    try:
        assert len(calls) == 1 and len(results) == 2
        assert all(row["source"]["kind"] == "codex_app_server" for row in results)
    finally:
        services.runs.close()


def test_live_failure_uses_rollout_and_is_cached(tmp_path, monkeypatch):
    from usage_fixtures import write_codex
    stores = make_stores(tmp_path)
    write_codex(stores.codex)
    services = make_services(stores, mock_mode=False, gui_session_sources=["codex"])
    services.usage.clock = lambda: NOW
    monkeypatch.setattr(usage_module.shutil, "which", lambda name: str(tmp_path / "bin" / name))
    calls = []
    services.usage.codex_runner = lambda exe, now: (calls.append(exe) or None, "source_unavailable: live quota failed")
    try:
        rows = [next(row for row in services.usage.plans()["apps"] if row["app"] == "codex") for _ in range(2)]
        assert len(calls) == 1
        assert all(row["source"]["kind"] == "codex_rollout" for row in rows)
        assert all("source_unavailable: live quota failed" in row["notes"] for row in rows)
    finally:
        services.runs.close()


def test_mock_mode_never_uses_live_runner(tmp_path):
    services = make_services(make_stores(tmp_path), mock_mode=True, gui_session_sources=["codex", "copilot"])
    services.usage.codex_runner = lambda *_: (_ for _ in ()).throw(AssertionError("codex started"))
    services.usage.copilot_runner = lambda *_: (_ for _ in ()).throw(AssertionError("copilot started"))
    try:
        services.usage.plans()
    finally:
        services.runs.close()


def test_copilot_live_quota_precedes_saved_cache(tmp_path, monkeypatch):
    stores = make_stores(tmp_path)
    cache = tmp_path / "copilot-cache.json"
    cache.write_text(json.dumps({"retrievedAt": "2026-12-26T10:00:00Z", "response": {
        "quota_reset_date_utc": "2027-01-01T00:00:00Z", "quota_snapshots": {"premium_interactions": {
            "entitlement": 100, "remaining": 10, "percent_remaining": 10}}}}), encoding="utf-8")
    services = make_services(stores, mock_mode=False, gui_session_sources=["copilot"],
                             usage_copilot_cache_file=cache)
    services.usage.clock = lambda: NOW
    monkeypatch.setattr(usage_module.shutil, "which", lambda name: str(tmp_path / "bin" / name))
    quota = live_quota.CopilotQuota(NOW, datetime(2027, 1, 1, tzinfo=UTC), 100, 60, 60, False, False, NOW)
    services.usage.copilot_runner = lambda exe, now: (quota, None)
    try:
        row = next(row for row in services.usage.plans()["apps"] if row["app"] == "copilot")
        assert row["source"] == {"kind": "copilot_account_quota", "observed_at": "2026-12-26T12:00:00Z"}
        assert row["windows"][0]["used_percent"] == 40
        assert row["credits"]["remaining"] == 60 and row["credits"]["cap_source"] == "copilot_account_quota"
    finally:
        services.runs.close()


def test_program_found_in_checkout_is_not_started(tmp_path, monkeypatch):
    services = make_services(make_stores(tmp_path), mock_mode=False, gui_session_sources=["codex"])
    monkeypatch.setattr(usage_module.shutil, "which", lambda name: str(Path.cwd() / "codex.cmd"))
    services.usage.codex_runner = lambda *_: (_ for _ in ()).throw(AssertionError("checkout executable started"))
    try:
        row = next(row for row in services.usage.plans()["apps"] if row["app"] == "codex")
        assert any("codex not found in PATH" in note for note in row["notes"])
    finally:
        services.runs.close()


def test_executable_lookup_failure_is_only_a_short_note(tmp_path, monkeypatch):
    services = make_services(make_stores(tmp_path), mock_mode=False, gui_session_sources=["codex"])
    def broken_lookup(_name):
        raise RuntimeError("PRIVATE_LOOKUP_DETAIL")
    monkeypatch.setattr(usage_module.shutil, "which", broken_lookup)
    try:
        row = next(row for row in services.usage.plans()["apps"] if row["app"] == "codex")
        assert row["status"] == "not_available"
        assert any(note.startswith("source_unavailable: codex") for note in row["notes"])
        assert "PRIVATE_LOOKUP_DETAIL" not in repr(row)
    finally:
        services.runs.close()


def test_a_test_never_starts_the_installed_apps_by_default(tmp_path, monkeypatch):
    from multiagent.executors import process
    monkeypatch.setattr(process, "start", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("a real app started")))
    services = make_services(make_stores(tmp_path), mock_mode=False, gui_session_sources=["codex", "copilot"])
    monkeypatch.setattr(usage_module.shutil, "which", lambda name: str(tmp_path / "bin" / name))
    try:
        rows = {row["app"]: row.get("notes") for row in services.usage.plans()["apps"]}
        assert "source_unavailable: not read in tests" in rows["codex"] and "source_unavailable: not read in tests" in rows["copilot"]
    finally:
        services.runs.close()


def _program(folder, body):
    """A real child process that answers like an installed CLI (a fake handle cannot show what the system does)."""
    script = folder / "fake.py"
    script.write_text(body, encoding="utf-8")
    if sys.platform == "win32":
        program = folder / "codex.cmd"
        program.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        program = folder / "codex"
        program.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        program.chmod(0o755)
    return str(program)


def test_a_real_child_that_stays_open_is_read_and_its_folder_removed(tmp_path, monkeypatch):
    # The app server stays up inside the temporary folder: on Windows the folder goes only after the program has ended.
    (tmp_path / "work").mkdir()
    monkeypatch.setattr(live_quota.tempfile, "tempdir", str(tmp_path / "work"))
    program = _program(tmp_path, "import json, sys\nfor line in sys.stdin:\n    message = json.loads(line)\n"
                       "    if message.get('id') == 1: print(json.dumps({'id': 1, 'result': {}}), flush=True)\n"
                       f"    if message.get('id') == 2: print({json.dumps(json.dumps(_codex_reply()))}, flush=True)\n")
    observed, note = live_quota.read_codex_live(program, NOW)
    assert note is None and [window.used_percent for window in observed.windows] == [12, 4]
    assert list((tmp_path / "work").iterdir()) == []


def test_the_two_live_readings_run_at_the_same_time(tmp_path, monkeypatch):
    services = make_services(make_stores(tmp_path), mock_mode=False, gui_session_sources=["codex", "copilot"],
                             usage_copilot_cache_file=tmp_path / "no-cache.json")
    services.usage.clock = lambda: NOW
    monkeypatch.setattr(usage_module.shutil, "which", lambda name: str(tmp_path / "bin" / name))
    both = threading.Barrier(2)
    quota = live_quota.CopilotQuota(NOW, datetime(2027, 1, 1, tzinfo=UTC), 100, 60, 60, False, False, NOW)

    def reading(answer):
        def run(_exe, _now):
            both.wait(5)          # breaks when the other one has not started
            return answer
        return run
    services.usage.codex_runner = reading(live_quota.parse_codex_response(_codex_reply(), NOW))
    services.usage.copilot_runner = reading((quota, None))
    try:
        kinds = {row["app"]: (row.get("source") or {}).get("kind") for row in services.usage.plans()["apps"]}
        assert (kinds["codex"], kinds["copilot"]) == ("codex_app_server", "copilot_account_quota")
    finally:
        services.runs.close()


def test_claude_parse_usage_reads_only_session_and_all_models_windows_without_private_text():
    observed, note = live_quota.parse_claude_usage(_claude_reply(), CLAUDE_NOW)
    assert note is None and observed is not None
    assert observed.app == "claude" and observed.source == "claude_usage_command"
    assert observed.observed_at == CLAUDE_NOW and observed.plan is None and observed.credits is None
    assert [(w.window, w.used_percent, w.window_minutes, w.resets_at, w.reset_source) for w in observed.windows] == [
        ("five_hour", 82.0, 300, datetime(2026, 12, 29, 5, 30, tzinfo=UTC), "app_epoch"),
        ("weekly", 36.0, 10080, datetime(2026, 12, 30, 13, 0, tzinfo=UTC), "app_epoch"),
    ]
    for private in ("What's contributing", "SECRET_PROJECT", "secret-skill", "Save workflows", "SECRET-SESSION", "Fable"):
        assert private not in repr(observed) and private not in repr(note)

    no_reset, note = live_quota.parse_claude_usage(
        _claude_reply(session="0% used", weekly=None, fable=None), CLAUDE_NOW,
    )
    assert note is None and no_reset is not None
    assert [(w.window, w.used_percent, w.resets_at, w.reset_source) for w in no_reset.windows] == [
        ("five_hour", 0.0, None, "none"),
    ]

    partial, note = live_quota.parse_claude_usage(
        _claude_reply(session="101% used · resets Dec 28, 11:30pm (America/Mexico_City)", fable="100% used"),
        CLAUDE_NOW,
    )
    assert note is None and partial is not None
    assert [w.window for w in partial.windows] == ["weekly"]

    for bad in (
        _claude_reply(session=None, weekly=None, fable="100% used"),
        _claude_reply(session="bad", weekly="200% used"),
        _claude_reply(is_error=True),
        json.dumps({"local_command": "usage", "num_turns": 0, "is_error": False, "result": 123}),
        "not json",
        "[1, 2]",
    ):
        assert live_quota.parse_claude_usage(bad, CLAUDE_NOW) == (None, "source_unavailable: claude live quota unreadable")


def test_claude_reset_without_a_time_or_a_known_zone_is_left_empty_instead_of_guessed():
    for unclear in ("40% used · resets soon", "40% used · resets Dec 28, 11:30pm (Nowhere/Unknown)"):
        observed, note = live_quota.parse_claude_usage(_claude_reply(session=unclear), CLAUDE_NOW)
        assert note is None and observed is not None
        five = next(w for w in observed.windows if w.window == "five_hour")
        assert (five.used_percent, five.resets_at, five.reset_source) == (40.0, None, "none"), unclear


def test_the_two_claude_calls_share_one_time_limit(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from multiagent.executors import process
    from multiagent.services import connections

    now = {"at": 50.0}
    limits_given = []

    def run(argv, **kwargs):
        limits_given.append(kwargs["timeout_seconds"])
        now["at"] += 7.0
        text = "2.1.346 (Claude Code)" if len(limits_given) == 1 else _claude_reply()
        return SimpleNamespace(exit_code=0, timed_out=False, stdout_truncated=False, stdout_tail=text)

    monkeypatch.setattr(process, "run", run)
    monkeypatch.setattr(live_quota.time, "monotonic", lambda: now["at"])
    assert live_quota.read_claude_live(str(tmp_path / "claude"), CLAUDE_NOW)[0] is not None
    assert limits_given == [live_quota.TIMEOUT_SECONDS, live_quota.CLAUDE_TOTAL_SECONDS - 7.0]
    assert live_quota.CLAUDE_TOTAL_SECONDS < connections.APP_TIME_LIMIT_SECONDS


def test_claude_live_runner_checks_version_and_exact_argv_in_empty_folder(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from multiagent.executors import process

    calls = []
    replies = iter([
        SimpleNamespace(exit_code=0, timed_out=False, stdout_truncated=False, stdout_tail="2.1.346 (Claude Code)\n"),
        SimpleNamespace(exit_code=0, timed_out=False, stdout_truncated=False, stdout_tail=_claude_reply()),
    ])

    def run(argv, **kwargs):
        calls.append((list(argv), dict(kwargs)))
        assert list(Path(kwargs["cwd"]).iterdir()) == []
        return next(replies)

    monkeypatch.setattr(process, "run", run)
    exe = str(tmp_path / "claude")
    observed, note = live_quota.read_claude_live(exe, CLAUDE_NOW)
    assert note is None and observed is not None
    assert [w.used_percent for w in observed.windows] == [82.0, 36.0]
    assert len(calls) == 2
    assert calls[0][0] == [exe, "--version"]
    assert calls[0][1]["stdin_text"] is None
    assert calls[0][1]["timeout_seconds"] == live_quota.TIMEOUT_SECONDS
    assert calls[0][1]["output_cap_bytes"] == live_quota.MAX_OUTPUT_BYTES
    assert calls[1][0] == [
        exe, "-p", "/usage", "--output-format", "json", "--no-session-persistence",
        "--strict-mcp-config", "--setting-sources", "",
    ]
    assert calls[1][1]["stdin_text"] == ""
    assert 0 < calls[1][1]["timeout_seconds"] <= live_quota.TIMEOUT_SECONDS
    assert calls[1][1]["output_cap_bytes"] == live_quota.MAX_OUTPUT_BYTES
    assert not Path(calls[0][1]["cwd"]).exists() and not Path(calls[1][1]["cwd"]).exists()

    for bad_outcome in (
        SimpleNamespace(exit_code=1, timed_out=False, stdout_truncated=False, stdout_tail="error"),
        SimpleNamespace(exit_code=0, timed_out=True, stdout_truncated=False, stdout_tail=""),
        SimpleNamespace(exit_code=0, timed_out=False, stdout_truncated=True, stdout_tail=_claude_reply()),
    ):
        seq = iter([
            SimpleNamespace(exit_code=0, timed_out=False, stdout_truncated=False, stdout_tail="2.1.346 (Claude Code)"),
            bad_outcome,
        ])
        monkeypatch.setattr(process, "run", lambda argv, **kw: next(seq))
        assert live_quota.read_claude_live(exe, CLAUDE_NOW) == (None, "source_unavailable: claude live quota failed")


def test_claude_old_unreadable_version_and_model_reply_never_show_percent_and_model_never_repeats(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from multiagent.executors import process
    from multiagent.executors.claude import ClaudeAdapter
    from multiagent.executors.registry import ExecutorRegistry
    from multiagent.services import ExecutorServices

    exe = str(tmp_path / "claude")
    for version_reply in (
        SimpleNamespace(exit_code=0, timed_out=False, stdout_truncated=False, stdout_tail="2.1.345 (Claude Code)"),
        SimpleNamespace(exit_code=0, timed_out=False, stdout_truncated=False, stdout_tail="Claude Code"),
        SimpleNamespace(exit_code=0, timed_out=False, stdout_truncated=False, stdout_tail=""),
        SimpleNamespace(exit_code=1, timed_out=False, stdout_truncated=False, stdout_tail=""),
    ):
        seen = []
        monkeypatch.setattr(process, "run", lambda argv, **kw: (seen.append(list(argv)) or version_reply))
        observed, note = live_quota.read_claude_live(exe, CLAUDE_NOW)
        assert (observed, note) == (None, "source_unavailable: claude live quota needs a newer version")
        assert seen == [[exe, "--version"]]

    for model_json in (
        _claude_reply(local_command=None, num_turns=1),
        _claude_reply(local_command=None, num_turns=0),
        _claude_reply(local_command="usage", num_turns=1),
    ):
        assert live_quota.parse_claude_usage(model_json, CLAUDE_NOW) == (
            None, "source_unavailable: claude live quota answered by a model",
        )

    # End-to-end Seguro 1 + Seguro 2 with UsageServices and Connections.
    mono = {"now": 100.0}
    monkeypatch.setattr(usage_module.time, "monotonic", lambda: mono["now"])
    monkeypatch.setattr(usage_module.shutil, "which", lambda name: exe if name == "claude" else None)

    stores = make_stores(tmp_path)
    services = make_services(stores, mock_mode=False, gui_session_sources=["claude"])
    services.usage.clock = lambda: CLAUDE_NOW
    services.connections.clock = lambda: CLAUDE_NOW
    services.connections.detector = lambda **kw: {"contexts": {"packaged_process": {"apps": [
        {"app": "claude", "detection": "detected", "version": "2.1.345", "session": {"state": "signed_in"}}
    ]}}}
    evidence = {"status": "supported", "source": "test fixture", "provenance": "test",
                "scope": "claude_cli", "observed_at": "2026-12-29", "values": ["claude-model"]}
    config = {"version": 1, "executors": {"claude_cli": {
        "surface": "claude_cli", "adapter_id": "claude_cli", "enabled": True, "model_support": evidence}}}
    services.executors = ExecutorServices(services, registry=ExecutorRegistry(config, [ClaudeAdapter()]))
    services.usage.claude_runner = live_quota.read_claude_live

    process_calls = []
    outcomes = iter([
        SimpleNamespace(exit_code=0, timed_out=False, stdout_truncated=False, stdout_tail="2.1.345 (Claude Code)"),
        SimpleNamespace(exit_code=0, timed_out=False, stdout_truncated=False, stdout_tail="2.1.346 (Claude Code)"),
        SimpleNamespace(exit_code=0, timed_out=False, stdout_truncated=False,
                        stdout_tail=_claude_reply(local_command=None, num_turns=1)),
    ])
    monkeypatch.setattr(process, "run", lambda argv, **kw: (process_calls.append(list(argv)) or next(outcomes)))
    try:
        old_entry = next(app for app in services.usage.plans()["apps"] if app["app"] == "claude")
        assert old_entry["status"] == "not_available"
        assert "source_unavailable: claude live quota needs a newer version" in old_entry["notes"]
        assert len(process_calls) == 1

        # Old version failure can be forgotten on explicit retry; model answer cannot.
        assert services.usage.forget_failed_plan("claude") is True
        model_entry = next(app for app in services.usage.plans()["apps"] if app["app"] == "claude")
        assert model_entry["status"] == "not_available"
        assert "source_unavailable: claude live quota answered by a model" in model_entry["notes"]
        assert len(process_calls) == 3

        assert services.usage.forget_failed_plan("claude") is False
        assert services.usage.forget_failed_plan("claude_cli") is False
        retried = services.connections.check("claude_cli", retry=True)
        assert retried["quota"]["status"] == "not_available" and retried["quota"]["windows"] == []
        assert len(process_calls) == 3

        mono["now"] = 2000.0
        still_locked = next(app for app in services.usage.plans()["apps"] if app["app"] == "claude")
        assert "source_unavailable: claude live quota answered by a model" in still_locked["notes"]
        assert len(process_calls) == 3
    finally:
        services.runs.close()


def test_claude_plans_and_connections_show_measured_quota_and_pause_only_on_session_or_all_models(tmp_path, monkeypatch):
    from multiagent.executors.claude import ClaudeAdapter
    from multiagent.executors.registry import ExecutorRegistry
    from multiagent.services import ExecutorServices

    stores = make_stores(tmp_path)
    services = make_services(stores, mock_mode=False, gui_session_sources=["claude"])
    services.usage.clock = lambda: CLAUDE_NOW
    services.connections.clock = lambda: CLAUDE_NOW
    services.connections.detector = lambda **kw: {"contexts": {"packaged_process": {"apps": [
        {"app": "claude", "detection": "detected", "version": "2.1.346", "session": {"state": "signed_in"}}
    ]}}}
    evidence = {"status": "supported", "source": "test fixture", "provenance": "test",
                "scope": "claude_cli", "observed_at": "2026-12-29", "values": ["claude-model"]}
    config = {"version": 1, "executors": {"claude_cli": {
        "surface": "claude_cli", "adapter_id": "claude_cli", "enabled": True, "model_support": evidence}}}
    services.executors = ExecutorServices(services, registry=ExecutorRegistry(config, [ClaudeAdapter()]))
    monkeypatch.setattr(usage_module.shutil, "which", lambda name: str(tmp_path / "bin" / name))

    current_reply = {"raw": _claude_reply()}
    services.usage.claude_runner = lambda _exe, now: live_quota.parse_claude_usage(current_reply["raw"], now)
    try:
        plans = services.usage.plans()
        claude = next(app for app in plans["apps"] if app["app"] == "claude")
        assert claude["status"] == "ok"
        assert claude["source"] == {"kind": "claude_usage_command", "observed_at": "2026-12-29T03:49:45Z"}
        assert "statusline_not_configured" not in claude["notes"]
        by_window = {w["window"]: w for w in claude["windows"]}
        assert set(by_window) == {"five_hour", "weekly"}
        assert (by_window["five_hour"]["used_percent"], by_window["five_hour"]["resets_at"]) == (
            82.0, "2026-12-29T05:30:00Z",
        )
        assert (by_window["weekly"]["used_percent"], by_window["weekly"]["resets_at"]) == (
            36.0, "2026-12-30T13:00:00Z",
        )
        serialized = json.dumps(claude)
        for private in ("What's contributing", "SECRET_PROJECT", "secret-skill", "Save workflows", "Fable"):
            assert private not in serialized

        row = services.connections.check("claude_cli")
        assert (row["reason"], row["available"]) == (None, True)
        assert row["quota"] == {
            "status": "ok",
            "observed_at": "2026-12-29T03:49:45Z",
            "windows": [
                {"window": "five_hour", "group": None, "used_percent": 82.0, "resets_at": "2026-12-29T05:30:00Z"},
                {"window": "weekly", "group": None, "used_percent": 36.0, "resets_at": "2026-12-30T13:00:00Z"},
            ],
        }

        services.usage._claude_live_cache = None
        current_reply["raw"] = _claude_reply(session="100% used · resets Dec 28, 11:30pm (America/Mexico_City)")
        paused = services.connections.check("claude_cli")
        assert (paused["reason"], paused["available"]) == ("quota_paused", False)
        assert paused["limit"]["code"] == "limit_reached"

        services.usage._claude_live_cache = None
        current_reply["raw"] = _claude_reply(
            session="10% used · resets Dec 28, 11:30pm (America/Mexico_City)",
            weekly="20% used · resets Dec 30, 7am (America/Mexico_City)",
            fable="100% used · resets Dec 30, 7am (America/Mexico_City)",
        )
        fable_only = services.connections.check("claude_cli")
        assert (fable_only["reason"], fable_only["available"]) == (None, True)
        assert [w["used_percent"] for w in fable_only["quota"]["windows"]] == [10.0, 20.0]
    finally:
        services.runs.close()


def test_claude_mock_and_live_failure_fallback_to_statusline_and_hits(tmp_path, monkeypatch):
    from multiagent.executors import process
    from usage_fixtures import NOW as FIXTURE_NOW, statusline_snapshot, write_claude

    mock_services = make_services(make_stores(tmp_path / "mock"), mock_mode=True, gui_session_sources=["claude"])
    mock_services.usage.claude_runner = lambda *_: (_ for _ in ()).throw(AssertionError("claude started"))
    monkeypatch.setattr(process, "run", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("process started")))
    try:
        mock_claude = next(app for app in mock_services.usage.plans()["apps"] if app["app"] == "claude")
        assert "statusline_not_configured" in mock_claude["notes"]
    finally:
        mock_services.runs.close()

    stores = make_stores(tmp_path / "live")
    write_claude(stores.claude)
    snapshot = statusline_snapshot(tmp_path / "statusline.json")
    services = make_services(stores, mock_mode=False, gui_session_sources=["claude", "codex"],
                             usage_claude_statusline_file=snapshot)
    mono = {"now": 100.0}
    services.usage.clock = lambda: FIXTURE_NOW
    monkeypatch.setattr(usage_module.time, "monotonic", lambda: mono["now"])
    monkeypatch.setattr(usage_module.shutil, "which", lambda name: str(tmp_path / "bin" / name))

    claude_calls = []
    codex_calls = []
    claude_mode = {"fail": True}

    def claude_runner(exe, now):
        claude_calls.append(exe)
        if claude_mode["fail"]:
            return None, "source_unavailable: claude live quota failed"
        return live_quota.parse_claude_usage(
            _claude_reply(
                session="55% used · resets Oct 11, 3pm (UTC)",
                weekly="20% used · resets Oct 17, 12am (UTC)",
            ),
            now,
        )

    services.usage.claude_runner = claude_runner
    services.usage.codex_runner = lambda exe, now: (
        codex_calls.append(exe) or live_quota.parse_codex_response(_codex_reply(), now)
    )
    try:
        fallback = next(app for app in services.usage.plans()["apps"] if app["app"] == "claude")
        assert fallback["status"] == "ok" and fallback["source"]["kind"] == "claude_statusline"
        assert fallback["notes"][0] == "source_unavailable: claude live quota failed"
        assert "statusline_not_configured" not in fallback["notes"]
        assert len(claude_calls) == 1 and len(codex_calls) == 1

        claude_mode["fail"] = False
        assert services.usage.forget_failed_plan("claude_cli") is True
        recovered = next(app for app in services.usage.plans()["apps"] if app["app"] == "claude")
        assert recovered["status"] == "ok" and recovered["source"]["kind"] == "claude_usage_command"
        assert "statusline_not_configured" not in recovered["notes"]
        five = next(w for w in recovered["windows"] if w["window"] == "five_hour")
        assert five["used_percent"] == 55.0 and five["last_hit_at"] == "2026-10-11T11:00:00Z"
        assert len(claude_calls) == 2

        # Good Claude reading cannot be forgotten and lasts CLAUDE_CACHE_SECONDS (180 s), unlike Codex (60 s).
        assert services.usage.forget_failed_plan("claude") is False
        mono["now"] = 220.0  # +120s: Codex expires (> 60s), Claude stays cached (< 180s)
        services.usage.plans()
        assert len(claude_calls) == 2 and len(codex_calls) == 2

        mono["now"] = 281.0  # +181s: Claude expires (> 180s)
        services.usage.plans()
        assert len(claude_calls) == 3
    finally:
        services.runs.close()


def test_the_limit_of_one_claude_model_does_not_pause_the_app_when_its_own_reading_says_it_has_room(tmp_path, monkeypatch):
    from usage_fixtures import NOW as FIXTURE_NOW, epoch, write_claude, write_jsonl

    stores = make_stores(tmp_path)
    write_claude(stores.claude)
    write_jsonl(stores.claude / "projects" / "proj" / "11111111-2222-4333-8444-555555555555.jsonl", [
        {"type": "assistant", "timestamp": "2026-10-11T11:30:00Z", "isApiErrorMessage": True, "error": "rate_limit",
         "apiErrorStatus": 429, "message": {"id": "synthetic-2", "model": "<synthetic>", "usage": {"input_tokens": 0, "output_tokens": 0},
                                            "content": [{"type": "text", "text": "You've hit your weekly limit"}]},
         "quotaLimits": {"status": "rejected", "resetsAt": epoch("2026-10-15T00:00:00Z"), "rateLimitType": "seven_day_opus",
                         "overageStatus": "rejected", "isUsingOverage": False}},
    ], mtime="2026-10-11T11:30:01Z")
    services = make_services(stores, mock_mode=False, gui_session_sources=["claude"])
    services.usage.clock = lambda: FIXTURE_NOW
    monkeypatch.setattr(usage_module.shutil, "which", lambda name: str(tmp_path / "bin" / name))
    answer = {"live": False}
    services.usage.claude_runner = lambda _exe, now: live_quota.parse_claude_usage(
        _claude_reply(session="10% used · resets Oct 11, 3pm (UTC)", weekly="20% used · resets Oct 17, 12am (UTC)"), now,
    ) if answer["live"] else (None, "source_unavailable: claude live quota failed")
    windows = lambda: [w["window"] for w in next(app for app in services.usage.plans()["apps"] if app["app"] == "claude")["windows"]]  # noqa: E731
    try:
        assert "model_weekly" in windows()                    # without the reading, the refusal is all there is
        answer["live"] = True
        services.usage._claude_live_cache = None
        assert windows() == ["five_hour", "weekly"]
    finally:
        services.runs.close()


def test_all_three_live_readings_run_at_the_same_time_and_default_tests_skip_claude(tmp_path, monkeypatch):
    from multiagent.executors import process

    monkeypatch.setattr(process, "run", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("real CLI started")))
    monkeypatch.setattr(process, "start", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("real CLI started")))
    default_services = make_services(make_stores(tmp_path / "default"), mock_mode=False,
                                     gui_session_sources=["claude", "codex", "copilot"])
    monkeypatch.setattr(usage_module.shutil, "which", lambda name: str(tmp_path / "bin" / name))
    try:
        rows = {row["app"]: row.get("notes") for row in default_services.usage.plans()["apps"]}
        assert "source_unavailable: not read in tests" in rows["claude"]
    finally:
        default_services.runs.close()

    services = make_services(make_stores(tmp_path / "parallel"), mock_mode=False,
                             gui_session_sources=["claude", "codex", "copilot"],
                             usage_copilot_cache_file=tmp_path / "no-cache.json")
    services.usage.clock = lambda: CLAUDE_NOW
    all_three = threading.Barrier(3)
    quota = live_quota.CopilotQuota(CLAUDE_NOW, datetime(2027, 1, 1, tzinfo=UTC), 100, 60, 60, False, False, CLAUDE_NOW)

    def reading(answer):
        def run(_exe, _now):
            all_three.wait(5)
            return answer
        return run

    services.usage.claude_runner = reading(live_quota.parse_claude_usage(_claude_reply(), CLAUDE_NOW))
    services.usage.codex_runner = reading(live_quota.parse_codex_response(_codex_reply(), CLAUDE_NOW))
    services.usage.copilot_runner = reading((quota, None))
    try:
        kinds = {row["app"]: (row.get("source") or {}).get("kind") for row in services.usage.plans()["apps"]}
        assert (kinds["claude"], kinds["codex"], kinds["copilot"]) == (
            "claude_usage_command", "codex_app_server", "copilot_account_quota",
        )
    finally:
        services.runs.close()
