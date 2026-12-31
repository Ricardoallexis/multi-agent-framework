# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T29: Claude is selectable in chat and office draft when ready, even with an empty model catalog."""
from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.executors import process
from multiagent.executors.antigravity import NOTICE_ID
from multiagent.gui import STATIC_DIR, composer_options_api
from multiagent.gui.token import ensure_token
from multiagent.services import ApplicationServices
from tests.launch_click_helpers import post_with_click

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
JS = STATIC_DIR / "js"
EXT = STATIC_DIR / "extensions" / "offices"
REAL_CLIS = frozenset({"claude", "codex", "copilot", "agy"})
NOW = datetime(2026, 12, 28, 16, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _never_a_real_cli(monkeypatch):
    real_resolve, real_find = process.resolve_executable, process.find_executable

    def resolve(name, cwd):
        if Path(name).stem.lower() in REAL_CLIS:
            pytest.fail(f"a test tried to resolve a real AI CLI ({name!r})")
        return real_resolve(name, cwd)

    def find(name, **kwargs):
        if name in REAL_CLIS:
            pytest.fail(f"a test looked up a real AI CLI ({name!r})")
        return real_find(name, **kwargs)

    monkeypatch.setattr(process, "resolve_executable", resolve)
    monkeypatch.setattr(process, "find_executable", find)


def _make_world(tmp_path: Path, *, sessions: dict[str, str] | None = None,
                installed: dict[str, bool] | None = None,
                plans: list[dict] | None = None,
                notice: str = NOTICE_ID):
    session_states = {"claude": "signed_in", "codex": "signed_in", "copilot": "unknown", "agy": "unknown",
                      **(sessions or {})}
    installed_states = {"claude": True, "codex": True, "copilot": True, "agy": True, **(installed or {})}
    state = {"sessions": session_states, "installed": installed_states, "plans": plans if plans is not None else []}

    def detector(**kwargs):
        apps = []
        for app in ("claude", "codex", "copilot", "agy"):
            found = bool(state["installed"].get(app, True))
            apps.append({
                "app": app,
                "detection": "detected" if found else "not_detected",
                "executable_found": found,
                "path": f"D:/fake/{app}.exe" if found else None,
                "version": "1.2.3" if found else None,
                "account": f"user-{app}@example.test" if found else None,
                "session": {"state": state["sessions"].get(app, "unknown")},
            })
        return {"contexts": {"packaged_process": {"state": "measured", "apps": apps}},
                "observed_at": NOW.isoformat()}

    settings = Settings(
        _env_file=None,
        local_dir=tmp_path / "local",
        worker_enabled=False,
        mock_mode=True,
        gemini_api_key="",
        openai_api_key="",
        openai_enabled=False,
        antigravity_notice_accepted=notice,
        gui_token_file=tmp_path / "gui-token",
    )
    services = ApplicationServices.create(settings, dry_run=True)
    services.connections.detector = detector
    services.connections.require_discovery_consent = True
    services.connections.clock = lambda: NOW
    services.executors.clock = lambda: NOW
    services.usage.plans = lambda: {"apps": list(state["plans"])}
    services.gui_settings.set_app_discovery("accepted")
    token = ensure_token(settings.gui_token_file)
    client = TestClient(create_app(services=services), base_url="http://localhost")
    return SimpleNamespace(
        services=services,
        client=client,
        headers={"Authorization": f"Bearer {token}"},
        state=state,
    )


def _activate(services: ApplicationServices, executor_id: str) -> None:
    asked = services.executor_activations.request(executor_id)
    services.user_approvals.decide(asked["approval_id"], "approve")
    services.executor_activations.activate(executor_id, asked["approval_id"])


def _pause_in_db(services: ApplicationServices, executor_id: str, *, minutes: int = 30) -> None:
    until = (NOW + timedelta(minutes=minutes)).isoformat()
    services.executors._append(
        "executor.paused",
        actor="system:executors",
        ref=executor_id,
        cause="quota or limit reached",
        payload={"executor_id": executor_id, "until": until, "minutes": minutes,
                 "reason": "quota_exhausted", "limit_kind": "usage_limit", "open_ended": False},
    )


def _run_office_draft_node(options_payload: dict) -> dict:
    script = (
        f"const ui = await import({json.dumps((JS / 'i18n.js').as_uri())});\n"
        f"await import({json.dumps((EXT / 'i18n.js').as_uri())});\n"
        "ui.setLanguage('en');\n"
        f"const m = await import({json.dumps((EXT / 'create-model.js').as_uri())});\n"
        "const optionsPayload = JSON.parse(process.env.OPTIONS_PAYLOAD);\n"
        "const office = m.createOfficeDraft({ now: () => 5 });\n"
        "await office.loadOptions(async (path) => (path === m.DRAFT_MODEL_PATH ? null : optionsPayload));\n"
        "office.setText('I run a small bakery and need weekly menus');\n"
        "const who = m.whoView(office.state);\n"
        "const picked = m.chosen(office.state);\n"
        "const body = picked ? m.draftBody(office.state.text, { who: picked }) : null;\n"
        "console.log(JSON.stringify({ choice: office.state.choice, who, picked, body, ready: office.ready() }));\n"
    )
    completed = subprocess.run(
        [NODE, "--input-type=module", "-e", script],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
        env={**__import__("os").environ, "OPTIONS_PAYLOAD": json.dumps(options_payload)},
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout.strip().splitlines()[-1])


# --- Criterion 1: Claude ready with empty model catalog -------------------------------------------------------------------

def test_claude_ready_with_empty_models_is_selectable_in_both_lists_and_server_accepts_launch(tmp_path, monkeypatch):
    world = _make_world(tmp_path)
    try:
        _activate(world.services, "claude_cli")
        world.services.connections.list()

        options_res = world.client.get("/gui/api/composer/options", headers=world.headers)
        assert options_res.status_code == 200
        options = {row["id"]: row for row in options_res.json()["options"]}
        claude_opt = options["claude_cli"]
        assert claude_opt["selectable"] is True
        assert claude_opt["status"] == "available"
        assert claude_opt["enabled"] is True and claude_opt["available"] is True
        assert claude_opt["reason"] is None
        assert claude_opt["models"] == ["opus", "sonnet", "haiku", "fable"]       # EXA-T26: suggested, never required
        assert claude_opt["efforts"] == ["high", "low", "max", "medium", "xhigh"]                    # EXA-T27

        exec_res = world.client.get("/gui/api/composer/executors", headers=world.headers)
        assert exec_res.status_code == 200
        executors = {row["executor_id"]: row for row in exec_res.json()["executors"]}
        assert "claude_cli" in executors
        assert executors["claude_cli"]["available"] is True
        assert executors["claude_cli"]["models"] == claude_opt["models"] and executors["claude_cli"]["own_model"] is True
        assert executors["claude_cli"]["efforts"] == ["high", "low", "max", "medium", "xhigh"]

        # Server accepts launching Claude without a model both in chat launch and office draft.
        launches = []

        def fake_run_task(task_id, executor_id, model=None, effort=None, **kwargs):
            launches.append((task_id, executor_id, model, effort))
            return {"outcome": "submitted", "model": model}

        monkeypatch.setattr(world.services.executors, "run_task", fake_run_task)
        monkeypatch.setattr(world.services.review_requests, "enforces_read_only", lambda executor_id: True)
        monkeypatch.setattr(world.services.envelopes, "get_result", lambda task_id: {
            "summary": "Bakery\nPrepares weekly menus.",
            "decisions": ["A1 | Menu | Weekly menu | private no", "A1 | Dishes | A draft menu"],
            "risks": ["A1 | Never invent prices."],
        })

        chat_launch = post_with_click(
            world.client, world.services, "/gui/api/executors/launch",
            json={"task": "Summarize weekly priorities", "executor_id": "claude_cli", "model": None, "confirmed": True},
            headers=world.headers,
        )
        assert chat_launch.status_code == 200, chat_launch.text

        office_draft = post_with_click(
            world.client, world.services, "/gui/api/offices/draft",
            json={"text": "I run a bakery", "executor_id": "claude_cli"},
            headers=world.headers,
        )
        assert office_draft.status_code == 200, office_draft.text
        assert office_draft.json()["draft"]["name"] == "Bakery"
        assert [(eid, model) for _, eid, model, _ in launches] == [("claude_cli", None), ("claude_cli", None)]
    finally:
        world.client.close()
        world.services.runs.close()


@needs_node
def test_office_draft_model_accepts_claude_without_models_and_omits_model_field(tmp_path):
    world = _make_world(tmp_path)
    try:
        _activate(world.services, "claude_cli")
        world.services.connections.list()
        payload = world.client.get("/gui/api/composer/options", headers=world.headers).json()
        out = _run_office_draft_node(payload)
        assert out["choice"] == "claude_cli"
        assert out["picked"] == {"id": "claude_cli", "name": "Claude", "model": "", "effort": "medium"}
        assert out["body"] == {"text": "I run a small bakery and need weekly menus", "executor_id": "claude_cli", "effort": "medium"}
        assert out["ready"] is True
        assert out["who"]["needsModel"] is False
        assert out["who"]["models"] == ["opus", "sonnet", "haiku", "fable"]
        assert out["who"]["own"] is True and out["who"]["model"] == ""
        assert [(row["value"], row["checked"]) for row in out["who"]["effort"]["efforts"]] == [
            ("low", False), ("medium", True), ("high", False), ("xhigh", False), ("max", False)]
    finally:
        world.client.close()
        world.services.runs.close()


# --- Criterion 2: Claude paused, disabled or without session ---------------------------------------------------------------

def test_claude_not_activated_is_disabled_with_same_reason_as_apps(tmp_path):
    world = _make_world(tmp_path)
    try:
        conn_rows = {row["id"]: row for row in world.services.connections.list()["connections"]}
        options = {row["id"]: row for row in world.client.get("/gui/api/composer/options", headers=world.headers).json()["options"]}
        executors = {row["executor_id"]: row for row in world.client.get("/gui/api/composer/executors", headers=world.headers).json()["executors"]}

        assert options["claude_cli"]["selectable"] is False
        assert options["claude_cli"]["status"] == "blocked"
        assert options["claude_cli"]["reason"] == conn_rows["claude_cli"]["reason"] == "disabled"
        assert options["claude_cli"]["missing_step"] == conn_rows["claude_cli"]["missing_step"] == "enable"
        assert "claude_cli" not in executors
    finally:
        world.client.close()
        world.services.runs.close()


def test_claude_without_session_is_blocked_with_same_reason_as_apps(tmp_path):
    world = _make_world(tmp_path)
    try:
        _activate(world.services, "claude_cli")
        world.state["sessions"]["claude"] = "signed_out"
        world.services.connections._last.pop("claude_cli", None)
        conn_rows = {row["id"]: row for row in world.services.connections.list()["connections"]}
        options = {row["id"]: row for row in world.client.get("/gui/api/composer/options", headers=world.headers).json()["options"]}
        executors = {row["executor_id"]: row for row in world.client.get("/gui/api/composer/executors", headers=world.headers).json()["executors"]}

        assert options["claude_cli"]["selectable"] is False
        assert options["claude_cli"]["status"] == "blocked"
        assert options["claude_cli"]["reason"] == conn_rows["claude_cli"]["reason"] == "session_missing"
        assert options["claude_cli"]["missing_step"] == conn_rows["claude_cli"]["missing_step"] == "session"
        # The chat's list only says that the app is on and not paused; the page crosses it with /gui/api/connections.
        assert executors["claude_cli"]["available"] is True
        connections = {row["id"]: row for row in world.client.get("/gui/api/connections", headers=world.headers).json()["connections"]}
        assert connections["claude_cli"]["available"] is False
        assert connections["claude_cli"]["reason"] == "session_missing"
    finally:
        world.client.close()
        world.services.runs.close()


def test_claude_paused_in_db_or_by_quota_or_activation_is_blocked_in_both_lists(tmp_path):
    world = _make_world(tmp_path)
    try:
        _activate(world.services, "claude_cli")
        world.services.connections.list()  # populates fresh_snapshot() as available=True

        # 1) Paused by executor.paused event even while fresh_snapshot() is still cached.
        _pause_in_db(world.services, "claude_cli")
        options_cached = {row["id"]: row for row in world.client.get("/gui/api/composer/options", headers=world.headers).json()["options"]}
        exec_paused = {row["executor_id"]: row for row in world.client.get("/gui/api/composer/executors", headers=world.headers).json()["executors"]}
        assert options_cached["claude_cli"]["selectable"] is False
        assert options_cached["claude_cli"]["reason"] == "quota_paused"
        assert exec_paused["claude_cli"]["available"] is False

        # After connections refresh, reason matches Apps identically.
        world.services.connections._last.pop("claude_cli", None)
        conn_paused = {row["id"]: row for row in world.services.connections.list()["connections"]}
        options_refreshed = {row["id"]: row for row in world.client.get("/gui/api/composer/options", headers=world.headers).json()["options"]}
        assert options_refreshed["claude_cli"]["selectable"] is False
        assert options_refreshed["claude_cli"]["reason"] == conn_paused["claude_cli"]["reason"] == "quota_paused"

        # 2) Lift DB pause, then hit 100% quota in usage plans.
        world.services.executors.lift_pause("claude_cli", actor="user:gui", reason="test")
        world.state["plans"] = [{"app": "claude", "status": "ok", "windows": [{"window": "weekly", "used_percent": 100}]}]
        world.services.connections._last.pop("claude_cli", None)
        conn_quota = {row["id"]: row for row in world.services.connections.list()["connections"]}
        options_quota = {row["id"]: row for row in world.client.get("/gui/api/composer/options", headers=world.headers).json()["options"]}
        assert conn_quota["claude_cli"]["available"] is False      # what the chat crosses its own list with
        assert options_quota["claude_cli"]["selectable"] is False
        assert options_quota["claude_cli"]["reason"] == conn_quota["claude_cli"]["reason"] == "quota_paused"

        # 3) Activation paused via stop_all -> disabled.
        world.state["plans"] = []
        world.services.executor_activations.stop_all()
        world.services.connections._last.pop("claude_cli", None)
        conn_stopped = {row["id"]: row for row in world.services.connections.list()["connections"]}
        options_stopped = {row["id"]: row for row in world.client.get("/gui/api/composer/options", headers=world.headers).json()["options"]}
        exec_stopped = {row["executor_id"]: row for row in world.client.get("/gui/api/composer/executors", headers=world.headers).json()["executors"]}
        assert options_stopped["claude_cli"]["selectable"] is False
        assert options_stopped["claude_cli"]["reason"] == conn_stopped["claude_cli"]["reason"] == "disabled"
        assert "claude_cli" not in exec_stopped
    finally:
        world.client.close()
        world.services.runs.close()


@needs_node
def test_office_draft_shows_apps_reason_when_claude_is_off_or_no_session(tmp_path):
    world = _make_world(tmp_path)
    try:
        world.services.connections.list()
        off_payload = world.client.get("/gui/api/composer/options", headers=world.headers).json()
        off_out = _run_office_draft_node(off_payload)
        off_row = next(row for row in off_out["who"]["rows"] if row["id"] == "claude_cli")
        assert off_row["usable"] is False
        assert "enable" in off_row["note"].lower()
        assert "not ready yet" not in off_row["note"].lower()

        _activate(world.services, "claude_cli")
        world.state["sessions"]["claude"] = "signed_out"
        world.services.connections._last.pop("claude_cli", None)
        world.services.connections.list()
        no_sess_payload = world.client.get("/gui/api/composer/options", headers=world.headers).json()
        no_sess_out = _run_office_draft_node(no_sess_payload)
        no_sess_row = next(row for row in no_sess_out["who"]["rows"] if row["id"] == "claude_cli")
        assert no_sess_row["usable"] is False
        assert "session" in no_sess_row["note"].lower()
        assert "not ready yet" not in no_sess_row["note"].lower()
    finally:
        world.client.close()
        world.services.runs.close()


def test_an_old_saved_row_does_not_turn_claude_off_after_a_restart(tmp_path):
    world = _make_world(tmp_path, plans=[
        {"app": "claude", "status": "ok", "windows": [{"window": "weekly", "used_percent": 100}]}])
    try:
        _activate(world.services, "claude_cli")
        saved = {row["id"]: row for row in world.services.connections.list()["connections"]}
        assert saved["claude_cli"]["available"] is False
    finally:
        world.client.close()
        world.services.runs.close()

    again = _make_world(tmp_path)                    # a new start: the limit is over and nothing is measured yet
    try:
        rows = {row["executor_id"]: row for row in
                again.client.get("/gui/api/composer/executors", headers=again.headers).json()["executors"]}
        assert rows["claude_cli"]["available"] is True
    finally:
        again.client.close()
        again.services.runs.close()


@pytest.mark.parametrize("connection", [
    {"id": "claude_cli", "measured": False},                                      # nobody measured it yet
    {"id": "claude_cli", "enabled": True},                                        # no word on whether it is available
    {"id": "claude_cli", "enabled": True, "available": False},
    {"id": "codex_cli", "enabled": True, "available": True},                      # another app's row
])
def test_a_connection_that_does_not_say_available_never_counts_as_one(tmp_path, connection):
    world = _make_world(tmp_path)
    try:
        _activate(world.services, "claude_cli")

        def claude(**kwargs):
            rows = composer_options_api.composer_executor_options(world.services.executors, **kwargs)["executors"]
            return next(row for row in rows if row["executor_id"] == "claude_cli")["available"]

        assert claude() is True
        assert claude(connection_rows=[{"id": "claude_cli", "enabled": True, "available": True}]) is True
        assert claude(connection_rows=[connection]) is False
        assert claude(status_by_id={}) is False
    finally:
        world.client.close()
        world.services.runs.close()


# --- Criterion 3: Copilot keeps requiring a model and the other three apps do not change ---------------------------------

def test_copilot_still_requires_a_model_even_when_connected_active_and_unpaused(tmp_path, monkeypatch):
    world = _make_world(tmp_path)
    try:
        _activate(world.services, "copilot_cli")
        monkeypatch.setattr(world.services.connections, "fresh_snapshot", lambda *a, **kw: {"connections": [
            {"id": "copilot_cli", "kind": "executor", "enabled": True, "available": True, "reason": None, "checked_at": NOW.isoformat()},
        ]})
        monkeypatch.setattr(world.services.executors, "_composer_options", lambda: {"executors": [
            {"executor_id": "copilot_cli", "surface": "copilot_cli", "mode": "manual", "available": False,
             "models": [], "efforts": ["low"], "effort_states": {"low": "unverified"},
             "effort_refused": {}, "model_states": {}, "model_refused": []},
        ]})

        options = {row["id"]: row for row in world.client.get("/gui/api/composer/options", headers=world.headers).json()["options"]}
        executors = {row["executor_id"]: row for row in world.client.get("/gui/api/composer/executors", headers=world.headers).json()["executors"]}
        assert options["copilot_cli"]["selectable"] is False
        assert options["copilot_cli"]["reason"] == "executor_unavailable"
        assert executors["copilot_cli"]["available"] is False
    finally:
        world.client.close()
        world.services.runs.close()


def test_other_three_apps_keep_their_behavior_and_runs_uses_common_helper(tmp_path):
    world = _make_world(tmp_path, plans=[
        {"app": "copilot", "status": "ok", "source": {"kind": "copilot_cache"},
         "windows": [{"window": "monthly", "used_percent": 40, "state": "ok"}]},
        {"app": "antigravity", "status": "ok",
         "windows": [{"window": "weekly", "used_percent": 20, "state": "ok"}]},
    ])
    try:
        for app_id in ("codex_cli", "copilot_cli", "antigravity_cli"):
            _activate(world.services, app_id)
        world.services.connections.list()

        options = {row["id"]: row for row in world.client.get("/gui/api/composer/options", headers=world.headers).json()["options"]}
        executors = {row["executor_id"]: row for row in world.client.get("/gui/api/composer/executors", headers=world.headers).json()["executors"]}
        raw = {row["executor_id"]: row for row in world.services.executors._composer_options()["executors"]}

        for app_id in ("codex_cli", "copilot_cli", "antigravity_cli"):
            assert options[app_id]["selectable"] is True
            # MOD-T10: the same models, with the one a chat starts with first; none is retired while the app gave no list.
            assert sorted(options[app_id]["models"]) == sorted(raw[app_id]["models"]) and len(options[app_id]["models"]) > 0
            assert executors[app_id] == {**raw[app_id], "models": options[app_id]["models"], "model_retired": []}

        # Common helper in composer_options_api directly drives the result.
        direct = {row["executor_id"]: row for row in composer_options_api.composer_executor_options(
            world.services.executors)["executors"]}
        assert direct == executors
    finally:
        world.client.close()
        world.services.runs.close()
