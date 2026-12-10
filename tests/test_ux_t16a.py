# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T16a: a finished executor chat accepts a person's next message in the same task.

The token, confirmation and executor choice still gate every message. The session is resumed when possible;
starting a new session after a refusal takes a second, explicit request. The history keeps one chat.
"""
from __future__ import annotations

import pytest

from multiagent.services.errors import ServiceError
from tests.test_gui_executor_launch import GUI_LAUNCH, GuiWorld, launch_body

REF = "0123456789abcdef0123456789abcdef"
FOLLOW_UP = ("Check the footer and fix its title. Then verify the navigation, page headings, "
             "and link labels. Report remaining issues.")
assert len(FOLLOW_UP) == 120


@pytest.fixture
def world(tmp_path, monkeypatch):
    instance = GuiWorld(tmp_path, monkeypatch)
    instance.configure({"claude_cli"})
    yield instance
    instance.client.close()
    instance.services.runs.close()


def start(world):
    response = world.client.post(GUI_LAUNCH, headers=world.auth,
                                 json=launch_body("claude_cli", launch_ref=REF))
    assert response.status_code == 200, response.text
    return response.json()["task_id"]


def follow(world, task_id, **values):
    body = launch_body("claude_cli", task=FOLLOW_UP, follow_up_of=task_id)
    body.update(values)
    return world.client.post(GUI_LAUNCH, headers=world.auth,
                             json=body)


def error(response, code, status):
    assert response.status_code == status, response.text
    assert response.json()["detail"]["code"] == code
    return response.json()["detail"]["details"]


def test_follow_up_resumes_same_task_with_feedback_and_two_turns(world, monkeypatch):
    task_id = start(world)
    original = world.services.executors.resume_task
    calls = []

    def resume(*args, **kwargs):
        calls.append((args, kwargs))
        return original(*args, **kwargs)

    monkeypatch.setattr(world.services.executors, "resume_task", resume)
    response = follow(world, task_id)
    assert response.status_code == 200, response.text
    assert response.json()["task_id"] == task_id
    assert len(calls) == 1 and calls[0][0] == (task_id,)
    assert calls[0][1]["actor"] == "user:operator"
    feedback = world.services.envelopes.get_envelope(task_id)["review_feedback"]
    assert feedback["cause"] == FOLLOW_UP
    assert FOLLOW_UP in world.fake_cli.calls("claude")[1]["stdin"]
    events = [event for event in world.services.tasks.events(task_id=task_id)
              if event["type"] == "task.changes_requested"]
    assert len(events) == 1 and events[0]["cause"] == FOLLOW_UP
    turns = response.json()["status"]["turns"]
    assert [turn["by"] for turn in turns] == ["person", "app", "person", "app"]
    assert [turn["text"] for turn in turns if turn["by"] == "person"] == [
        "Summarize the current project.", FOLLOW_UP]
    assert [turn["attempt"] for turn in turns if turn["by"] == "app"] == [1, 2]
    assert all(turn["at"] for turn in turns)
    assert response.json()["status"]["latest_result"]["attempt"] == 2
    assert len(world.client.get("/gui/api/executors/launches", headers=world.auth).json()["launches"]) == 1


def test_follow_up_too_long_never_transitions(world):
    task_id = start(world)
    response = follow(world, task_id, task="x" * 501)
    assert error(response, "follow_up_too_long", 422)["limit"] == 500
    assert world.services.tasks.get_task(task_id)["state"] == "submitted"
    assert not any(event["type"] == "task.changes_requested"
                   for event in world.services.tasks.events(task_id=task_id))


@pytest.mark.parametrize("state, expected", [("running", "follow_up_busy"),
                                             ("failed", "follow_up_not_ready")])
def test_follow_up_rejects_other_states(world, monkeypatch, state, expected):
    task_id = start(world)
    if state == "failed":
        world.services.tasks.transition(task_id, "request_changes", actor="user:operator", cause="Try again")
        world.services.tasks.transition(task_id, "fail", actor="user:operator", cause="Cannot continue")
    else:
        real_get = world.services.tasks.get_task

        def running(task):
            value = real_get(task)
            if task == task_id:
                return {**value, "state": "running", "status": "running"}
            return value

        monkeypatch.setattr(world.services.tasks, "get_task", running)
    response = follow(world, task_id)
    details = error(response, expected, 409)
    if state == "failed":
        assert details["status"] == "failed"


def test_resume_refusal_keeps_feedback_and_new_session_requires_another_post(world, monkeypatch):
    task_id = start(world)
    original_run = world.services.executors.run_task
    runs = []

    def unavailable(*args, **kwargs):
        raise ServiceError("session_open_in_app", "Session open", status=409)

    def run(*args, **kwargs):
        runs.append((args, kwargs))
        return original_run(*args, **kwargs)

    monkeypatch.setattr(world.services.executors, "resume_task", unavailable)
    monkeypatch.setattr(world.services.executors, "run_task", run)
    details = error(follow(world, task_id), "resume_unavailable", 409)
    assert details["reason"] == "session_open_in_app"
    assert world.services.tasks.get_task(task_id)["state"] == "needs_changes"
    assert [event["cause"] for event in world.services.tasks.events(task_id=task_id)
            if event["type"] == "task.changes_requested"] == [FOLLOW_UP]
    error(follow(world, task_id), "follow_up_busy", 409)
    assert runs == []
    response = follow(world, task_id, follow_up_mode="new_session")
    assert response.status_code == 200, response.text
    assert response.json()["task_id"] == task_id
    assert len(runs) == 1 and runs[0][0][:2] == (task_id, "claude_cli")
    assert runs[0][1]["actor"] == "user:operator"
    assert len(world.client.get("/gui/api/executors/launches", headers=world.auth).json()["launches"]) == 1


def test_follow_up_keeps_human_gates_and_original_route(world):
    task_id = start(world)
    assert world.client.post(GUI_LAUNCH, json=launch_body(
        "claude_cli", task=FOLLOW_UP, follow_up_of=task_id)).status_code == 401
    error(follow(world, task_id, confirmed=False), "confirmation_required", 409)
    for extra in ({"launch_ref": "f" * 32}, {"folder_id": "folder"},
                  {"executor_id": "codex_cli"}, {"model": "different"}, {"effort": "high"}):
        body = launch_body("claude_cli", task=FOLLOW_UP, follow_up_of=task_id)
        body.update(extra)
        assert world.client.post(GUI_LAUNCH, headers=world.auth, json=body).status_code == 422
    assert world.services.tasks.get_task(task_id)["state"] == "submitted"


def test_missing_task_and_invalid_retry_are_refused(world):
    missing = "gui-executor-" + "f" * 32
    error(follow(world, missing), "not_found", 404)
    task_id = start(world)
    error(follow(world, task_id, follow_up_mode="new_session"), "follow_up_not_ready", 409)


def test_empty_executor_id_without_follow_up_is_still_422_before_confirmation(world):
    body = launch_body("")
    body["confirmed"] = False
    assert world.client.post(GUI_LAUNCH, headers=world.auth, json=body).status_code == 422
