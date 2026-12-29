# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""OFA-T22: office app work, delivery notices, names, and internal group retirement."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR
from multiagent.run_request import RunRequest
from multiagent.services.errors import ServiceError
from multiagent.services.app_draft import AppDraftServices
from multiagent.services.office_draft import OfficeDraftServices
from test_ofa_t15 import PROPOSAL, approved, waiting, world  # noqa: F401
from test_tasks_api import PLAN


def test_working_is_background_and_delivery_is_new_pending(world):
    run_id = waiting(world)
    run = world.services.runs.get(run_id)
    world.services.office_app_step._remember(run_id, state="working", step_id=run["waiting_step"],
                                            attempt=run["waiting_attempt"])
    pending = world.client.get("/gui/api/pending", headers=world.headers).json()["items"]
    background = world.client.get("/gui/api/pending/background", headers=world.headers).json()["items"]
    assert not any(item["id"] == "run:" + run_id for item in pending)
    assert sum(item["id"] == "run:" + run_id for item in background) == 1

    world.services.office_app_step._remember(run_id, state="failed", reason="app_unavailable")
    assert any(item["id"] == "run:" + run_id for item in
               world.client.get("/gui/api/pending", headers=world.headers).json()["items"])

    delivered, _ = approved(world, run_id, {"executor_id": "claude_cli"})
    assert delivered.json()["reason"] == ""
    item = next(item for item in world.client.get("/gui/api/pending", headers=world.headers).json()["items"]
                if item["id"] == "run:" + run_id)
    assert item["reason_code"] == "review"
    assert item["attempt"] == 1


def test_office_run_list_uses_area_name(world):
    run_id = waiting(world)
    second = {**PROPOSAL, "name": "Second office", "areas": [{**PROPOSAL["areas"][0], "name": "Numbers"}]}
    world.services.offices.import_zip(OfficeDraftServices(world.services).package_bytes(second), actor="user:local")
    other = world.services.runs.create(RunRequest(workflow_id="draft", project_name="Pilot",
                                                   inputs={"request": "A second text."}),
                                           bundle="second-office__numbers")
    rows = world.client.get("/gui/api/runs", headers=world.headers).json()
    row = next(row for row in rows if row["id"] == run_id)
    assert row["display_name"] == "Pilot office · Writing"
    assert next(row for row in rows if row["id"] == other["id"])["display_name"] == "Second office · Numbers"


def test_the_offices_are_read_once_for_a_list_of_runs(world, monkeypatch):
    first = waiting(world)
    for index in range(3):
        world.services.runs.create(RunRequest(workflow_id="draft", project_name="Pilot",
                                              inputs={"request": f"Text {index}."}),
                                   bundle=world.services.runs.get(first)["bundle"])
    real, calls = world.services.offices.list, []
    monkeypatch.setattr(world.services.offices, "list", lambda: calls.append(1) or real())
    rows = world.client.get("/gui/api/runs", headers=world.headers).json()
    assert [row["display_name"] for row in rows] == ["Pilot office · Writing"] * 4
    assert len(calls) == 1
    world.client.get("/gui/api/pending", headers=world.headers)
    assert len(calls) == 2
    monkeypatch.setattr(world.services.offices, "list", lambda: (_ for _ in ()).throw(OSError("unreadable")))
    rows = world.client.get("/gui/api/runs", headers=world.headers).json()
    assert len(rows) == 4 and not any("display_name" in row for row in rows)


def test_draft_group_is_retired_after_delivery(world):
    run_id = waiting(world)
    delivered, _ = approved(world, run_id, {"executor_id": "claude_cli"})
    assert delivered.json()["reason"] == ""
    groups = [group for group in world.services.tasks.list_groups() if group["id"].startswith("OfficeStep-")]
    assert len(groups) == 1
    assert groups[0]["lifecycle_state"] == "closed"


@pytest.mark.parametrize("outcome,reason", [({"outcome": "timeout"}, "timeout"),
                                            ({"outcome": "failed"}, "app_unavailable")])
def test_draft_group_is_retired_after_failure(world, outcome, reason):
    run_id = waiting(world)
    world.outcome.clear()
    world.outcome.update(outcome)
    response, _ = approved(world, run_id, {"executor_id": "claude_cli"})
    assert response.json()["reason"] == reason
    groups = [group for group in world.services.tasks.list_groups() if group["id"].startswith("OfficeStep-")]
    assert len(groups) == 1 and groups[0]["lifecycle_state"] == "closed"


def test_draft_group_is_retired_after_cancel(world, monkeypatch):
    run_id = waiting(world)
    def cancel_during_app(*args, **kwargs):
        world.services.runs.cancel(run_id)
        return {"outcome": "cancelled"}
    monkeypatch.setattr(world.services.executors, "run_task", cancel_during_app)
    response, _ = approved(world, run_id, {"executor_id": "claude_cli"})
    assert response.json()["reason"] == "run_changed"
    groups = [group for group in world.services.tasks.list_groups() if group["id"].startswith("OfficeStep-")]
    assert len(groups) == 1 and groups[0]["lifecycle_state"] == "closed"


def test_empty_group_is_retired_if_task_creation_fails(world, monkeypatch):
    original = ServiceError("invalid_state", "Synthetic setup failure", status=409)
    def fail_creation(*args, **kwargs):
        raise original
    monkeypatch.setattr(world.services.tasks, "create_task", fail_creation)
    with pytest.raises(ServiceError) as caught:
        AppDraftServices(world.services)._one("claude_cli", None, "text", "objective", "Draft",
                                          "OfficeDraft-", 10, None, None)
    assert caught.value is original
    groups = [group for group in world.services.tasks.list_groups() if group["id"].startswith("OfficeDraft-")]
    assert len(groups) == 1 and groups[0]["lifecycle_state"] == "closed"


def test_retire_group_only_when_empty_or_all_cancelled(world):
    tasks = world.services.tasks
    tasks.create_group("retire-empty", "Empty", actor="test", authorized=True)
    closed = tasks.retire_group("retire-empty", actor="test", cause="finished")
    assert closed["lifecycle_state"] == "closed"
    before = [event for event in tasks.events() if event["type"] == "group.lifecycle_changed"
              and event.get("group_id") == "retire-empty"]
    assert before[0]["actor"] == "test" and before[0]["cause"] == "finished"
    assert before[0]["payload"]["from"] == "open" and before[0]["payload"]["to"] == "closed"
    assert before[0]["payload"]["revision"] == closed["revision"]
    tasks.retire_group("retire-empty", actor="test", cause="again")
    after = [event for event in tasks.events() if event["type"] == "group.lifecycle_changed"
             and event.get("group_id") == "retire-empty"]
    assert len(before) == len(after) == 1

    tasks.create_group("retire-live", "Live", actor="test", authorized=True)
    tasks.create_task("retire-live", "retire-task", "Task", actor="test")
    tasks.create_task("retire-live", "retire-task-two", "Task two", actor="test")
    with pytest.raises(ServiceError) as error:
        tasks.retire_group("retire-live", actor="test", cause="too early")
    assert error.value.status == 409
    assert tasks.get_group("retire-live")["lifecycle_state"] == "open"
    assert not [event for event in tasks.events(group_id="retire-live") if event["type"] == "group.lifecycle_changed"]
    tasks.transition("retire-task", "cancel", actor="test", cause="done")
    with pytest.raises(ServiceError):
        tasks.retire_group("retire-live", actor="test", cause="one still lives")
    tasks.transition("retire-task-two", "cancel", actor="test", cause="done")
    assert tasks.retire_group("retire-live", actor="test", cause="done")["lifecycle_state"] == "closed"

    tasks.create_group("retire-submitted", "Submitted", actor="test", authorized=True)
    tasks.create_task("retire-submitted", "submitted-task", "Task", actor="test")
    for action in ("claim", "start", "submit"):
        tasks.transition("submitted-task", action, actor="agent:test")
    with pytest.raises(ServiceError) as error:
        tasks.retire_group("retire-submitted", actor="test", cause="too early")
    assert error.value.status == 409
    assert tasks.get_group("retire-submitted")["lifecycle_state"] == "open"

    with pytest.raises(ServiceError) as error:
        tasks.retire_group("missing-retire", actor="test", cause="missing")
    assert error.value.status == 404


def test_project_and_activities_groups_cannot_be_retired(world):
    tasks = world.services.tasks
    plan = world.services.projects.plan(PLAN, key="retire")
    project = world.services.projects.create(PLAN, key="retire", plan_sha256=plan["plan_sha256"], actor="user:test")
    group = next(group for group in tasks.list_groups() if group.get("project_id") == project["id"])
    with pytest.raises(ServiceError) as error:
        tasks.retire_group(group["id"], actor="test", cause="not mine")
    assert error.value.status == 409
    assert tasks.get_group(group["id"])["lifecycle_state"] == "open"

    with tasks.store.transaction() as conn:
        tasks.store.insert_group(conn, "activities-retire", "Activities", actor="test", kind="activities")
    with pytest.raises(ServiceError) as error:
        tasks.retire_group("activities-retire", actor="test", cause="not mine")
    assert error.value.status == 409
    assert tasks.get_group("activities-retire")["lifecycle_state"] == "open"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_notice_key_and_simple_task_filter():
    pending = (STATIC_DIR / "js" / "pending-model.js").as_uri()
    sidebar = (STATIC_DIR / "js" / "sidebar-model.js").as_uri()
    task_model = (STATIC_DIR / "extensions" / "tasks" / "model.js").as_uri()
    script = f'''
      import {{ pendingIds, newlyPending }} from {json.dumps(pending)};
      import {{ runItems, matches }} from {json.dumps(sidebar)};
      import {{ visibleGroups }} from {json.dumps(task_model)};
      const first = [{{id:"run:1", type:"run", reason_code:"execute_step", attempt:1}}];
      const next = [{{id:"run:1", type:"run", reason_code:"review", attempt:1}}];
      const seen = pendingIds(first);
      const groups = [{{id:"OfficeStep-a"}}, {{id:"OfficeDraft-a"}}, {{id:"OfficeReview-a"}}, {{id:"normal"}}];
      console.log(JSON.stringify({{
        once:newlyPending(next, seen, true, "granted").length,
        twice:newlyPending(next, pendingIds(next), true, "granted").length,
        title:runItems([{{id:"1", workflow_id:"draft", display_name:"Pilot office · Writing", status:"waiting_human"}}])[0].title,
        attention:runItems([{{id:"1", workflow_id:"draft", display_name:"Pilot office · Writing", status:"waiting_human", app_step_working:true}}])[0].attention,
        workingDetail:runItems([{{id:"1", workflow_id:"draft", display_name:"Pilot office · Writing", status:"waiting_human", app_step_working:true}}])[0].detail,
        runningDetail:runItems([{{id:"1", workflow_id:"draft", status:"running"}}])[0].detail,
        search:matches(runItems([{{id:"1", workflow_id:"draft", display_name:"Pilot office · Writing", status:"waiting_human"}}])[0], "Writing"),
        simple:visibleGroups(groups, true).map(g=>g.id),
        advanced:visibleGroups(groups, false).map(g=>g.id),
        failedAgain:newlyPending(first, pendingIds([]), true, "granted").length,
      }}));
    '''
    done = subprocess.run([shutil.which("node"), "--input-type=module"], input=script,
                          text=True, capture_output=True, encoding="utf-8", cwd=STATIC_DIR)
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result == {"once": 1, "twice": 0, "title": "Pilot office · Writing", "attention": False,
                      "search": True, "workingDetail": result["runningDetail"], "runningDetail": result["runningDetail"],
                      "simple": ["normal"], "advanced": ["OfficeStep-a", "OfficeDraft-a", "OfficeReview-a", "normal"], "failedAgain": 1}
