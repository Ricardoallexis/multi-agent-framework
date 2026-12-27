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
