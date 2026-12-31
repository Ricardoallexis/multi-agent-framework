# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""INI-T02: the five steps of «Inicio» and their times, on the server.

``LOCAL_DIR`` is in ``tmp_path``. No real CLI, no network and nobody presses anything: the connection rows come from a
double, the activations from a double of ``active_ids``, and the runs are Mock runs of the example package.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from multiagent.adapters.fake import FakeAdapter
from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.gui.token import ensure_token
from multiagent.run_request import RunRequest
from multiagent.services import ApplicationServices, ServiceError
from multiagent.services.first_run import (FIRST_RUN_FILE, FIRST_RUN_SCHEMA, START_FILE, STEP_TITLES, STEPS,
                                           FirstRunServices)

ACTOR = "user:test"
NOW = datetime(2026, 11, 22, 12, 0, 0, tzinfo=timezone.utc)
CONNECTION_ROW = {"id": "claude_cli", "kind": "executor", "installed": True, "available": True, "reason": None}


def make_settings(tmp_path, *, mock=True) -> Settings:
    return Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False, mock_mode=mock,
                    gemini_api_key="", openai_api_key="", openai_enabled=False,
                    gui_token_file=tmp_path / "gui-token")


class FakeDetector:
    """The shape of ``setup.detect.detect`` with no app found. It never runs anything."""

    def __call__(self, **kwargs):
        return {"contexts": {"packaged_process": {"state": "measured", "apps": []}}}


@pytest.fixture
def env(tmp_path):
    settings = make_settings(tmp_path)
    services = ApplicationServices.create(settings, dry_run=True, adapter_overrides={"ollama": FakeAdapter()})
    services.connections.detector = FakeDetector()
    # The real list() reads the home of whoever runs the tests (session logs, usage files): never in a test.
    services.connections.list = lambda: {"connections": []}
    token = ensure_token(settings.gui_token_file)
    with TestClient(create_app(services=services), base_url="http://localhost") as client:
        yield SimpleNamespace(services=services, settings=settings, client=client, tmp=tmp_path,
                              headers={"Authorization": f"Bearer {token}"}, first_run=services.first_run)
    services.runs.close()


def install_example(env):
    return env.services.installed.install_shipped("general", actor=ACTOR)


def queue_run(env):
    return env.services.runs.create(RunRequest(workflow_id="ask_once", project_name="Prueba",
                                               inputs={"task": "Explica la idea."}), bundle="general")["id"]


def complete_run(env):
    run_id = queue_run(env)
    assert env.services.runs._bundle_runtime("general").worker.process_once()
    assert env.services.runs.get(run_id)["status"] == "completed"
    return run_id


def done(status):
    return {step["id"]: step["done"] for step in status["steps"]}


def test_fresh_install_all_pending(env):
    status = env.first_run.status()
    assert STEP_TITLES["install"] == "Install an office"
    assert status["schema"] == FIRST_RUN_SCHEMA == "maf.first-run/1"
    assert [step["id"] for step in status["steps"]] == list(STEPS)
    assert [step["title"] for step in status["steps"]] == [STEP_TITLES[step] for step in STEPS]
    assert status["pending"] == [step for step in STEPS if step != "activate"] and status["all_done"] is False
    assert next(step for step in status["steps"] if step["id"] == "activate")["applicable"] is False
    assert status["offer_real"] is False and status["mock"] is True and status["times"] == []
    assert all(step["done_at"] is None for step in status["steps"])
    assert status["install_started_at"]


def test_install_step_from_registry(env):
    assert done(env.first_run.status())["install"] is False
    install_example(env)
    status = env.first_run.status()
    assert done(status)["install"] is True
    step = status["steps"][STEPS.index("install")]
    assert step["done_at"] and [item["id"] for item in status["times"]] == ["install"]
    assert "install" not in status["pending"]


def test_install_step_from_office_registry(env):
    assert done(env.first_run.status())["install"] is False
    env.services.offices.install_example(actor=ACTOR, channel="test")
    status = env.first_run.status()
    assert done(status)["install"] is True
    assert status["steps"][STEPS.index("install")]["done_at"]
    assert "install" not in status["pending"]


def test_try_mock_needs_completed_run_with_document(env):
    install_example(env)
    queue_run(env)                                           # queued: no result yet, so it does not count
    status = env.first_run.status()
    assert done(status)["try_mock"] is False and status["offer_real"] is False
    assert env.services.runs._bundle_runtime("general").worker.process_once()
    status = env.first_run.status()
    assert done(status)["try_mock"] is True and status["offer_real"] is True


def test_real_run_step_ignores_runs_from_a_mock_process(env):
    install_example(env)
    complete_run(env)
    status = env.first_run.status()
    assert done(status)["try_mock"] is True and done(status)["real_run"] is False
    assert status["mock"] is True and status["models"] == "mock"


def test_runs_before_process_start_do_not_count(env):
    install_example(env)
    complete_run(env)
    later = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    after_restart = FirstRunServices(env.services, started_at=later)
    status = after_restart.status()
    assert done(status)["try_mock"] is False and status["offer_real"] is False
    earlier = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    assert done(FirstRunServices(env.services, started_at=earlier).status())["try_mock"] is True


def test_done_step_stays_done(env):
    install_example(env)
    complete_run(env)
    first = env.first_run.status()
    assert done(first)["try_mock"] is True
    saved = json.loads((env.settings.local_dir / FIRST_RUN_FILE).read_text(encoding="utf-8"))
    assert saved["schema"] == FIRST_RUN_SCHEMA and saved["steps"]["try_mock"]["done_at"]
    assert not list(env.settings.local_dir.glob("*.tmp"))
    later = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    again = FirstRunServices(env.services, started_at=later).status()      # no run counts for this process now
    assert done(again)["try_mock"] is True
    assert {item["id"]: item["done_at"] for item in again["times"]}["try_mock"] == \
        {item["id"]: item["done_at"] for item in first["times"]}["try_mock"]


def test_a_broken_file_reads_as_empty(env):
    (env.settings.local_dir / FIRST_RUN_FILE).write_text("{not json", encoding="utf-8")
    assert env.first_run.status()["pending"] == [step for step in STEPS if step != "activate"]


def test_connect_ignores_mock_double(env):
    # connections.list() has no row for Mock itself: the stand-in is a provider whose adapter is the FakeAdapter double.
    assert isinstance(env.services.system.adapters["ollama"], FakeAdapter)
    env.services.connections.list = lambda: {"connections": [{"id": "ollama", "kind": "model", "available": True,
                                                                "reason": None}]}
    assert done(env.first_run.status())["connect"] is False
    env.services.connections.list = lambda: {"connections": [
        {"id": "ollama", "kind": "model", "available": True, "reason": None}, dict(CONNECTION_ROW)]}   # + a fake CLI
    assert done(env.first_run.status())["connect"] is True


def test_connect_needs_an_available_row(env):
    env.services.connections.list = lambda: {"connections": [{**CONNECTION_ROW, "available": False,
                                                                "reason": "session_missing"}]}
    assert done(env.first_run.status())["connect"] is False


def test_activate_from_active_ids(env):
    assert done(env.first_run.status())["activate"] is False
    env.services.executor_activations.active_ids = lambda: ["codex_cli"]               # the double of the activation
    assert done(env.first_run.status())["activate"] is True


def test_activate_applies_to_detected_cli_but_not_ollama(env):
    env.services.connections.list = lambda: {"connections": [{"id": "ollama", "kind": "model", "available": True},
                                                                {"id": "acp", "kind": "executor", "installed": True}]}
    only_model = env.first_run.status()
    activate = next(step for step in only_model["steps"] if step["id"] == "activate")
    assert activate["applicable"] is False and "activate" not in only_model["pending"]
    assert "Activate it: not applicable" in env.first_run.times_text(only_model)

    env.services.connections.list = lambda: {"connections": [{"id": "claude_cli", "kind": "executor",
                                                                "installed": True, "available": False}]}
    detected = env.first_run.status()
    activate = next(step for step in detected["steps"] if step["id"] == "activate")
    assert activate["applicable"] is True and "activate" in detected["pending"]


def turn_on(env, *ids):
    """The saved activations, so the real ``active_ids`` answers. No program is looked for or started."""
    env.services.executor_activations._write({executor_id: {"fingerprint": {}} for executor_id in ids})
    assert env.services.executor_activations.active_ids() == list(ids)


def executor_rows(env, **installed):
    env.services.connections.list = lambda: {"connections": [
        {"id": executor_id, "kind": "executor", "installed": found, "available": False}
        for executor_id, found in installed.items()]}


def activate_step(status):
    return next(step for step in status["steps"] if step["id"] == "activate")


def test_an_app_that_only_talks_live_is_not_one_activated_for_jobs(env):
    """AGE-T02: a live conversation does no jobs, so the step waits for an app that does."""
    executor_rows(env, codex_cli=True, codex_acp=True)
    turn_on(env, "codex_acp")
    status = env.first_run.status()
    assert activate_step(status)["done"] is False and activate_step(status)["applicable"] is True
    assert "activate" in status["pending"] and status["all_done"] is False
    saved = json.loads((env.settings.local_dir / FIRST_RUN_FILE).read_text(encoding="utf-8"))
    assert "activate" not in saved["steps"]                                     # nothing is kept as done by mistake
    turn_on(env, "codex_cli", "codex_acp")
    status = env.first_run.status()
    assert activate_step(status)["done"] is True and "activate" not in status["pending"]


@pytest.mark.parametrize("active", [(), ("codex_acp",)])
def test_only_the_live_way_installed_asks_for_no_activation(env, active):
    """AGE-T02: this computer has no app for jobs, so "Home" does not ask to activate one."""
    executor_rows(env, codex_cli=False, codex_acp=True)
    turn_on(env, *active)
    status = env.first_run.status()
    assert activate_step(status)["done"] is False and activate_step(status)["applicable"] is False
    assert "activate" not in status["pending"]
    assert "Activate it: not applicable" in env.first_run.times_text(status)


def test_completed_mock_without_renderable_document_remains_pending(env, monkeypatch):
    install_example(env)
    complete_run(env)
    def missing_document(_run_id):
        raise ServiceError("not_found", "No document", status=404)
    monkeypatch.setattr(env.services.runs, "document", missing_document)
    assert done(env.first_run.status())["try_mock"] is False


def test_times_from_launcher_start(env):
    install_example(env)
    folder = env.settings.local_dir
    folder.mkdir(parents=True, exist_ok=True)
    (folder / START_FILE).write_text((NOW - timedelta(minutes=3)).isoformat(timespec="seconds"), encoding="utf-8-sig")
    first_run = FirstRunServices(env.services, clock=lambda: NOW)
    status = first_run.status()
    assert status["install_started_at"].startswith("2026-11-22T11:57:00")
    assert status["times"][0]["id"] == "install" and status["times"][0]["minutes"] == 3
    text = first_run.times_text()
    assert "Install an office" in text and "3 min" in text and "pending" in text
    assert STEP_TITLES["real_run"] in text


def test_clock_starts_at_first_status_without_launcher_file(env):
    first_run = FirstRunServices(env.services, clock=lambda: NOW)
    assert first_run.status()["install_started_at"].startswith("2026-11-22T12:00:00")
    later = FirstRunServices(env.services, clock=lambda: NOW + timedelta(minutes=9))
    assert later.status()["install_started_at"].startswith("2026-11-22T12:00:00")      # it stays


def test_set_models_route(env):
    response = env.client.post("/gui/api/settings/models", headers=env.headers, json={"models": "real"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body == {"models": "real", "restart_required": True, "text": "Close this window and reopen the Iniciar launcher"}
    assert env.services.gui_settings.value("models") == "real"
    assert env.client.post("/gui/api/settings/models", headers=env.headers, json={"models": "otro"}).status_code == 422
    back = env.client.post("/gui/api/settings/models", headers=env.headers, json={"models": "mock"})
    assert back.json()["models"] == "mock" and env.services.gui_settings.value("models") == "mock"
    assert env.client.post("/gui/api/settings/models", json={"models": "real"}).status_code in (401, 403)


def test_start_route(env):
    install_example(env)
    response = env.client.get("/gui/api/start", headers=env.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["schema"] == FIRST_RUN_SCHEMA and body["pending"] == ["connect", "try_mock", "real_run"]
    assert "Install an office" in body["times_text"]
    assert env.client.get("/gui/api/start").status_code in (401, 403)


def test_not_in_api_v1(env):
    paths = [getattr(route, "path", "") for route in env.client.app.routes]
    assert not [path for path in paths if path.startswith("/api/v1") and ("first-run" in path or "start" in path)]
    for path in ("/api/v1/start", "/api/v1/first-run", "/api/v1/primer-recorrido"):
        assert env.client.get(path).status_code in (401, 404, 405)


def test_a_run_of_the_same_second_before_the_start_does_not_count(env):
    install_example(env)
    complete_run(env)
    restarted = FirstRunServices(env.services)             # a new process right after: started_at keeps its fractions
    assert done(restarted.status())["try_mock"] is False


# --- UX-T38: who can work now, apart from the steps ------------------------------------------------------------------------

def model_rows(*, ollama=False, measured=True):
    """The three model rows, as ``connections.list()`` gives them; a row nobody measured yet says so."""
    state = {} if measured else {"measured": False}
    return [{"id": identifier, "kind": "model", "available": identifier == "ollama" and ollama, **state}
            for identifier in ("gemini", "openai", "ollama")]


def set_rows(env, *rows):
    env.services.connections.list = lambda: {"connections": list(rows)}


def cli_row(executor_id, **extra):
    return {"id": executor_id, "kind": "executor", "installed": True, "available": False, **extra}


def pause(env, *ids):
    """The saved activations of ``ids``, all paused, as «Turn all off» leaves them."""
    env.services.executor_activations._write({executor_id: {
        "fingerprint": {}, "paused": {"reason": "stopped_by_person", "changes": [], "at": NOW.isoformat()}} for executor_id in ids})
    assert env.services.executor_activations.active_ids() == []


def test_choosing_who_works_goes_before_the_office_the_trial_and_the_real_data():
    assert STEPS == ("connect", "activate", "install", "try_mock", "real_run")


def test_with_nobody_to_work_the_state_is_none(env):
    set_rows(env, *model_rows(), cli_row("claude_cli"))
    status = env.first_run.status()
    assert status["who_can_work"] == "none"
    assert status["pending"] == list(STEPS)                        # the steps are the ones of always: the state travels apart


def test_an_active_app_or_an_available_model_is_ready(env):
    env.services.system.adapters["ollama"] = object()              # a real provider, not the stand-in of the tests
    set_rows(env, *model_rows(ollama=True), cli_row("claude_cli"))
    assert env.first_run.status()["who_can_work"] == "ready"       # a model
    set_rows(env, *model_rows(), cli_row("claude_cli"))
    assert env.first_run.status()["who_can_work"] == "none"        # it is read again each time
    turn_on(env, "claude_cli")
    assert env.first_run.status()["who_can_work"] == "ready"       # an app


def test_the_stand_in_of_the_tests_is_nobody(env):
    set_rows(env, *model_rows(ollama=True))
    assert isinstance(env.services.system.adapters["ollama"], FakeAdapter)
    assert env.first_run.status()["who_can_work"] == "none"


def test_an_app_the_person_added_for_jobs_is_ready_and_paused_like_the_others(env, monkeypatch):
    set_rows(env, *model_rows())
    monkeypatch.setattr(env.services.executor_activations, "active_recipe_ids", lambda: ["recipe_mine"])
    assert env.first_run.status()["who_can_work"] == "ready"
    monkeypatch.setattr(env.services.executor_activations, "active_recipe_ids", lambda: [])
    monkeypatch.setattr(env.services.cli_recipes, "ids", lambda: ["recipe_mine"])
    pause(env, "recipe_mine")
    assert env.first_run.status()["who_can_work"] == "paused"


def test_the_step_of_activating_is_done_with_an_app_that_the_person_added(env, monkeypatch):
    set_rows(env, *model_rows(), cli_row("claude_cli"))            # an included app is there, and it is off
    assert "activate" in env.first_run.status()["pending"]
    monkeypatch.setattr(env.services.executor_activations, "active_recipe_ids", lambda: ["recipe_mine"])
    status = env.first_run.status()
    assert status["who_can_work"] == "ready" and "activate" not in status["pending"]


def test_a_live_conversation_is_nobody_for_jobs(env):
    """AGE-T02: active, available or paused, the live way takes no job."""
    set_rows(env, *model_rows(), cli_row("codex_cli"), cli_row("codex_acp", available=True))
    turn_on(env, "codex_acp")
    assert env.first_run.status()["who_can_work"] == "none"
    pause(env, "codex_acp")
    assert env.first_run.status()["who_can_work"] == "none"


def test_paused_is_said_only_when_nobody_else_can_work(env):
    set_rows(env, *model_rows(), cli_row("claude_cli"), cli_row("codex_cli"))
    pause(env, "claude_cli", "codex_cli")
    assert env.first_run.status()["who_can_work"] == "paused"
    env.services.executor_activations._write({
        "claude_cli": {"fingerprint": {}, "paused": {"reason": "changed", "changes": [], "at": NOW.isoformat()}},
        "codex_cli": {"fingerprint": {}}})
    assert env.first_run.status()["who_can_work"] == "ready"
    pause(env, "claude_cli")
    env.services.system.adapters["ollama"] = object()
    set_rows(env, *model_rows(ollama=True), cli_row("claude_cli"))
    assert env.first_run.status()["who_can_work"] == "ready"


def test_the_saved_activation_says_who_is_on_and_never_the_row_of_its_last_measurement(env):
    """The row of an app is measured once: it still says ``available`` after a pause, until somebody checks the app again."""
    measured = cli_row("claude_cli", enabled=True, available=True, reason=None)
    set_rows(env, *model_rows(), measured)
    turn_on(env, "claude_cli")
    assert env.first_run.status()["who_can_work"] == "ready"
    pause(env, "claude_cli")
    assert env.first_run.status()["who_can_work"] == "paused"
    env.services.executor_activations.deactivate("claude_cli")
    assert env.first_run.status()["who_can_work"] == "none"


def test_an_app_turned_on_by_hand_in_the_catalog_is_ready(env, monkeypatch):
    """docs/EXECUTORS.md: it has no activation, and the row of an app whose session cannot be checked is not ``available``."""
    def catalog(*ids):
        monkeypatch.setattr(env.services.executors, "status", lambda: {"executors": [
            {"executor_id": executor_id, "enabled": executor_id in ids} for executor_id in ("claude_cli", "copilot_cli", "codex_acp")]})

    set_rows(env, *model_rows(), cli_row("copilot_cli", enabled=True, reason="session_unverifiable"))
    catalog("copilot_cli")
    assert env.first_run.status()["who_can_work"] == "ready"
    pause(env, "copilot_cli")                                      # its activation is paused: no launch is let through
    assert env.first_run.status()["who_can_work"] == "paused"
    pause(env)
    catalog("codex_acp")
    assert env.first_run.status()["who_can_work"] == "none"


def test_your_apps_are_paused_is_not_said_while_one_is_on_for_live_conversations(env, monkeypatch):
    set_rows(env, *model_rows(), cli_row("claude_cli"))
    paused = {"fingerprint": {}, "paused": {"reason": "changed", "changes": [], "at": NOW.isoformat()}}
    env.services.executor_activations._write({"claude_cli": paused, "codex_acp": {"fingerprint": {}}})
    assert env.first_run.status()["who_can_work"] == "none"
    env.services.executor_activations._write({"claude_cli": paused})
    assert env.first_run.status()["who_can_work"] == "paused"
    monkeypatch.setattr(env.services.executor_activations, "active_agent_ids", lambda: ["own_agent"])
    assert env.first_run.status()["who_can_work"] == "none"


def test_the_pause_is_said_when_no_step_is_missing_and_nothing_of_it_is_saved(env):
    folder = env.settings.local_dir
    folder.mkdir(parents=True, exist_ok=True)
    (folder / FIRST_RUN_FILE).write_text(json.dumps({"schema": FIRST_RUN_SCHEMA, "install_started_at": NOW.isoformat(),
                                                     "steps": {step: {"done_at": NOW.isoformat()} for step in STEPS}}), encoding="utf-8")
    before = (folder / FIRST_RUN_FILE).read_bytes()
    set_rows(env, *model_rows(), cli_row("claude_cli"))
    pause(env, "claude_cli")
    status = env.first_run.status()
    assert status["pending"] == [] and status["all_done"] is True and status["who_can_work"] == "paused"
    assert (folder / FIRST_RUN_FILE).read_bytes() == before
    assert env.client.get("/gui/api/start", headers=env.headers).json()["who_can_work"] == "paused"


def broken_list():
    raise RuntimeError("the rows cannot be read")


@pytest.mark.parametrize("paused", [(), ("claude_cli",)])
@pytest.mark.parametrize("listed", [broken_list, lambda: {"connections": []},
                                    lambda: {"connections": [*model_rows(measured=False), cli_row("claude_cli")]}])
def test_what_is_not_known_is_unknown_and_the_screen_still_opens(env, listed, paused):
    env.services.connections.list = listed
    pause(env, *paused)
    status = env.first_run.status()
    assert status["who_can_work"] == "unknown" and "connect" in status["pending"]


def test_the_rows_are_read_once_and_not_at_all_when_nothing_asks_for_them(env):
    reads = []
    env.services.connections.list = lambda: reads.append(1) or {"connections": [*model_rows(), cli_row("claude_cli")]}
    env.first_run.status()
    assert len(reads) == 1                                         # the steps and the state share one reading
    env.services.connections.list = lambda: reads.append(1) or {"connections": [cli_row("claude_cli", available=True)]}
    turn_on(env, "claude_cli")
    assert env.first_run.status()["who_can_work"] == "ready" and len(reads) == 2
    assert env.first_run.status()["who_can_work"] == "ready" and len(reads) == 2      # an app is active: the start waits for no reading


def test_the_state_looks_for_nothing_and_turns_nothing_on(env):
    calls = []
    env.services.connections.detector = lambda **kwargs: calls.append(kwargs) or {}
    env.services.executor_activations.detector = env.services.connections.detector
    set_rows(env, *model_rows(), cli_row("claude_cli"))
    pause(env, "claude_cli")
    saved = (env.settings.local_dir / "executors-activados.json").read_bytes()
    env.first_run.status()
    assert calls == [] and (env.settings.local_dir / "executors-activados.json").read_bytes() == saved
