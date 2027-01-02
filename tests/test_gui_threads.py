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


@pytest.fixture
def office_thread(monkeypatch):
    from multiagent.gui import threads_api

    monkeypatch.setattr(threads_api, "run_view", lambda *args: {
        "steps": [], "project_name": "", "project_id": None, "project_title": None, "execution_mode": "auto"})
    run = {"id": "r1", "workflow_id": "weekly_plan", "bundle": "bakery__inventory", "status": "running",
           "events": [
               {"id": 1, "seq": 1, "ts": "now", "event_type": "workflow_started", "payload": {}},
               {"id": 2, "seq": 2, "ts": "now", "event_type": "step_completed", "payload": {"step_id": "plan"}},
               {"id": 3, "seq": 3, "ts": "now", "event_type": "user.message", "payload": {"text": "Note"}},
           ], "request": {}, "artifacts": []}
    definition = SimpleNamespace(read_workflow=lambda *args, **kwargs: {"steps": []})

    def build(offices, *, after=0):
        return threads_api.build_thread(SimpleNamespace(definitions=definition, offices=offices), run, after=after)

    return build


@pytest.mark.parametrize("after", [2, 3])
def test_office_catalog_is_not_read_without_a_new_launch_or_step(office_thread, after):
    calls = {"get": 0, "list": 0}

    def get_office(office_id):
        calls["get"] += 1
        return {"name": "Bakery", "areas": [{"bundle": "bakery__inventory", "name": "Inventory"}]}

    def list_offices():
        calls["list"] += 1
        return []

    page = office_thread(SimpleNamespace(get=get_office, list=list_offices), after=after)
    assert [entry["kind"] for entry in page["entries"]] == (["user_message"] if after == 2 else [])
    assert calls == {"get": 0, "list": 0}


@pytest.mark.parametrize("after,kind", [(0, "launched"), (1, "step")])
def test_office_thread_prefers_one_get_for_named_entries(office_thread, after, kind):
    calls = {"get": [], "list": 0}

    def get_office(office_id):
        calls["get"].append(office_id)
        return {"name": "Bakery", "areas": [{"bundle": "bakery__inventory", "name": "Inventory"}]}

    def list_offices():
        calls["list"] += 1
        return []

    page = office_thread(SimpleNamespace(get=get_office, list=list_offices), after=after)
    entry = next(entry for entry in page["entries"] if entry["kind"] == kind)
    assert entry["area_title"] == "Inventory"
    if kind == "launched":
        assert entry["office_title"] == "Bakery"
        assert entry["conversation_title"] == "Bakery · Inventory"
    assert calls == {"get": ["bakery"], "list": 0}


@pytest.mark.parametrize("get_result", ["missing", "unrecognized"])
def test_office_thread_uses_list_when_get_cannot_resolve_area(office_thread, get_result):
    calls = {"get": [], "list": 0}

    def get_office(office_id):
        calls["get"].append(office_id)
        if get_result == "missing":
            raise LookupError(office_id)
        return {"name": "Other", "areas": [{"bundle": "bakery__other", "name": "Other"}]}

    def list_offices():
        calls["list"] += 1
        return [{"name": "Bakery", "areas": [{"bundle": "bakery__inventory", "name": "Inventory"}]}]

    page = office_thread(SimpleNamespace(get=get_office, list=list_offices), after=1)
    step = next(entry for entry in page["entries"] if entry["kind"] == "step")
    assert step["area_title"] == "Inventory"
    assert calls == {"get": ["bakery"], "list": 1}


def test_office_thread_uses_list_when_get_is_unavailable(office_thread):
    calls = []

    def list_offices():
        calls.append("list")
        return [{"name": "Bakery", "areas": [{"bundle": "bakery__inventory", "name": "Inventory"}]}]

    page = office_thread(SimpleNamespace(list=list_offices), after=1)
    assert next(entry for entry in page["entries"] if entry["kind"] == "step")["area_title"] == "Inventory"
    assert calls == ["list"]


def test_review_thread_and_incremental_cursor(env):
    run_id = create(env)
    initial = get(env, run_id).json()
    # GUI5-T09: a non-sensitive run with non-empty inputs emits a synthetic user_message before launched on the same seq.
    assert [entry["kind"] for entry in initial["entries"]] == ["user_message", "launched"]
    user, launch = initial["entries"]
    assert user["seq"] == launch["seq"]
    assert user["message_id"] == f"initial:{run_id}:{launch['seq']}"
    assert user["text"] == "Cats\n\nInstagram\n\nTeams\n\nPlain"
    assert all(key not in user["text"] for key in ("topic", "platform", "audience", "instructions"))
    assert user["inputs"] == {"topic": "Cats", "platform": "Instagram", "audience": "Teams", "instructions": "Plain"}
    assert user["input_labels"] == {"topic": "Topic", "platform": "Platform", "audience": "Audience", "instructions": "Instructions"}
    assert (launch["workflow_id"], launch["project_name"], launch["execution_mode"]) == (
        "social_post", "Thread test", "auto")
    assert launch["has_request"] is True
    assert launch["conversation_title"] == "Thread test"
    assert launch["workflow_title"]
    assert env.services.system.worker.process_once()
    reply = get(env, run_id, after=initial["cursor"]).json()
    assert reply["cursor"] > initial["cursor"]
    assert all(item["seq"] > initial["cursor"] for item in reply["entries"])
    assert all(item["kind"] not in {"user_message", "launched"} for item in reply["entries"])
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


@pytest.mark.parametrize("maybe_done", [None, False, True])
def test_tool_approval_id_and_read_only_action_list(env, monkeypatch, maybe_done):
    run_id = create(env)
    store = env.services.system.store
    store.update_run(run_id, status="waiting_human", waiting_reason="tool_approval",
                     waiting_step="create", waiting_attempt=1)
    store.db.log_event(run_id, "tool_approval_requested", {"step_id": "create", "attempt": 1})
    monkeypatch.setattr("multiagent.gui.runs.pending_tool_approval", lambda run: {
        "permission_request_id": "tpr_test", **({} if maybe_done is None else {"maybe_done": maybe_done})})
    waiting = entries(env, run_id)[-1]
    assert waiting["decision"] == {"type": "tool_approval", "step_id": "create", "attempt": 1,
                                   "actions": ["approve", "reject"], "permission_request_id": "tpr_test",
                                   "tool": {"tool_id": "", "summary": "", "impacts": [], "actions": [],
                                            "actions_total": 0, "maybe_done": bool(maybe_done)}}


def test_function_review_carries_declared_input_labels_without_values(env):
    run_id = create(env)
    store = env.services.system.store
    store.update_run(run_id, status="waiting_human", waiting_reason="function_review",
                     waiting_step="create", waiting_attempt=1)
    store.db.log_event(run_id, "function_review_requested", {"step_id": "create", "attempt": 1})
    waiting = entries(env, run_id)[-1]
    assert waiting["reason"] == "function_review"
    assert waiting["inputs"] == {"topic": "Cats", "platform": "Instagram", "audience": "Teams", "instructions": "Plain"}
    assert waiting["input_labels"] == {"topic": "Topic", "platform": "Platform", "audience": "Audience",
                                       "instructions": "Instructions"}
    assert all(value not in json.dumps(waiting["input_labels"]) for value in waiting["inputs"].values())

    from multiagent.gui import threads_api

    run = env.services.runs.get(run_id)
    for hidden_run in ({**run, "data_class": "sensitive"}, {**run, "data_class": "restricted"},
                       {**run, "request": {**(run.get("request") or {}), "sensitive": True}}):
        hidden = threads_api.build_thread(env.services, hidden_run)["entries"][-1]
        assert hidden["reason"] == "function_review"
        assert hidden["inputs"] == {} and hidden["input_labels"] == {} and hidden["prior_outputs"] == {}
        assert "Instagram" not in json.dumps(hidden)


def test_input_labels_keep_only_declared_labels_of_present_inputs():
    from multiagent.gui.threads_api import _input_labels

    declarations = [{"name": "topic", "label": " Topic "}, {"name": "platform"}, {"name": "audience", "label": "  "},
                    {"name": "absent", "label": "Absent"}, "loose", {"label": "No name"}, {"name": "tone", "label": 3}]
    values = {"topic": "Cats", "platform": "Instagram", "audience": "Teams", "tone": "Warm"}
    assert _input_labels(declarations, values) == {"topic": "Topic"}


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


def test_a_budget_wait_gives_the_page_every_reason_with_only_what_it_says(env):
    run_id = create(env)
    store = env.services.system.store
    store.update_run(run_id, status="waiting_human", waiting_reason="budget_cut_approval",
                     waiting_step="create", waiting_attempt=1)
    store.db.log_event(run_id, "call_paused", {
        "step_id": "create", "attempt": 1, "waiting_reason": "budget_cut_approval",
        "request": {"breaches": [
            {"budget_id": "cap", "scope": "month", "provider": None, "project": None, "reason": "over_budget", "amount": 5.0,
             "currency": "USD", "projected": 6.5, "estimated": 1.25, "unknown_count": 0, "used": 6.0, "run_id": run_id,
             "period": "2026-12", "key": "secret fingerprint"},
            {"budget_id": "cap", "scope": "month", "reason": "past_cost_unknown", "unknown_count": 2, "key": "secret fingerprint"},
            "unreadable"]}})
    waiting = entries(env, run_id)[-1]
    assert waiting["budget_breaches"] == [
        {"budget_id": "cap", "scope": "month", "provider": None, "project": None, "reason": "over_budget", "currency": "USD",
         "amount": 5.0, "projected": 6.5, "estimated": 1.25, "unknown_count": 0},
        {"budget_id": "cap", "scope": "month", "provider": None, "project": None, "reason": "past_cost_unknown", "currency": None,
         "amount": None, "projected": None, "estimated": None, "unknown_count": 2}]
    assert "secret fingerprint" not in str(waiting)


@pytest.mark.parametrize("project,shown", [("Thread test", "Autumn fair"), ("p1", "Autumn fair"), ("another", "another")])
def test_the_budget_of_a_project_is_shown_by_its_title(env, monkeypatch, project, shown):
    from multiagent.gui import threads_api

    run_id = create(env)
    store = env.services.system.store
    store.update_run(run_id, status="waiting_human", waiting_reason="budget_cut_approval", waiting_step="create", waiting_attempt=1)
    store.db.log_event(run_id, "call_paused", {
        "step_id": "create", "attempt": 1, "waiting_reason": "budget_cut_approval",
        "request": {"breaches": [{"budget_id": "cap", "scope": "project", "project": project, "reason": "price_unknown"}]}})
    original = threads_api.run_view
    monkeypatch.setattr(threads_api, "run_view",
                        lambda *args: {**original(*args), "project_id": "p1", "project_title": "Autumn fair"})
    assert entries(env, run_id)[-1]["budget_breaches"][0]["project"] == shown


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
    all_entries = entries(env, run_id)
    assert [entry["kind"] for entry in all_entries] == ["user_message", "launched", "user_message", "message_consumed"]
    assert all_entries[0]["message_id"] != "m1"
    messages = all_entries[2:]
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
    launch = next(entry for entry in entries(env, run_id) if entry["kind"] == "launched")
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


def test_initial_request_entry_for_ask_once_and_social_post_and_overlap_cursor(env):
    ask = env.client.post("/gui/api/runs", headers={"Authorization": f"Bearer {env.token}"}, json={
        "workflow_id": "ask_once", "project_name": "Quick question",
        "inputs": {"task": "Explain photosynthesis."}, "execution_mode": "local"})
    assert ask.status_code == 202, ask.text
    ask_id = ask.json()["id"]
    ask_page = get(env, ask_id).json()
    assert [entry["kind"] for entry in ask_page["entries"]] == ["user_message", "launched"]
    ask_user, ask_launch = ask_page["entries"]
    assert ask_user["seq"] == ask_launch["seq"]
    assert ask_user["message_id"] == f"initial:{ask_id}:{ask_launch['seq']}"
    assert ask_user["text"] == "Explain photosynthesis."
    assert ask_user["inputs"] == {"task": "Explain photosynthesis."}
    assert ask_user["input_labels"] == {"task": "Task"}
    assert ask_launch["has_request"] is True
    assert env.services.system.worker.process_once()

    social = env.client.post("/gui/api/runs", headers={"Authorization": f"Bearer {env.token}"}, json={
        "workflow_id": "social_post", "project_name": "Social check",
        "inputs": {"topic": "Cats", "platform": "Instagram", "audience": "Teams",
                   "instructions": "Plain", "research_context": "7 of 10 queries", "strategy_context": ""},
        "execution_mode": "auto"})
    assert social.status_code == 202, social.text
    social_id = social.json()["id"]
    initial = get(env, social_id).json()
    social_user = initial["entries"][0]
    assert social_user["text"] == "Cats\n\nInstagram\n\nTeams\n\nPlain\n\n7 of 10 queries"
    for internal_key in ("topic", "platform", "audience", "instructions", "research_context", "strategy_context"):
        assert internal_key not in social_user["text"]
    assert list(social_user["inputs"]) == ["topic", "platform", "audience", "instructions", "research_context"]
    assert env.services.system.worker.process_once()

    full = get(env, social_id, after=0).json()
    assert full["status"] == "waiting_human"
    assert [entry["kind"] for entry in full["entries"]] == ["user_message", "launched", "step", "waiting"]
    assert full["entries"][-1]["reason"] == "review"
    overlap = get(env, social_id, after=max(0, initial["cursor"] - 1)).json()
    assert overlap["entries"][0]["message_id"] == social_user["message_id"]
    after_initial = get(env, social_id, after=initial["cursor"]).json()
    assert [entry["kind"] for entry in after_initial["entries"]] == ["step", "waiting"]


def test_initial_request_omitted_for_empty_missing_and_sensitive_or_restricted_runs(env):
    from multiagent.gui import threads_api

    sensitive_resp = env.client.post("/gui/api/runs", headers={"Authorization": f"Bearer {env.token}"}, json={
        "workflow_id": "ask_once", "project_name": "Private run",
        "inputs": {"task": "TOP_SECRET_REQUEST"}, "execution_mode": "local", "sensitive": True})
    assert sensitive_resp.status_code == 202, sensitive_resp.text
    sensitive_thread = get(env, sensitive_resp.json()["id"]).json()
    assert [entry["kind"] for entry in sensitive_thread["entries"]] == ["launched"]
    assert "TOP_SECRET_REQUEST" not in json.dumps(sensitive_thread)

    base_run = env.services.runs.get(sensitive_resp.json()["id"])
    for blank_inputs in ({}, {"task": "   "}, {"task": ""}):
        blank_run = {**base_run, "request": {"workflow_id": "ask_once", "inputs": blank_inputs, "sensitive": False}}
        blank_built = threads_api.build_thread(env.services, blank_run)
        assert [entry["kind"] for entry in blank_built["entries"]] == ["launched"]
        assert "has_request" not in blank_built["entries"][0]

    for data_class in ("sensitive", "restricted"):
        tagged = {**base_run, "data_class": data_class,
                  "request": {"workflow_id": "ask_once", "inputs": {"task": "CLASSIFIED_INPUT"}, "sensitive": False}}
        built = threads_api.build_thread(env.services, tagged)
        assert [entry["kind"] for entry in built["entries"]] == ["launched"]
        assert "CLASSIFIED_INPUT" not in json.dumps(built)

    # A run of an office area already carries its area's class (RunServices._tag): each poll reads no office registry.
    area_reads: list[str] = []
    area_services = SimpleNamespace(
        definitions=env.services.definitions,
        projects=env.services.projects,
        offices=SimpleNamespace(list=lambda: [], area_class=lambda bundle: area_reads.append(bundle) or "sensitive"),
    )
    for data_class, shown in (("sensitive", False), ("restricted", False), ("non_sensitive", True)):
        area_run = {**base_run, "bundle": "office__hr", "data_class": data_class,
                    "request": {"workflow_id": "ask_once", "inputs": {"task": "HR_REQUEST"}, "sensitive": False}}
        area_built = threads_api.build_thread(area_services, area_run)
        assert [entry["kind"] for entry in area_built["entries"]] == (
            ["user_message", "launched"] if shown else ["launched"])
        assert ("HR_REQUEST" in json.dumps(area_built)) is shown
    assert area_reads == []


def test_initial_request_text_leaves_out_local_path_inputs(env):
    from multiagent.gui import threads_api

    created = env.client.post("/gui/api/runs", headers={"Authorization": f"Bearer {env.token}"}, json={
        "workflow_id": "ask_once", "project_name": "Path check",
        "inputs": {"task": "Summarize the notes."}, "execution_mode": "local"})
    assert created.status_code == 202, created.text
    base_run = env.services.runs.get(created.json()["id"])
    run = {**base_run, "request": {"workflow_id": "ask_once", "sensitive": False, "inputs": {
        "task": "Summarize the notes.", "source_path": "C:/private/notes.txt", "path": "D:/private/other.txt"}}}
    built = threads_api.build_thread(env.services, run)
    user = built["entries"][0]
    assert user["kind"] == "user_message" and user["text"] == "Summarize the notes."
    assert user["inputs"] == {"task": "Summarize the notes."}
    assert "/private/" not in json.dumps(built)        # _clean drops local-path keys; their values stay out of the text too
