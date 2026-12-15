# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Requested automatic review rounds after the confirmed initial review."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Event, get_ident

import pytest

from multiagent.services import ServiceError
from multiagent.services import tasks as task_services
from multiagent.tasks.envelopes import result_ref
from test_executor_services import RESULT, codex_out, copilot_out
from test_gui_executor_launch import allow_write, launch_body, post_launch, register_folder
from test_orq_t71b import GUI_LAUNCH, make_author, world  # noqa: F401
from test_orq_t72a import wait_chain


def ask_rounds(world, author, rounds):
    response = post_launch(world, {"executor_id": "copilot_cli", "model": "gpt-6-luna",
                                   "confirmed": True, "analyze": True, "rounds": rounds},
                           f"{GUI_LAUNCH}/{author}/review")
    wait_chain()
    return response


@pytest.mark.parametrize("rounds, expected", [(0, 0), (2, 1)])
def test_rounds_stop_as_soon_as_reviewer_is_ready(world, monkeypatch, rounds, expected):
    author = make_author(world)
    calls = []
    real = world.services.executors.run_task

    def run(task_id, *args, **kwargs):
        calls.append(task_id)
        if "-review-" in task_id:
            verdict = "needs_changes" if task_id.endswith("-review-1") else "ready"
            world.fake_cli.set("copilot", stdout=copilot_out({**RESULT, "verdict": verdict}))
        else:
            world.fake_cli.set("codex", stdout=codex_out({**RESULT, "verdict": "ready"}))
        return real(task_id, *args, **kwargs)

    monkeypatch.setattr(world.services.executors, "run_task", run)
    response = ask_rounds(world, author, rounds)
    assert response.status_code == 200, response.text
    chain = world.services.review_chain.status(author)
    assert chain["plan"]["rounds"] == rounds
    assert chain["round"] == expected and chain["rounds"] == rounds
    assert chain["step"] == "waiting_person" and chain["stop"] is None
    assert len([task for task in calls if task == author]) == expected
    assert len([task for task in calls if "-review-" in task]) == expected + 1
    assert len([task for task in calls if "-analysis-" in task]) == 1
    if expected:
        assert f"{author}-review-2" in calls
        events = [item for item in world.services.tasks.events(task_id=author)
                  if item["type"] == "review_chain.state"]
        assert any(item["payload"]["step"] == "applying" and item["payload"]["round"] == 1
                   and item["payload"]["plan_ref"] for item in events)
        feedback = next(item for item in task_services.review_history(world.services.tasks, author)
                        if item["type"] == "review.rejected")
        assert result_ref(f"{author}-review-1", 1) in feedback["result_refs"]
        assert feedback["actor"] == chain["plan"]["actor"]
        transition = next(item for item in task_services.review_history(world.services.tasks, author)
                          if item["type"] == "task.changes_requested")
        plan_event = next(item for item in world.services.tasks.events(task_id=author)
                          if item["type"] == "review_chain.planned")
        confirmed = datetime.fromisoformat(chain["plan"]["confirmed_at"])
        expected_cause = ("Round 1 of 2, confirmed by the person at "
                          f"{confirmed.astimezone().strftime('%H:%M')} (event {plan_event['seq']})")
        assert transition["cause"] == expected_cause


def test_rounds_are_limited_even_when_every_review_requests_changes(world, monkeypatch):
    author = make_author(world)
    calls = []
    real = world.services.executors.run_task

    def run(task_id, *args, **kwargs):
        calls.append(task_id)
        if "-review-" in task_id:
            world.fake_cli.set("copilot", stdout=copilot_out({**RESULT, "verdict": "needs_changes"}))
        else:
            world.fake_cli.set("codex", stdout=codex_out({**RESULT, "verdict": "ready"}))
        return real(task_id, *args, **kwargs)

    monkeypatch.setattr(world.services.executors, "run_task", run)
    assert ask_rounds(world, author, 2).status_code == 200
    chain = world.services.review_chain.status(author)
    assert chain["round"] == 2 and chain["step"] == "waiting_person"
    assert [task for task in calls if "-review-" in task] == [f"{author}-review-1", f"{author}-review-2",
                                                               f"{author}-review-3"]
    assert calls.count(author) == 2
    # SEC-T09: one click confirmed the chain; its analysis, reviews and author rounds asked for no other.
    clicks = [(item["location"]["operation"], item["state"]) for item in world.services.user_approvals._all().values()
              if item["kind"] == "executor_launch_click"]
    assert clicks == [("new", "consumed"), ("review_chain", "consumed")]


@pytest.mark.parametrize("verdict, path, stop", [
    ("ready", ".github\\workflows\\deploy.yml", "sensitive_path"),
    ("blocked", None, "author_blocked"),
    ("failed", None, "author_failed"),
])
def test_round_stops_before_another_review_for_sensitive_or_unusable_author_result(
        world, monkeypatch, verdict, path, stop):
    author = make_author(world)
    calls = []
    real = world.services.executors.run_task
    get_result = world.services.envelopes.get_result

    def result(task_id, *args, **kwargs):
        value = get_result(task_id, *args, **kwargs)
        if path and task_id == author and value["attempt"] == 2:
            return {**value, "patch": {"files": [path]}}
        return value

    monkeypatch.setattr(world.services.envelopes, "get_result", result)

    def run(task_id, *args, **kwargs):
        calls.append(task_id)
        if "-review-" in task_id:
            world.fake_cli.set("copilot", stdout=copilot_out({**RESULT, "verdict": "needs_changes"}))
        else:
            world.fake_cli.set("codex", stdout=codex_out({**RESULT, "verdict": verdict}))
        return real(task_id, *args, **kwargs)

    monkeypatch.setattr(world.services.executors, "run_task", run)
    assert ask_rounds(world, author, 2).status_code == 200
    chain = world.services.review_chain.status(author)
    assert chain["stop"] == stop and chain["step"] == "waiting_person"
    assert chain["detail"] == path if path else chain["detail"] is None
    assert [task for task in calls if "-review-" in task] == [f"{author}-review-1"]


def test_rounds_need_analyzed_chain(world):
    author = make_author(world)
    response = world.client.post(f"{GUI_LAUNCH}/{author}/review", headers=world.auth,
                                 json={"executor_id": "copilot_cli", "model": "gpt-6-luna",
                                       "confirmed": True, "rounds": 1})
    assert response.status_code == 422
    assert world.services.review_chain.status(author) is None


def test_stop_during_a_round_prevents_the_author_launch(world, monkeypatch):
    from multiagent.services import tasks as tasks_module

    author = make_author(world)
    real_review = tasks_module.review_task
    calls = []
    real_run = world.services.executors.run_task

    def review(*args, **kwargs):
        answer = real_review(*args, **kwargs)
        world.services.review_chain.stop(author)
        return answer

    def run(task_id, *args, **kwargs):
        calls.append(task_id)
        if "-review-" in task_id:
            world.fake_cli.set("copilot", stdout=copilot_out({**RESULT, "verdict": "needs_changes"}))
        return real_run(task_id, *args, **kwargs)

    monkeypatch.setattr(tasks_module, "review_task", review)
    monkeypatch.setattr(world.services.executors, "run_task", run)
    assert ask_rounds(world, author, 2).status_code == 200
    assert world.services.review_chain.status(author)["stop"] == "stopped_by_person"
    assert author not in calls


@pytest.mark.parametrize("target", ["applying", "reviewing"])
def test_stop_serializes_state_change_and_next_launch(world, monkeypatch, target):
    author = make_author(world)
    chain = world.services.review_chain
    entered, release = Event(), Event()
    original_write = chain._write
    original_run = world.services.executors.run_task
    calls = []

    def write(author_id, kind, payload):
        if kind == "review_chain.state" and payload.get("step") == target and (
                target == "applying" or payload.get("round") == 1):
            entered.set()
            assert release.wait(20)
        return original_write(author_id, kind, payload)

    def run(task_id, *args, **kwargs):
        calls.append(task_id)
        if "-review-" in task_id:
            world.fake_cli.set("copilot", stdout=copilot_out({**RESULT, "verdict": "needs_changes"}))
        else:
            world.fake_cli.set("codex", stdout=codex_out({**RESULT, "verdict": "ready"}))
        return original_run(task_id, *args, **kwargs)

    # Stop must be waiting on the chain lock while the state change holds it, not merely "started".
    original_lock = chain._chain_lock
    stop_thread, stop_waiting = {}, Event()

    class WatchedLock:
        def __init__(self, lock):
            self.lock = lock

        def __enter__(self):
            if get_ident() == stop_thread.get("id"):
                stop_waiting.set()
            return self.lock.__enter__()

        def __exit__(self, *exc):
            return self.lock.__exit__(*exc)

    def stop_now():
        stop_thread["id"] = get_ident()
        return chain.stop(author)

    monkeypatch.setattr(chain, "_write", write)
    monkeypatch.setattr(chain, "_chain_lock", lambda author_id: WatchedLock(original_lock(author_id)))
    monkeypatch.setattr(world.services.executors, "run_task", run)
    with ThreadPoolExecutor(max_workers=2) as pool:
        launch = pool.submit(ask_rounds, world, author, 2)
        try:
            assert entered.wait(20)
            stopped = pool.submit(stop_now)
            assert stop_waiting.wait(20)
            assert not stopped.done()
        finally:
            release.set()
        assert stopped.result(timeout=20)["stop"] == "stopped_by_person"
        assert launch.result(timeout=20).status_code == 200
    wait_chain()
    assert chain.status(author)["step"] == "stopped"
    assert chain.status(author)["stop"] == "stopped_by_person"
    # Criterion 7: nothing after the interrupted step is launched.
    assert not [call for call in calls if "-analysis-" in call]
    if target == "applying":
        assert world.services.tasks.get_task(author)["state"] != "running"
        assert not [call for call in calls if call.endswith("-review-2")]
    else:
        reviewer = chain.status(author)["reviewer_task_id"]
        assert world.services.tasks.get_task(reviewer)["state"] != "running"
        assert calls.count(author) == 1


def test_author_quota_stops_without_handoff(world, monkeypatch):
    author = make_author(world)
    original_resolve = world.services.gui_settings.resolve

    def continuity(kind):
        value = original_resolve(kind)
        if kind == "continuity":
            return {**value, "mode": "auto", "candidates": {"claude_cli": "no_ask"}, "max_handoffs": 1}
        return value

    real_run = world.services.executors.run_task

    def run(task_id, *args, **kwargs):
        if "-review-" in task_id:
            world.fake_cli.set("copilot", stdout=copilot_out({**RESULT, "verdict": "needs_changes"}))
        elif task_id == author:
            world.fake_cli.set("codex", stdout="", stderr="You've hit your usage limit", exit=1)
        return real_run(task_id, *args, **kwargs)

    monkeypatch.setattr(world.services.gui_settings, "resolve", continuity)
    monkeypatch.setattr(world.services.executors, "run_task", run)
    assert ask_rounds(world, author, 2).status_code == 200
    chain = world.services.review_chain.status(author)
    assert chain["stop"] == "quota"
    assert world.fake_cli.calls("claude") == []


@pytest.mark.parametrize("failure, expected", [("permission", "author_blocked"),
                                                 ("rejected_result", "author_failed")])
def test_unusable_author_attempt_never_starts_another_review(world, monkeypatch, failure, expected):
    author = make_author(world)
    original_run = world.services.executors.run_task
    original_status = world.services.executors.status
    calls = []

    def run(task_id, *args, **kwargs):
        calls.append(task_id)
        if "-review-" in task_id:
            world.fake_cli.set("copilot", stdout=copilot_out({**RESULT, "verdict": "needs_changes"}))
        elif task_id == author and failure == "permission":
            world.services.tasks.transition(author, "start", actor="user:operator")
            world.services.tasks.transition(author, "pause", actor="user:operator")
            world.services.review_chain.after_attempt(author)
            return {"outcome": "permission_blocked"}
        else:
            envelope = {**RESULT, "verdict": "ready"}
            if failure == "rejected_result":
                envelope["attempt"] = 99
            world.fake_cli.set("codex", stdout=codex_out(envelope))
        return original_run(task_id, *args, **kwargs)

    def status(task_id, *args, **kwargs):
        value = original_status(task_id, *args, **kwargs)
        if failure == "permission" and task_id == author and value["task"].get("attempts"):
            value = {**value, "task": {**value["task"], "attempts": [
                *value["task"]["attempts"], {"outcome": "permission_blocked"}]}}
        return value

    monkeypatch.setattr(world.services.executors, "run_task", run)
    monkeypatch.setattr(world.services.executors, "status", status)
    assert ask_rounds(world, author, 2).status_code == 200
    assert world.services.review_chain.status(author)["stop"] == expected
    assert calls.count(f"{author}-review-1") == 1
    assert not any(task.startswith(f"{author}-review-2") for task in calls)
    if failure == "rejected_result":
        with pytest.raises(ServiceError):
            world.services.envelopes.get_result(author, attempt=2)


def test_lost_folder_permission_stops_before_second_review(world, monkeypatch, tmp_path):
    folder_id = register_folder(world, tmp_path / "workspace")
    allow_write(world, folder_id)
    response = post_launch(world, launch_body("codex_cli", model="gpt-6.1-sol", folder_id=folder_id))
    assert response.status_code == 200, response.text
    author = response.json()["task_id"]
    real_run = world.services.executors.run_task
    real_result = world.services.envelopes.get_result
    real_folder = world.services.project_folders.resolve_for_launch
    changed = [False]
    calls = []

    def result(task_id, *args, **kwargs):
        value = real_result(task_id, *args, **kwargs)
        if task_id == author and value["attempt"] == 2:
            changed[0] = True
        return value

    def folder(folder_id):
        value = real_folder(folder_id)
        return {**value, "permission": "read"} if changed[0] else value

    def run(task_id, *args, **kwargs):
        calls.append(task_id)
        if "-review-" in task_id:
            world.fake_cli.set("copilot", stdout=copilot_out({**RESULT, "verdict": "needs_changes"}))
        else:
            world.fake_cli.set("codex", stdout=codex_out({**RESULT, "verdict": "ready"}))
        return real_run(task_id, *args, **kwargs)

    monkeypatch.setattr(world.services.envelopes, "get_result", result)
    monkeypatch.setattr(world.services.project_folders, "resolve_for_launch", folder)
    monkeypatch.setattr(world.services.executors, "run_task", run)
    assert ask_rounds(world, author, 2).status_code == 200
    assert world.services.review_chain.status(author)["stop"] == "permission"
    assert [task for task in calls if "-review-" in task] == [f"{author}-review-1"]


def test_stale_author_revision_stops_without_retry(world, monkeypatch):
    author = make_author(world)
    calls = []
    real_run = world.services.executors.run_task
    real_review = task_services.review_task

    def reject(*args, **kwargs):
        assert args[1:3] == (author, "request_changes")
        old_revision = kwargs["expected_revision"]
        world.services.tasks.transition(author, "accept", actor="user:operator")
        assert world.services.tasks.get_task(author)["revision"] > old_revision
        with pytest.raises(ServiceError) as conflict:
            real_review(*args, **kwargs)
        assert conflict.value.status == 409
        raise conflict.value

    def run(task_id, *args, **kwargs):
        calls.append(task_id)
        if "-review-" in task_id:
            world.fake_cli.set("copilot", stdout=copilot_out({**RESULT, "verdict": "needs_changes"}))
        return real_run(task_id, *args, **kwargs)

    monkeypatch.setattr(task_services, "review_task", reject)
    monkeypatch.setattr(world.services.executors, "run_task", run)
    assert ask_rounds(world, author, 2).status_code == 200
    chain = world.services.review_chain.status(author)
    assert chain["stop"] == "out_of_plan" and chain["detail"] == "invalid_state"
    assert author not in calls
    assert len([item for item in world.services.tasks.events(task_id=author)
                if item["type"] == "review_chain.state" and item["payload"].get("step") == "applying"]) == 1


def test_reasked_reviewer_suffix_is_distinct_from_automatic_round(world, monkeypatch):
    author = make_author(world)
    requests = world.services.review_requests
    first = requests.request_review(author, actor="user:operator")["review_task_id"]
    world.services.tasks.transition(first, "cancel", actor="user:operator")
    second = requests.request_review(author, actor="user:operator")["review_task_id"]
    assert second == f"{author}-review-1-2"
    chain = world.services.review_chain
    chain.plan(author, second, "copilot_cli", "gpt-6-luna", actor="user:operator", rounds=1)
    original_run = world.services.executors.run_task
    calls = []

    def run(task_id, *args, **kwargs):
        calls.append(task_id)
        if "-review-" in task_id:
            world.fake_cli.set("copilot", stdout=copilot_out({**RESULT, "verdict":
                                                                "needs_changes" if task_id == second else "ready"}))
        else:
            world.fake_cli.set("codex", stdout=codex_out({**RESULT, "verdict": "ready"}))
        return original_run(task_id, *args, **kwargs)

    monkeypatch.setattr(world.services.executors, "run_task", run)
    run(second, "copilot_cli", "gpt-6-luna", actor="user:operator")
    wait_chain()
    assert chain.status(author)["round"] == 1
    assert chain.status(author)["plan"]["reviewer"]["task_id"] == second
    assert chain.status(author)["reviewer_task_id"] == f"{author}-review-2"
    assert first not in calls and second in calls


def test_allowed_snapshot_candidate_can_finish_round_review(world, monkeypatch):
    author = make_author(world)
    original_resolve = world.services.gui_settings.resolve
    original_run = world.services.executors.run_task
    original_task = world.services.tasks.get_task
    original_status = world.services.executors.status
    candidate_review = [None]

    def continuity(kind):
        value = original_resolve(kind)
        if kind == "continuity":
            return {**value, "mode": "auto", "candidates": {"claude_cli": "no_ask"}, "max_handoffs": 1}
        return value

    def run(task_id, *args, **kwargs):
        if "-review-" in task_id:
            verdict = "needs_changes" if task_id.endswith("-review-1") else "ready"
            world.fake_cli.set("copilot", stdout=copilot_out({**RESULT, "verdict": verdict}))
            if verdict == "ready":
                candidate_review[0] = task_id
        else:
            world.fake_cli.set("codex", stdout=codex_out({**RESULT, "verdict": "ready"}))
        return original_run(task_id, *args, **kwargs)

    def task(task_id, *args, **kwargs):
        value = original_task(task_id, *args, **kwargs)
        if task_id == candidate_review[0]:
            continuity_value = value.get("continuity") or {}
            return {**value, "continuity": {**continuity_value, "chain": ["claude_cli"], "handoffs": 1}}
        return value

    def status(task_id, *args, **kwargs):
        value = original_status(task_id, *args, **kwargs)
        if task_id == candidate_review[0]:
            routes = value["task"].get("routings") or []
            return {**value, "task": {**value["task"], "routings": [*routes,
                    {"executor_id": "claude_cli", "model": None}]}}
        return value

    monkeypatch.setattr(world.services.gui_settings, "resolve", continuity)
    monkeypatch.setattr(world.services.executors, "run_task", run)
    monkeypatch.setattr(world.services.tasks, "get_task", task)
    monkeypatch.setattr(world.services.executors, "status", status)
    assert ask_rounds(world, author, 1).status_code == 200
    chain = world.services.review_chain.status(author)
    assert chain["step"] == "waiting_person" and chain["stop"] is None
    assert candidate_review[0] == f"{author}-review-2"


@pytest.mark.parametrize("rounds", [-1, 6, True, "2"])
def test_rounds_must_be_an_integer_from_zero_to_five(world, rounds):
    author = make_author(world)
    response = ask_rounds(world, author, rounds)
    assert response.status_code == 422
    assert world.services.review_chain.status(author) is None
