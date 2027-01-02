# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""EXA-T28: a task and the program behind it say the same thing, with fake programs only.

Cancelling a task through the API stops its program; a launch that fails around its program does not leave the task
``running``; and the next start of the API closes the attempt that a forced close cut. The harness is the one of
``test_background_runs`` and ``test_executor_services``: the real adapters run a generated script, never a real app.
"""
from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.executors.claude import ClaudeAdapter
from multiagent.executors.registry import ExecutorRegistry
from multiagent.services import attempt_lock
from multiagent.services.assignment import AssignmentServices
from multiagent.services.availability import AvailabilityPolicy
from multiagent.services.watcher import pid_alive
from test_background_runs import (  # noqa: F401  (the fixtures are used by name)
    LONG, background, finished_wait, patient, policy,
)
from test_executor_services import (  # noqa: F401
    attempt_events, claude_out, event_types, make_services, never_a_real_cli, routing_config, world,
)
from test_orq_t71b import make_author, world as chain_world  # noqa: F401

LIMIT = 30.0     # how long a condition is waited for: far less than LONG, so a program that nobody killed is seen


def until(condition, message: str, timeout: float = LIMIT):
    deadline = time.monotonic() + timeout
    while True:
        value = condition()
        if value:
            return value
        assert time.monotonic() < deadline, message
        time.sleep(0.02)


def api(services) -> TestClient:
    return TestClient(create_app(services=services, gui=False), base_url="http://127.0.0.1")


def running_handle(services, task_id: str):
    """The handle of the program of a task, once it is up."""
    def look():
        attempt = services.executors.background.get(task_id)
        return attempt._handle if attempt is not None else None

    return until(look, f"the program of {task_id} did not start")


# --------------------------------------------------------------------------- cancelling through the API

@pytest.mark.parametrize("wait", [False, True], ids=["background", "inline"])
def test_cancelling_a_task_through_the_api_stops_its_program(background, wait):
    services = background.services
    background.fake.set("claude", sleep=LONG, stdout=claude_out())
    with api(services) as client:
        launch = threading.Thread(target=client.post, args=("/api/v1/executors/run",),
                                  kwargs={"json": {"task_id": "T1", "executor_id": "claude_cli", "wait": wait}}, daemon=True)
        launch.start()
        handle = running_handle(services, "T1")
        assert not handle.done() and services.tasks.get_task("T1")["state"] == "running"

        response = client.post("/api/v1/tasks/T1/transitions", json={"action": "cancel", "actor": "user"})

        assert response.status_code == 200 and response.json()["state"] == "cancelled", response.text
        until(handle.done, "the program was still running after its task was cancelled")
        finished_wait(services, LIMIT)
        launch.join(LIMIT)
        assert not launch.is_alive()
    assert handle.wait(0).cancelled is True
    assert services.tasks.get_task("T1")["state"] == "cancelled"                     # the attempt that ended left it alone
    assert [event["outcome"] for event in attempt_events(services, "T1")] == ["cancelled"]


@pytest.mark.parametrize("mode", ["background", "inline"])
def test_cancelling_a_task_from_another_window_stops_the_program_too(world, other, mode):
    """The program runs in another process of the framework: that one sees the cancelled task and stops its program."""
    framework = other(mode)
    services = wired(world.root, list(world.fake.command("claude")))
    with api(services) as client:
        response = client.post("/api/v1/tasks/T1/transitions", json={"action": "cancel", "actor": "user"})
        assert response.status_code == 200 and response.json()["state"] == "cancelled", response.text
        until(lambda: not pid_alive(framework.program), "the program of the other window was still running")
        until(lambda: attempt_events(services, "T1"), "the other window did not write the end of its attempt")
    assert pid_alive(framework.pid)
    assert services.tasks.get_task("T1")["state"] == "cancelled"
    assert [event["outcome"] for event in attempt_events(services, "T1")] == ["cancelled"]


def test_a_cancel_that_is_refused_leaves_the_program_running(background):
    services = background.services
    background.fake.set("claude", sleep=LONG, stdout=claude_out())
    with api(services) as client:
        assert services.executors.run_task("T1", "claude_cli")["outcome"] == "running"
        handle = running_handle(services, "T1")
        stale = services.tasks.get_task("T1")["revision"] - 1

        response = client.post("/api/v1/tasks/T1/transitions",
                               json={"action": "cancel", "actor": "user", "expected_revision": stale})

        assert response.status_code == 409, response.text
        attempt = services.executors.background.get("T1")
        assert attempt is not None and attempt._cancel_requested is False and not handle.done()
        assert services.tasks.get_task("T1")["state"] == "running"


# --------------------------------------------------------------------------- a note that cannot be written

ATTENTION = {"kind": "permission_blocked", "since": "2026-09-20T00:00:00Z", "last_output_at": None,
             "source": "executor_result", "deadline": None}
HOLD = {"reason": "plan_limit", "window": "five_hour", "outcome": "wait_until_reset", "reset_at": None, "resume_after": None,
        "reset_confidence": "high", "executor_id": "claude_cli", "actor": "executor:claude_cli", "checkpoint": None,
        "open_ended": False, "decision": "pending"}


class Refusal:
    """The database itself refuses some writes (a trigger), as it does when the disk is full: nothing is mocked."""

    def __init__(self, services):
        self.path = services.settings.db_path
        self.names: list[str] = []

    def _add(self, table: str, when: str, message: str = "the disk is full") -> None:
        name = f"refuse_{len(self.names)}"
        with sqlite3.connect(self.path) as conn:
            conn.execute(f"CREATE TRIGGER {name} BEFORE {table} WHEN {when} "
                         f"BEGIN SELECT RAISE(ABORT, '{message}'); END")
        conn.close()
        self.names.append(name)

    def event(self, event_type: str) -> None:
        self._add("INSERT ON team_events", f"NEW.type = '{event_type}'")

    def state(self, state: str, task_id: str = "T1") -> None:
        self._add("UPDATE ON tasks", f"NEW.state = '{state}' AND NEW.id = '{task_id}'", "the disk is still full")

    def over(self) -> None:
        with sqlite3.connect(self.path) as conn:
            for name in self.names:
                conn.execute(f"DROP TRIGGER {name}")
        conn.close()
        self.names.clear()


def paused_before(services, **left) -> None:
    """T1 after a first attempt by hand, paused with what that attempt left (an attention or a hold)."""
    actor = "executor:claude_cli"
    services.tasks.transition("T1", "claim", actor=actor)
    services.tasks.transition("T1", "start", actor=actor)
    if "attention" in left:
        assert services.executors._write_attention("T1", 1, "claude_cli", left["attention"])
    services.tasks.transition("T1", "pause", actor=actor, continuity={"hold": left["hold"]} if "hold" in left else None)


@pytest.mark.parametrize("wait", [False, True], ids=["background", "inline"])
@pytest.mark.parametrize("event_type, left", [
    ("executor.routing_selected", None), ("executor.attention", {"attention": ATTENTION}),
    ("continuity.resumed", {"hold": HOLD})], ids=["routing", "attention", "hold"])
def test_a_note_that_fails_after_the_start_does_not_leave_the_task_running(background, patient, event_type, left, wait):
    services = background.services
    services.executors.availability = patient
    if left:
        paused_before(services, **left)
    refusal = Refusal(services)
    refusal.event(event_type)

    with pytest.raises(sqlite3.IntegrityError, match="the disk is full"):            # the original error comes out
        services.executors.run_task("T1", "claude_cli", wait=wait)

    assert services.tasks.get_task("T1")["state"] == "paused"
    assert services.executors.background.active() == [] and background.fake.calls() == []
    # The place is free and the task can be run again once the database writes.
    refusal.over()
    assert services.executors.run_task("T1", "claude_cli", wait=wait)["outcome"] == "submitted"


@pytest.mark.parametrize("wait", [False, True], ids=["background", "inline"])
def test_a_launch_that_breaks_is_closed_even_if_its_attention_cannot_be_cleared(background, patient, wait):
    services = background.services
    service = services.executors
    service.availability = patient
    refusal = Refusal(services)

    def explode(adapter, request, resume_session):
        assert service._write_attention("T1", 1, "claude_cli", ATTENTION)
        refusal.event("executor.attention")
        raise RuntimeError("something nobody planned for")

    service._call_adapter = explode
    if wait:
        with pytest.raises(RuntimeError, match="nobody planned for"):                # not the error of the note
            service.run_task("T1", "claude_cli", wait=True)
    else:
        out = service.run_task("T1", "claude_cli")
        assert out["outcome"] == "failed" and out["evidence"] == "internal_error: RuntimeError"
        assert [event["outcome"] for event in attempt_events(services, "T1")] == ["failed"]
    assert services.tasks.get_task("T1")["state"] == "paused" and service.background.active() == []


# --------------------------------------------------------------------------- the framework was closed by force

CHILD = """
import json, sys, threading, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from test_exa_t28 import wired
services = wired(Path(sys.argv[2]), json.loads(sys.argv[3]), background=sys.argv[4] == "background")
threading.Thread(target=services.executors.run_task, args=("T1", "claude_cli"), daemon=True).start()
while True:
    attempt = services.executors.background.get("T1")
    if attempt is not None and attempt._handle is not None:
        break
    time.sleep(0.02)
import os
print(json.dumps({"pid": os.getpid(), "program": attempt._handle.pid}), flush=True)
time.sleep(600)
"""


def wired(root: Path, command: list[str], *, background: bool = False):
    """Services of their own over the database of a world that exists: what another process, or the next start, has."""
    services = make_services(root / "local")
    config = routing_config()
    services.system.catalog.executor_routing = config
    services.system.catalog.executor_routing_valid = True
    registry = ExecutorRegistry(config, [ClaudeAdapter(command=tuple(command))])
    services.assignment = AssignmentServices(services, registry=registry)
    services.executors._session_activity = lambda adapter, session_id: None
    if background:
        services.executors.availability = AvailabilityPolicy(enabled=True, max_wait_seconds=1, heartbeat_seconds=5)
    return services


class OtherFramework:
    """Another process of the framework with the program of T1 running, closed the way a forced close does it."""

    def __init__(self, world, mode: str):
        self.process = subprocess.Popen(
            [sys.executable, "-c", CHILD, str(Path(__file__).parent), str(world.root),
             json.dumps(world.fake.command("claude")), mode], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        line = self.process.stdout.readline()
        assert line, self.process.stderr.read()
        facts = json.loads(line)
        self.pid, self.program = facts["pid"], facts["program"]

    def kill(self) -> None:
        self._kill(self.pid)       # the pid it gave: in a virtual environment of Windows, Popen has the pid of a launcher

    def kill_program(self) -> None:
        self._kill(self.program)

    def _kill(self, pid: int) -> None:
        def gone() -> bool:
            self.process.poll()    # POSIX keeps the number of a child that ended until its parent asks
            return not pid_alive(pid)

        if not gone():
            try:
                os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))
            except OSError:
                pass
        until(gone, f"process {pid} is still alive")

    def close(self) -> None:
        self.process.kill()
        self._kill(self.pid)
        self._kill(self.program)
        self.process.communicate(timeout=LIMIT)


@pytest.fixture
def other(world):
    opened: list[OtherFramework] = []

    def start(mode: str) -> OtherFramework:
        world.fake.set("claude", sleep=LONG, stdout=claude_out())
        opened.append(OtherFramework(world, mode))
        return opened[-1]

    yield start
    for framework in opened:
        framework.close()


def next_start(world, *, later: timedelta = timedelta(0)):
    """Start and stop the API once over the same database, as a person does after the close; gives its services."""
    services = wired(world.root, list(world.fake.command("claude")))
    services.executors.clock = lambda: datetime.now(timezone.utc) + later
    with api(services):
        pass
    return services


def noted_in(lock: Path) -> int:
    """The program that the lock of an attempt tells of, once the system freed it."""
    def read():
        try:
            return lock.read_bytes()
        except PermissionError:      # Windows frees the lock of a process that died an instant later
            return None

    return int(until(read, "the lock of a process that died was still held"))


@pytest.mark.parametrize("mode", ["background", "inline"])
def test_the_next_start_closes_the_attempt_that_a_forced_close_cut(world, other, mode):
    framework = other(mode)
    before = event_types(world.services, "T1")
    assert before[:3] == ["task.created", "task.claimed", "task.started"]

    # A second window: the other process is alive and its program works, so its task is not touched.
    services = next_start(world, later=timedelta(days=10))
    assert services.tasks.get_task("T1")["state"] == "running" and attempt_events(services, "T1") == []

    framework.kill()
    framework.kill_program()                                                         # Windows already killed it
    lock, = (Path(services.settings.db_path).parent / attempt_lock.FOLDER).iterdir()
    assert noted_in(lock) == framework.program               # where a program outlives its launcher, this tells of it
    revision = services.tasks.get_task("T1")["revision"]
    known = len(event_types(services, "T1"))
    services = next_start(world)

    task = services.tasks.get_task("T1")
    assert (task["state"], task["attempt"], task["revision"]) == ("paused", 1, revision + 1)
    assert event_types(services, "T1")[known:] == ["task.paused", "executor.attempt_finished"]     # and nothing else
    (finished,) = attempt_events(services, "T1")
    assert (finished["executor_id"], finished["adapter_id"], finished["attempt"], finished["mode"]) == (
        "claude_cli", "claude_cli", 1, "launch")
    assert finished["outcome"] == finished["run_status"] == "cancelled" and finished["failure_kind"] is None
    assert len(world.fake.calls("claude")) == 1                                      # the start launched nothing

    next_start(world)                                                                # once: another start adds nothing
    assert len(attempt_events(services, "T1")) == 1
    # The person launches it again from the page.
    world.fake.set("claude", stdout=claude_out())
    with api(services) as client:
        again = client.post("/api/v1/executors/run", json={"task_id": "T1", "executor_id": "claude_cli"})
        assert again.status_code == 200 and again.json()["outcome"] == "submitted", again.text
    assert [event["outcome"] for event in attempt_events(services, "T1")] == ["cancelled", "submitted"]


def test_a_start_never_touches_the_tasks_that_no_executor_launched(world):
    services = world.services
    for task_id, actor, cause in (("T1", "agent:outside", ""), ("T3", "agent:outside", "working on it")):
        services.tasks.transition(task_id, "claim", actor=actor)
        services.tasks.transition(task_id, "start", actor=actor, cause=cause)
    # An executor ran T3 before, but the one who works now is the agent.
    services.tasks.transition("T3", "pause", actor="agent:outside")
    services.tasks.transition("T3", "resume", actor="agent:outside", cause="executor launch in claude_cli, by hand")
    after = next_start(world, later=timedelta(days=30))
    assert [after.tasks.get_task(task_id)["state"] for task_id in ("T1", "T3")] == ["running", "running"]


def launched_by_an_older_version(services, task_id: str, executor_id: str, actor: str) -> None:
    """A task as a version before this fix left it: an executor launched it and nothing says who was behind it."""
    for action in ("claim", "start"):
        services.tasks.transition(task_id, action, actor=actor, cause=f"executor launch in {executor_id}")


def test_an_attempt_without_any_trace_of_its_launcher_is_closed_only_when_no_attempt_can_last_that_long(world):
    launched_by_an_older_version(world.services, "T1", "claude_cli", "executor:claude_cli")
    services = next_start(world, later=timedelta(hours=30))                          # longer than any attempt, not by much
    assert services.tasks.get_task("T1")["state"] == "running" and attempt_events(services, "T1") == []
    services = next_start(world, later=timedelta(hours=49))
    assert services.tasks.get_task("T1")["state"] == "paused"
    assert [event["outcome"] for event in attempt_events(services, "T1")] == ["cancelled"]


def test_the_step_of_a_review_chain_is_closed_before_the_chain_looks_at_it(chain_world):
    """The chain leaves a step with a recent heartbeat alone: closed first, it finds it paused and stops as it always did."""
    services = chain_world.services
    author = make_author(chain_world)
    reviewer = f"{author}-review-1"
    services.review_chain.plan(author, reviewer, "codex_cli", "gpt-6.2-terra", actor="user:operator")
    services.review_requests.request_review(author, actor="user:operator")
    launched_by_an_older_version(services, reviewer, "codex_cli", "user:operator")
    store = services.tasks.store
    with store.transaction() as conn:
        store.append_event(conn, "executor.heartbeat", actor="system:watcher", task_id=reviewer,
                           group_id=services.tasks.get_task(reviewer)["group_id"], payload={"attempt": 1})
    calls = len(chain_world.fake_cli.calls("codex"))
    services.executors.clock = lambda: datetime.now(timezone.utc) + timedelta(hours=49)
    with api(services):
        assert services.review_chain.status(author)["stop"] == "restart"
    assert services.tasks.get_task(reviewer)["state"] == "cancelled"                  # released by the chain, once
    assert [event["outcome"] for event in attempt_events(services, reviewer)] == ["cancelled"]
    assert len(chain_world.fake_cli.calls("codex")) == calls


def test_a_launch_that_could_not_even_be_closed_is_closed_by_the_next_start(background):
    """The full disk: the note fails, the pause that closes the attempt fails too, and the next start finds the task."""
    services = background.services
    refusal = Refusal(services)
    refusal.event("executor.routing_selected")
    refusal.state("paused")
    with pytest.raises(sqlite3.IntegrityError, match="the disk is full"):
        services.executors.run_task("T1", "claude_cli")
    assert services.executors.background.active() == []                              # the place is free all the same
    assert services.tasks.get_task("T1")["state"] == "running" and attempt_events(services, "T1") == []
    refusal.over()

    after = next_start(background)
    assert after.tasks.get_task("T1")["state"] == "paused" and background.fake.calls() == []
    assert [event["outcome"] for event in attempt_events(after, "T1")] == ["cancelled"]
    assert after.executors.run_task("T1", "claude_cli")["outcome"] == "submitted"


def test_an_attempt_that_ended_leaves_no_lock_behind(background, patient):
    services = background.services
    folder = Path(services.settings.db_path).parent / attempt_lock.FOLDER
    services.executors.availability = patient
    for task_id, wait in (("T1", False), ("T3", True)):
        assert services.executors.run_task(task_id, "claude_cli", wait=wait)["outcome"] == "submitted"
        until(lambda: services.executors.background.active() == [], "the place was not given back")
    assert list(folder.iterdir()) == []


def test_a_folder_that_cannot_hold_the_lock_does_not_stop_the_launch(world):
    services = world.services
    folder = Path(services.settings.db_path).parent / attempt_lock.FOLDER
    folder.write_text("not a folder", encoding="utf-8")
    assert services.executors.run_task("T1", "claude_cli")["outcome"] == "submitted"
    # Without the lock nobody can tell: as with an older version, such a task waits for the longest attempt.
    launched_by_an_older_version(services, "T3", "claude_cli", "executor:claude_cli")
    assert next_start(world).tasks.get_task("T3")["state"] == "running"


def cut(services, task_id: str, program: int | None = None) -> None:
    """A task whose launcher died: its lock is there and nobody holds it."""
    launched_by_an_older_version(services, task_id, "claude_cli", "executor:claude_cli")
    lock = attempt_lock.take(services.settings.db_path, task_id)
    if program is not None:
        lock.program(program)
    lock.release(ended=False)


def test_a_task_that_cannot_be_closed_does_not_stop_the_others(world):
    for task_id in ("T1", "T3"):
        cut(world.services, task_id)
    refusal = Refusal(world.services)
    refusal.state("paused")
    services = next_start(world)
    assert [services.tasks.get_task(task_id)["state"] for task_id in ("T1", "T3")] == ["running", "paused"]
    refusal.over()
    assert next_start(world).tasks.get_task("T1")["state"] == "paused"               # the next start tries again


def test_a_program_that_outlived_its_launcher_keeps_its_task_running(world, monkeypatch):
    """POSIX: the program leads a session of its own, so the forced close of the framework does not end it."""
    monkeypatch.setattr(attempt_lock, "PROGRAM_OUTLIVES_LAUNCHER", True)
    program = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    try:
        cut(world.services, "T1", program.pid)
        services = next_start(world)
        assert services.tasks.get_task("T1")["state"] == "running" and attempt_events(services, "T1") == []
    finally:
        program.communicate(b"\n", timeout=LIMIT)
    until(lambda: not pid_alive(program.pid), "the program did not end")
    del program                      # Windows keeps the number of a process while somebody has its handle
    assert next_start(world).tasks.get_task("T1")["state"] == "paused"


def test_an_attempt_that_wrote_its_end_before_the_close_gets_no_second_end(world):
    services = world.services
    cut(services, "T1")
    services.executors._append("executor.attempt_finished", actor="executor:claude_cli", task=services.tasks.get_task("T1"),
                               payload={"executor_id": "claude_cli", "attempt": 1, "outcome": "failed"})
    after = next_start(world)
    assert after.tasks.get_task("T1")["state"] == "paused"
    assert [event["outcome"] for event in attempt_events(after, "T1")] == ["failed"]


def test_a_launch_that_comes_while_the_start_looks_is_left_alone(world, monkeypatch):
    services = world.services
    cut(services, "T1")
    real = attempt_lock.look

    def look(db_path, task_id):
        found = real(db_path, task_id)
        for action in ("pause", "resume"):                     # the same attempt number, but another run of the task
            services.tasks.transition(task_id, action, actor="executor:claude_cli", cause="executor resume in claude_cli")
        return found

    monkeypatch.setattr(attempt_lock, "look", look)
    after = next_start(world)
    assert after.tasks.get_task("T1")["state"] == "running" and attempt_events(after, "T1") == []
