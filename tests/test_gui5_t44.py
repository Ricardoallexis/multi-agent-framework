# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T44: test models do not suppress real app signals in the person's GUI."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.executors.copilot import CopilotAdapter
from multiagent.executors.registry import ExecutorRegistry
from multiagent.gui import STATIC_DIR
from multiagent.gui.token import ensure_token
from multiagent.services import ExecutorServices
from multiagent.services import usage as usage_module
from session_fixtures import make_services, make_stores

NOW = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)
NODE = shutil.which("node")


def _services(tmp_path, *, real_signals):
    services = make_services(make_stores(tmp_path), apps_signals_real=real_signals)
    evidence = {"status": "supported", "source": "test fixture", "provenance": "test",
                "scope": "copilot_cli", "observed_at": "2026-11-20", "values": ["copilot-model"]}
    config = {"version": 1, "executors": {"copilot_cli": {
        "surface": "copilot_cli", "adapter_id": "copilot_cli", "enabled": True,
        "model_support": evidence}}}
    services.executors = ExecutorServices(services, registry=ExecutorRegistry(config, [CopilotAdapter()]))
    services.usage.clock = lambda: NOW
    services.connections.clock = lambda: NOW
    services.connections.detector = lambda **kw: {"contexts": {"packaged_process": {"apps": [
        {"app": "copilot", "detection": "detected", "version": "1", "session": {"state": "unknown"}}]}}}
    return services


def _cache(tmp_path):
    path = tmp_path / "copilot" / "copilot-user-cache.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"copilotUserCache": {"period": {
        "retrievedAt": "2026-11-20T10:00:00Z", "response": {
            "quota_reset_date_utc": "2026-12-01T00:00:00Z",
            "quota_snapshots": {"premium_interactions": {
                "entitlement": 100, "remaining": 40, "quota_remaining": 40,
                "percent_remaining": 40, "timestamp_utc": "2026-11-20T10:00:00Z"}}}}}}), encoding="utf-8")


def test_mock_gui_reads_real_copilot_cache_for_connections_and_composer(tmp_path, monkeypatch):
    _cache(tmp_path)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    services = _services(tmp_path, real_signals=True)
    try:
        row = services.connections.check("copilot_cli")
        assert (row["session"], row["reason"], row["verification"], row["available"]) == (
            "signed_in", None, "verified", True)
        token = ensure_token(services.settings.gui_token_file)
        with TestClient(create_app(services=services), base_url="http://localhost") as client:
            options = client.get("/gui/api/composer/options", headers={"Authorization": f"Bearer {token}"})
            assert options.status_code == 200
            copilot = next(item for item in options.json()["options"] if item["id"] == "copilot_cli")
            assert copilot["available"] is True and copilot["verification"] == "verified"
            composer = client.get("/gui/api/composer/executors", headers={"Authorization": f"Bearer {token}"})
            assert composer.status_code == 200
            choice = next(item for item in composer.json()["executors"] if item["executor_id"] == "copilot_cli")
            assert choice["available"] is True and choice["models"] == ["copilot-model"]
    finally:
        services.runs.close()


def test_mock_gui_runs_fake_agy_usage_reader(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "empty"))
    monkeypatch.setattr(usage_module.shutil, "which", lambda name: "C:/fixture/agy.exe" if name == "agy" else None)
    services = _services(tmp_path, real_signals=True)
    calls = []
    services.usage.agy_runner = lambda argv, timeout: (calls.append((argv, timeout)) or (0,
        "Gemini Models\tWeekly Limit Remaining\t90%\t2026-12-01T00:00:00Z\n"))
    try:
        plan = next(item for item in services.usage.plans()["apps"] if item["app"] == "antigravity")
        assert plan["source"]["kind"] == "agy_usage_command"
        assert len(calls) == 1 and calls[0][0][1:3] == ["-p", "/usage"]
    finally:
        services.runs.close()


def test_default_mock_settings_do_not_read_machine_cache_or_start_agy(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    _cache(tmp_path)
    monkeypatch.setattr(usage_module.sources, "read_copilot_quota_cache",
                        lambda *args: pytest.fail("machine cache must not be read"))
    monkeypatch.setattr(usage_module.shutil, "which", lambda name: pytest.fail("agy must not be looked up"))
    services = make_services(make_stores(tmp_path))
    services.usage.clock = lambda: NOW
    services.usage.agy_runner = lambda *args: pytest.fail("agy must not start")
    try:
        assert services.settings.apps_signals_real is False
        plans = {item["app"]: item for item in services.usage.plans()["apps"]}
        assert plans["copilot"]["source"] is None
        assert plans["antigravity"]["status"] == "not_available"
    finally:
        services.runs.close()


def test_only_person_gui_enables_app_signals_in_test_models_mode(tmp_path, monkeypatch):
    import multiagent.bootstrap
    from multiagent.gui.__main__ import run

    class StopBeforeServer(Exception):
        pass

    seen = []
    def stop(settings):
        seen.append((settings.mock_mode, settings.apps_signals_real))
        raise StopBeforeServer

    monkeypatch.setenv("LOCAL_DIR", str(tmp_path / "local"))
    monkeypatch.setenv("MOCK_MODE", "false")
    # The throwaway token from conftest sits under the pytest temp folder, outside home on CI and with --basetemp.
    monkeypatch.setenv("GUI_TOKEN_OUTSIDE_HOME", "true")
    monkeypatch.setattr(multiagent.bootstrap, "build_system", stop)
    with pytest.raises(StopBeforeServer):
        run(real=False, no_browser=True)
    monkeypatch.setenv("MOCK_MODE", "false")
    with pytest.raises(StopBeforeServer):
        run(real=True, no_browser=True)
    assert seen == [(True, True), (False, False)]


def test_test_models_badge_has_honest_localized_help():
    shell = (STATIC_DIR / "js" / "shell.js").read_text(encoding="utf-8")
    en = (STATIC_DIR / "i18n" / "en" / "shell.js").read_text(encoding="utf-8")
    es = (STATIC_DIR / "i18n" / "es" / "shell.js").read_text(encoding="utf-8")
    assert '${t("shell.mock_badge")}' in shell
    assert 'title=${t("shell.mock_title")}' in shell
    assert '"shell.mock_badge": "Test"' in en
    assert '"shell.mock_badge": "Prueba"' in es
    assert "no model calls" not in en.lower() and "sin llamadas a modelos" not in es.lower()
    for text in (en, es):
        for app in ("Codex", "Copilot", "Claude", "Antigravity"):
            assert app in text


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_review_choices_include_verified_copilot():
    model = (STATIC_DIR / "js" / "new-session-model.js").as_uri()
    script = f'''import {{ reviewChoices }} from {json.dumps(model)};
const choices = reviewChoices([
  {{ id: "codex_cli", available: true, models: ["codex-model"] }},
  {{ id: "copilot_cli", available: true, models: ["copilot-model"] }}
], {{ executorId: "codex_cli", model: "codex-model" }});
console.log(JSON.stringify(choices));'''
    result = subprocess.run([NODE, "--input-type=module", "-e", script], cwd=STATIC_DIR,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert [(item["id"], item["model"]) for item in json.loads(result.stdout)] == [
        ("copilot_cli", "copilot-model")]
