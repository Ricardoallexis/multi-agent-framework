# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""ORQ-T68: the token-protected routes of task groups, tasks and the person's review under ``/gui/api``.

They serve every group: one of a project, one whose tasks were launched in a registered project folder (``folder_id``
in the task's continuity) and one made from the CLI or the executor view without a project. The actor of a review is
always the server's ``user:operator``; the body cannot name one.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.gui.token import ensure_token
from multiagent.services import ApplicationServices

FOLDER = "fld-0123456789ab"
PERSON = "user:operator"
PLAN = {
    "schema": "maf.project-template/1", "id": "synthetic-plan", "title": "Synthetic plan",
    "stages": [{"code": "INV", "title": "Research", "tasks": [{"id": "T01", "title": "Audience study"}]}],
}


@pytest.fixture
def env(tmp_path: Path):
    settings = Settings(
        _env_file=None, local_dir=tmp_path / "local", worker_enabled=False, mock_mode=True, gemini_api_key="",
        openai_api_key="", openai_enabled=False, gui_token_file=tmp_path / "gui-token",
    )
    services = ApplicationServices.create(settings, dry_run=True)
    token = ensure_token(settings.gui_token_file)
    tasks = services.tasks
    tasks.create_group("CLI", "Launched from the executor view", actor="user", authorized=True)
    tasks.create_task("CLI", "CLI-1", "Change the page", actor="user", objective="Change the landing page.")
    tasks.create_task("CLI", "CLI-2", "Review the page", actor="user",
                      depends_on=[{"task_id": "CLI-1", "requires": "submitted"}])
    tasks._edit_continuity("CLI-1", {"folder_id": FOLDER}, actor="user")
    with TestClient(create_app(services=services), base_url="http://localhost") as client:
        yield SimpleNamespace(client=client, services=services, token=token)
    services.runs.close()


def auth(env) -> dict:
    return {"Authorization": f"Bearer {env.token}"}


def get(env, path: str, **params):
    return env.client.get(f"/gui/api{path}", headers=auth(env), params=params)


def review(env, task_id: str, body: dict, headers=None):
    return env.client.post(f"/gui/api/tasks/{task_id}/review", json=body,
                           headers=headers if headers is not None else auth(env))


def deliver(env, task_id: str = "CLI-1", agent: str = "agent:a", summary: str = "Changed the page.") -> dict:
    tasks = env.services.tasks
    if tasks.get_task(task_id)["state"] == "needs_changes":
        tasks.transition(task_id, "start", actor=agent)
    else:
        tasks.transition(task_id, "claim", actor=agent)
        tasks.transition(task_id, "start", actor=agent)
    env.services.envelopes.submit_result(task_id, {"summary": summary}, actor=agent)
    return tasks.get_task(task_id)


def head(env) -> int:
    return env.services.tasks.events()[-1]["seq"]


def test_every_route_needs_the_token(env):
    for path in ("/gui/api/task-groups", "/gui/api/tasks", "/gui/api/tasks/CLI-1"):
        assert env.client.get(path).status_code == 401
        assert env.client.get(path, headers={"Authorization": "Bearer wrong"}).status_code == 401
    body = {"action": "accept", "expected_revision": 1}
    assert env.client.post("/gui/api/tasks/CLI-1/review", json=body).status_code == 401
    assert review(env, "CLI-1", body, headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_groups_of_a_folder_or_without_a_project_are_listed_with_their_tasks(env):
    groups = get(env, "/task-groups")
    assert groups.status_code == 200
    (group,) = groups.json()["groups"]
    assert (group["id"], group["project_id"], group["counts"]) == ("CLI", None, {"ready": 1, "blocked": 1})
    assert group["label"]["text"] and group["last_activity_seq"] >= 1
    assert [item["id"] for item in get(env, "/task-groups", folder_id=FOLDER).json()["groups"]] == ["CLI"]
    assert get(env, "/task-groups", folder_id="fld-other").json() == {"groups": []}
    for params in ({}, {"folder_id": FOLDER}, {"group_id": "CLI"}):
        assert [task["id"] for task in get(env, "/tasks", **params).json()["tasks"]] == ["CLI-1", "CLI-2"]
    assert get(env, "/tasks", group_id="NOPE").json() == {"tasks": []}
    assert get(env, "/task-groups", folder_id="x" * 129).status_code == 422
    assert get(env, "/tasks", project_id="x" * 129).status_code == 422


def test_a_project_group_is_listed_and_filtered_too(env):
    services = env.services
    plan = services.projects.plan(PLAN, key="mkt")
    project = services.projects.create(PLAN, key="mkt", plan_sha256=plan["plan_sha256"], actor="user:ana")
    ids = [group["id"] for group in get(env, "/task-groups").json()["groups"]]
    staged = [group["id"] for group in get(env, "/task-groups", project_id=project["id"]).json()["groups"]]
    assert staged and "CLI" not in staged and set(staged) < set(ids) and ids[-1] == "CLI"    # newest activity first
    assert {task["group_id"] for task in get(env, "/tasks", project_id=project["id"]).json()["tasks"]} <= set(staged)


def test_one_task_shows_its_label_dependencies_result_and_reviews(env):
    task = get(env, "/tasks/CLI-2").json()
    assert task["label"]["text"] and task["depends_on"] == [{"task_id": "CLI-1", "requires": "submitted",
                                                             "satisfied": False}]
    assert task["result"] is None and task["reviews"] == []
    deliver(env)
    task = get(env, "/tasks/CLI-1").json()
    assert task["state"] == "submitted" and task["dependents"] == ["CLI-2"]
    assert task["result"]["ref"] == "result://CLI-1/1" and task["result"]["summary"] == "Changed the page."
    assert get(env, "/tasks/NOPE").status_code == 404


def test_a_review_of_a_task_without_a_project_records_the_review_and_the_transition(env):
    revision = deliver(env)["revision"]
    deliver(env, "CLI-2", agent="agent:reviewer", summary="The title is too long.")

    res = review(env, "CLI-1", {"action": "request_changes", "expected_revision": revision,
                                "cause": "Shorten the title.", "result_refs": ["result://CLI-2/1"]})

    assert res.status_code == 200 and res.json()["state"] == "needs_changes"
    events = [event for event in env.services.tasks.events(task_id="CLI-1")
              if event["type"] in ("review.rejected", "task.changes_requested")]
    assert [(event["type"], event["actor"]) for event in events] == [
        ("review.rejected", PERSON), ("task.changes_requested", PERSON)]
    assert events[0]["payload"]["result_refs"] == ["result://CLI-2/1"] and events[1]["cause"] == "Shorten the title."
    # The next attempt of the author receives both, with no further step.
    env.services.tasks.transition("CLI-1", "start", actor="agent:a")
    assert env.services.envelopes.get_envelope("CLI-1")["review_feedback"] == {
        "comment": "", "cause": "Shorten the title.",
        "result_refs": [{"task_id": "CLI-2", "attempt": 1, "result_ref": "result://CLI-2/1"}]}
    env.services.envelopes.submit_result("CLI-1", {"summary": "Shortened."}, actor="agent:a")
    revision = env.services.tasks.get_task("CLI-1")["revision"]
    res = review(env, "CLI-1", {"action": "accept", "expected_revision": revision, "cause": "Looks right."})
    assert res.status_code == 200 and res.json()["state"] == "accepted"
    reviews = get(env, "/tasks/CLI-1").json()["reviews"]
    assert [(item["type"], item["actor"]) for item in reviews] == [
        ("review.rejected", PERSON), ("task.changes_requested", PERSON),
        ("review.approved", PERSON), ("task.accepted", PERSON)]


def test_a_review_is_refused_without_writing_for_a_stale_revision_a_missing_cause_or_an_actor(env):
    revision = deliver(env)["revision"]
    seen = head(env)
    for body, status in [
        ({"action": "accept", "expected_revision": revision - 1}, 409),
        ({"action": "request_changes", "expected_revision": revision}, 422),
        ({"action": "request_changes", "expected_revision": revision, "cause": "   "}, 422),
        ({"action": "accept", "expected_revision": revision, "actor": "user:someone"}, 422),
        ({"action": "accept"}, 422),
        ({"action": "accept", "expected_revision": "3"}, 422),
        ({"action": "accept", "expected_revision": True}, 422),
        ({"action": "reopen", "expected_revision": revision, "cause": "x"}, 422),
        ({"action": "request_changes", "expected_revision": revision, "cause": "x" * 501}, 422),
        ({"action": "request_changes", "expected_revision": revision, "cause": "x",
          "result_refs": [f"result://CLI-1/{i}" for i in range(1, 12)]}, 422),
        ({"action": "request_changes", "expected_revision": revision, "cause": "x",
          "result_refs": ["doc://README.md"]}, 422),
        ({"action": "accept", "expected_revision": revision, "result_refs": ["result://CLI-1/1"]}, 422),
    ]:
        res = review(env, "CLI-1", body)
        assert res.status_code == status, (body, res.json())
    assert review(env, "NOPE", {"action": "accept", "expected_revision": 1}).status_code == 404
    assert head(env) == seen and env.services.tasks.get_task("CLI-1")["state"] == "submitted"
