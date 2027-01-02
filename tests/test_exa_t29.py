# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""EXA-T29: what works on a task stops when the task does, with fake programs and the mock backend only.

Pausing a task or marking it as failed stops its program as cancelling it does (EXA-T28), and a program that goes on long
after its task was submitted is stopped too. Cancelling or failing a task also cancels the runs that were created for it.
"""
from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from multiagent.db.task_store import TaskStore
from multiagent.run_request import RunRequest
from multiagent.services import ServiceError
from multiagent.services import executors as executor_module
from multiagent.services.watcher import pid_alive
from test_background_runs import (  # noqa: F401  (the fixtures are used by name)
    LONG, background, finished_wait, policy,
)
from test_exa_t28 import LIMIT, api, other, running_handle, until, wired  # noqa: F401
from test_executor_services import attempt_events, claude_out, event_types, never_a_real_cli, world  # noqa: F401
from test_plan_autoadvance import approved, env  # noqa: F401
from test_plan_execution import INPUTS, by_id, make_plan, services as plan_services  # noqa: F401

CLAUDE = "executor:claude_cli"          # who works on T1 in these tests: only the assignee pauses and submits
STOPS = [("pause", CLAUDE, "paused"), ("fail", "user", "failed")]


def change(client, task_id: str, action: str, actor: str, **more):
    return client.post(f"/api/v1/tasks/{task_id}/transitions", json={"action": action, "actor": actor, **more})


def working(background, *, wait: bool = False):
    """T1 with a long program in the background: its handle."""
    background.fake.set("claude", sleep=LONG, stdout=claude_out())
    assert background.services.executors.run_task("T1", "claude_cli", wait=wait)["outcome"] == "running"
    return running_handle(background.services, "T1")


# --------------------------------------------------------------------------- the program of an attempt

@pytest.mark.parametrize("action, actor, state", STOPS, ids=["pause", "fail"])
def test_pausing_or_failing_a_task_through_the_api_stops_its_program(background, action, actor, state):
    services = background.services
    handle = working(background)
    with api(services) as client:
        # Only the route is looked at here: the watch of the attempt would also see the new state.
        services.executors._must_stop = lambda *args: False
        response = change(client, "T1", action, actor)
        assert response.status_code == 200 and response.json()["state"] == state, response.text
        until(handle.done, f"the program was still running after its task was {state}")
        finished_wait(services, LIMIT)
    assert handle.wait(0).cancelled is True
    assert services.tasks.get_task("T1")["state"] == state                           # the attempt that ended left it alone
    assert [event["outcome"] for event in attempt_events(services, "T1")] == ["cancelled"]
    assert event_types(services, "T1").count("task.paused") == (1 if action == "pause" else 0)
    if action == "pause":                                                            # and a person launches it again
        background.fake.set("claude", stdout=claude_out())
        assert services.executors.run_task("T1", "claude_cli", wait=True)["outcome"] == "submitted"


@pytest.mark.parametrize("mode, action, actor, state", [("background", *STOPS[0]), ("inline", *STOPS[1])],
                         ids=["pause", "fail"])
def test_pausing_or_failing_a_task_from_another_window_stops_the_program_too(world, other, mode, action, actor, state):
    framework = other(mode)
    services = wired(world.root, list(world.fake.command("claude")))
    with api(services) as client:
        response = change(client, "T1", action, actor)
        assert response.status_code == 200 and response.json()["state"] == state, response.text
        until(lambda: not pid_alive(framework.program), "the program of the other window was still running")
        until(lambda: attempt_events(services, "T1"), "the other window did not write the end of its attempt")
    assert pid_alive(framework.pid)
    assert services.tasks.get_task("T1")["state"] == state
    assert [event["outcome"] for event in attempt_events(services, "T1")] == ["cancelled"]


def test_a_pause_that_is_refused_leaves_the_program_running(background):
    services = background.services
    handle = working(background)
    with api(services) as client:
        assert change(client, "T1", "pause", "user").status_code == 409              # only the assignee pauses its task
        stale = services.tasks.get_task("T1")["revision"] - 1
        assert change(client, "T1", "fail", "user", expected_revision=stale).status_code == 409
        attempt = services.executors.background.get("T1")
        assert attempt is not None and attempt._cancel_requested is False and not handle.done()
        assert services.tasks.get_task("T1")["state"] == "running"


def test_the_program_that_submits_its_task_has_time_to_end_and_is_then_stopped(background, monkeypatch):
    services = background.services
    assert executor_module.AWAY_GRACE_SECONDS == 120
    monkeypatch.setattr(executor_module, "AWAY_GRACE_SECONDS", 1.5)
    handle = working(background)
    with api(services) as client:
        submitted = time.monotonic()
        assert change(client, "T1", "submit", CLAUDE).json()["state"] == "submitted"
        assert services.executors.background.get("T1")._cancel_requested is False
        until(handle.done, "the program was still running long after its task was submitted")
        assert time.monotonic() - submitted >= 1.5, "the program was cut before its last words"
        finished_wait(services, LIMIT)
    assert services.tasks.get_task("T1")["state"] == "submitted"
    assert [event["outcome"] for event in attempt_events(services, "T1")] == ["cancelled"]
    assert "task.paused" not in event_types(services, "T1")


def test_a_program_is_stopped_at_once_when_its_task_runs_again_in_a_later_attempt(background):
    services = background.services
    handle = working(background)
    with api(services) as client:
        for action, actor in (("submit", CLAUDE), ("request_changes", "user"), ("start", CLAUDE)):
            assert change(client, "T1", action, actor).status_code == 200
        until(handle.done, "the program of the first attempt was still running beside the second one")
        finished_wait(services, LIMIT)
    task = services.tasks.get_task("T1")
    assert (task["state"], task["attempt"]) == ("running", 2)                        # the new attempt is not its to pause
    assert [(event["attempt"], event["outcome"]) for event in attempt_events(services, "T1")] == [(1, "cancelled")]


def test_what_the_state_of_a_task_means_for_the_program_of_its_attempt(world, monkeypatch):
    service = world.services.executors
    found: dict = {}

    def get_task(store, task_id, **more):
        if "error" in found:
            raise found["error"]
        return found["task"]

    def stops(task, away, *, attempt: int = 2) -> bool:
        found.clear()
        found.update({"error": task} if isinstance(task, Exception) else {"task": task})
        return service._must_stop("T1", attempt, away)

    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(TaskStore, "get_task", get_task)
    monkeypatch.setattr(executor_module, "time", SimpleNamespace(monotonic=lambda: clock.now))
    for state in ("cancelled", "failed", "paused"):
        assert stops({"state": state, "attempt": 2}, [None]) is True
    assert stops({"state": "running", "attempt": 2}, [None]) is False
    assert stops({"state": "running", "attempt": 2}, [0.0]) is False
    assert stops({"state": "running", "attempt": 3}, [None]) is True
    for state in ("submitted", "accepted", "validating", "needs_changes", "open", "claimed"):
        away = [None]
        assert stops({"state": state, "attempt": 2}, away) is False
        clock.now += 120
        assert stops(RuntimeError("the database is locked"), away) is False
        assert stops(None, away) is False
        assert stops({"state": state, "attempt": 2}, away) is False
        clock.now += 0.1
        assert stops(RuntimeError("the database is locked"), away) is False          # what cannot be read stops nothing
        assert stops({"state": state, "attempt": 2}, away) is True


# --------------------------------------------------------------------------- the runs of a task

def status(services, run_id: str) -> str:
    return services.runs.get(run_id)["status"]


def run_events(services, run_id: str, event_type: str) -> int:
    return sum(event["event_type"] == event_type for event in services.runs.get(run_id)["events"])


def as_running(services, run_id: str) -> None:
    """The run as a worker of another window has it: taken, so a cancel only asks for it."""
    with services.system.store.db.tx() as conn:
        conn.execute("UPDATE runs SET status='running' WHERE id=?", (run_id,))


@pytest.fixture
def started(plan_services):
    """A plan whose first task has its run queued: the services, the document and the run."""
    document = make_plan(plan_services)
    run_id = by_id(plan_services.plans.advance(document, actor="planner"))["plan"]["run"]["id"]
    assert status(plan_services, run_id) == "queued"
    return SimpleNamespace(services=plan_services, document=document, run_id=run_id)


@pytest.mark.parametrize("action", ["cancel", "fail"])
@pytest.mark.parametrize("run_state", ["queued", "waiting_human", "running"])
def test_cancelling_or_failing_a_task_through_the_api_cancels_its_run(started, action, run_state):
    services, run_id = started.services, started.run_id
    if run_state == "waiting_human":
        while status(services, run_id) != "waiting_human":
            assert services.system.worker.process_once()
    elif run_state == "running":
        as_running(services, run_id)
    with api(services) as client:
        response = change(client, "plan", action, "user")
    assert response.status_code == 200, response.text
    assert response.json()["state"] == services.tasks.get_task("plan")["state"] == {"cancel": "cancelled", "fail": "failed"}[action]
    if run_state == "running":                                                       # its worker ends it, as with the button
        assert status(services, run_id) == "running" and run_events(services, run_id, "cancel_requested") == 1
    else:
        assert status(services, run_id) == "cancelled"


def test_a_pause_or_a_refused_cancel_leaves_the_run_of_the_task_alone(started):
    services = started.services
    with api(services) as client:
        assert change(client, "plan", "cancel", "user", expected_revision=0).status_code == 409
        assert status(services, started.run_id) == "queued"
        assert change(client, "plan", "pause", "planner").json()["state"] == "paused"
    services.plans.advance(started.document, actor="planner")
    assert status(services, started.run_id) == "queued"


def test_the_run_of_a_bundle_is_cancelled_with_its_task(plan_services):
    document = make_plan(plan_services)
    document["tasks"] = {"plan": {"workflow": "spec_review", "bundle": "review",
                                  "inputs": {"spec_text": "Users can reset a password by email."}}}
    run_id = by_id(plan_services.plans.advance(document, actor="planner"))["plan"]["run"]["id"]
    with api(plan_services) as client:
        assert change(client, "plan", "cancel", "user").status_code == 200
        assert status(plan_services, run_id) == "cancelled"


@pytest.mark.parametrize("error", [ServiceError("invalid_state", "The run already ended", status=409),
                                   RuntimeError("the database is locked")], ids=["refused", "broken"])
def test_a_run_that_cannot_be_cancelled_is_not_an_error_of_the_task(started, monkeypatch, error):
    services = started.services
    second = services.runs.create(RunRequest(workflow_id="social_post", project_name="Product launch", inputs=INPUTS,
                                             task_id="plan"))["id"]
    real = services.runs.cancel

    def cancel(run_id, **more):
        if run_id == started.run_id:
            raise error
        return real(run_id, **more)

    monkeypatch.setattr(services.runs, "cancel", cancel)
    with api(services) as client:
        response = change(client, "plan", "cancel", "user")
    assert response.status_code == 200 and response.json()["state"] == "cancelled", response.text
    assert status(services, second) == "cancelled"                                   # and the others are cancelled all the same


def test_a_run_that_ended_stays_as_it_ended(started):
    services = started.services
    with services.system.store.db.tx() as conn:
        conn.execute("UPDATE runs SET status='failed' WHERE id=?", (started.run_id,))
    with api(services) as client:
        assert change(client, "plan", "cancel", "user").status_code == 200
    assert status(services, started.run_id) == "failed"
    assert services.system.store.cancel_requested(started.run_id) is False


def test_the_cancel_message_of_a_person_cancels_the_runs_of_the_task_too(background):
    services = background.services
    run_id = services.runs.create(RunRequest(workflow_id="social_post", project_name="Product launch", inputs=INPUTS,
                                             task_id="T1"))["id"]
    handle = working(background)
    services.inbox.post("task", "T1", message_id="cancel-1", kind="cancel", text="stop", actor="ana")
    until(handle.done, "the program was still running after the person cancelled its task")
    finished_wait(services, LIMIT)
    assert services.tasks.get_task("T1")["state"] == "cancelled"
    until(lambda: status(services, run_id) == "cancelled", "the run of the cancelled task was still there")


@pytest.mark.parametrize("action", ["cancel", "fail"])
def test_advancing_a_plan_cancels_the_run_of_a_task_that_was_closed_some_other_way(started, action):
    services = started.services
    services.tasks.transition("plan", action, actor="user")                          # not through the route
    assert status(services, started.run_id) == "queued"
    after = services.plans.advance(started.document, actor="planner")
    assert by_id(after)["plan"]["run"] == {"id": started.run_id, "status": "cancelled"}
    assert after["status"] == "failed"


def test_advancing_a_plan_asks_once_for_the_cancel_of_a_run_that_works(started):
    services = started.services
    as_running(services, started.run_id)
    services.tasks.transition("plan", "cancel", actor="user")
    for _ in range(3):
        services.plans.advance(started.document, actor="planner")
    assert run_events(services, started.run_id, "cancel_requested") == 1


@pytest.mark.parametrize("ended, back", [("failed", "reopen"), ("completed", "request_changes"), ("failed", "pause")])
def test_an_older_run_of_the_task_never_decides_over_the_app_that_works_on_it_now(background, monkeypatch, ended, back):
    """The person gives the task back after its run ended, or pauses it before, and launches an app on it; then the plan advances."""
    services = background.services
    monkeypatch.setattr(executor_module, "AWAY_GRACE_SECONDS", 0.5)
    document = {"schema": "multiagent.plan/1", "group_id": "ORQ", "tasks": {"T1": {"workflow": "social_post", "inputs": INPUTS}}}
    run_id = by_id(services.plans.advance(document, actor=CLAUDE))["T1"]["run"]["id"]
    if back == "pause":
        services.tasks.transition("T1", "pause", actor=CLAUDE)
    with services.system.store.db.tx() as conn:
        conn.execute("UPDATE runs SET status=? WHERE id=?", (ended, run_id))
    services.plans.advance(document, actor=CLAUDE)
    if back != "pause":
        services.tasks.transition("T1", back, actor="user", cause="make it shorter",
                                  expected_revision=services.tasks.get_task("T1")["revision"])
    background.fake.set("claude", sleep=3, stdout=claude_out())
    assert services.executors.run_task("T1", "claude_cli", wait=False)["outcome"] == "running"
    running_handle(services, "T1")

    assert by_id(services.plans.advance(document, actor="system:worker"))["T1"]["state"] == "running"

    finished_wait(services, LIMIT)
    assert [event["outcome"] for event in attempt_events(services, "T1")] == ["submitted"]
    assert services.tasks.get_task("T1")["state"] == "submitted"


def test_a_task_that_a_person_paused_and_resumed_still_ends_with_its_run(started):
    services = started.services
    for action in ("pause", "resume"):
        services.tasks.transition("plan", action, actor="planner")
    with services.system.store.db.tx() as conn:
        conn.execute("UPDATE runs SET status='completed' WHERE id=?", (started.run_id,))
    assert by_id(services.plans.advance(started.document, actor="planner"))["plan"]["state"] == "submitted"


def test_a_person_advances_an_approved_plan_with_a_cancelled_task_and_a_finished_one(env):
    """The cancelled run tells the plan, which then advances by itself inside this advance: both see the same tasks."""
    services = env.services
    proposal_id = approved(services)
    plan = services.plan_proposals.get(proposal_id)["proposal"]["plan"]
    services.tasks.create_task("launch", "other", "Another task", actor="user:ana")
    for action in ("claim", "start"):
        services.tasks.transition("other", action, actor="user:ana")
    ended = services.runs.create(RunRequest(workflow_id="social_post", project_name="Product launch", inputs=INPUTS,
                                            task_id="other"))["id"]
    with services.system.store.db.tx() as conn:
        conn.execute("UPDATE runs SET status='completed' WHERE id=?", (ended,))
    first = by_id(services.plans.status(plan))["first"]["run"]["id"]
    services.tasks.transition("first", "cancel", actor="user:ana")

    result = services.plan_proposals.advance(proposal_id, actor="user:ana")

    tasks = by_id(result)
    assert tasks["first"]["run"] == {"id": first, "status": "cancelled"}
    assert tasks["other"]["state"] == "submitted" and tasks["second"]["run"] is None


def test_the_app_of_a_step_stops_with_the_run_and_never_the_other_way_round(started):
    """The task of an app that writes a step belongs to the run: no run is linked to it, and the run is the one that ends it."""
    services, run_id = started.services, started.run_id
    services.tasks.create_group("OfficeStep-1", "Office area draft", actor="user:gui", authorized=True)
    for task_id in ("office-app-1", "office-app-2"):
        services.tasks.create_task("OfficeStep-1", task_id, "Office area draft", actor="user:gui")
        services.office_app_step._remember(run_id, state="working", task_id=task_id, step_id="draft", attempt=1)
        if task_id == "office-app-1":
            with api(services) as client:
                assert change(client, task_id, "cancel", "user").status_code == 200
            assert status(services, run_id) == "queued" and services.tasks.get_task("plan")["state"] == "running"
    with api(services) as client:
        assert change(client, "plan", "cancel", "user").status_code == 200
    assert status(services, run_id) == "cancelled"
    assert services.tasks.get_task("office-app-2")["state"] == "cancelled"
