# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""ORQ-T72a: a confirmed review chain returns the review to its author."""

from __future__ import annotations

import multiprocessing
import os
import json
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event, current_thread, enumerate as active_threads

import pytest

from multiagent.services.review_chain import ReviewChainServices, sensitive_paths
from multiagent.services import ServiceError
from multiagent.tasks.envelopes import result_ref
from test_executor_services import RESULT, claude_out, codex_out, copilot_out
from test_executor_recipe_launch import activate, launch as recipe_launch, store_recipe, world as recipe_world  # noqa: F401
from test_executor_recipe_service import Fake as RecipeFake, HELP_STDIN, stdin_recipe
from test_orq_t71b import GUI_LAUNCH, ask as _ask, decide, make_author, world  # noqa: F401


def wait_chain():
    while True:
        threads = [thread for thread in active_threads() if thread.name == "review-chain-dispatch"]
        if not threads:
            return
        for thread in threads:
            thread.join(20)
            assert not thread.is_alive(), "review-chain dispatch did not finish"


def ask(world, author, **values):
    response = _ask(world, author, **values)
    wait_chain()
    return response


def _hold_lock(path: str, ready, release):
    from multiagent.executors.antigravity import lock_file, unlock_file

    descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    assert lock_file(descriptor)
    ready.set()
    assert release.wait(20)
    unlock_file(descriptor)
    os.close(descriptor)


def _stop_from_passive_process(local_dir: str, author: str, queue):
    from multiagent.config import Settings
    from multiagent.services import ApplicationServices

    services = ApplicationServices.create(Settings(_env_file=None, local_dir=Path(local_dir),
                                                   worker_enabled=False, mock_mode=True))
    try:
        assert services.review_chain.start() is False
        queue.put(services.review_chain.stop(author))
    finally:
        services.runs.close()


def test_analyzed_review_records_plan_and_exposes_chain(world):
    author = make_author(world)
    world.fake_cli.set("codex", stdout=codex_out({**RESULT, "verdict": "ready"}))
    response = ask(world, author, analyze=True, executor_id="codex_cli", model="gpt-6.2-terra")
    assert response.status_code == 200, response.text
    chain = world.client.get(f"{GUI_LAUNCH}/{author}", headers=world.auth).json()["chain"]
    assert chain["plan"]["analyze"] is True
    assert chain["plan"]["reviewer"]["executor_id"] == "codex_cli"
    assert chain["plan"]["continuity"]["mode"]
    assert chain["step"] == "waiting_person"
    analysis_id = chain["analysis_task_id"]
    assert analysis_id == f"{author}-analysis-1"
    envelope = world.services.envelopes.get_envelope(analysis_id)
    assert f"result://{author}/1" in envelope["context_refs"]
    assert f"result://{author}-review-1/1" in envelope["context_refs"]
    assert world.services.tasks.get_task(author)["state"] == "submitted"


def test_review_without_analysis_keeps_chain_null(world):
    author = make_author(world)
    response = ask(world, author)
    assert response.status_code == 200, response.text
    assert world.client.get(f"{GUI_LAUNCH}/{author}", headers=world.auth).json()["chain"] is None


def test_stopping_chain_requires_token_and_is_durable(world):
    author = make_author(world)
    world.fake_cli.set("codex", stdout=codex_out({**RESULT, "verdict": "ready"}))
    assert ask(world, author, analyze=True, executor_id="codex_cli", model="gpt-6.2-terra").status_code == 200
    url = f"{GUI_LAUNCH}/{author}/chain/stop"
    assert world.client.post(url).status_code == 401
    response = world.client.post(url, headers=world.auth, json={})
    assert response.status_code == 200, response.text
    chain = world.client.get(f"{GUI_LAUNCH}/{author}", headers=world.auth).json()["chain"]
    assert chain["stop"] == "stopped_by_person"


def test_a_confirmed_review_with_an_enforced_permission_adapter_runs(world):
    author = make_author(world)
    world.fake_cli.set("copilot", stdout=copilot_out({**RESULT, "verdict": "ready"}))
    response = ask(world, author, analyze=True)
    assert response.status_code == 200, response.text
    chain = world.services.review_chain.status(author)
    assert chain["step"] == "waiting_person" and chain["stop"] is None
    assert chain["analysis_result"] is not None


def test_generic_recipe_review_stops_before_launch(recipe_world):
    pipe = RecipeFake(recipe_world.tmp / "pipe", "pipeagent")
    pipe.respond(stdout="Plain text answer.\n")
    store_recipe(recipe_world.services, stdin_recipe(pipe.program), HELP_STDIN)
    activate(recipe_world.services, "recipe_fakeagent")
    activate(recipe_world.services, "recipe_pipeagent")
    author = recipe_launch(recipe_world).json()["task_id"]
    response = recipe_world.client.post(f"{GUI_LAUNCH}/{author}/review", headers=recipe_world.auth,
                                        json={"executor_id": "recipe_pipeagent", "model": "pipe-small",
                                              "confirmed": True, "analyze": True})
    assert response.status_code == 409 and response.json()["detail"]["code"] == "no_read_only"
    # SEC-T09: a chain this app cannot keep read only is refused before the click is asked, so no plan is recorded.
    assert recipe_world.client.get(f"{GUI_LAUNCH}/{author}", headers=recipe_world.auth).json()["chain"] is None
    assert [event for event in recipe_world.services.tasks.store.events(limit=500)
            if event["type"] == "user_approval.requested" and event["payload"]["kind"] == "executor_launch_click"
            and event["payload"]["location"]["operation"] != "new"] == []
    assert pipe.calls() == []


def test_sensitive_paths_include_secret_and_workflow_names():
    result = {"patch": {"files": [".ENV", ".github\\workflows\\ci.yml", "src/main.py"]}}
    assert sensitive_paths(result) == [".ENV", ".github\\workflows\\ci.yml"]


def test_only_one_process_coordinates_the_same_store(world):
    path = str(Path(world.services.settings.db_path).parent / "review-chain.lock")
    context = multiprocessing.get_context("spawn")
    ready, release = context.Event(), context.Event()
    child = context.Process(target=_hold_lock, args=(path, ready, release))
    child.start()
    try:
        assert ready.wait(20)
        assert world.services.review_chain.start() is False
        try:
            world.services.review_chain.require_coordinator()
        except Exception as error:
            assert getattr(error, "status", None) == 409
        else:
            raise AssertionError("passive server accepted chain coordination")
    finally:
        release.set()
        child.join(20)
    assert child.exitcode == 0
    new_service = ReviewChainServices(world.services)
    assert new_service.start() is True
    new_service.close()


def test_review_and_analysis_appear_under_the_author_and_both_results_return(world):
    author = make_author(world)
    world.fake_cli.set("codex", stdout=codex_out({**RESULT, "verdict": "needs_changes"}))
    assert ask(world, author, analyze=True, executor_id="codex_cli", model="gpt-6.2-terra").status_code == 200
    chain = world.services.review_chain.status(author)
    analysis_id = chain["analysis_task_id"]
    assert chain["analysis_result"], repr(world.services.executors.status(analysis_id)["task"]["attempts"])
    launches = world.client.get("/gui/api/executors/launches", headers=world.auth).json()["launches"]
    by_id = {item["task_id"]: item for item in launches}
    assert by_id[f"{author}-review-1"]["parent_task_id"] == author
    assert by_id[f"{author}-review-1"]["role"] == "review"
    assert by_id[analysis_id]["parent_task_id"] == author
    assert by_id[analysis_id]["role"] == "analysis"
    response = decide(world, author, "request_changes", cause="Apply the recommendation.")
    assert response.status_code == 200, response.text
    world.services.tasks.transition(author, "start", actor="user:operator")
    refs = world.services.envelopes.get_envelope(author)["review_feedback"]["result_refs"]
    assert result_ref(f"{author}-review-1", 1) in [item["result_ref"] for item in refs]
    assert result_ref(analysis_id, 1) in [item["result_ref"] for item in refs]


def test_unknown_reviewer_verdict_waits_for_person_without_analysis(world):
    author = make_author(world)
    assert ask(world, author, analyze=True, executor_id="codex_cli", model="gpt-6.2-terra").status_code == 200
    chain = world.services.review_chain.status(author)
    assert chain["stop"] == "reviewer_unknown"
    assert chain["analysis_task_id"] is None


def test_reconcile_pauses_a_pending_chain_and_does_not_launch(world):
    author = make_author(world)
    chain_service = world.services.review_chain
    chain_service.plan(author, f"{author}-review-1", "codex_cli", "gpt-6.2-terra", actor="user:operator")
    before = len(world.fake_cli.calls("codex"))
    approvals = list(world.services.user_approvals._all().values())
    chain_service.reconcile()
    assert chain_service.status(author)["stop"] == "restart"
    assert len(world.fake_cli.calls("codex")) == before
    assert list(world.services.user_approvals._all().values()) == approvals    # SEC-T09: the stop asks for no click


@pytest.mark.parametrize("verdict, reason", [("blocked", "reviewer_blocked"),
                                            ("failed", "reviewer_failed")])
def test_reviewer_terminal_verdict_stops_without_analysis(world, verdict, reason):
    author = make_author(world)
    world.fake_cli.set("codex", stdout=codex_out({**RESULT, "verdict": verdict}))
    assert ask(world, author, analyze=True, executor_id="codex_cli", model="gpt-6.2-terra").status_code == 200
    chain = world.services.review_chain.status(author)
    assert chain["stop"] == reason
    assert chain["analysis_task_id"] is None


def test_a_refused_start_is_recorded_and_the_author_is_unchanged(world, monkeypatch):
    author = make_author(world)
    real = world.services.executors.run_task

    def refuse(task_id, *args, **kwargs):
        if task_id.endswith("-review-1"):
            raise ServiceError("invalid_state", "Start refused", status=409)
        return real(task_id, *args, **kwargs)

    monkeypatch.setattr(world.services.executors, "run_task", refuse)
    response = ask(world, author, analyze=True, executor_id="codex_cli", model="gpt-6.2-terra")
    assert response.status_code == 409
    assert world.services.review_chain.status(author)["stop"] == "start_refused"
    assert world.services.tasks.get_task(author)["state"] == "submitted"


def test_repeated_dispatch_does_not_launch_another_analysis(world):
    author = make_author(world)
    world.fake_cli.set("codex", stdout=codex_out({**RESULT, "verdict": "ready"}))
    assert ask(world, author, analyze=True, executor_id="codex_cli", model="gpt-6.2-terra").status_code == 200
    reviewer_id = f"{author}-review-1"
    before = len(world.fake_cli.calls("codex"))
    world.services.review_chain.after_attempt(reviewer_id)
    world.services.review_chain.after_attempt(reviewer_id)
    wait_chain()
    assert len(world.fake_cli.calls("codex")) == before
    assert world.services.review_chain.status(author)["step"] == "waiting_person"


def test_another_enforced_read_only_adapter_can_review(world):
    author = make_author(world)
    world.fake_cli.set("claude", stdout=claude_out(json.dumps({**RESULT, "verdict": "ready"})))
    response = ask(world, author, analyze=True, executor_id="claude_cli", model=None)
    assert response.status_code == 200, response.text
    chain = world.services.review_chain.status(author)
    assert chain["step"] == "waiting_person"
    assert chain["analysis_result"] is not None


@pytest.mark.parametrize("mode, uses_candidate", [("semi_auto", False), ("auto", True)])
def test_analysis_quota_uses_only_a_snapshot_automatic_candidate(world, monkeypatch, mode, uses_candidate):
    author = make_author(world)
    original_resolve = world.services.gui_settings.resolve

    def continuity(kind):
        value = original_resolve(kind)
        if kind == "continuity":
            return {**value, "mode": mode, "candidates": {"claude_cli": "no_ask"}, "max_handoffs": 1}
        return value

    monkeypatch.setattr(world.services.gui_settings, "resolve", continuity)
    world.fake_cli.set("codex", stdout=codex_out({**RESULT, "verdict": "ready"}))
    world.fake_cli.set("claude", stdout=claude_out(json.dumps({**RESULT, "verdict": "ready"})))
    real = world.services.executors.run_task

    def quota_analysis(task_id, *args, **kwargs):
        if task_id.endswith("-analysis-1") and not world.fake_cli.calls("claude"):
            world.fake_cli.set("codex", stdout="", stderr="You've hit your usage limit", exit=1)
        return real(task_id, *args, **kwargs)

    monkeypatch.setattr(world.services.executors, "run_task", quota_analysis)
    assert ask(world, author, analyze=True, executor_id="codex_cli", model="gpt-6.2-terra").status_code == 200
    chain = world.services.review_chain.status(author)
    if uses_candidate:
        assert chain["step"] == "waiting_person" and chain["stop"] is None
        assert len(world.fake_cli.calls("claude")) == 1
    else:
        assert chain["stop"] == "quota"
        assert world.fake_cli.calls("claude") == []


def test_dispatch_failure_preserves_the_review_result(world, monkeypatch):
    author = make_author(world)
    world.fake_cli.set("codex", stdout=codex_out({**RESULT, "verdict": "ready"}))

    def broken(*_args):
        raise RuntimeError("dispatch broke")

    monkeypatch.setattr(world.services.review_chain, "_advance", broken)
    response = ask(world, author, analyze=True, executor_id="codex_cli", model="gpt-6.2-terra")
    assert response.status_code == 200, response.text
    assert world.services.tasks.get_task(f"{author}-review-1")["state"] == "submitted"
    assert world.services.review_chain.status(author)["stop"] == "failed"


def test_chain_dispatch_contains_no_app_specific_names():
    code = (Path(__file__).resolve().parents[1] / "multiagent/services/review_chain.py").read_text()
    assert not any(name in code.casefold() for name in
                   ("codex", "copilot", "claude", "agy", "gemini", "ollama"))


def test_two_dispatchers_claim_one_analysis_task(world, monkeypatch):
    author = make_author(world)
    reviewer = f"{author}-review-1"
    world.fake_cli.set("codex", stdout=codex_out({**RESULT, "verdict": "ready"}))
    chain = world.services.review_chain
    chain.plan(author, reviewer, "codex_cli", "gpt-6.2-terra", actor="user:operator")
    world.services.review_requests.request_review(author, actor="user:operator")
    real_after = chain.after_attempt
    monkeypatch.setattr(chain, "after_attempt", lambda _task_id: None)
    world.services.executors.run_task(reviewer, "codex_cli", "gpt-6.2-terra", actor="user:operator")
    monkeypatch.setattr(chain, "after_attempt", real_after)
    barrier = Barrier(2)

    def dispatch():
        barrier.wait(10)
        chain.after_attempt(reviewer)

    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(dispatch) for _ in range(2)]
        for job in jobs:
            job.result(timeout=20)
    wait_chain()
    assert chain.status(author)["step"] == "waiting_person"
    assert len([task for task in world.services.tasks.list_tasks() if task["id"].endswith("-analysis-1")]) == 1
    assert len(world.fake_cli.calls("codex")) == 3


def test_stop_after_claim_cancels_the_unstarted_analysis(world, monkeypatch):
    author = make_author(world)
    reviewer = f"{author}-review-1"
    world.fake_cli.set("codex", stdout=codex_out({**RESULT, "verdict": "ready"}))
    chain = world.services.review_chain
    chain.plan(author, reviewer, "codex_cli", "gpt-6.2-terra", actor="user:operator")
    world.services.review_requests.request_review(author, actor="user:operator")
    real_after = chain.after_attempt
    monkeypatch.setattr(chain, "after_attempt", lambda _task_id: None)
    world.services.executors.run_task(reviewer, "codex_cli", "gpt-6.2-terra", actor="user:operator")
    monkeypatch.setattr(chain, "after_attempt", real_after)
    claimed, release = Event(), Event()
    real_create = world.services.tasks.create_task

    def create(group_id, task_id, *args, **kwargs):
        if task_id.endswith("-analysis-1"):
            claimed.set()
            assert release.wait(20)
        return real_create(group_id, task_id, *args, **kwargs)

    monkeypatch.setattr(world.services.tasks, "create_task", create)
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(chain.after_attempt, reviewer)
        assert claimed.wait(20)
        chain.stop(author)
        release.set()
        job.result(timeout=20)
    wait_chain()
    assert chain.status(author)["stop"] == "stopped_by_person"
    assert world.services.tasks.get_task(f"{author}-analysis-1")["state"] == "cancelled"
    assert len(world.fake_cli.calls("codex")) == 2


def test_reconcile_leaves_a_recently_heartbeating_attempt_alone(world):
    author = make_author(world)
    reviewer = f"{author}-review-1"
    chain = world.services.review_chain
    chain.plan(author, reviewer, "codex_cli", "gpt-6.2-terra", actor="user:operator")
    world.services.review_requests.request_review(author, actor="user:operator")
    world.services.tasks.transition(reviewer, "claim", actor="user:operator")
    world.services.tasks.transition(reviewer, "start", actor="user:operator")
    store = world.services.tasks.store
    group_id = world.services.tasks.get_task(reviewer)["group_id"]
    with store.transaction() as conn:
        store.append_event(conn, "executor.heartbeat", actor="system:watcher",
                           group_id=group_id, task_id=reviewer,
                           payload={"attempt": 1})
    chain.reconcile()
    assert chain.status(author)["step"] == "reviewing"
    assert chain.status(author)["stop"] is None


def test_stop_preserves_a_running_step_without_a_local_attempt(world):
    author = make_author(world)
    reviewer = f"{author}-review-1"
    chain = world.services.review_chain
    chain.plan(author, reviewer, "codex_cli", "gpt-6.2-terra", actor="user:operator")
    world.services.review_requests.request_review(author, actor="user:operator")
    world.services.tasks.transition(reviewer, "claim", actor="user:operator")
    world.services.tasks.transition(reviewer, "start", actor="user:operator")
    assert world.services.executors.background.get(reviewer) is None
    response = chain.stop(author)
    assert response["running_elsewhere"] is True
    assert world.services.tasks.get_task(reviewer)["state"] == "running"
    assert any(event["type"] == "review_chain.stopped" for event in world.services.tasks.events(task_id=author))


@pytest.mark.parametrize("read_flags", [[], ["--sandbox", "read"]])
def test_generic_recipe_never_counts_as_enforced_read_only(recipe_world, read_flags):
    pipe = RecipeFake(recipe_world.tmp / "pipe", "pipeagent")
    raw = stdin_recipe(pipe.program)
    raw["permission_args"]["read"] = read_flags
    store_recipe(recipe_world.services, raw, HELP_STDIN)
    activate(recipe_world.services, "recipe_pipeagent")
    assert recipe_world.services.review_requests.enforces_read_only("recipe_pipeagent") is False


def test_adapter_watch_exception_stops_after_the_turn_is_released(world, monkeypatch):
    author = make_author(world)
    reviewer = f"{author}-review-1"
    chain = world.services.review_chain
    chain.plan(author, reviewer, "codex_cli", "gpt-6.2-terra", actor="user:operator")
    world.services.review_requests.request_review(author, actor="user:operator")

    def fail_watch(*_args, **_kwargs):
        raise RuntimeError("watch failed before finishing the attempt")

    monkeypatch.setattr(world.services.executors, "_call_with_watch", fail_watch)
    with pytest.raises(RuntimeError):
        world.services.executors.run_task(reviewer, "codex_cli", "gpt-6.2-terra", actor="user:operator")
    wait_chain()
    assert chain.status(author)["stop"] == "reviewer_failed"
    assert chain.status(author)["step"] == "waiting_person"


def test_analysis_dispatch_starts_after_its_turn_is_released(world, monkeypatch):
    world.services.gui_settings.set_concurrency({"mode": "normal"})
    author = make_author(world)
    world.fake_cli.set("codex", stdout=codex_out({**RESULT, "verdict": "ready"}))
    chain = world.services.review_chain
    real_advance = chain._advance
    seen = []

    def advance(author_id, task_id):
        if task_id.endswith("-review-1"):
            seen.append(world.services.executors._turns.held())
        return real_advance(author_id, task_id)

    monkeypatch.setattr(chain, "_advance", advance)
    assert ask(world, author, analyze=True, executor_id="codex_cli", model="gpt-6.2-terra").status_code == 200
    assert seen == [0]
    assert chain.status(author)["step"] == "waiting_person"


def test_dispatch_does_not_hold_the_finished_attempt(world, monkeypatch):
    author = make_author(world)
    entered, release = Event(), Event()
    chain = world.services.review_chain
    real_advance = chain._advance

    def blocked_advance(author_id, task_id):
        entered.set()
        assert release.wait(20)
        return real_advance(author_id, task_id)

    monkeypatch.setattr(chain, "_advance", blocked_advance)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            job = pool.submit(_ask, world, author, analyze=True, executor_id="codex_cli",
                              model="gpt-6.2-terra")
            assert entered.wait(20)
            assert job.result(timeout=3).status_code == 200
    finally:
        release.set()


def test_stop_response_reports_a_step_running_on_another_server(world):
    author = make_author(world)
    reviewer = f"{author}-review-1"
    chain = world.services.review_chain
    chain.plan(author, reviewer, "codex_cli", "gpt-6.2-terra", actor="user:operator")
    world.services.review_requests.request_review(author, actor="user:operator")
    world.services.tasks.transition(reviewer, "claim", actor="user:operator")
    world.services.tasks.transition(reviewer, "start", actor="user:operator")
    passive = ReviewChainServices(world.services)
    assert passive.start() is False
    response = passive.stop(author)
    assert response["stopped"] is True
    assert response["running_elsewhere"] is True
    assert chain.status(author)["stop"] == "stopped_by_person"


def test_passive_stop_keeps_remote_result_and_prevents_next_step(world, monkeypatch):
    author = make_author(world)
    reviewer = f"{author}-review-1"
    chain = world.services.review_chain
    chain.plan(author, reviewer, "codex_cli", "gpt-6.2-terra", actor="user:operator")
    world.services.review_requests.request_review(author, actor="user:operator")
    world.fake_cli.set("codex", stdout=codex_out({**RESULT, "verdict": "ready"}))
    entered, release = Event(), Event()
    real_call = world.services.executors._call_with_watch

    def held_call(launch, **kwargs):
        if launch.task["id"] == reviewer:
            entered.set()
            assert release.wait(20)
        return real_call(launch, **kwargs)

    monkeypatch.setattr(world.services.executors, "_call_with_watch", held_call)
    context = multiprocessing.get_context("spawn")
    queue = context.Queue()
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(world.services.executors.run_task, reviewer, "codex_cli", "gpt-6.2-terra",
                          actor="user:operator")
        try:
            assert entered.wait(20)
            child = context.Process(target=_stop_from_passive_process,
                                    args=(str(world.services.settings.local_dir), author, queue))
            child.start()
            response = queue.get(timeout=20)
            child.join(20)
            assert child.exitcode == 0
            assert response["stopped"] is True and response["running_elsewhere"] is True
            assert world.services.tasks.get_task(reviewer)["state"] == "running"
        finally:
            release.set()
        result = job.result(timeout=20)
    wait_chain()
    assert result["outcome"] == "submitted"
    assert world.services.tasks.get_task(reviewer)["state"] == "submitted"
    assert world.services.envelopes.get_result(reviewer)["verdict"] == "ready"
    assert chain.status(author)["analysis_task_id"] is None


def test_local_inline_stop_does_not_report_running_elsewhere(world, monkeypatch):
    author = make_author(world)
    reviewer = f"{author}-review-1"
    chain = world.services.review_chain
    chain.plan(author, reviewer, "codex_cli", "gpt-6.2-terra", actor="user:operator")
    world.services.review_requests.request_review(author, actor="user:operator")
    entered, release = Event(), Event()
    real_call = world.services.executors._call_with_watch

    def held_call(launch, **kwargs):
        if launch.task["id"] == reviewer:
            entered.set()
            assert release.wait(20)
        return real_call(launch, **kwargs)

    monkeypatch.setattr(world.services.executors, "_call_with_watch", held_call)
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(world.services.executors.run_task, reviewer, "codex_cli", "gpt-6.2-terra",
                          actor="user:operator")
        try:
            assert entered.wait(20)
            response = chain.stop(author)
            assert response["running_elsewhere"] is False
            assert world.services.tasks.get_task(reviewer)["state"] == "cancelled"
        finally:
            release.set()
        job.result(timeout=20)


def test_author_quota_never_hands_off_to_a_chain_candidate(world, monkeypatch):
    author = make_author(world)
    chain = world.services.review_chain
    reviewer = f"{author}-review-1"
    original_resolve = world.services.gui_settings.resolve

    def continuity(kind):
        value = original_resolve(kind)
        if kind == "continuity":
            return {**value, "mode": "auto", "candidates": {"claude_cli": "no_ask"}, "max_handoffs": 1}
        return value

    monkeypatch.setattr(world.services.gui_settings, "resolve", continuity)
    chain.plan(author, reviewer, "codex_cli", "gpt-6.2-terra", actor="user:operator")
    assert chain.status(author)["plan"]["continuity"]["candidates"]["claude_cli"] == "no_ask"
    world.services.tasks.transition(author, "request_changes", actor="user:operator", cause="Try again")
    world.fake_cli.set("codex", stdout="", stderr="You've hit your usage limit", exit=1)
    world.services.executors.run_task(author, "codex_cli", "gpt-6.1-sol", actor="user:operator")
    assert chain.status(author)["stop"] == "quota"
    assert world.fake_cli.calls("claude") == []
    routes = world.services.executors.status(author)["task"]["routings"]
    assert routes[-1]["executor_id"] == "codex_cli"
    assert routes[-1]["model"] == "gpt-6.1-sol"


def test_lowering_current_handoff_maximum_after_confirmation_stops_at_quota(world, monkeypatch):
    author = make_author(world)
    original_resolve = world.services.gui_settings.resolve
    current_maximum = [1]

    def continuity(kind):
        value = original_resolve(kind)
        if kind == "continuity":
            return {**value, "mode": "auto", "candidates": {"claude_cli": "no_ask"},
                    "max_handoffs": current_maximum[0]}
        return value

    monkeypatch.setattr(world.services.gui_settings, "resolve", continuity)
    world.fake_cli.set("codex", stdout=codex_out({**RESULT, "verdict": "ready"}))
    real_run = world.services.executors.run_task

    def quota_analysis(task_id, *args, **kwargs):
        if task_id.endswith("-analysis-1"):
            current_maximum[0] = 0
            world.fake_cli.set("codex", stdout="", stderr="You've hit your usage limit", exit=1)
        return real_run(task_id, *args, **kwargs)

    monkeypatch.setattr(world.services.executors, "run_task", quota_analysis)
    assert ask(world, author, analyze=True, executor_id="codex_cli", model="gpt-6.2-terra").status_code == 200
    assert world.services.review_chain.status(author)["plan"]["continuity"]["max_handoffs"] == 1
    assert world.services.review_chain.status(author)["stop"] == "quota"
    assert world.fake_cli.calls("claude") == []


def test_resume_review_dispatches_analysis_after_releasing_turn(world, monkeypatch):
    author = make_author(world)
    reviewer = f"{author}-review-1"
    chain = world.services.review_chain
    chain.plan(author, reviewer, "claude_cli", None, actor="user:operator")
    world.services.review_requests.request_review(author, actor="user:operator")
    original_after = chain.after_attempt
    monkeypatch.setattr(chain, "after_attempt", lambda _task_id: None)
    world.fake_cli.set("claude", stdout=claude_out("no envelope here"))
    assert world.services.executors.run_task(reviewer, "claude_cli", actor="user:operator")["outcome"] == "failed"
    monkeypatch.setattr(chain, "after_attempt", original_after)
    world.fake_cli.set("claude", stdout=claude_out(json.dumps({**RESULT, "verdict": "ready"})))
    assert world.services.executors.resume_task(reviewer, actor="user:operator")["outcome"] == "submitted"
    wait_chain()
    assert chain.status(author)["step"] == "waiting_person"
    assert chain.status(author)["analysis_result"] is not None


def test_background_done_is_set_while_next_dispatch_waits(world, monkeypatch):
    from multiagent.services import availability
    from multiagent.services.availability import AvailabilityPolicy

    monkeypatch.setattr(availability, "MIN_MAX_WAIT_SECONDS", 0.1)
    monkeypatch.setattr(availability, "MIN_HEARTBEAT_SECONDS", 0.1)
    author = make_author(world)
    reviewer = f"{author}-review-1"
    chain = world.services.review_chain
    chain.plan(author, reviewer, "codex_cli", "gpt-6.2-terra", actor="user:operator")
    world.services.review_requests.request_review(author, actor="user:operator")
    entered, release = Event(), Event()
    real_advance = chain._advance

    def blocked_advance(author_id, task_id):
        entered.set()
        assert release.wait(20)
        return real_advance(author_id, task_id)

    monkeypatch.setattr(chain, "_advance", blocked_advance)
    world.fake_cli.set("codex", sleep=1, stdout=codex_out({**RESULT, "verdict": "ready"}))
    world.services.executors.availability = AvailabilityPolicy(enabled=True, max_wait_seconds=0.2,
                                                               heartbeat_seconds=0.2)
    try:
        assert world.services.executors.run_task(reviewer, "codex_cli", "gpt-6.2-terra",
                                                 actor="user:operator", wait=False)["outcome"] == "running"
        background = world.services.executors.background.get(reviewer)
        assert background is not None
        assert entered.wait(20)
        assert background.done.wait(3)
    finally:
        release.set()
    wait_chain()
    assert world.services.executors.background.join(20)     # ORQ-T74: the analysis is in the background too, still working
    wait_chain()
    assert chain.status(author)["step"] == "waiting_person"


def test_passive_process_stop_prevents_coordinator_from_dispatching(world, monkeypatch):
    author = make_author(world)
    reviewer = f"{author}-review-1"
    chain = world.services.review_chain
    chain.plan(author, reviewer, "codex_cli", "gpt-6.2-terra", actor="user:operator")
    world.services.review_requests.request_review(author, actor="user:operator")
    original_after = chain.after_attempt
    monkeypatch.setattr(chain, "after_attempt", lambda _task_id: None)
    world.fake_cli.set("codex", stdout=codex_out({**RESULT, "verdict": "ready"}))
    world.services.executors.run_task(reviewer, "codex_cli", "gpt-6.2-terra", actor="user:operator")
    monkeypatch.setattr(chain, "after_attempt", original_after)
    context = multiprocessing.get_context("spawn")
    queue = context.Queue()
    child = context.Process(target=_stop_from_passive_process,
                            args=(str(world.services.settings.local_dir), author, queue))
    child.start()
    response = queue.get(timeout=20)
    child.join(20)
    assert child.exitcode == 0
    assert response["stopped"] is True
    chain.after_attempt(reviewer)
    wait_chain()
    assert chain.status(author)["analysis_task_id"] is None
    assert len(world.fake_cli.calls("codex")) == 2


def test_stop_rereads_analysis_after_stale_initial_status(world, monkeypatch):
    author = make_author(world)
    reviewer = f"{author}-review-1"
    chain = world.services.review_chain
    chain.plan(author, reviewer, "codex_cli", "gpt-6.2-terra", actor="user:operator")
    world.services.review_requests.request_review(author, actor="user:operator")
    original_after = chain.after_attempt
    monkeypatch.setattr(chain, "after_attempt", lambda _task_id: None)
    world.fake_cli.set("codex", stdout=codex_out({**RESULT, "verdict": "ready"}))
    world.services.executors.run_task(reviewer, "codex_cli", "gpt-6.2-terra", actor="user:operator")
    monkeypatch.setattr(chain, "after_attempt", original_after)
    read_old, release_read, before_launch, release_launch = Event(), Event(), Event(), Event()
    real_status = chain.status
    real_run = world.services.executors.run_task

    def status(author_id):
        value = real_status(author_id)
        if current_thread().name.startswith("stop-caller") and not read_old.is_set():
            read_old.set()
            assert release_read.wait(20)
        return value

    def run(task_id, *args, **kwargs):
        if task_id.endswith("-analysis-1"):
            before_launch.set()
            assert release_launch.wait(20)
        return real_run(task_id, *args, **kwargs)

    monkeypatch.setattr(chain, "status", status)
    monkeypatch.setattr(world.services.executors, "run_task", run)
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="stop-caller") as pool:
        stopped = pool.submit(chain.stop, author)
        try:
            assert read_old.wait(20)
            chain.after_attempt(reviewer)
            assert before_launch.wait(20)
            release_read.set()
            assert stopped.result(timeout=20)["stop"] == "stopped_by_person"
        finally:
            release_read.set()
            release_launch.set()
    wait_chain()
    assert world.services.tasks.get_task(f"{author}-analysis-1")["state"] == "cancelled"
    assert len(world.fake_cli.calls("codex")) == 2
