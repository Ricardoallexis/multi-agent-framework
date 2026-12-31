# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Connection checks use synthetic facts and never invoke generation."""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi import APIRouter, Depends, FastAPI
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.cli import build_parser
from multiagent.config import Settings
from multiagent.gui.connections_api import add_connection_routes
from multiagent.gui.security import require_token
from multiagent.gui.token import ensure_token
from multiagent.routing import ExecutorDescriptor
from multiagent.services import ApplicationServices, quota_groups
from multiagent.services.connections import ConnectionServices, IDS


def fixture(*, missing=None, signed_out=None, enabled=True, notice=True, quota=0, health=None, key=True,
            acp_installed=False, acp_probe=None):
    missing, signed_out = set(missing or ()), set(signed_out or ())
    def detector(**kwargs):
        assert kwargs["include_antigravity"] is True
        return {"contexts": {"packaged_process": {"apps": [
            {"app": app, "detection": "not_detected" if app in missing else "detected", "version": "1.2.3",
             "session": {"state": "signed_out" if app in signed_out else "signed_in"}}
            for app in ("claude", "codex", "copilot", "agy")]}}}
    def forbidden(*args, **kwargs):
        raise AssertionError("generation was called")
    descriptor = ExecutorDescriptor(executor_id="codex_cli", surface="codex_cli",
                                    transports=("cli",), enabled=enabled)
    registry = SimpleNamespace(
        get=lambda identifier: descriptor if identifier == "codex_cli" else None,
        snapshot=lambda: {"codex_cli": descriptor},
    )
    settings = SimpleNamespace(gemini_api_key="SYNTHETIC_SECRET" if key else "",
                               openai_api_key="SYNTHETIC_SECRET" if key else "", openai_enabled=True,
                               antigravity_notice_accepted="agy-third-party-notice/1" if notice else "")
    executor = SimpleNamespace(status=lambda: {"executors": [
        {"executor_id": identifier, "enabled": enabled, "pause_reason": None}
        for identifier in IDS if identifier.endswith("_cli")]}, registry=registry, run_task=forbidden)
    usage = SimpleNamespace(plans=lambda: {"apps": [
        {"app": app, "status": "ok", "windows": [{"window": "weekly", "used_percent": quota,
                                                    "resets_at": "2026-12-01T00:00:00Z"}]}
        for app in ("claude", "codex", "copilot", "antigravity")]})
    adapter = SimpleNamespace(health=lambda: health or {"available": True, "version": "0.1"}, generate=forbidden,
                              generate_structured=forbidden)
    services = SimpleNamespace(settings=settings, executors=executor, usage=usage,
                               system=SimpleNamespace(adapters={"ollama": adapter}))
    return ConnectionServices(services, detector=detector,
                              clock=lambda: datetime(2026, 11, 18, tzinfo=timezone.utc),
                              acp_resolver=lambda cwd: r"C:\synthetic\codex-acp.exe" if acp_installed else None,
                              acp_probe=acp_probe or (lambda *args, **kwargs: {"status": "no_response"}))


def test_ready_missing_install_session_and_cache():
    service = fixture(missing={"codex"}, signed_out={"claude"})
    rows = {row["id"]: row for row in service.list()["connections"]}
    assert len(rows) == 8 and rows["ollama"]["available"] is True
    assert rows["codex_cli"]["missing_step"] == "install"
    assert rows["codex_acp"]["missing_step"] == "install"
    assert rows["claude_cli"]["missing_step"] == "session"
    assert rows["copilot_cli"]["session"] == "unknown"
    assert rows["copilot_cli"]["available"] is False
    assert rows["antigravity_cli"]["session"] == "signed_in"
    assert service.list()["connections"][0]["checked_at"] == "2026-11-18T00:00:00+00:00"


def test_codex_and_codex_acp_detection_are_independent():
    acp_only = {row["id"]: row for row in fixture(missing={"codex"}, acp_installed=True).list()["connections"]}
    assert acp_only["codex_cli"]["installed"] is False
    assert acp_only["codex_acp"]["installed"] is True
    assert acp_only["codex_acp"]["enabled"] is False
    assert acp_only["codex_acp"]["available"] is False
    assert acp_only["codex_acp"]["reason"] == "acp_probe_required"
    assert acp_only["codex_acp"]["missing_step"] == "probe"

    cli_only = {row["id"]: row for row in fixture().list()["connections"]}
    assert cli_only["codex_cli"]["installed"] is True
    assert cli_only["codex_acp"]["installed"] is False


def test_acp_probe_is_separate_from_activation_and_registry_snapshot():
    def fake_probe(executable, *, cwd):
        assert executable == r"C:\synthetic\codex-acp.exe"
        return {"status": "compatible", "protocol_version": 1,
                "capabilities": {"loadSession": True}, "auth_methods": []}

    service = fixture(acp_installed=True, acp_probe=fake_probe)
    registry = service._services.executors.registry
    before = registry.snapshot()
    before_status = service._services.executors.status()["executors"]
    row = service.probe_acp("codex_acp")

    assert row["enabled"] is False and row["session"] == "not_applicable"
    assert row["available"] is False
    assert row["acp_probe"]["status"] == "compatible"
    descriptor = row["acp_probe"]["descriptor"]
    assert descriptor["transports"] == ["cli", "acp"]
    assert descriptor["transport_evidence"]["values"] == ["acp"]
    assert descriptor["enabled"] is before["codex_cli"].enabled
    assert descriptor["mode"] == before["codex_cli"].mode
    assert registry.snapshot() == before
    assert service._services.executors.status()["executors"] == before_status
    assert "stdout" not in row["acp_probe"] and "stderr" not in row["acp_probe"]


def test_acp_initialize_runs_only_for_explicit_post(tmp_path):
    calls = []

    def fake_probe(executable, *, cwd):
        calls.append(executable)
        return {"status": "no_response", "reason": "empty_output"}

    service = fixture(acp_installed=True, acp_probe=fake_probe)
    app = FastAPI()
    app.state.gui_token_file = tmp_path / "gui-token"
    app.state.gui_token_file.write_text("synthetic-token-with-enough-length", encoding="utf-8")
    router = APIRouter(prefix="/gui/api", dependencies=[Depends(require_token)])
    add_connection_routes(router, SimpleNamespace(connections=service))
    app.include_router(router)
    headers = {"Authorization": "Bearer synthetic-token-with-enough-length"}
    with TestClient(app) as client:
        assert client.get("/gui/api/connections", headers=headers).status_code == 200
        assert client.post("/gui/api/connections/codex_acp/check", headers=headers).status_code == 200
        assert client.get("/gui/api/connections/codex_acp/acp-probe", headers=headers).status_code == 405
        assert calls == []
        response = client.post("/gui/api/connections/codex_acp/acp-probe", headers=headers)
        assert response.status_code == 200
        assert response.json()["acp_probe"]["status"] == "no_response"
    assert calls == [r"C:\synthetic\codex-acp.exe"]


def test_key_notice_quota_and_certificate():
    assert fixture(key=False).check("gemini")["missing_step"] == "key"
    text = str(fixture().check("openai"))
    assert "OPENAI_API_KEY" in text and "SYNTHETIC_SECRET" not in text
    assert fixture().check("openai")["available"] is True
    assert fixture().check("gemini")["reachable"] is None
    agy = fixture(notice=False).check("antigravity_cli")
    assert agy["missing_step"] == "enable" and agy["notice_id"] == "agy-third-party-notice/1"
    for used, reason in ((90, "quota_below_launch_floor"), (95, "quota_below_pause_floor")):
        row = fixture(quota=used).check("antigravity_cli")
        assert row["available"] is True and row["reason"] is None
        assert row["warning"] == {"reason": reason, "remaining_percent": 100 - used,
                                  "resets_at": "2026-12-01T00:00:00Z"}
    zero = fixture(quota=100).check("antigravity_cli")
    assert zero["available"] is False and zero["reason"] == "quota_below_pause_floor"
    assert "warning" not in zero
    tls = fixture(health={"available": False, "error": "CERTIFICATE_VERIFY_FAILED: secret path"}).check("ollama")
    assert tls["reason"] == "tls_certificate" and "secret path" not in str(tls)


def test_quota_carries_the_time_it_was_measured_never_the_time_of_the_check():
    """GUI5-T55: the chat says how old a quota is; that is the usage reading's own time, or nothing when it has none."""
    service = fixture()
    weekly = {"window": "weekly", "used_percent": 40, "resets_at": "2026-12-01T00:00:00Z"}
    service._services.usage = SimpleNamespace(plans=lambda: {"apps": [
        {"app": "codex", "status": "ok", "windows": [weekly],
         "source": {"kind": "codex_rollout", "observed_at": "2026-11-17T21:30:00+00:00"}},
        {"app": "claude", "status": "ok", "windows": [weekly], "source": None},
        {"app": "copilot", "status": "not_available", "windows": []},
    ]})
    codex = service.check("codex_cli")
    assert codex["quota"] == {"status": "ok", "windows": [{"window": "weekly", "group": None, "used_percent": 40,
                                                           "resets_at": "2026-12-01T00:00:00Z"}],
                              "observed_at": "2026-11-17T21:30:00+00:00"}
    assert codex["checked_at"] == "2026-11-18T00:00:00+00:00"           # the check is a different time
    rows = {row["id"]: row for row in service.list()["connections"]}
    assert rows["codex_cli"]["quota"]["observed_at"] == "2026-11-17T21:30:00+00:00"
    assert rows["claude_cli"]["quota"]["observed_at"] is None             # no reading time: no age, never the check's
    assert rows["copilot_cli"]["quota"] == {"status": "not_available", "windows": [], "observed_at": None}


def test_limited_connection_keeps_reason_and_excludes_unavailable_suggestions():
    service = fixture(quota=100)
    rows = {row["id"]: row for row in service.list()["connections"]}
    claude = rows["claude_cli"]
    assert claude["reason"] == "quota_paused" and claude["available"] is False
    assert claude["limit"]["code"] == "limit_reached"
    assert claude["limit"]["resets_at"] == "2026-12-01T00:00:00Z"
    assert "claude_cli" not in claude["limit"]["suggestions"]
    assert "codex_cli" not in claude["limit"]["suggestions"]


def test_gui_token_and_cli_parser(tmp_path):
    token = tmp_path / "gui-token"
    token.write_text("synthetic-token-with-enough-length", encoding="utf-8")
    service = fixture()
    app = FastAPI()
    app.state.gui_token_file = token
    router = APIRouter(prefix="/gui/api", dependencies=[Depends(require_token)])
    add_connection_routes(router, SimpleNamespace(connections=service))
    app.include_router(router)
    client = TestClient(app)
    assert client.get("/gui/api/connections").status_code == 401
    headers = {"Authorization": "Bearer synthetic-token-with-enough-length"}
    assert len(client.get("/gui/api/connections", headers=headers).json()["connections"]) == 8
    assert client.post("/gui/api/connections/ollama/check", headers=headers).json()["available"] is True
    acp = client.post("/gui/api/connections/codex_acp/acp-probe", headers=headers).json()
    assert acp["acp_probe"]["status"] == "not_installed"
    args = build_parser().parse_args(["connections", "--check", "ollama"])
    assert args.check == "ollama"


def test_connection_routes_are_mounted_on_real_app_with_fakes(tmp_path):
    settings = Settings(_env_file=None, local_dir=tmp_path, worker_enabled=False, mock_mode=True,
                        gui_token_file=tmp_path / "gui-token")
    services = ApplicationServices.create(settings, dry_run=True)
    services.connections = fixture()
    token = ensure_token(settings.gui_token_file)
    with TestClient(create_app(services=services), base_url="http://localhost") as client:
        assert client.get("/gui/api/connections").status_code == 401
        headers = {"Authorization": f"Bearer {token}"}
        assert len(client.get("/gui/api/connections", headers=headers).json()["connections"]) == 8
        assert client.get("/api/v1/connections").json()["connections"][0]["id"] == "gemini"
        headers["Content-Type"] = "application/json"
        assert client.post("/gui/api/connections/ollama/check", headers=headers).json()["available"] is True
        assert client.post("/api/v1/connections/wrong/check").status_code == 404


def test_certificate_failure_is_found_in_the_cause_chain_for_ollama():
    """ARR3-T07: ``_tls_failure`` is ``is_tls_failure``: an SDK error that only wraps the ssl error still counts."""
    import ssl

    def boom():
        try:
            raise ssl.SSLCertVerificationError(1, "[SSL: CERTIFICATE_VERIFY_FAILED] bad")
        except ssl.SSLCertVerificationError as cause:
            raise RuntimeError("Connection error.") from cause

    service = fixture()
    service._services.system.adapters["ollama"].health = boom
    row = service.check("ollama")
    assert row["reason"] == "tls_certificate" and "TLS certificate" in row["diagnosis"]
    assert row["tls_trust"] == "certifi" and row["tls_fix"]["trust"] == "system"   # the stub has no local_dir: certifi
    assert fixture(health={"available": False, "error": "timed out"}).check("ollama")["reason"] == "unreachable"


def test_codex_acp_missing_step_is_install_probe_then_enable():
    def compatible(executable, *, cwd):
        return {"status": "compatible", "protocol_version": 1}

    absent = fixture(acp_installed=False).check("codex_acp")
    assert (absent["reason"], absent["missing_step"]) == ("not_installed", "install")
    unprobed = fixture(acp_installed=True).check("codex_acp")
    assert (unprobed["installed"], unprobed["compatible"]) == (True, False)
    assert (unprobed["reason"], unprobed["missing_step"]) == ("acp_probe_required", "probe")
    probed = fixture(acp_installed=True, acp_probe=compatible)
    row = probed.probe_acp("codex_acp")
    assert row["compatible"] is True and row["missing_step"] == "enable"


def test_codex_acp_row_carries_read_only_install_data_and_runs_nothing(monkeypatch):
    import subprocess

    def forbidden(*args, **kwargs):
        raise AssertionError("the product must never run the install command")

    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    row = fixture(acp_installed=False).check("codex_acp")
    assert row["install"] == {
        "package": "@agentclientprotocol/codex-acp", "version": "2.12.0", "license": "Apache-2.0",
        "command": "npm install -g @agentclientprotocol/codex-acp@2.12.0",
        "source": "https://www.npmjs.com/package/@agentclientprotocol/codex-acp"}
    assert "install" not in fixture().check("claude_cli")


def test_stale_probe_of_another_executable_is_not_exposed():
    paths = [r"C:\synthetic\one.exe"]

    def fake_probe(executable, *, cwd):
        return {"status": "compatible", "protocol_version": 1, "agent_info": {"version": "9.9"}}

    service = fixture(acp_installed=True, acp_probe=fake_probe)
    service._acp_resolver = lambda cwd: paths[0]
    first = service.probe_acp("codex_acp")
    assert first["compatible"] is True and first["protocol_version"] == 1 and first["version"] == "9.9"
    paths[0] = r"C:\synthetic	wo.exe"
    second = service.check("codex_acp")
    assert second["compatible"] is False and second["missing_step"] == "probe"
    assert second["protocol_version"] is None and second["version"] is None and "acp_probe" not in second


def test_the_history_choice_is_saved_without_a_consent_and_closes_the_live_conversations(tmp_path):
    """ACP-T07: a PUT with only the choice adds no ``acp_consents`` entry; the consent stays unconfigured and ``close_scope`` runs."""
    from multiagent.services.gui_settings import GuiSettingsServices

    service = fixture()
    closed = []
    shell = SimpleNamespace(settings=Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False, mock_mode=True,
                                              gemini_api_key="", openai_api_key="", gui_token_file=tmp_path / "gui-token"))
    gui_settings = GuiSettingsServices(shell)
    service._services.gui_settings = gui_settings
    service._services.bundle_path = lambda bundle: tmp_path
    service._services.offices = SimpleNamespace(office_of=lambda bundle: ("office", "area"), area_class=lambda bundle: "sensitive")
    service._services.runs = SimpleNamespace(acp=SimpleNamespace(close_scope=closed.append))
    token = tmp_path / "gui-token"
    token.write_text("synthetic-token-with-enough-length", encoding="utf-8")
    app = FastAPI()
    app.state.gui_token_file = token
    router = APIRouter(prefix="/gui/api", dependencies=[Depends(require_token)])
    add_connection_routes(router, SimpleNamespace(connections=service))
    app.include_router(router)
    client = TestClient(app)
    headers = {"Authorization": "Bearer synthetic-token-with-enough-length"}
    path = "/gui/api/connections/codex_acp/history"
    assert client.put(path, json={"bundle": "b", "keep_history": True}).status_code == 401
    assert client.put(path, headers=headers, json={"bundle": "b", "keep_history": True, "allow_write": True}).status_code == 422
    assert client.put(path, headers=headers, json={"bundle": "b"}).status_code == 422
    for loose in ("yes", 1, 0, "true"):                                     # only a real boolean is a choice
        assert client.put(path, headers=headers, json={"bundle": "b", "keep_history": loose}).status_code == 422
    view = client.put(path, headers=headers, json={"bundle": "b", "keep_history": True})
    assert view.status_code == 200 and view.json()["keep_history"] is True
    assert view.json()["configured"] is False and view.json()["allow_write"] is False       # still no consent, no permission
    assert closed == ["office/area"]
    assert gui_settings.acp_consent("office/area") is None and "acp_consents" not in gui_settings.read()
    assert client.get("/gui/api/connections/codex_acp/consent?bundle=b", headers=headers).json()["keep_history"] is True
    off = client.put(path, headers=headers, json={"bundle": "b", "keep_history": False}).json()
    assert off["keep_history"] is False and off["configured"] is False and closed == ["office/area", "office/area"]


def test_copilot_live_account_quota_verifies_session_and_rejects_stale_failed_or_unentitled(tmp_path, monkeypatch):
    """USO-T16 (F1): live ``copilot_account_quota`` proves session like ``copilot_cache``, never enabling or unpausing."""
    from multiagent.executors.copilot import CopilotAdapter
    from multiagent.executors.registry import ExecutorRegistry
    from multiagent.services import ExecutorServices
    from multiagent.services import usage as usage_module
    from multiagent.sessions import live_quota
    from session_fixtures import make_services, make_stores

    now = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)
    reset = datetime(2026, 12, 1, tzinfo=timezone.utc)
    stores = make_stores(tmp_path)
    cache_file = tmp_path / "copilot-user-cache.json"
    services = make_services(stores, apps_signals_real=True, usage_copilot_cache_file=cache_file)
    try:
        services.usage.clock = lambda: now
        services.connections.clock = lambda: now
        services.connections.detector = lambda **kw: {"contexts": {"packaged_process": {"apps": [
            {"app": "copilot", "detection": "detected", "version": "1.0.0", "session": {"state": "unknown"}}]}}}
        monkeypatch.setattr(usage_module.shutil, "which", lambda name: str(tmp_path / "bin" / name) if name == "copilot" else None)

        live = live_quota.CopilotQuota(now, reset, 100, 60, 60, False, False, now)
        services.usage.copilot_runner = lambda exe, at: (live, None)

        # Recent live quota does not activate an unactivated executor.
        disabled = services.connections.check("copilot_cli")
        assert (disabled["session"], disabled["verification"]) == ("signed_in", "verified")
        assert (disabled["enabled"], disabled["reason"], disabled["available"]) == (False, "disabled", False)
        assert services.executor_activations.active_ids() == []

        # Enable copilot_cli in the registry (simulating active state without touching executors.py).
        evidence = {"status": "supported", "source": "test fixture", "provenance": "test",
                    "scope": "copilot_cli", "observed_at": "2026-11-20", "values": ["copilot-model"]}
        config = {"version": 1, "executors": {"copilot_cli": {
            "surface": "copilot_cli", "adapter_id": "copilot_cli", "enabled": True, "model_support": evidence}}}
        paused_flag = {"reason": None}
        services.executors = ExecutorServices(services, registry=ExecutorRegistry(config, [CopilotAdapter()]))
        original_status = services.executors.status
        services.executors.status = lambda: {
            "executors": [{**item, "pause_reason": paused_flag["reason"], "paused_until": "2026-11-20T13:00:00Z" if paused_flag["reason"] else None}
                          for item in original_status()["executors"]]
        }

        ready = services.connections.check("copilot_cli")
        assert (ready["session"], ready["verification"], ready["reason"], ready["available"]) == (
            "signed_in", "verified", None, True)
        assert "session_note" not in ready
        assert ready["quota"]["observed_at"] == "2026-11-20T12:00:00Z"

        # Unlimited live quota (status == "partial") and reached monthly limit both count as verified session.
        services.usage._copilot_live_cache = None
        services.usage.copilot_runner = lambda exe, at: (
            live_quota.CopilotQuota(now, reset, None, None, None, True, False, now), None)
        unlimited = services.connections.check("copilot_cli")
        assert (unlimited["session"], unlimited["verification"], unlimited["reason"], unlimited["available"]) == (
            "signed_in", "verified", None, True)

        services.usage._copilot_live_cache = None
        services.usage.copilot_runner = lambda exe, at: (
            live_quota.CopilotQuota(now, reset, 100, 0, 0, False, False, now), None)
        limited = services.connections.check("copilot_cli")
        assert (limited["session"], limited["verification"], limited["reason"], limited["available"]) == (
            "signed_in", "verified", "limit_reached", False)
        assert limited["limit"]["code"] == "limit_reached"

        # A pause is never cleared by live quota.
        services.usage._copilot_live_cache = None
        services.usage.copilot_runner = lambda exe, at: (live, None)
        paused_flag["reason"] = "plan_limit"
        paused = services.connections.check("copilot_cli")
        assert (paused["reason"], paused["available"]) == ("quota_paused", False)
        paused_flag["reason"] = None

        # Existing copilot_cache source still verifies session when live fails.
        cache_file.write_text(
            '{"retrievedAt":"2026-11-20T10:00:00Z","response":{"quota_reset_date_utc":"2026-12-01T00:00:00Z",'
            '"quota_snapshots":{"premium_interactions":{"entitlement":100,"remaining":40,"percent_remaining":40}}}}',
            encoding="utf-8",
        )
        services.usage._copilot_live_cache = None
        services.usage.copilot_runner = lambda exe, at: (None, "source_unavailable: copilot live quota failed")
        from_cache = services.connections.check("copilot_cli")
        assert (from_cache["session"], from_cache["verification"], from_cache["reason"], from_cache["available"]) == (
            "signed_in", "verified", None, True)

        # Failed live quota + stale previous-month cache stays unverified / sign-in needed.
        cache_file.write_text(
            '{"retrievedAt":"2026-10-20T10:00:00Z","response":{"quota_reset_date_utc":"2026-11-01T00:00:00Z",'
            '"quota_snapshots":{"premium_interactions":{"entitlement":100,"remaining":40,"percent_remaining":40}}}}',
            encoding="utf-8",
        )
        services.usage._copilot_live_cache = None
        services.usage.copilot_runner = lambda exe, at: (None, "source_unavailable: copilot live quota failed")
        failed = services.connections.check("copilot_cli")
        assert (failed["session"], failed["verification"], failed["reason"], failed["available"]) == (
            "unknown", "unverified", "session_unverifiable", False)

        # Unentitled / other-account reply (hasQuota=False) stays sign-in needed.
        import json
        raw_no_quota = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"quotaSnapshots": {"premium_interactions": {
            "hasQuota": False, "isUnlimitedEntitlement": False, "entitlementRequests": 100,
            "usedRequests": 0, "remainingPercentage": 100, "resetDate": "2026-12-01T00:00:00Z"}}}}).encode("utf-8")
        wire = b"Content-Length: " + str(len(raw_no_quota)).encode() + b"\r\n\r\n" + raw_no_quota
        services.usage._copilot_live_cache = None
        services.usage.copilot_runner = lambda exe, at: live_quota.parse_copilot_output(wire, at)
        other_account = services.connections.check("copilot_cli")
        assert (other_account["session"], other_account["verification"], other_account["reason"], other_account["available"]) == (
            "unknown", "unverified", "session_unverifiable", False)

        # Synthetic not_available or window_reset quota entries with copilot_account_quota source do not verify session.
        services.usage.plans = lambda: {"apps": [{"app": "copilot", "status": "not_available", "windows": [],
                                                  "source": {"kind": "copilot_account_quota", "observed_at": "2026-11-20T12:00:00Z"}}]}
        assert services.connections.check("copilot_cli")["reason"] == "session_unverifiable"
        services.usage.plans = lambda: {"apps": [{"app": "copilot", "status": "partial",
                                                  "windows": [{"window": "monthly", "state": "window_reset", "used_percent": None,
                                                               "resets_at": "2026-11-01T00:00:00Z"}],
                                                  "source": {"kind": "copilot_account_quota", "observed_at": "2026-10-20T12:00:00Z"}}]}
        assert services.connections.check("copilot_cli")["reason"] == "session_unverifiable"
    finally:
        services.runs.close()


def test_agy_notice_accepted_from_activation_or_settings_never_activates_or_unpauses(tmp_path):
    """USO-T16 (F2): one helper answers notice acceptance from settings or GUI activation across all three sites."""
    from multiagent.executors.antigravity import NOTICE_ID
    from multiagent.services.connections import settings_notice
    from session_fixtures import make_services, make_stores

    services = make_services(make_stores(tmp_path))
    try:
        assert services.settings.antigravity_notice_accepted == ""
        services.connections.detector = lambda **kw: {"contexts": {"packaged_process": {"apps": [
            {"app": app, "detection": "detected", "path": f"C:\\synthetic\\{app}.exe", "version": "1.2.3",
             "session": {"state": "unknown" if app in {"copilot", "agy"} else "signed_in"}}
            for app in ("claude", "codex", "copilot", "agy")]}}}
        services.connections.require_discovery_consent = True
        services.usage.plans = lambda: {"apps": [{"app": "antigravity", "status": "ok", "windows": [
            {"window": "weekly", "group": "Gemini", "used_percent": 10, "resets_at": "2026-12-01T00:00:00Z"}]}]}

        # Before activation and without setting: unsearched and searched both report notice_accepted=False.
        assert settings_notice(services.settings, services.executor_activations) is False
        unsearched_before = services.connections.check("antigravity_cli")
        assert (unsearched_before["discovery"], unsearched_before["notice_accepted"], unsearched_before["enabled"]) == (
            "consent_required", False, False)
        assert (unsearched_before["reason"], unsearched_before["available"]) == ("consent_required", False)

        services.connections.set_discovery("accepted", measure=False)
        before = services.connections.check("antigravity_cli")
        assert (before["notice_accepted"], before["enabled"], before["reason"], before["missing_step"], before["available"]) == (
            False, False, "notice_not_accepted", "enable", False)

        # Activate agy via GUI flow: notice is accepted through activation, with setting still empty.
        asked = services.executor_activations.request("antigravity_cli")
        services.user_approvals.decide(asked["approval_id"], "approve")
        services.executor_activations.activate("antigravity_cli", asked["approval_id"])

        assert services.settings.antigravity_notice_accepted == ""
        assert settings_notice(services.settings) is False
        assert settings_notice(services.settings, services.executor_activations) is True

        ready = services.connections.check("antigravity_cli")
        assert (ready["notice_accepted"], ready["enabled"], ready["session"], ready["reason"], ready["available"]) == (
            True, True, "signed_in", None, True)

        # Unreadable/mismatched activation notice stays False; active agy without quota shows usage_unavailable, never notice_not_accepted.
        assert settings_notice(services.settings, SimpleNamespace(notice_accepted=lambda _id: "agy-third-party-notice/0")) is False
        assert settings_notice(services.settings, SimpleNamespace(notice_accepted=lambda _id: (_ for _ in ()).throw(RuntimeError("boom")))) is False
        services.usage.plans = lambda: {"apps": [{"app": "antigravity", "status": "not_available", "windows": []}]}
        no_usage = services.connections.check("antigravity_cli")
        assert (no_usage["notice_accepted"], no_usage["enabled"], no_usage["reason"], no_usage["available"]) == (
            True, True, "usage_unavailable", False)
        services.usage.plans = lambda: {"apps": [{"app": "antigravity", "status": "ok", "windows": [
            {"window": "weekly", "group": "Gemini", "used_percent": 10, "resets_at": "2026-12-01T00:00:00Z"}]}]}

        # Quota pause on an active agy stays quota_paused (never unpaused by notice acceptance).
        real_status = services.executors.status
        services.executors.status = lambda: {"executors": [
            {**item, "pause_reason": "plan_limit", "paused_until": "2026-12-01T00:00:00Z"}
            if item["executor_id"] == "antigravity_cli" else item
            for item in real_status()["executors"]]}
        quota_paused = services.connections.check("antigravity_cli")
        assert (quota_paused["notice_accepted"], quota_paused["reason"], quota_paused["available"]) == (
            True, "quota_paused", False)
        services.executors.status = real_status

        # Even if discovery consent is withdrawn (_unsearched path), active GUI activation keeps notice_accepted=True.
        services.connections.set_discovery("declined", measure=False)
        unsearched_active = services.connections.check("antigravity_cli")
        assert (unsearched_active["discovery"], unsearched_active["notice_accepted"], unsearched_active["enabled"]) == (
            "consent_required", True, True)
        assert (unsearched_active["reason"], unsearched_active["available"]) == (None, True)

        # Pausing via stop_all drops active notice acceptance and is never cleared by checking connections.
        services.executors.background = SimpleNamespace(active=lambda: [], cancel=lambda task_id: False)
        services.executor_activations.stop_all()
        assert services.executor_activations._read()["antigravity_cli"]["paused"] is not None
        assert settings_notice(services.settings, services.executor_activations) is False
        unsearched_paused = services.connections.check("antigravity_cli")
        assert (unsearched_paused["notice_accepted"], unsearched_paused["enabled"], unsearched_paused["available"]) == (
            False, False, False)

        services.connections.set_discovery("accepted", measure=False)
        paused = services.connections.check("antigravity_cli")
        assert (paused["notice_accepted"], paused["enabled"], paused["reason"], paused["available"]) == (
            False, False, "notice_not_accepted", False)
        assert services.executor_activations._read()["antigravity_cli"]["paused"] is not None

        # Setting antigravity_notice_accepted alone gives notice_accepted=True but never activates or unpauses.
        services.settings.antigravity_notice_accepted = NOTICE_ID
        assert settings_notice(services.settings, services.executor_activations) is True
        with_setting = services.connections.check("antigravity_cli")
        assert (with_setting["notice_accepted"], with_setting["enabled"], with_setting["reason"], with_setting["available"]) == (
            True, False, "disabled", False)
        assert services.executor_activations.active_ids() == []
    finally:
        services.runs.close()


# --- USO-T20: each group of models has its own quota -------------------------------------------------------------------

GEMINI, OTHERS = "Gemini Models", "Claude and GPT models"
SOON, LATER, LAST = "2026-11-18T05:00:00Z", "2026-11-20T00:00:00Z", "2026-11-25T00:00:00Z"
AGY_MODELS = ["gemini-4-argon-low", "gemini-4-argon-high", "gemini-3-flash", "claude-opus-5-5-high", "gpt-oss-120b"]


def window(used, group=None, name="weekly", resets=LATER, **more):
    return {"window": name, "group": group, "used_percent": used, "resets_at": resets, **more}


def with_windows(app, windows, *, status="ok", source=None, **more):
    """The connections of a service whose usage reading of ``app`` has these windows; the other apps have none."""
    service = fixture(**more)
    service._services.usage = SimpleNamespace(plans=lambda: {"apps": [
        {"app": app, "status": status, "windows": windows, "source": source}]})
    return service


def states(row, models):
    return {name: entry["state"] for name, entry in quota_groups.models_quota(row, models).items()}


def test_one_group_that_ran_out_turns_off_its_models_and_not_the_app():
    """Case A: Gemini at 7 %, Claude and GPT at 100 %."""
    row = with_windows("antigravity", [window(7, GEMINI), window(3, GEMINI, "five_hour"), window(100, OTHERS, resets=LAST),
                                       window(100, OTHERS, "five_hour", SOON)]).check("antigravity_cli")
    assert row["available"] is True and row["reason"] is None
    assert "limit" not in row and "warning" not in row
    found = quota_groups.models_quota(row, AGY_MODELS)
    assert states(row, AGY_MODELS) == {"": "spent", "gemini-4-argon-low": "ok", "gemini-4-argon-high": "ok", "gemini-3-flash": "ok",
                                       "claude-opus-5-5-high": "spent", "gpt-oss-120b": "spent"}
    assert found["gpt-oss-120b"]["resets_at"] == LAST             # both windows must come back, so the last one counts
    assert found["gemini-3-flash"]["remaining_percent"] == 93
    assert found["gemini-3-flash"]["windows"] == [{"window": "weekly", "group": GEMINI}, {"window": "five_hour", "group": GEMINI}]
    assert found[""]["windows"] is None                             # the app's own model is not known: every window counts


def test_the_warning_is_of_the_group_of_the_chosen_model():
    """Case B: Gemini at 7 %, Claude and GPT at 92 %."""
    row = with_windows("antigravity", [window(7, GEMINI), window(92, OTHERS)]).check("antigravity_cli")
    assert row["available"] is True and "warning" not in row        # the app as a whole has room
    found = quota_groups.models_quota(row, AGY_MODELS)
    assert states(row, AGY_MODELS) == {"": "least", "gemini-4-argon-low": "ok", "gemini-4-argon-high": "ok", "gemini-3-flash": "ok",
                                       "claude-opus-5-5-high": "least", "gpt-oss-120b": "least"}
    assert found["gpt-oss-120b"]["remaining_percent"] == 8 and found["gpt-oss-120b"]["resets_at"] == LATER
    both = with_windows("antigravity", [window(88, GEMINI), window(92, OTHERS)]).check("antigravity_cli")
    assert both["warning"] == {"reason": "quota_below_launch_floor", "remaining_percent": 12, "resets_at": LATER}
    assert states(both, ["gemini-3-flash", "gpt-oss-120b"]) == {"": "least", "gemini-3-flash": "low", "gpt-oss-120b": "least"}


def test_the_week_of_one_model_turns_off_that_model_only():
    """Case C: one model at 100 % with its group free."""
    row = with_windows("antigravity", [window(7, GEMINI), window(20, OTHERS), window(100, "Gemini 4 Argon", "model_weekly")]
                       ).check("antigravity_cli")
    assert row["available"] is True and row["reason"] is None and "limit" not in row
    assert states(row, AGY_MODELS) == {"": "spent", "gemini-4-argon-low": "spent", "gemini-4-argon-high": "spent",
                                       "gemini-3-flash": "ok", "claude-opus-5-5-high": "ok", "gpt-oss-120b": "ok"}
    assert states(row, ["gemini-pro-orchestrator"])["gemini-pro-orchestrator"] == "spent"       # the other name of that model


def test_claude_without_a_live_reading_loses_only_the_model_whose_week_ended():
    """Case D: Claude says that Opus reached its week, with no percentage."""
    hit = {"window": "model_weekly", "used_percent": None, "state": "limit_reached", "resets_at": LATER, "detail": "seven_day_opus"}
    service = with_windows("claude", [hit], status="partial")
    row = service.check("claude_cli")
    assert row["available"] is True and row["reason"] is None and "limit" not in row
    assert row["quota"]["windows"] == [{"window": "model_weekly", "group": "Opus", "used_percent": None, "resets_at": LATER,
                                        "state": "limit_reached"}]
    found = quota_groups.models_quota(row, ["opus", "sonnet", "claude-opus-5-6"])
    assert {name: entry["state"] for name, entry in found.items()} == {
        "": "spent", "opus": "spent", "sonnet": "ok", "claude-opus-5-6": "spent"}
    assert found["opus"]["resets_at"] == LATER
    assert {item["id"]: item for item in service.list()["connections"]}["claude_cli"].get("limit") is None
    week = {**hit, "window": "weekly", "detail": "seven_day"}                  # the week of everything still stops the app
    whole = with_windows("claude", [week, hit], status="partial").check("claude_cli")
    assert whole["reason"] == "quota_paused" and whole["limit"]["resets_at"] == LATER


def test_the_app_asks_its_own_adapter_the_same_question():
    """Case E: the check before a launch and the screens agree on every model, whatever windows come."""
    from multiagent.executors import antigravity

    windows = [window(7, GEMINI), window(100, OTHERS), window(4, "Gemini 4 Argon", "model_weekly"), window(100, GEMINI, "five_hour"),
               window(9, "Claude Opus 5", "model_weekly")]
    lines = [SimpleNamespace(window=item["window"], name=item["group"]) for item in windows]
    for model in [*AGY_MODELS, "gemini-4-argonaut", "claude-opus-5", "claude-opus-55", *antigravity._MODEL_ROW_ALIASES, "other-1", ""]:
        chosen = antigravity.applicable_limits(lines, model or None)
        assert quota_groups.windows_of("antigravity_cli", windows, model) == [
            item for item, line in zip(windows, lines) if any(line is kept for kept in chosen)], model


def test_a_model_with_little_left_of_its_own_week_is_low():
    """Case G: 5 % left of the week of the chosen model, with its group free."""
    row = with_windows("antigravity", [window(7, GEMINI), window(20, OTHERS), window(95, "Gemini 4 Argon", "model_weekly", LAST)]
                       ).check("antigravity_cli")
    assert row["available"] is True and "warning" not in row
    found = quota_groups.models_quota(row, AGY_MODELS)
    assert (found["gemini-4-argon-high"]["state"], found["gemini-4-argon-high"]["remaining_percent"],
            found["gemini-4-argon-high"]["resets_at"]) == ("least", 5, LAST)
    assert found["gemini-3-flash"]["state"] == "ok"


def test_the_app_stops_when_every_group_ran_out_or_a_window_of_all_of_them_did():
    every = with_windows("antigravity", [window(100, GEMINI, resets=LAST), window(100, GEMINI, "five_hour", SOON), window(100, OTHERS)]
                         ).check("antigravity_cli")
    assert every["available"] is False and every["reason"] == "quota_below_pause_floor"
    assert every["limit"]["resets_at"] == LATER                      # the first group that comes back whole
    common = with_windows("antigravity", [window(7, GEMINI), window(100, resets=LAST), window(100, OTHERS)]).check("antigravity_cli")
    assert common["available"] is False and common["limit"]["resets_at"] == LAST
    free = window(10, "Gemini 4 Argon", "model_weekly")               # the week of a model is not a group with room
    assert with_windows("antigravity", [window(100, GEMINI), window(100, OTHERS), free]).check("antigravity_cli")["available"] is False
    unknown = with_windows("antigravity", [window(100, GEMINI, resets=None), window(100, OTHERS, resets=None)]).check("antigravity_cli")
    assert unknown["limit"]["resets_at"] is None


def test_an_app_with_three_groups_nobody_knows_is_told_apart_by_their_names():
    groups = [window(100, "Alpha models"), window(30, "Beta and Delta models"), window(100, "Gamma", "five_hour", LAST), window(1)]
    names = ["alpha-1", "beta-2-high", "Delta", "gamma-pro", "other"]
    expected = {"": "spent", "alpha-1": "spent", "beta-2-high": "ok", "Delta": "ok", "gamma-pro": "spent", "other": "spent"}
    source = {"kind": "copilot_account_quota", "observed_at": SOON}
    for app, identifier in (("codex", "codex_cli"), ("claude", "claude_cli"), ("copilot", "copilot_cli")):
        row = with_windows(app, groups, source=source).check(identifier)
        assert row["available"] is True and row["reason"] is None and row.get("limit") is None, app
        assert states(row, names) == expected, app
        full = with_windows(app, [*groups, window(100, "Beta and Delta models", "five_hour", SOON)], source=source).check(identifier)
        assert full["available"] is False and full["limit"]["resets_at"] == SOON, app
    assert quota_groups.models_quota({"id": "codex_cli", "quota": None}, ["gpt-test"]) == {}         # nothing measured, nothing said


def test_a_pause_that_was_saved_says_that_it_is_one_and_until_when():
    windows = [window(7, GEMINI), window(100, OTHERS)]
    for until, open_ended in ((LAST, False), (None, True)):
        service = with_windows("antigravity", windows)
        service._services.executors.status = lambda until=until, open_ended=open_ended: {"executors": [
            {"executor_id": "antigravity_cli", "enabled": True, "pause_reason": "plan_limit", "paused_until": until,
             "paused_open_ended": open_ended}]}
        row = service.check("antigravity_cli")
        assert row["available"] is False and row["reason"] == "quota_paused"
        assert row["pause"] == {"until": until}
        # Without a time of its own, the one of a group is not given as the time of the app: Gemini never ran out.
        assert row["limit"]["resets_at"] == until
    spent = with_windows("codex", [window(100)]).check("codex_cli")
    assert spent["reason"] == "quota_paused" and "pause" not in spent             # its quota ended; nothing is paused


def test_a_model_that_comes_back_is_read_again_when_its_time_passes():
    now = datetime(2026, 11, 21, tzinfo=timezone.utc)
    hit = {"window": "model_weekly", "used_percent": None, "state": "limit_reached", "resets_at": LATER, "detail": "seven_day_opus"}
    row = with_windows("claude", [hit], status="partial").check("claude_cli")
    assert ConnectionServices._limit_ended(row, now) is True
