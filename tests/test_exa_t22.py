"""EXA-T22 server cancellation with the fake executor program only."""
from __future__ import annotations

import threading
import time

import pytest

from test_executor_activations import env, post  # noqa: F401 - shared GUI fixture
from test_executor_services import attempt_events, claude_out, never_a_real_cli, world  # noqa: F401


def _start_inline(world, *, stdout=None, exit_code=0):
    world.fake.set("claude", sleep=30, stdout=claude_out() if stdout is None else stdout, exit=exit_code)
    result = {}

    def run():
        try:
            result["value"] = world.services.executors.run_task("T1", "claude_cli")
        except BaseException as exc:
            result["error"] = exc

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        attempt = world.services.executors.background.get("T1")
        if attempt is not None and attempt._handle is not None:
            return thread, result, attempt
        time.sleep(0.02)
    world.services.executors.background.shutdown(2)
    pytest.fail("The inline run never registered its process handle")


def test_stop_one_cancels_inline_run_and_records_its_existing_end_event(world):
    thread, result, attempt = _start_inline(world)
    try:
        started = time.monotonic()
        assert world.services.executor_activations.stop_one("T1") == {"stopped": True}
        thread.join(max(0, 3 - (time.monotonic() - started)))
        assert not thread.is_alive() and time.monotonic() - started < 3
        assert "error" not in result
        assert result["value"]["outcome"] == "cancelled"
        assert attempt._handle.wait(0).cancelled is True
        assert [row["outcome"] for row in attempt_events(world.services, "T1")] == ["cancelled"]
        assert world.services.tasks.get_task("T1")["state"] == "paused"
        assert world.services.executors.background.active() == []
    finally:
        world.services.executors.background.shutdown(2)


def test_stop_all_counts_inline_run(world):
    thread, result, _ = _start_inline(world)
    try:
        stopped = world.services.executor_activations.stop_all()
        thread.join(3)
        assert not thread.is_alive()
        assert stopped["stopped_tasks"] == ["T1"]
        assert result["value"]["outcome"] == "cancelled"
        assert world.services.executors.background.active() == []
    finally:
        world.services.executors.background.shutdown(2)


def test_stop_one_idle_run_writes_nothing(world):
    before = world.services.tasks.events(task_id="T1")
    assert world.services.executor_activations.stop_one("T1") == {"stopped": False}
    assert world.services.tasks.events(task_id="T1") == before
    assert world.services.executors.background.active() == []


def test_stop_one_does_not_pause_app_or_write_kill_switch(world):
    thread, result, _ = _start_inline(world)
    switch = world.services.settings.antigravity_kill_switch
    try:
        assert world.services.executor_activations.stop_one("T1") == {"stopped": True}
        thread.join(3)
        assert not thread.is_alive() and result["value"]["outcome"] == "cancelled"
        assert world.services.executor_activations._read() == {}
        assert not switch.exists()
    finally:
        world.services.executors.background.shutdown(2)


def test_inline_registry_is_empty_after_success_and_failure(world):
    assert world.services.executors.run_task("T1", "claude_cli")["outcome"] == "submitted"
    assert world.services.executors.background.active() == []
    world.fake.set("claude", stdout="", exit=1)
    assert world.services.executors.run_task("T3", "claude_cli")["outcome"] == "failed"
    assert world.services.executors.background.active() == []


def test_inline_registry_is_empty_after_internal_error(world, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("synthetic adapter failure")

    monkeypatch.setattr(world.services.executors, "_call_adapter", fail)
    with pytest.raises(RuntimeError, match="synthetic adapter failure"):
        world.services.executors.run_task("T1", "claude_cli")
    assert world.services.executors.background.active() == []
    assert world.services.tasks.get_task("T1")["state"] == "paused"


def test_gui_stop_route_requires_token_and_returns_false_for_idle_task(env):
    path = "/executors/launch/T1/stop"
    assert env.client.post("/gui/api" + path, json={}).status_code == 401
    response = post(env, path)
    assert response.status_code == 200
    assert response.json() == {"stopped": False}
    assert env.client.post("/gui/api" + path, headers=env.headers, json={"actor": "executor:forged"}).status_code == 422


def test_gui_stop_route_dispatches_only_the_named_task(env, monkeypatch):
    seen = []
    monkeypatch.setattr(env.activations, "stop_one", lambda task_id: seen.append(task_id) or {"stopped": True})
    response = post(env, "/executors/launch/T1/stop")
    assert response.status_code == 200 and response.json() == {"stopped": True}
    assert seen == ["T1"]


def test_inline_handle_is_released_and_done_when_entering_running_fails(world, monkeypatch):
    seen = []
    real = world.services.executors.background.track_inline

    def spy(task_id, executor_id):
        seen.append(real(task_id, executor_id))
        return seen[-1]

    def refuse(*args, **kwargs):
        raise RuntimeError("synthetic enter failure")

    monkeypatch.setattr(world.services.executors.background, "track_inline", spy)
    monkeypatch.setattr(world.services.executors, "_enter_running", refuse)
    with pytest.raises(RuntimeError, match="synthetic enter failure"):
        world.services.executors.run_task("T1", "claude_cli")
    assert world.services.executors.background.active() == []
    assert seen[0].done.is_set()
