# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""PRY-T16a: segmented work progress reads existing tasks, results, and events.

Synthetic data only, in temporary folders, in Mock mode.
"""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.gui.token import ensure_token
from multiagent.services.work_progress import build_work_progress
from multiagent.tasks import labels
from test_projects_service import AGENT, OWNER, authorize, make_project, make_services, plan_doc


@pytest.fixture
def services(tmp_path):
    found = make_services(tmp_path / "local")
    yield found
    found.runs.close()


def test_one_task_is_not_segmented(services):
    services.tasks.create_group("one", "One", actor=OWNER, authorized=True)
    services.tasks.create_task("one", "T1", "Only task", actor=OWNER)
    assert build_work_progress(services, group_id="one") == {"segmented": False}


def test_group_progress_reads_labels_routing_results_and_events(services):
    tasks = services.tasks
    tasks.create_group("work", "Work goal", actor=OWNER, authorized=True)
    for number in range(1, 5):
        tasks.create_task("work", f"T{number}", f"Task {number}", actor=OWNER,
                          objective="PRIVATE TASK PROMPT")
    for task_id in ("T1", "T2", "T3"):
        tasks.transition(task_id, "claim", actor=AGENT)
        tasks.transition(task_id, "start", actor=AGENT)
    services.envelopes.submit_result("T1", {"summary": "A" * 200}, actor=AGENT)
    tasks.transition("T1", "accept", actor=OWNER, cause="reviewed")
    services.envelopes.submit_result("T3", {"summary": "Review this"}, actor=AGENT)
    with tasks.store.transaction() as conn:
        tasks.store.append_event(conn, "executor.routing_selected", actor=AGENT,
                                 group_id="work", task_id="T2",
                                 payload={"executor_id": "codex_cli", "model": "test-model"})
    before = len(tasks.events())
    view = build_work_progress(services, group_id="work")
    assert len(tasks.events()) == before
    assert view["scope"] == {"kind": "group", "id": "work", "title": "Work goal", "authorized": True}
    assert [(item["task_id"], item["key"]) for item in view["segments"]] == [
        ("T1", "done"), ("T2", "doing"), ("T3", "review"), ("T4", "ready")]
    assert view["percent"] == labels.progress_weighted(["accepted", "running", "submitted", "open"])["percent"]
    assert [{key: item[key] for key in ("task_id", "title", "app", "model")} for item in view["now"]] == [
        {"task_id": "T2", "title": "Task 2", "app": "codex_cli", "model": "test-model"}]
    assert view["now"][0]["since"]
    assert [item["task_id"] for item in view["next"]] == ["T4"]
    assert [item["task_id"] for item in view["for_you"]["reviews"]] == ["T3"]
    assert view["notes"] == {"T1": "A" * 160, "T3": "Review this"}
    assert view["goal"] == "Work goal"
    assert view["last_change"]["seq"] == tasks.events(group_id="work")[-1]["seq"]
    assert "PRIVATE TASK PROMPT" not in str(view)


def test_unauthorized_group_has_approval_and_unauthorized_segments(services):
    services.tasks.create_group("held", "Needs approval", actor=OWNER, authorized=False)
    for number in range(2):
        services.tasks.create_task("held", f"H{number}", f"Task {number}", actor=OWNER)
    view = build_work_progress(services, group_id="held")
    assert all(item["unauthorized"] for item in view["segments"])
    assert view["for_you"]["approvals"] == [{"group_id": "held", "title": "Needs approval"}]


def test_project_reuses_its_weighted_progress_across_stages(services):
    doc = plan_doc(stages=[
        {"code": "AA", "title": "First", "tasks": [{"id": "T01", "title": "First task"}]},
        {"code": "BB", "title": "Second", "tasks": [{"id": "T02", "title": "Second task"}]},
    ])
    make_project(services, doc=doc)
    authorize(services, "mkt-AA", "mkt-BB")
    view = build_work_progress(services, project_id="mkt")
    assert [item["task_id"] for item in view["segments"]] == ["mkt-AA-T01", "mkt-BB-T02"]
    assert view["percent"] == services.projects.get("mkt")["progress_weighted"]["percent"]


def test_route_requires_token_and_exactly_one_scope(services):
    services.tasks.create_group("work", "Work", actor=OWNER, authorized=True)
    for number in range(2):
        services.tasks.create_task("work", f"T{number}", f"Task {number}", actor=OWNER)
    token = ensure_token(services.system.settings.gui_token_file)
    with TestClient(create_app(services=services), base_url="http://localhost") as client:
        path = "/gui/api/work-progress"
        assert client.get(path, params={"group": "work"}).status_code == 401
        auth = {"Authorization": f"Bearer {token}"}
        assert client.get(path, headers=auth).status_code == 422
        assert client.get(path, params={"group": "work", "project": "mkt"}, headers=auth).status_code == 422
        before = len(services.tasks.events())
        response = client.get(path, params={"group": "work"}, headers=auth)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.json()["segmented"] is True
        assert len(services.tasks.events()) == before


def test_large_group_caps_segments_without_losing_total_progress(services):
    services.tasks.create_group("large", "Large", actor=OWNER, authorized=True)
    for number in range(301):
        services.tasks.create_task("large", f"T{number:03}", f"Task {number}", actor=OWNER)
    started = time.monotonic()
    view = build_work_progress(services, group_id="large")
    assert time.monotonic() - started < 1
    assert len(view["segments"]) == 300 and view["truncated"] is True
    assert view["percent"] == 0


def test_running_task_without_route_or_result(services):
    tasks = services.tasks
    tasks.create_group("bare", "Bare", actor=OWNER, authorized=True)
    for number in range(1, 3):
        tasks.create_task("bare", f"B{number}", f"Task {number}", actor=OWNER)
        tasks.transition(f"B{number}", "claim", actor=AGENT)
        tasks.transition(f"B{number}", "start", actor=AGENT)
    view = build_work_progress(services, group_id="bare")
    assert {item["task_id"]: (item["app"], item["model"]) for item in view["now"]}["B1"] == (None, None)
    assert view["notes"] == {}
