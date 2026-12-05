# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""The run thread is a read-only projection of persisted run events."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.gui.token import ensure_token
from multiagent.services import ApplicationServices

BUNDLE = Path(__file__).parent / "fixtures" / "bundles" / "spec_review"


@pytest.fixture
def env(tmp_path):
    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False, mock_mode=True,
                        max_llm_calls=4, gemini_api_key="", openai_api_key="", openai_enabled=False,
                        gui_token_file=tmp_path / "gui-token")
    services = ApplicationServices.create(settings, bundles={"team": BUNDLE}, dry_run=True)
    token = ensure_token(settings.gui_token_file)
    with TestClient(create_app(services=services), base_url="http://localhost") as client:
        yield SimpleNamespace(client=client, services=services, token=token)
    services.runs.close()


def get(env, run_id, **params):
    return env.client.get(f"/gui/api/threads/runs/{run_id}", params=params,
                          headers={"Authorization": f"Bearer {env.token}"})


def create(env):
    response = env.client.post("/gui/api/runs", headers={"Authorization": f"Bearer {env.token}"}, json={
        "workflow_id": "social_post", "project_name": "Thread test",
        "inputs": {"topic": "Cats", "platform": "Instagram", "audience": "Teams", "instructions": "Plain"},
        "execution_mode": "auto"})
    assert response.status_code == 202, response.text
    return response.json()["id"]


def entries(env, run_id):
    response = get(env, run_id)
    assert response.status_code == 200, response.text
    return response.json()["entries"]


def test_office_area_names_are_available_to_the_thread(monkeypatch):
    from multiagent.gui import threads_api

    services = SimpleNamespace(
        definitions=SimpleNamespace(read_workflow=lambda *args, **kwargs: {"description": "Weekly plan", "steps": []}),
        offices=SimpleNamespace(list=lambda: [{"name": "Bakery", "areas": [
            {"bundle": "bakery__inventory", "name": "Inventory"}]}]),
    )
    monkeypatch.setattr(threads_api, "run_view", lambda *args: {
        "steps": [], "project_name": "", "project_id": None, "project_title": None, "execution_mode": "auto"})
    run = {"id": "r1", "workflow_id": "weekly_plan", "bundle": "bakery__inventory", "status": "running",
           "events": [{"id": 1, "seq": 1, "ts": "now", "event_type": "workflow_started", "payload": {}}],
           "request": {}, "artifacts": []}
    launch = threads_api.build_thread(services, run)["entries"][0]
    assert launch["office_title"] == "Bakery"
    assert launch["area_title"] == "Inventory"
    assert launch["conversation_title"] == "Bakery · Inventory"


def test_review_thread_and_incremental_cursor(env):
    run_id = create(env)
    initial = get(env, run_id).json()
    assert [entry["kind"] for entry in initial["entries"]] == ["launched"]
    launch = initial["entries"][0]
    assert (launch["workflow_id"], launch["project_name"], launch["execution_mode"]) == (
        "social_post", "Thread test", "auto")
    assert launch["conversation_title"] == "Thread test"
    assert launch["workflow_title"]
    assert env.services.system.worker.process_once()
    reply = get(env, run_id, after=initial["cursor"]).json()
    assert reply["cursor"] > initial["cursor"]
    assert all(item["seq"] > initial["cursor"] for item in reply["entries"])
    assert [item["seq"] for item in reply["entries"]] == sorted(item["seq"] for item in reply["entries"])
    step = next(item for item in reply["entries"] if item["kind"] == "step")
    assert step["step_id"] == "create" and step["status"] == "completed"
    assert step["actor_label"]
    assert step["executor"]["kind"] == "model"
    waiting = next(item for item in reply["entries"] if item["kind"] == "waiting")
    assert waiting["reason"] == "review"
    assert waiting["decision"]["actions"] == ["approve", "changes", "reject"]
    assert waiting["decision"]["step_id"] == "create"
    assert get(env, run_id, after=reply["cursor"]).json()["entries"] == []
    env.services.runs.approve(run_id)
    final = get(env, run_id, after=reply["cursor"]).json()["entries"]
    assert len(final) == 1 and final[0]["kind"] == "final" and final[0]["status"] == "completed"
    assert final[0]["output"]


def test_tool_approval_id_and_read_only_action_list(env, monkeypatch):
    run_id = create(env)
    store = env.services.system.store
    store.update_run(run_id, status="waiting_human", waiting_reason="tool_approval",
                     waiting_step="create", waiting_attempt=1)
    store.db.log_event(run_id, "tool_approval_requested", {"step_id": "create", "attempt": 1})
    monkeypatch.setattr("multiagent.gui.runs.pending_tool_approval", lambda run: {
        "permission_request_id": "tpr_test"})
    waiting = entries(env, run_id)[-1]
    assert waiting["decision"] == {"type": "tool_approval", "step_id": "create", "attempt": 1,
                                   "actions": ["approve", "reject"], "permission_request_id": "tpr_test"}


@pytest.mark.parametrize("reason,actions", [
    ("budget_exhausted", ["approve", "reject"]),
    ("budget_cut_approval", ["approve", "reject"]),
    ("escalation_approval", ["approve", "reject"]),
    ("content_review", ["approve", "reject"]),
    ("egress_review", ["approve", "reject"]),
    ("execute_step", ["human-submit", "reject"]),
])
def test_other_wait_reasons(env, reason, actions):
    run_id = create(env)
    store = env.services.system.store
    store.update_run(run_id, status="waiting_human", waiting_reason=reason,
                     waiting_step="create", waiting_attempt=1)
    store.db.log_event(run_id, "call_paused", {"step_id": "create", "attempt": 1,
                                              "waiting_reason": reason})
    waiting = entries(env, run_id)[-1]
    assert waiting["reason"] == reason and waiting["decision"]["actions"] == actions


@pytest.mark.parametrize("status,event,error", [
    ("failed", "workflow_failed", "bad run"),
    ("cancelled", "workflow_cancelled", ""),
    ("rejected", "human_rejected", ""),
])
def test_terminal_messages(env, status, event, error):
    run_id = create(env)
    env.services.system.store.update_run(run_id, status=status, error=error)
    env.services.system.store.db.log_event(run_id, event, {"error": error})
    final = entries(env, run_id)[-1]
    assert final["kind"] == "final" and final["status"] == status
    assert final["error"] == error


def test_inbox_events_and_clean_text(env):
    run_id = create(env)
    store = env.services.system.store
    store.db.log_event(run_id, "user.message", {"message_id": "m1", "kind": "note",
                                                "text": "x" * 2100, "path": "C:/secret"})
    store.db.log_event(run_id, "user.message_consumed", {"message_id": "m1"})
    messages = entries(env, run_id)[1:]
    assert [entry["kind"] for entry in messages] == ["user_message", "message_consumed"]
    assert len(messages[0]["text"]) == 2003 and "C:/secret" not in json.dumps(messages)


def test_missing_run_and_missing_token(env):
    assert get(env, "missing").status_code == 404
    assert env.client.get("/gui/api/threads/runs/missing").status_code == 401
    run_id = create(env)
    assert get(env, run_id, after=-1).status_code == 422


def test_bundle_run_is_read_from_its_own_store(env):
    response = env.client.post("/gui/api/runs", headers={"Authorization": f"Bearer {env.token}"}, json={
        "workflow_id": "spec_review", "bundle": "team", "project_name": "Bundle thread",
        "inputs": {"spec_text": "Synthetic requirement"}})
    assert response.status_code == 202, response.text
    run_id = response.json()["id"]
    launch = entries(env, run_id)[0]
    assert launch["workflow_id"] == "spec_review" and launch["project_name"] == "Bundle thread"


# -------- PRY-T11: the project of a run reaches the view and the launched entry --------
def test_pry_t11_the_run_view_and_the_launched_entry_carry_the_project(tmp_path):
    from multiagent.gui.runs import run_view
    from multiagent.gui.threads_api import build_thread
    from multiagent.run_request import RunRequest
    from test_projects_service import make_project, make_services as make_project_services, plan_doc

    svc = make_project_services(tmp_path / "local")
    try:
        project = make_project(svc, "mkt", plan_doc())
        store = svc.system.store
        on_task = store.create_run(RunRequest(workflow_id="w", project_name="own-name", task_id="mkt-INV-T01"), 4, 300)["id"]
        own = store.create_run(RunRequest(workflow_id="w", project_name="own-name"), 4, 300)["id"]
        for run_id, expected in ((on_task, (project["id"], project["title"])), (own, None)):
            run = svc.runs.get(run_id)
            view = run_view(svc, run)
            launched = next(e for e in build_thread(svc, run)["entries"] if e["kind"] == "launched")
            if expected is None:    # the run's own project: its id and title (the name given at creation)
                expected = (run["project_id"], "own-name")
            assert (view["project_id"], view["project_title"]) == expected
            assert (launched["project_id"], launched["project_title"]) == expected
            assert launched["project_name"] == view["project_name"] == "own-name"
        # a package run without a task gives no id: it would be a link to "not found"
        bundled = {**svc.runs.get(own), "bundle": "pkg"}
        assert run_view(svc, bundled)["project_id"] is None
        assert next(e for e in build_thread(svc, bundled)["entries"] if e["kind"] == "launched")["project_id"] is None
    finally:
        svc.runs.close()


# --- AVZ-T05: every page carries the whole list of steps ----------------------------------------------------------

def test_every_thread_page_carries_the_steps_even_with_a_cursor(env):
    run_id = create(env)
    first = get(env, run_id).json()
    assert isinstance(first["steps"], list) and first["steps"]
    assert all({"id", "state"} <= set(step) for step in first["steps"])
    assert env.services.system.worker.process_once()
    full = get(env, run_id).json()
    assert len(full["entries"]) > 1 and full["steps"] != first["steps"]   # the steps follow the run
    partial = get(env, run_id, after=first["cursor"]).json()
    assert partial["steps"] == full["steps"]                              # the whole list, not a slice
    assert [entry["seq"] for entry in partial["entries"]] == [e["seq"] for e in full["entries"] if e["seq"] > first["cursor"]]
    later = get(env, run_id, after=full["cursor"]).json()
    assert later["steps"] == full["steps"] and later["entries"] == []     # `after` filters only the entries


# -------- RND-T10: the stream cursor is the store-wide event id --------
def test_rnd_t10_stream_cursor_is_the_store_wide_id_of_the_last_event(env):
    from multiagent.gui.events import read_after
    create(env)
    second = create(env)
    assert env.services.system.worker.process_once()
    store = env.services.system.store
    page = get(env, second).json()
    last = store.get_run(second)["events"][-1]
    assert page["stream_cursor"] == last["id"] and page["cursor"] == last["seq"]
    assert page["stream_cursor"] > page["cursor"]   # a second run: its position is below the store-wide id
    assert read_after(store, page["stream_cursor"], run_id=second) == []
    assert get(env, second, after=page["cursor"]).json()["stream_cursor"] == page["stream_cursor"]


def test_rnd_t10_stream_cursor_is_zero_for_a_run_without_events(env, monkeypatch):
    import multiagent.gui.threads_api as module
    run = {"id": "r", "status": "queued", "workflow_id": "w", "events": [], "artifacts": [], "request": {}}
    monkeypatch.setattr(module, "run_view", lambda services, item: {
        "steps": [], "artifacts": [], "project_name": None, "project_id": None, "project_title": None,
        "execution_mode": None})
    page = module.build_thread(env.services, run)
    assert page["stream_cursor"] == 0 and page["cursor"] == 0


def test_rnd_t10_a_bundle_run_gets_the_id_of_its_own_store(env):
    from multiagent.gui.events import read_after
    response = env.client.post("/gui/api/runs", headers={"Authorization": f"Bearer {env.token}"}, json={
        "workflow_id": "spec_review", "bundle": "team", "project_name": "Bundle stream",
        "inputs": {"spec_text": "Synthetic requirement"}})
    assert response.status_code == 202, response.text
    run_id = response.json()["id"]
    page = get(env, run_id).json()
    bundle_store = env.services.runs._find(run_id).store
    assert bundle_store is not env.services.system.store
    assert page["stream_cursor"] >= page["cursor"] >= 1
    assert read_after(bundle_store, page["stream_cursor"], run_id=run_id) == []
    assert read_after(bundle_store, 0, run_id=run_id)[-1]["id"] == page["stream_cursor"]
