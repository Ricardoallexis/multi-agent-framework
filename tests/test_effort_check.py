# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""EXA-T20c (service and route): «Check efforts», a check of unverified effort levels that only a person starts.

Fake adapters only: nothing real is launched, and the GUI token lives in a temporary folder.
"""
from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.executors.contract import FailureKind, RunStatus
from multiagent.executors.registry import ExecutorRegistry
from multiagent.gui.token import ensure_token
from multiagent.services import ApplicationServices
from multiagent.services.assignment import AssignmentServices
from multiagent.services.effort_check import GROUP_PREFIX, KIND, TIMEOUT_SECONDS
from multiagent.services.user_approvals import HIDDEN_KINDS, KINDS
from test_effort_observed import MODELS, NOW, PROFILE, FakeApp, FakeAppWithoutFlags, _evidence

ROOT = Path(__file__).resolve().parents[1]
BASE = "/gui/api/executors/fake_cli/effort-check"
TERMINAL = {"accepted", "failed", "cancelled"}


class SequencedApp(FakeApp):
    """A fake app whose n-th launch answers ``plans[n]`` (a ``script`` dict); the rest succeed."""

    def __init__(self, adapter_id):
        super().__init__(adapter_id)
        self.plans = []

    def launch(self, request):
        self.script = self.plans[len(self.requests)] if len(self.requests) < len(self.plans) else {}
        return super().launch(request)


def make_world(tmp_path, *, adapter_class=SequencedApp, levels=("low", "medium", "high"), enabled=True):
    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False, mock_mode=True,
                        gemini_api_key="", openai_api_key="", openai_enabled=False,
                        gui_token_file=tmp_path / "gui-token")
    services = ApplicationServices.create(settings)
    catalog = services.system.catalog
    catalog.models = dict(MODELS)
    catalog.routing_profiles = {"economic": dict(PROFILE)}
    adapter = adapter_class("fake_cli")
    declaration = {"surface": "fake_cli", "adapter_id": "fake_cli", "enabled": enabled,
                   "model_support": _evidence("operator_test", "fake-small", "fake-big"),
                   "effort_support": _evidence("vendor_docs", *levels),
                   "noninteractive_launch": _evidence("operator_test", "fake")}
    config = {"version": 1, "executors": {"fake_cli": declaration}, "requirement_map": {}, "data_classifications": {},
              "profiles": {"auto": {"version": 1, "enabled": True, "executor_ids": ["fake_cli"],
                                    "model_routing_profile_id": "economic", "permission_ceiling": []}},
              "operator_boundary": {"operator_id": "ops", "authorized_aliases": ["agent:verified"],
                                    "claim_actor_alias": "agent:verified", "operator_grants": [],
                                    "alias_grants": {"agent:verified": []}}}
    catalog.executor_routing = config
    catalog.executor_routing_valid = True
    services.assignment = AssignmentServices(services, registry=ExecutorRegistry(config, [adapter]))
    services.executors.clock = lambda: NOW
    services.connections._last["fake_cli"] = {"id": "fake_cli", "version": "1.0"}
    token = ensure_token(settings.gui_token_file)
    client = TestClient(create_app(services=services), base_url="http://localhost")
    return SimpleNamespace(services=services, adapter=adapter, client=client,
                           auth={"Authorization": f"Bearer {token}"})


@pytest.fixture
def world(tmp_path):
    instance = make_world(tmp_path)
    yield instance
    instance.client.close()
    instance.services.runs.close()


def get_plan(world, model="fake-small"):
    return world.client.get(BASE, params={"model": model}, headers=world.auth)


def approve(world, model="fake-small", *, actor="user:gui"):
    """Ask for the approval over HTTP and decide it the way the given actor would."""
    asked = world.client.post(BASE + "/approval", json={"model": model}, headers=world.auth)
    assert asked.status_code == 200, asked.text
    approval_id = asked.json()["approval_id"]
    world.services.user_approvals.decide(approval_id, "approve", actor=actor)
    return approval_id


def post_run(world, approval_id, model="fake-small"):
    body = {"model": model}
    if approval_id is not None:
        body["approval_id"] = approval_id
    return world.client.post(BASE + "/run", json=body, headers=world.auth)


def check_tasks(world):
    return [task for task in world.services.tasks.list_tasks() if task["group_id"].startswith(GROUP_PREFIX)]


def reason(response):
    return response.json()["detail"]["details"]["reason"]


# --------------------------------------------------------------------------- criterion 1: the plan launches nothing

def test_the_plan_launches_nothing_and_does_not_measure_the_quota_again(world, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("the quota was measured again")

    monkeypatch.setattr(world.services.usage, "plans", forbidden)
    monkeypatch.setattr(world.services.connections, "list", forbidden)
    monkeypatch.setattr(world.services.connections, "check", forbidden)
    response = get_plan(world)
    assert response.status_code == 200
    body = response.json()
    assert body["levels"] == ["low", "medium", "high"] and body["runs"] == 3 and body["model"] == "fake-small"
    assert "read-only" in body["note"] and "quota" in body["note"] and "folders" in body["note"]
    assert world.adapter.requests == [] and check_tasks(world) == []


def test_the_plan_lists_only_unverified_levels_for_that_model(world):
    world.adapter.plans = [{}]
    approval = approve(world)
    assert post_run(world, approval).status_code == 200            # all three get checked for fake-small
    assert get_plan(world).json()["levels"] == []
    assert get_plan(world, "fake-big").json()["levels"] == ["low", "medium", "high"]


def test_the_plan_shows_the_quota_the_row_already_holds(world):
    world.services.connections._last["fake_cli"]["quota"] = {"status": "ok", "windows": [
        {"window": "weekly", "group": None, "used_percent": 12.5, "resets_at": None},
        {"window": "five_hour", "group": None, "used_percent": 40, "resets_at": None}]}
    quota = get_plan(world).json()["quota"]
    assert quota["known"] is True
    assert quota["text"] == "40 % used (60 % left)" and quota["text_es"] == "40 % usado (queda 60 %)"
    assert {item["window"] for item in quota["windows"]} == {"weekly", "five_hour"}


def test_an_unknown_quota_says_so(world):
    quota = get_plan(world).json()["quota"]
    assert quota["known"] is False and quota["text"] == "quota unknown" and quota["text_es"] == "cupo desconocido"
    world.services.connections._last["fake_cli"]["quota"] = {"status": "ok", "windows": [
        {"window": "weekly", "used_percent": None}]}
    assert get_plan(world).json()["quota"]["text_es"] == "cupo desconocido"


def test_copilot_like_apps_need_an_explicit_model(world):
    response = world.client.get("/gui/api/executors/copilot_cli/effort-check", headers=world.auth)
    assert response.status_code == 422 and "model_required" in response.text and world.adapter.requests == []


def test_the_routes_need_the_gui_token(world):
    assert world.client.get(BASE).status_code == 401
    assert world.client.post(BASE + "/approval", json={}).status_code == 401
    assert world.client.post(BASE + "/run", json={"approval_id": "x"}).status_code == 401
    assert world.client.post(BASE + "/stop", json={}).status_code == 401


# --------------------------------------------------------------------------- criterion 6: who has the check

def test_an_app_that_does_not_pass_the_level_has_no_check(tmp_path):
    other = make_world(tmp_path, adapter_class=FakeAppWithoutFlags)
    try:
        response = other.client.get(BASE, headers=other.auth)
        assert response.status_code == 404 and reason(response) == "effort_check_unavailable"
        assert other.client.post(BASE + "/approval", json={}, headers=other.auth).status_code == 404
    finally:
        other.client.close()
        other.services.runs.close()


def test_an_inactive_app_has_no_check(tmp_path):
    other = make_world(tmp_path, enabled=False)
    try:
        response = other.client.get(BASE, headers=other.auth)
        assert response.status_code == 409 and reason(response) == "executor_disabled"
        assert other.adapter.requests == []
    finally:
        other.client.close()
        other.services.runs.close()


def test_an_unknown_app_has_no_check(world):
    response = world.client.get("/gui/api/executors/claude_cli/effort-check", headers=world.auth)
    assert response.status_code in (404, 409)
    assert world.adapter.requests == []


# --------------------------------------------------------------------------- criterion 2: a run needs a valid approval

def test_a_run_without_an_approval_gives_409_and_launches_nothing(world):
    for approval_id in (None, "", "nope"):
        response = post_run(world, approval_id)
        assert response.status_code == 409 and reason(response) == "approval_required"
    assert world.adapter.requests == [] and check_tasks(world) == []


def test_a_pending_or_rejected_approval_does_not_run(world):
    asked = world.client.post(BASE + "/approval", json={"model": "fake-small"}, headers=world.auth).json()
    pending = post_run(world, asked["approval_id"])
    assert pending.status_code == 409 and reason(pending) == "approval_not_approved"
    world.services.user_approvals.decide(asked["approval_id"], "reject")
    rejected = post_run(world, asked["approval_id"])
    assert rejected.status_code == 409 and reason(rejected) == "approval_not_approved"
    assert world.adapter.requests == []


def test_an_approval_works_once(world):
    approval = approve(world)
    assert post_run(world, approval).status_code == 200
    launches = len(world.adapter.requests)
    again = post_run(world, approval)
    assert again.status_code == 409 and reason(again) == "approval_used"
    assert len(world.adapter.requests) == launches == 3


def test_an_approval_of_another_plan_does_not_run(world):
    approval = approve(world, "fake-small")
    other_model = post_run(world, approval, "fake-big")
    assert other_model.status_code == 409 and reason(other_model) == "approval_other_plan"
    assert world.adapter.requests == []
    # a plan that changed since the person approved (a level was checked meanwhile) is another plan too
    world.adapter.plans = [{}]
    first = approve(world, "fake-big")
    assert post_run(world, first, "fake-big").status_code == 200
    stale = approve(world, "fake-small")
    world.services.executors._observe_effort("fake_cli", "fake-small", "low", "accepted", "1.0")
    changed = post_run(world, stale)
    assert changed.status_code == 409 and reason(changed) == "approval_other_plan"


def test_an_approval_of_another_kind_does_not_run(world):
    other = world.services.user_approvals.request(kind="osv_query", destination="api.osv.dev", location="x",
                                                  sha256="a" * 64)
    world.services.user_approvals.decide(other["id"], "approve")
    response = post_run(world, other["id"])
    assert response.status_code == 409 and reason(response) == "approval_other_plan"
    assert world.adapter.requests == []


@pytest.mark.parametrize("actor", ["agent:codex", "system:watcher", "executor:fake_cli"])
def test_an_approval_decided_by_a_non_person_does_not_run(world, actor):
    approval = approve(world, actor=actor)
    response = post_run(world, approval)
    assert response.status_code == 409 and reason(response) == "approval_not_person"
    assert world.adapter.requests == [] and check_tasks(world) == []
    # and the approval was not spent
    assert world.services.user_approvals.peek(approval)["state"] == "approved"


def test_the_approval_kind_is_hidden_from_the_general_list(world):
    assert KIND in KINDS and KIND in HIDDEN_KINDS
    asked = world.client.post(BASE + "/approval", json={"model": "fake-small"}, headers=world.auth)
    assert asked.status_code == 200
    assert world.services.user_approvals.pending() == []
    assert world.client.get("/gui/api/approvals", headers=world.auth).json()["items"] == []


def test_a_forged_request_cannot_decide_its_own_approval(world):
    asked = world.client.post(BASE + "/approval", json={"model": "fake-small"}, headers=world.auth).json()
    forged = world.client.post(f"/gui/api/approvals/{asked['approval_id']}/decision", headers=world.auth,
                               json={"decision": "approve", "code": "guess"})
    assert forged.status_code in (400, 401, 403, 409, 422)
    assert post_run(world, asked["approval_id"]).status_code == 409
    assert world.adapter.requests == []


# --------------------------------------------------------------------------- criterion 3 and 5: the runs

def test_a_valid_approval_runs_each_level_read_only_without_a_folder(world):
    approval = approve(world)
    response = post_run(world, approval)
    assert response.status_code == 200
    body = response.json()
    assert [item["level"] for item in body["results"]] == ["low", "medium", "high"]
    assert {item["outcome"] for item in body["results"]} == {"accepted"} and body["stopped"] is None
    requests = world.adapter.requests
    assert [request.effort for request in requests] == ["low", "medium", "high"]
    assert {request.model for request in requests} == {"fake-small"}
    assert {request.permission.value for request in requests} == {"read"}
    assert {request.timeout_seconds for request in requests} == {TIMEOUT_SECONDS} == {120}
    assert not any(request.allow_untrusted_workdir for request in requests)
    tasks = check_tasks(world)
    assert len(tasks) == 3
    assert len({task["group_id"] for task in tasks}) == 3          # each level has its own group
    for task in tasks:
        full = world.services.tasks.get_task(task["id"])
        assert re.fullmatch(r"EffortCheck-[0-9a-f]{32}", full["group_id"])
        assert full["file_scope"] == [] and not (full.get("continuity") or {}).get("folder_id")
        assert full["state"] in TERMINAL


def test_the_run_records_through_the_effort_ledger_and_adds_no_event_type(world):
    before = {row["type"] for row in _events(world)}
    approval = approve(world)
    post_run(world, approval)
    after = _events(world)
    new_types = {row["type"] for row in after} - before
    assert "executor.effort_observed" in {row["type"] for row in after}
    assert not [kind for kind in new_types if "effort" in kind and kind != "executor.effort_observed"]
    assert not any("check" in kind for kind in new_types)
    assert get_plan(world).json()["levels"] == []


def _events(world):
    with world.services.tasks.store.db.connect() as conn:
        return [dict(row) for row in conn.execute("SELECT seq, type, ref FROM team_events")]


def test_the_objective_is_fixed_and_carries_nothing_of_the_person(world):
    approval = approve(world)
    post_run(world, approval)
    objectives = {world.services.tasks.get_task(task["id"])["objective"] for task in check_tasks(world)}
    assert len(objectives) == 1 and "result envelope" in next(iter(objectives))


def test_a_level_the_app_refuses_is_rejected_and_the_check_goes_on(world):
    world.adapter.plans = [{}, {"status": RunStatus.FAILED, "session": None, "failure_kind": FailureKind.OTHER,
                               "stderr": "error: reasoning effort 'medium' is not supported by this model"}, {}]
    body = post_run(world, approve(world)).json()
    assert [(item["level"], item["outcome"]) for item in body["results"]] == [
        ("low", "accepted"), ("medium", "rejected"), ("high", "accepted")]
    assert body["stopped"] is None and len(world.adapter.requests) == 3


def test_a_failure_that_says_nothing_about_the_level_is_no_result(world):
    world.adapter.plans = [{"status": RunStatus.FAILED, "session": None, "failure_kind": None,
                            "stderr": "something else broke"}]
    body = post_run(world, approve(world)).json()
    assert body["results"][0] == {"level": "low", "outcome": "no_result"}
    assert body["stopped"] is None and len(world.adapter.requests) == 3


# --------------------------------------------------------------------------- criterion 4: a limit stops the check

def test_a_limit_at_the_second_level_stops_the_third_and_leaves_no_task_waiting(world):
    world.adapter.plans = [{}, {"status": RunStatus.QUOTA_EXHAUSTED, "session": None,
                               "failure_kind": FailureKind.PLAN_LIMIT, "stderr": "usage limit reached"}]
    response = post_run(world, approve(world))
    assert response.status_code == 200
    body = response.json()
    assert [item["outcome"] for item in body["results"]] == ["accepted", "no_result", "not_run"]
    assert body["stopped"] == {"reason": "limit"}
    assert len(world.adapter.requests) == 2
    tasks = check_tasks(world)
    assert len(tasks) == 2                                          # no group or task was made for the third level
    assert all(world.services.tasks.get_task(task["id"])["state"] in TERMINAL for task in tasks)
    assert not [task for task in tasks if task["status"] in ("paused", "running", "ready", "submitted", "claimed")]


def test_stop_ends_the_check_before_the_next_level(world):
    original = world.adapter.launch

    def launch_then_stop(request):
        result = original(request)
        world.client.post(BASE + "/stop", json={}, headers=world.auth)
        return result

    world.adapter.launch = launch_then_stop
    body = post_run(world, approve(world)).json()
    assert [item["outcome"] for item in body["results"]] == ["accepted", "not_run", "not_run"]
    assert body["stopped"] == {"reason": "stopped_by_person"} and len(world.adapter.requests) == 1


def test_stop_with_no_check_running_does_nothing(world):
    response = world.client.post(BASE + "/stop", json={}, headers=world.auth)
    assert response.status_code == 200 and response.json()["stopping"] is False
    assert world.adapter.requests == []


# --------------------------------------------------------------------------- criterion 9: the launches list

def test_the_launches_list_does_not_show_the_check_tasks(world):
    post_run(world, approve(world))
    assert len(check_tasks(world)) == 3
    launches = world.client.get("/gui/api/executors/launches", headers=world.auth).json()["launches"]
    assert launches == []
    assert not [item for item in launches if "effort" in item["task_id"]]


def test_the_check_tasks_are_never_resumed_by_continuity(world):
    world.adapter.plans = [{"status": RunStatus.QUOTA_EXHAUSTED, "session": None,
                            "failure_kind": FailureKind.PLAN_LIMIT, "stderr": "usage limit reached"}]
    post_run(world, approve(world))
    done = world.services.executors.resume_met()
    assert not done.get("resumed") and len(world.adapter.requests) == 1


# --------------------------------------------------------------------------- criterion 8: nothing else calls it

def test_no_watcher_schedule_flow_or_resume_module_imports_effort_check():
    importers = []
    for path in (ROOT / "multiagent").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if re.search(r"(?m)^\s*(?:from|import)\s+[\w.]*\beffort_check\b|\bEffortCheckServices\b", text):
            importers.append(path.relative_to(ROOT).as_posix())
    allowed = {"multiagent/services/effort_check.py", "multiagent/gui/effort_check_api.py"}
    assert set(importers) <= allowed, importers


def test_the_service_is_not_on_the_application_facade_or_the_public_api(world):
    assert not hasattr(world.services, "effort_check")
    routes = {getattr(route, "path", "") for route in world.client.app.routes}
    assert not [path for path in routes if "effort-check" in path and not path.startswith("/gui/api/")]
