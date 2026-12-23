# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""ORQ-T76: after a chain that stopped or ended, another one can be confirmed; and a waiting chain notices what happened.

A new confirmation saves a new plan, and everything of the chain is read from that plan on: no stop, round, warning or
acceptance of the earlier one is kept, and a late step of the earlier one moves nothing (A4/B5). The plan names the reviewer
that really runs (B5). A step that a quota warning stopped and that somebody resumed outside the chain takes the chain on,
or stops it with its cause (B6/A5). A read-only app under a pause is still read only (B10). A reviewer that a stopped chain
left paused without a result is cancelled, so that the person can ask for another review. The apps are the fakes of
``test_gui_executor_launch``: no real CLI is started and no quota is spent."""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from multiagent.services import ServiceError
from test_executor_antigravity import MODEL, service_run
from test_executor_recipe_launch import activate, launch as recipe_launch, store_recipe, world as recipe_world  # noqa: F401
from test_executor_recipe_service import Fake as RecipeFake, HELP_STDIN, stdin_recipe
from test_executor_services import claude_out, codex_out, copilot_out
from test_gui_executor_launch import allow_write, launch_body, post_launch, register_folder
from test_orq_t71b import AUTHOR_MODEL, GUI_LAUNCH, REVIEW_MODEL, make_author, world  # noqa: F401  (fixture)
from test_orq_t72a import wait_chain
from test_orq_t73a_backend import (AGY, COPILOT, LAUNCH_FLOOR, PAUSE_FLOOR, Script, agy, ask_chain,  # noqa: F401
                                   chain_to_warning, events_of, expected_of, last_attempt, pause_of, result, set_agy)
from test_orq_t75 import WAITING, click_continue, click_stop, hold_place, stops, where

PLANNED, STATE, STOPPED = "review_chain.planned", "review_chain.state", "review_chain.stopped"
DONE = ("waiting_person", None)
WAIT = 30


def follow_up(world, author, text="Do something else"):
    """The person sends the author another message; it delivers one more attempt."""
    before = world.services.tasks.get_task(author)["attempt"]
    response = post_launch(world, launch_body("codex_cli", model=AUTHOR_MODEL, task=text, follow_up_of=author))
    wait_chain()
    assert response.status_code == 200, response.text
    task = world.services.tasks.get_task(author)
    assert (task["state"], task["attempt"]) == ("submitted", before + 1)


def short(author, calls) -> list[str]:
    return [task_id.removeprefix(author) for task_id, _kwargs in calls]


def plans(world, author) -> list[dict]:
    return [event for event in events_of(world, PLANNED) if event["task_id"] == author]


def state_of(world, task_id) -> str:
    return world.services.tasks.get_task(task_id)["state"]


class Gates:
    """Holds the app of the given tasks inside its attempt until ``open`` is called for it."""

    def __init__(self, world, monkeypatch, *task_ids):
        self.gates = {task_id: (Event(), Event()) for task_id in task_ids}
        real = world.services.executors._call_adapter

        def call(adapter, request, *args, **kwargs):
            if request.task_id in self.gates:
                inside, release = self.gates[request.task_id]
                inside.set()
                assert release.wait(WAIT), f"{request.task_id} was never released"
            return real(adapter, request, *args, **kwargs)

        monkeypatch.setattr(world.services.executors, "_call_adapter", call)

    def inside(self, task_id):
        assert self.gates[task_id][0].wait(WAIT), f"{task_id} never started"

    def open(self, *task_ids):
        for task_id in task_ids or self.gates:
            self.gates[task_id][1].set()


# --------------------------------------------------------------------------- 1: a new confirmation after a chain that stopped

def stop_first_chain(world, monkeypatch, script, author, cause) -> None:
    """Take the first chain (reviewer: agy) to ``cause`` by its real path, up to where the chat can ask for another."""
    chain, executors = world.services.review_chain, world.services.executors
    path = f"{GUI_LAUNCH}/{author}/review"
    if cause == "quota":                                       # 0 %: the route cancels the reviewer
        script.quota["review"] = [0]
        assert ask_chain(world, author).status_code == 409
    elif cause == "stopped_by_person":
        script.quota["review"] = [PAUSE_FLOOR]
        assert ask_chain(world, author).status_code == 409
        assert where(world, author) == WAITING
        click_stop(world, author)
    elif cause == "start_refused":
        wrapped, refused = executors.run_task, []

        def run(task_id, *args, **kwargs):
            if not refused:
                refused.append(task_id)
                raise ServiceError("invalid_state", "Start refused", status=409)
            return wrapped(task_id, *args, **kwargs)

        monkeypatch.setattr(executors, "run_task", run)
        assert ask_chain(world, author).status_code == 409
    elif cause == "restart":                                   # the program ended before the reviewer started
        chain.plan(author, f"{author}-review-1", AGY, MODEL, actor="user:operator")
        world.services.review_requests.request_review(author, actor="user:operator")
        chain.close()
        chain.start_and_reconcile()
    elif cause == "sensitive_path":                            # the author's round leaves a new attempt to review
        real = world.services.envelopes.get_result

        def get_result(task_id, *args, **kwargs):
            value = real(task_id, *args, **kwargs)
            return {**value, "patch": {"files": [".env"]}} if task_id == author and value["attempt"] == 2 else value

        monkeypatch.setattr(world.services.envelopes, "get_result", get_result)
        script.verdicts["review"] = ["needs_changes"]
        assert ask_chain(world, author, rounds=1).status_code == 200
    else:                                                      # the review was delivered: the person asks for more work
        give_back = None
        if cause == "failed":
            real_advance, broken = chain._advance, []

            def advance(*args):
                if not broken:
                    broken.append(args)
                    raise RuntimeError("the dispatch broke")
                return real_advance(*args)

            monkeypatch.setattr(chain, "_advance", advance)
        elif cause == "no_free_place":
            give_back = hold_place(world, "codex")
        elif cause == "reviewer_blocked":
            script.verdicts["review"] = ["blocked"]
        elif cause == "reviewer_failed":
            script.verdicts["review"] = ["failed"]
        elif cause == "out_of_plan":
            real_group, closed = world.services.tasks.get_group, []

            def get_group(group_id, *args, **kwargs):
                value = real_group(group_id, *args, **kwargs)
                if state_of(world, author) == "submitted" and not closed and any(
                        task["id"] == f"{author}-review-1" and task["state"] == "submitted"
                        for task in world.services.tasks.list_tasks()):
                    closed.append(group_id)
                    return {**value, "lifecycle_state": "closed"}
                return value

            monkeypatch.setattr(world.services.tasks, "get_group", get_group)
        response = post_launch(world, {"executor_id": AGY, "model": MODEL, "confirmed": True, "analyze": True,
                                       "rounds": 0}, path)
        wait_chain()
        assert response.status_code == 200, response.text
        if give_back:
            give_back()
        assert where(world, author) == ("waiting_person", None if cause == "finished" else cause)
        follow_up(world, author)
        return
    assert chain.status(author)["stop"] == cause


@pytest.mark.parametrize("cause, attempt, first", [
    ("quota", 1, "-review-1-2"), ("stopped_by_person", 1, "-review-1-2"), ("start_refused", 1, "-review-1-2"),
    ("restart", 1, "-review-1"), ("sensitive_path", 2, "-review-2"), ("failed", 2, "-review-2"),
    ("no_free_place", 2, "-review-2"), ("reviewer_blocked", 2, "-review-2"), ("reviewer_failed", 2, "-review-2"),
    ("out_of_plan", 2, "-review-2"), ("finished", 2, "-review-2")])
def test_a_chain_confirmed_after_one_that_stopped_runs_exactly_what_was_confirmed(agy, monkeypatch, cause, attempt, first):
    world, chain = agy, agy.services.review_chain
    author = make_author(world)
    script = Script(world, monkeypatch)
    stop_first_chain(world, monkeypatch, script, author, cause)
    script.quota.clear()
    script.verdicts.clear()
    script.verdicts["review"] = ["needs_changes", "needs_changes", "ready"]
    launched = len(script.calls)

    response = ask_chain(world, author, COPILOT, REVIEW_MODEL, rounds=2)
    assert response.status_code == 200, response.text
    assert response.json()["task_id"] == author + first
    second, third = f"-review-{attempt + 1}", f"-review-{attempt + 2}"
    assert short(author, script.calls[launched:]) == [first, "", second, "", third, f"-analysis-{attempt + 2}"]
    status = chain.status(author)
    assert (status["step"], status["stop"]) == DONE, status
    assert (status["round"], status["rounds"]) == (2, 2)
    assert status["plan"]["reviewer"] == {"executor_id": COPILOT, "model": REVIEW_MODEL, "task_id": author + first}
    assert status["reviewer_task_id"] == author + third
    assert status["analysis_task_id"] == f"{author}-analysis-{attempt + 2}" and status["analysis_result"] is not None
    assert len(plans(world, author)) == 2
    refs = {event["payload"]["plan_ref"] for event in chain._events(author) if event["type"] == STATE}
    assert refs == {plans(world, author)[-1]["seq"]}


@pytest.mark.parametrize("verdict, launched", [("ready", ["-review-1-2", "-analysis-1"]),
                                               ("needs_changes", ["-review-1-2", "", "-review-2", "-analysis-2"])])
def test_the_plan_names_the_reviewer_that_really_runs_after_a_cancelled_one(agy, monkeypatch, verdict, launched):
    """A plain review was cancelled by the quota; the chain confirmed next has another reviewer task (``-2``)."""
    world, chain = agy, agy.services.review_chain
    author = make_author(world)
    script = Script(world, monkeypatch, quota={"review": [0]}, verdicts={"review": ["ready", verdict]})
    plain = post_launch(world, {"executor_id": AGY, "model": MODEL, "confirmed": True}, f"{GUI_LAUNCH}/{author}/review")
    assert plain.status_code == 409 and chain.status(author) is None
    assert state_of(world, f"{author}-review-1") == "cancelled"
    seen, wrapped = [], world.services.executors.run_task

    def run(task_id, *args, **kwargs):
        if task_id == f"{author}-review-1-2":
            seen.append(chain.status(author))
        return wrapped(task_id, *args, **kwargs)

    monkeypatch.setattr(world.services.executors, "run_task", run)
    before = len(script.calls)
    response = ask_chain(world, author, COPILOT, REVIEW_MODEL, rounds=1)
    assert response.status_code == 200 and response.json()["created"] is True, response.text
    assert seen[0]["reviewer_task_id"] == seen[0]["plan"]["reviewer"]["task_id"] == f"{author}-review-1-2"
    assert short(author, script.calls[before:]) == launched
    assert where(world, author) == DONE and chain.status(author)["analysis_result"] is not None
    launches = world.client.get("/gui/api/executors/launches", headers=world.auth).json()["launches"]
    row = next(item for item in launches if item["task_id"] == f"{author}-review-1-2")
    assert (row["parent_task_id"], row["role"]) == (author, "review")


def test_the_real_reviewer_waits_at_the_warning_and_the_click_continues_it(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    author = make_author(world)
    script = Script(world, monkeypatch, quota={"review": [0, PAUSE_FLOOR]})
    assert ask_chain(world, author).status_code == 409
    set_agy(world, 100)
    if pause_of(world) is not None:
        world.services.executors.lift_pause(AGY, actor="user:operator", reason="test: the reset came")
    assert ask_chain(world, author).status_code == 409
    assert where(world, author) == WAITING                     # its first warning, although the chat asked twice
    assert chain.status(author)["quota_warning"]["task_id"] == f"{author}-review-1-2"
    assert click_continue(world, author).status_code == 202
    assert where(world, author) == DONE
    assert short(author, script.calls)[-2:] == ["-review-1-2", "-analysis-1"]


# --------------------------------------------------------------------------- 1: what the new plan does not inherit

def test_a_new_plan_keeps_no_round_stop_warning_or_acceptance_of_the_earlier_one(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    world.services.gui_settings.set_chain_quota_accept_scope("whole_chain")
    author = make_author(world)
    script = Script(world, monkeypatch, quota={"review": [PAUSE_FLOOR] * 3},
                    verdicts={"review": ["ready", "needs_changes", "blocked"]})
    assert ask_chain(world, author, rounds=1).status_code == 409
    assert click_continue(world, author).status_code == 202
    old = chain.status(author)
    assert (old["stop"], old["round"]) == ("reviewer_blocked", 1)
    assert any(event["payload"].get("quota_acceptance") for event in chain._events(author))
    seq = pause_of(world)["seq"]
    follow_up(world, author)
    seen, wrapped = [], world.services.executors.run_task

    def run(task_id, *args, **kwargs):
        if task_id == f"{author}-review-3":
            seen.append((chain.status(author), chain.accepted_pause(author, task_id, AGY),
                         chain.accepted_pause(author, f"{author}-review-2", AGY)))
        return wrapped(task_id, *args, **kwargs)

    monkeypatch.setattr(world.services.executors, "run_task", run)
    before = len(script.calls)
    assert ask_chain(world, author, COPILOT, REVIEW_MODEL).status_code == 200
    fresh, mine, earlier = seen[0]
    assert (fresh["step"], fresh["stop"], fresh["detail"], fresh["round"], fresh["rounds"]) == ("reviewing", None, None, 0, 0)
    assert fresh["quota_warning"] is None and fresh["quota_acceptance"] is None and fresh["sensitive"] == []
    assert fresh["analysis_task_id"] is None and fresh["analysis_result"] is None
    assert mine is None and earlier is None and pause_of(world)["seq"] == seq
    assert short(author, script.calls[before:]) == ["-review-3", "-analysis-3"]
    assert all(not kwargs.get("accept_quota_warning") and "quota_chain_id" not in kwargs
               for _task, kwargs in script.calls[before:])
    assert where(world, author) == DONE and chain.status(author)["round"] == 0
    assert all(not event["payload"].get("quota_acceptance") for event in chain._events(author))


def test_nothing_starts_without_a_new_confirmation(agy, monkeypatch):
    """After the stop, a plain review runs alone: it neither revives the chain nor saves a plan."""
    world, chain = agy, agy.services.review_chain
    author = make_author(world)
    script = Script(world, monkeypatch, quota={"review": [0]}, verdicts={"review": ["ready", "needs_changes"]})
    assert ask_chain(world, author, rounds=2).status_code == 409
    before, stopped = len(script.calls), chain.status(author)
    chain.after_attempt(f"{author}-review-1")
    chain.reconcile()
    wait_chain()
    assert len(script.calls) == before and chain.status(author) == stopped
    plain = post_launch(world, {"executor_id": COPILOT, "model": REVIEW_MODEL, "confirmed": True},
                        f"{GUI_LAUNCH}/{author}/review")
    wait_chain()
    assert plain.status_code == 200, plain.text
    assert short(author, script.calls[before:]) == ["-review-1-2"]
    assert chain.status(author) == stopped and len(plans(world, author)) == 1


def test_a_chain_that_waits_at_a_warning_is_not_replaced(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    author = make_author(world)
    script = Script(world, monkeypatch, quota={"review": [PAUSE_FLOOR]})
    assert ask_chain(world, author, rounds=1).status_code == 409
    follow_up(world, author)                                   # now another attempt could be reviewed
    waiting, before = chain.status(author), len(script.calls)
    response = ask_chain(world, author, COPILOT, REVIEW_MODEL, rounds=2)
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["details"]["reason"] == "chain_plan_differs"
    assert chain.status(author) == waiting and len(script.calls) == before and len(plans(world, author)) == 1
    click_stop(world, author)
    assert ask_chain(world, author, COPILOT, REVIEW_MODEL, rounds=0).status_code == 200
    assert short(author, script.calls[before:]) == ["-review-2", "-analysis-2"] and where(world, author) == DONE


def test_two_confirmations_after_a_stop_save_one_plan(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    author = make_author(world)
    Script(world, monkeypatch, quota={"review": [0]})
    assert ask_chain(world, author).status_code == 409
    real_write, inside, release = chain._write, Event(), Event()

    def write(author_id, kind, payload):
        if kind == PLANNED and not inside.is_set():
            inside.set()
            assert release.wait(WAIT)
        return real_write(author_id, kind, payload)

    monkeypatch.setattr(chain, "_write", write)

    def plan(rounds):
        try:                                                   # the route always passes the first id of the attempt
            return chain.plan(author, f"{author}-review-1", COPILOT, REVIEW_MODEL, actor="user:operator", rounds=rounds)
        except ServiceError as error:
            return error.details["reason"]

    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(plan, 2)
        assert inside.wait(WAIT)
        second = pool.submit(plan, 0)
        release.set()
        saved = first.result(timeout=WAIT)
        assert second.result(timeout=WAIT) == "chain_plan_differs"
    assert saved["rounds"] == 2 and saved["reviewer_task_id"] == f"{author}-review-1-2"
    assert plan(2) == saved and len(plans(world, author)) == 2


def test_a_confirmation_whose_reviewer_already_delivered_opens_no_chain(agy, monkeypatch):
    """The second of two tabs, when the chain of the first one has ended: nothing would ever move that plan."""
    world, chain = agy, agy.services.review_chain
    author = make_author(world)
    Script(world, monkeypatch)
    assert ask_chain(world, author, COPILOT, REVIEW_MODEL).status_code == 200
    ended = chain.status(author)
    assert (ended["step"], ended["stop"]) == DONE
    assert chain.plan(author, f"{author}-review-1", COPILOT, REVIEW_MODEL, actor="user:operator", rounds=3) == ended
    assert chain.status(author) == ended and len(plans(world, author)) == 1


def test_a_plan_that_no_reviewer_could_follow_is_refused_before_it_is_saved(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    author = make_author(world)
    Script(world, monkeypatch, quota={"review": [0]})
    assert ask_chain(world, author).status_code == 409
    stopped, real_group = chain.status(author), world.services.tasks.get_group
    monkeypatch.setattr(world.services.tasks, "get_group",
                        lambda *args, **kwargs: {**real_group(*args, **kwargs), "lifecycle_state": "closed"})
    with pytest.raises(ServiceError) as caught:
        chain.plan(author, f"{author}-review-1", COPILOT, REVIEW_MODEL, actor="user:operator")
    assert caught.value.status == 409 and caught.value.details["reason"] == "group_closed"
    assert chain.status(author) == stopped and len(plans(world, author)) == 1


# --------------------------------------------------------------------------- 1: Stop and late results

def test_stop_on_the_second_chain_cancels_its_steps_and_no_step_of_the_first(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    author = make_author(world)
    script = Script(world, monkeypatch, quota={"review": [100, PAUSE_FLOOR]})
    wrapped = world.services.executors.run_task

    def run(task_id, *args, **kwargs):
        if task_id != f"{author}-review-1":
            return wrapped(task_id, *args, **kwargs)
        world.fake_cli.set("copilot", stdout="", stderr="You've hit your usage limit", exit=1)
        return script.real(task_id, *args, **kwargs)

    monkeypatch.setattr(world.services.executors, "run_task", run)
    ask_chain(world, author, COPILOT, REVIEW_MODEL)
    assert where(world, author) == ("waiting_person", "quota") and state_of(world, f"{author}-review-1") == "cancelled"
    follow_up(world, author)
    script.quota["review"] = [PAUSE_FLOOR]
    assert ask_chain(world, author).status_code == 409
    assert where(world, author) == WAITING
    answer = click_stop(world, author)
    assert answer["stopped"] is True and answer["reviewer_task_id"] == f"{author}-review-2"
    assert where(world, author) == ("stopped", "stopped_by_person")
    assert state_of(world, f"{author}-review-2") == "cancelled"
    assert state_of(world, author) == "submitted"


def test_a_late_result_of_the_first_chain_does_not_touch_the_second(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    author = make_author(world)
    script = Script(world, monkeypatch)
    old, new = f"{author}-review-1", f"{author}-review-1-2"
    gates = Gates(world, monkeypatch, old, new)
    with ThreadPoolExecutor(2) as pool:
        try:
            first = pool.submit(ask_chain, world, author, AGY, MODEL, 2)
            gates.inside(old)
            click_stop(world, author)
            second = pool.submit(ask_chain, world, author, COPILOT, REVIEW_MODEL)
            gates.inside(new)
            running = chain.status(author)
            assert (running["step"], running["stop"], running["reviewer_task_id"]) == ("reviewing", None, new)
            gates.open(old)
            first.result(timeout=WAIT)                         # its attempt ended and told the chain
            chain.after_attempt(old)
            wait_chain()
            assert chain.status(author) == running and state_of(world, old) == "cancelled"
        finally:
            gates.open()
        assert second.result(timeout=WAIT).status_code == 200
    wait_chain()
    assert where(world, author) == DONE
    assert short(author, script.calls) == ["-review-1", "-review-1-2", "-analysis-1"]


@pytest.mark.parametrize("window", ["launch", "dispatch"])
def test_a_late_thread_of_the_first_chain_neither_launches_nor_stops_the_second(agy, monkeypatch, window):
    """``launch``: the first chain was about to start its second review. ``dispatch``: it was about to read its first one."""
    world, chain = agy, agy.services.review_chain
    author = make_author(world)
    script = Script(world, monkeypatch, verdicts={"review": ["needs_changes"]})
    name = "_launch_step" if window == "launch" else "_advance"
    real, entered, release, ended = getattr(chain, name), Event(), Event(), Event()

    def late(author_id, task_id, *args, **kwargs):
        if entered.is_set() or task_id != author + ("-review-2" if window == "launch" else "-review-1"):
            return real(author_id, task_id, *args, **kwargs)
        entered.set()
        assert release.wait(WAIT)
        try:
            return real(author_id, task_id, *args, **kwargs)
        finally:
            ended.set()

    monkeypatch.setattr(chain, name, late)
    new = author + ("-review-2-2" if window == "launch" else "-review-2")
    gates = Gates(world, monkeypatch, new)
    body = {"executor_id": AGY, "model": MODEL, "confirmed": True, "analyze": True, "rounds": 1}
    assert post_launch(world, body, f"{GUI_LAUNCH}/{author}/review").status_code == 200
    assert entered.wait(WAIT)
    click_stop(world, author)
    if window == "dispatch":
        response = post_launch(world, launch_body("codex_cli", model=AUTHOR_MODEL, task="More", follow_up_of=author))
        assert response.status_code == 200, response.text
    before = len(script.calls)
    with ThreadPoolExecutor(1) as pool:
        try:
            second = pool.submit(post_launch, world, {**body, "executor_id": COPILOT, "model": REVIEW_MODEL, "rounds": 0},
                                 f"{GUI_LAUNCH}/{author}/review")
            gates.inside(new)
            running = chain.status(author)
            assert (running["step"], running["stop"], running["reviewer_task_id"]) == ("reviewing", None, new)
            release.set()
            assert ended.wait(WAIT)
            wait_chain()
            assert chain.status(author) == running
        finally:
            release.set()
            gates.open()
        assert second.result(timeout=WAIT).status_code == 200
    wait_chain()
    assert where(world, author) == DONE
    assert short(author, script.calls[before:]) == [new.removeprefix(author), "-analysis-2"]


def test_a_late_end_of_the_author_in_the_first_chain_does_not_stop_the_second_while_it_applies(agy, monkeypatch):
    """Both chains have the author's own task as a step: only the chain that the end was told to may read it."""
    world, chain = agy, agy.services.review_chain
    author = make_author(world)
    script = Script(world, monkeypatch, verdicts={"review": ["needs_changes", "needs_changes"]})
    real_advance, real_launch = chain._advance, chain._launch_step
    entered, release, ended, applied = Event(), Event(), Event(), []

    def advance(author_id, task_id):
        if task_id != author or entered.is_set():
            return real_advance(author_id, task_id)
        entered.set()
        assert release.wait(WAIT)
        try:
            return real_advance(author_id, task_id)
        finally:
            ended.set()

    def launch_step(author_id, task_id, *args, **kwargs):
        if entered.is_set() and task_id == author:             # the second chain applies; its author has not started yet
            applied.append(chain.status(author))
            release.set()
            assert ended.wait(WAIT)
            assert chain.status(author) == applied[0]
        return real_launch(author_id, task_id, *args, **kwargs)

    monkeypatch.setattr(chain, "_advance", advance)
    monkeypatch.setattr(chain, "_launch_step", launch_step)
    try:
        body = {"executor_id": AGY, "model": MODEL, "confirmed": True, "analyze": True, "rounds": 1}
        assert post_launch(world, body, f"{GUI_LAUNCH}/{author}/review").status_code == 200
        assert entered.wait(WAIT)                              # the first round ended and nobody has read it yet
        click_stop(world, author)
        assert state_of(world, author) == "submitted"
        before = len(script.calls)
        assert ask_chain(world, author, COPILOT, REVIEW_MODEL, rounds=1).status_code == 200
    finally:
        release.set()
    assert len(applied) == 1 and applied[0]["step"] == "applying"
    assert where(world, author) == DONE, chain.status(author)
    assert short(author, script.calls[before:]) == ["-review-2", "", "-review-3", "-analysis-3"]


# --------------------------------------------------------------------------- 1: restarts and earlier databases

def test_a_restart_handles_each_author_once_and_only_its_last_chain(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    author, idle = make_author(world), make_author(world)
    script = Script(world, monkeypatch, quota={"review": [0, 0]})
    for each in (author, idle):
        assert ask_chain(world, each).status_code == 409
        assert where(world, each) == ("waiting_person", "quota")
        if pause_of(world) is not None:      # so that the next review is asked for too
            world.services.executors.lift_pause(AGY, actor="user:operator", reason="test")
    chain.plan(author, f"{author}-review-1", COPILOT, REVIEW_MODEL, actor="user:operator", rounds=2)
    world.services.review_requests.request_review(author, actor="user:operator")
    handled, real_stop, launched = [], chain.stop_reason, len(script.calls)

    def stop_reason(author_id, reason, *args, **kwargs):
        handled.append((author_id, reason))
        return real_stop(author_id, reason, *args, **kwargs)

    monkeypatch.setattr(chain, "stop_reason", stop_reason)
    chain.close()
    chain.start_and_reconcile()
    wait_chain()
    assert handled == [(author, "restart")] and len(script.calls) == launched
    assert where(world, author) == ("waiting_person", "restart") and stops(world, author) == [None, "restart"]
    assert where(world, idle) == ("waiting_person", "quota")
    chain.close()
    chain.start_and_reconcile()
    assert len(handled) == 1


def old_event(world, author, kind, payload) -> int:
    """An event as the earlier version wrote it, straight into the log."""
    store = world.services.tasks.store
    with store.transaction() as conn:
        return store.append_event(conn, kind, actor="system:review_chain", task_id=author, payload=payload,
                                  group_id=world.services.tasks.get_task(author)["group_id"])


def old_plan(world, author, rounds=0) -> int:
    old_event(world, author, PLANNED, {
        "reviewer": {"executor_id": AGY, "model": MODEL, "task_id": f"{author}-review-1"},
        "author": {"executor_id": "codex_cli", "model": AUTHOR_MODEL}, "folder_id": None, "folder_path": None,
        "permission": "read", "analyze": True, "rounds": rounds, "actor": "user:operator",
        "confirmed_at": "2026-12-01T10:00:00+00:00", "confirmation_ref": None,
        "continuity": world.services.gui_settings.resolve("continuity")})
    return plans(world, author)[-1]["seq"]


@pytest.mark.parametrize("ending", ["stopped", "quota", "stuck"])
def test_a_database_of_the_earlier_version_goes_on(agy, monkeypatch, ending):
    """``stuck``: the earlier version left the chain reviewing with a cancelled reviewer (B5); the restart closes it."""
    world, chain = agy, agy.services.review_chain
    author = make_author(world)
    script = Script(world, monkeypatch, verdicts={"review": ["needs_changes"]})
    ref = old_plan(world, author, rounds=3)
    world.services.review_requests.request_review(author, actor="user:operator")
    world.services.tasks.transition(f"{author}-review-1", "cancel", actor="user:operator", cause="limit")
    if ending != "stuck":
        old_event(world, author, STATE, {"round": 2, "plan_ref": ref, "step": "waiting_person", "stop": "quota",
                                         "detail": "old"})
    if ending == "stopped":
        old_event(world, author, STOPPED, {"step": "stopped", "stop": "stopped_by_person"})
    assert chain.status(author)["rounds"] == 3
    chain.close()
    chain.start_and_reconcile()
    assert where(world, author) == {"stopped": ("stopped", "stopped_by_person"), "quota": ("waiting_person", "quota"),
                                    "stuck": ("waiting_person", "restart")}[ending]
    assert script.calls == []
    assert ask_chain(world, author, COPILOT, REVIEW_MODEL, rounds=1).status_code == 200
    assert short(author, script.calls) == ["-review-1-2", "", "-review-2", "-analysis-2"]
    status = chain.status(author)
    assert (status["step"], status["stop"]) == DONE and (status["round"], status["detail"]) == (1, None)


def test_a_chain_of_the_earlier_version_that_waits_still_continues(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    author = make_author(world)
    Script(world, monkeypatch, quota={"review": [PAUSE_FLOOR]})
    old_plan(world, author)
    chain.start()
    asked = world.services.review_requests.request_review(author, actor="user:operator")
    world.services.executors.run_task(asked["review_task_id"], AGY, MODEL, actor="user:operator")
    wait_chain()
    assert where(world, author) == WAITING
    assert click_continue(world, author).status_code == 202 and where(world, author) == DONE
    assert chain.status(author)["analysis_result"] is not None


# --------------------------------------------------------------------------- 3: the warned step was resumed outside

def resume_outside(world, percent=100, run=None):
    """The app may run again and ``resume-due`` resumes what waited, as the command line does; no click of the chain."""
    executors = world.services.executors
    if pause_of(world) is not None:
        executors.lift_pause(AGY, actor="user:operator", reason="test: the reset came")
    set_agy(world, percent)
    if run is not None:
        world.fake_agy.set(run=run)
    outcomes = [item["outcome"] for item in executors.resume_due()["resumed"]]
    wait_chain()
    return outcomes


@pytest.mark.parametrize("step, launched", [("reviewing", ["-analysis-2"]), ("analyzing", []),
                                            ("applying", ["-review-2", "-analysis-2"])])
def test_a_warned_step_delivered_outside_takes_the_chain_on(agy, monkeypatch, step, launched):
    world, chain = agy, agy.services.review_chain
    world.services.gui_settings.set_chain_quota_accept_scope("whole_chain")
    author, script = chain_to_warning(world, monkeypatch, step, PAUSE_FLOOR)
    script.quota.clear()
    before, number = len(script.calls), chain.status(author)["round"]
    assert where(world, author) == WAITING
    assert resume_outside(world) == ["submitted"]
    assert short(author, script.calls[before:]) == launched     # the steps the person had confirmed, and only them
    status = chain.status(author)
    assert (status["step"], status["stop"]) == DONE, status
    assert status["round"] == number and status["analysis_result"] is not None and status["quota_warning"] is None
    assert all(not kwargs.get("accept_quota_warning") and "quota_chain_id" not in kwargs
               for _task, kwargs in script.calls[before:])
    assert all(not event["payload"].get("quota_acceptance") for event in chain._events(author))
    assert len(events_of(world, "executor.pause_lifted")) == 1  # the one of the test: the chain lifted nothing
    assert click_continue(world, author).json()["detail"]["code"] == "chain_not_waiting"


def test_the_first_review_delivered_outside_goes_on_with_the_confirmed_rounds(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    author = make_author(world)
    script = Script(world, monkeypatch, quota={"review": [PAUSE_FLOOR]})
    assert ask_chain(world, author, rounds=1).status_code == 409
    before = len(script.calls)
    assert resume_outside(world, run=service_run(result("needs_changes"))) == ["submitted"]
    assert short(author, script.calls[before:]) == ["", "-review-2", "-analysis-2"]
    assert where(world, author) == DONE and chain.status(author)["round"] == 1


def test_after_a_delivery_outside_the_next_warning_waits_for_the_person(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    author, script = chain_to_warning(world, monkeypatch, "applying", PAUSE_FLOOR)
    script.quota = {"analysis": [LAUNCH_FLOOR]}
    before = len(script.calls)
    assert resume_outside(world) == ["submitted"]
    assert short(author, script.calls[before:]) == ["-review-2", "-analysis-2"]
    assert where(world, author) == WAITING and chain.status(author)["quota_warning"]["step"] == "analyzing"
    assert click_continue(world, author).status_code == 202 and where(world, author) == DONE


@pytest.mark.parametrize("step, cause", [("reviewing", "reviewer_failed"), ("analyzing", "failed"),
                                         ("applying", "author_failed")])
def test_a_warned_step_that_ended_badly_outside_stops_the_chain_with_its_cause(agy, monkeypatch, step, cause):
    world, chain = agy, agy.services.review_chain
    author, script = chain_to_warning(world, monkeypatch, step, PAUSE_FLOOR)
    before = len(script.calls)
    outcomes = resume_outside(world, run={"stdout": "no envelope here"})
    assert outcomes and outcomes != ["submitted"]
    assert where(world, author) == ("waiting_person", cause) and len(script.calls) == before
    assert chain.status(author)["quota_warning"] is None
    assert click_continue(world, author).json()["detail"]["code"] == "chain_not_waiting"


@pytest.mark.parametrize("percent, stop", [(PAUSE_FLOOR, "quota_warning"), (0, "quota")])
def test_a_warned_step_that_meets_the_quota_again_outside_shows_the_stop_of_now(agy, monkeypatch, percent, stop):
    world, chain = agy, agy.services.review_chain
    author, script = chain_to_warning(world, monkeypatch, "reviewing", PAUSE_FLOOR)
    old = chain.status(author)["quota_warning"]
    before = len(script.calls)
    assert resume_outside(world, percent) == ["quota_exhausted"]
    assert where(world, author) == ("waiting_person", stop) and len(script.calls) == before
    warning = chain.status(author)["quota_warning"]
    if stop == "quota":
        assert warning is None
        return
    assert warning["attempt_seq"] == last_attempt(world, old["task_id"])["seq"] != old["attempt_seq"]
    assert warning["pause_seq"] == pause_of(world)["seq"] != old["pause_seq"]
    script.quota.clear()
    assert click_continue(world, author).status_code == 202 and where(world, author) == DONE


def test_a_review_of_older_work_delivered_outside_opens_no_round(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    author = make_author(world)
    script = Script(world, monkeypatch, quota={"review": [PAUSE_FLOOR]})
    assert ask_chain(world, author, rounds=1).status_code == 409
    follow_up(world, author)
    before = len(script.calls)
    assert resume_outside(world, run=service_run(result("needs_changes"))) == ["submitted"]
    assert where(world, author) == ("waiting_person", "out_of_plan") and len(script.calls) == before
    task = world.services.tasks.get_task(author)
    assert (task["state"], task["attempt"]) == ("submitted", 2) and chain.status(author)["round"] == 0


@pytest.mark.parametrize("ending", ["submitted", "failed"])
def test_a_resume_from_another_process_is_noticed_and_accept_is_not_dead(agy, monkeypatch, ending):
    """``multiagent executors resume-due`` runs apart from the server that coordinates: it launches no step of the chain."""
    world, chain = agy, agy.services.review_chain
    author, script = chain_to_warning(world, monkeypatch, "reviewing", PAUSE_FLOOR)
    before = len(script.calls)
    chain.close()
    chain._started = True                                      # this service does not coordinate, as the command line
    assert not chain.coordinator
    resume_outside(world, run=None if ending == "submitted" else {"stdout": "no envelope here"})
    assert len(script.calls) == before
    if ending == "failed":
        assert where(world, author) == ("waiting_person", "reviewer_failed")
        return
    assert where(world, author) == WAITING
    chain.close()
    chain.start_and_reconcile()                                # the server again: nothing starts by itself
    wait_chain()
    assert where(world, author) == WAITING and len(script.calls) == before
    script.quota.clear()
    assert click_continue(world, author).status_code == 202
    assert short(author, script.calls[before:]) == ["-analysis-2"] and where(world, author) == DONE


def test_accepting_the_warning_of_a_step_somebody_cancelled_says_so_and_ends_the_wait(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    author, script = chain_to_warning(world, monkeypatch, "reviewing", PAUSE_FLOOR)
    world.services.tasks.transition(chain.status(author)["quota_warning"]["task_id"], "cancel", actor="user:operator",
                                    cause="not needed")
    before = len(script.calls)
    response = click_continue(world, author)
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "chain_step_changed" and detail["details"]["stop"] == "reviewer_failed"
    assert where(world, author) == ("waiting_person", "reviewer_failed") and len(script.calls) == before


def test_accept_while_the_step_runs_outside_changes_nothing_and_its_end_goes_on(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    author, script = chain_to_warning(world, monkeypatch, "reviewing", PAUSE_FLOOR)
    script.quota.clear()
    waiting = chain.status(author)
    task_id = waiting["quota_warning"]["task_id"]
    gates = Gates(world, monkeypatch, task_id)
    with ThreadPoolExecutor(1) as pool:
        try:
            job = pool.submit(resume_outside, world)
            gates.inside(task_id)
            with pytest.raises(ServiceError) as caught:
                chain.continue_after_quota_warning(author, actor="user:operator", expected=expected_of(waiting))
            assert caught.value.code == "chain_step_changed" and chain.status(author) == waiting
        finally:
            gates.open()
        assert job.result(timeout=WAIT) == ["submitted"]
    wait_chain()
    assert where(world, author) == DONE


# --------------------------------------------------------------------------- 5: the reviewer that a stopped chain left paused

def folder_author(world, tmp_path) -> str:
    folder_id = register_folder(world, tmp_path / "workspace")
    allow_write(world, folder_id)
    response = post_launch(world, launch_body("codex_cli", model=AUTHOR_MODEL, folder_id=folder_id))
    assert response.status_code == 200, response.text
    return response.json()["task_id"]


@pytest.mark.parametrize("cause", ["quota", "permission", "out_of_plan", "limit_while_running", "reviewer_failed"])
def test_a_review_can_be_asked_again_after_a_chain_stopped_with_its_reviewer_paused(agy, monkeypatch, tmp_path, cause):
    """The reviewer never delivered and nobody can take it on from the chat. The new request has another reviewer, and
    nothing starts before it."""
    world, chain = agy, agy.services.review_chain
    author = folder_author(world, tmp_path)
    reviewer = f"{author}-review-1"
    ends_at_once = cause in ("limit_while_running", "reviewer_failed")
    script = Script(world, monkeypatch, quota={"review": [] if ends_at_once else [PAUSE_FLOOR, 0]})
    folders = world.services.project_folders
    real_folder, scripted = folders.resolve_for_launch, world.services.executors.run_task
    if ends_at_once:
        error = "You've hit your usage limit" if cause == "limit_while_running" else "It broke"

        def run(task_id, *args, **kwargs):
            if task_id != reviewer:
                return scripted(task_id, *args, **kwargs)
            world.fake_cli.set("copilot", stdout="", stderr=error, exit=1)
            return script.real(task_id, *args, **kwargs)

        monkeypatch.setattr(world.services.executors, "run_task", run)
        ask_chain(world, author, COPILOT, REVIEW_MODEL)
        if pause_of(world, COPILOT) is not None:
            world.services.executors.lift_pause(COPILOT, actor="user:operator", reason="test: the reset came")
    else:
        assert ask_chain(world, author).status_code == 409
        assert where(world, author) == WAITING and state_of(world, reviewer) == "paused"       # it waits for the person
        if cause == "permission":
            monkeypatch.setattr(folders, "resolve_for_launch", lambda folder: {**real_folder(folder), "permission": "read"})
        elif cause == "out_of_plan":
            monkeypatch.setattr(folders, "resolve_for_launch", lambda folder: {**real_folder(folder), "path": "D:/other"})
        assert click_continue(world, author).status_code == (202 if cause == "quota" else 409)
        wait_chain()
        monkeypatch.setattr(folders, "resolve_for_launch", real_folder)
    assert where(world, author) == ("waiting_person", "quota" if cause == "limit_while_running" else cause)
    assert state_of(world, reviewer) == "cancelled" and state_of(world, author) == "submitted"
    record = [event["cause"] for event in world.services.tasks.store.events(limit=5000)
              if event["task_id"] == reviewer and "review chain stopped" in str(event["cause"])]
    assert record and all("by person" not in text for text in record)      # nobody pressed «Stop»
    before = len(script.calls)
    wait_chain()
    assert len(script.calls) == before
    script.quota.clear()
    response = ask_chain(world, author, COPILOT, REVIEW_MODEL)
    assert response.status_code == 200, response.text
    assert response.json()["created"] is True and response.json()["launch"] is not None
    assert short(author, script.calls[before:]) == ["-review-1-2", "-analysis-1"] and where(world, author) == DONE


def test_the_end_of_a_chain_keeps_a_reviewer_that_works_delivered_or_waits_for_an_answer(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    author = make_author(world)
    reviewer = f"{author}-review-1"
    Script(world, monkeypatch, quota={"review": [PAUSE_FLOOR]})
    assert ask_chain(world, author).status_code == 409 and where(world, author) == WAITING
    chain.close()
    chain.start_and_reconcile()
    assert where(world, author) == WAITING and state_of(world, reviewer) == "paused"
    ref, real_get = chain.status(author)["plan_ref"], world.services.tasks.get_task
    chain._write(author, STATE, {"step": "waiting_person", "stop": "quota", "quota_warning": None})
    cancelled = []
    monkeypatch.setattr(world.services.tasks, "transition", lambda task_id, action, **_more: cancelled.append((task_id, action)))
    for changed in ({"state": "running"}, {"state": "submitted"}, {"waiting": {"kind": "permission_blocked"}}):
        monkeypatch.setattr(world.services.tasks, "get_task", lambda task_id, _more=changed: {
            **real_get(task_id), **(_more if task_id == reviewer else {})})
        chain._release_reviewer(author, ref)
    monkeypatch.setattr(world.services.tasks, "get_task", real_get)
    real_status = world.services.executors.status
    for outcome in ("permission_blocked", "blocked_open_session", "secret_review_required"):
        with monkeypatch.context() as patch:
            patch.setattr(world.services.executors, "status", lambda task_id, _outcome=outcome: {
                "task": {**real_status(task_id)["task"], "attempts": [{"seq": 1, "outcome": _outcome}]}})
            chain._release_reviewer(author, ref)
    with monkeypatch.context() as patch:
        patch.setattr(chain, "_working", lambda task_id: task_id == reviewer)
        chain._release_reviewer(author, ref)
    with monkeypatch.context() as patch:
        patch.setattr(world.services.envelopes, "get_result", lambda *_args, **_kwargs: result())
        chain._release_reviewer(author, ref)
    chain._release_reviewer(author, ref - 1)                       # the late end of an earlier chain
    assert cancelled == []
    chain._release_reviewer(author, ref)
    assert cancelled == [(reviewer, "cancel")]


def test_the_end_of_a_chain_does_not_cancel_a_reviewer_that_a_resume_takes_at_that_moment(agy, monkeypatch):
    """Read as paused, it starts before the cancel is written: the resume wins and its review is delivered."""
    world, chain = agy, agy.services.review_chain
    author = make_author(world)
    reviewer = f"{author}-review-1"
    Script(world, monkeypatch, quota={"review": [PAUSE_FLOOR]})
    assert ask_chain(world, author).status_code == 409 and where(world, author) == WAITING
    chain._write(author, STATE, {"step": "waiting_person", "stop": "quota", "quota_warning": None})
    gates, real_get, jobs = Gates(world, monkeypatch, reviewer), world.services.envelopes.get_result, []
    with ThreadPoolExecutor(1) as pool:
        def get_result(task_id, *args, **kwargs):
            if task_id == reviewer and not jobs:
                jobs.append(pool.submit(resume_outside, world))
                gates.inside(reviewer)
            return real_get(task_id, *args, **kwargs)

        monkeypatch.setattr(world.services.envelopes, "get_result", get_result)
        try:
            chain._release_reviewer(author, chain.status(author)["plan_ref"])
            assert jobs and state_of(world, reviewer) == "running"
        finally:
            gates.open()
        assert jobs[0].result(timeout=WAIT) == ["submitted"]
    assert state_of(world, reviewer) == "submitted" and where(world, author) == ("waiting_person", "quota")


@pytest.mark.parametrize("window", ["running", "cancelling"])
@pytest.mark.parametrize("ending", ["failed", "submitted", "permission_blocked"])
def test_stop_while_the_first_review_ends_leaves_no_paused_reviewer_behind(agy, monkeypatch, window, ending):
    """The program of the reviewer ends after Stop read its task as running: before its attempt is looked up (``running``) or
    while it is cancelled (``cancelling``). Only one left paused with nothing to answer is cancelled, and then the chat can
    ask for another review."""
    world, chain, background = agy, agy.services.review_chain, agy.services.executors.background
    author = make_author(world)
    reviewer = f"{author}-review-1"
    script, gates = Script(world, monkeypatch), Gates(world, monkeypatch, reviewer)
    name, ended = "get" if window == "running" else "cancel", []
    real, real_status = getattr(background, name), world.services.executors.status

    def end_first(task_id):
        if task_id == reviewer and not ended:
            attempt = background._active[reviewer]
            ended.append(attempt)
            if ending != "submitted":
                world.fake_cli.set("copilot", stdout="", stderr="It broke", exit=1)
            gates.open(reviewer)
            assert attempt.done.wait(WAIT)
            assert state_of(world, reviewer) == ("submitted" if ending == "submitted" else "paused")
        return real(task_id)

    def status(task_id=None, *args, **kwargs):
        value = real_status(task_id, *args, **kwargs)
        if ending != "permission_blocked" or task_id != reviewer or not value["task"]["attempts"]:
            return value
        attempts = value["task"]["attempts"]
        return {**value, "task": {**value["task"], "attempts": [*attempts[:-1], {**attempts[-1], "outcome": ending}]}}

    monkeypatch.setattr(world.services.executors, "status", status)
    with ThreadPoolExecutor(1) as pool:
        try:
            first = pool.submit(ask_chain, world, author, COPILOT, REVIEW_MODEL)
            gates.inside(reviewer)
            monkeypatch.setattr(background, name, end_first)
            answer = click_stop(world, author)
        finally:
            gates.open()
        first.result(timeout=WAIT)
    wait_chain()
    assert ended and answer["running_elsewhere"] is False
    assert where(world, author) == ("stopped", "stopped_by_person")
    assert state_of(world, reviewer) == {"failed": "cancelled", "submitted": "submitted", "permission_blocked": "paused"}[ending]
    assert short(author, script.calls) == ["-review-1"]
    if ending == "failed":
        response = ask_chain(world, author, AGY, MODEL)
        assert response.status_code == 200 and response.json()["created"] is True, response.text
        assert short(author, script.calls) == ["-review-1", "-review-1-2", "-analysis-1"] and where(world, author) == DONE


def test_a_restart_frees_the_review_of_a_chain_that_the_earlier_version_left_stopped(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    author = make_author(world)
    script = Script(world, monkeypatch, quota={"review": [PAUSE_FLOOR]})
    assert ask_chain(world, author).status_code == 409
    old_event(world, author, STATE, {"round": 0, "step": "waiting_person", "stop": "quota", "quota_warning": None})
    launched = len(script.calls)
    chain.close()
    chain.start_and_reconcile()
    wait_chain()
    assert where(world, author) == ("waiting_person", "quota") and len(script.calls) == launched
    assert state_of(world, f"{author}-review-1") == "cancelled"
    response = ask_chain(world, author, COPILOT, REVIEW_MODEL)
    assert response.json()["created"] is True and where(world, author) == DONE


# --------------------------------------------------------------------------- 4: a paused candidate is still read only

def candidates(world, monkeypatch, *names, max_handoffs=2) -> None:
    real = world.services.gui_settings.resolve
    monkeypatch.setattr(world.services.gui_settings, "resolve", lambda kind: {
        **real(kind), "mode": "auto", "candidates": dict.fromkeys(names, "no_ask"), "max_handoffs": max_handoffs}
        if kind == "continuity" else real(kind))
    world.fake_cli.set("claude", stdout=claude_out(json.dumps(result())))


def ask_with_a_limited_reviewer(world, percent) -> str:
    """A copilot author; the codex reviewer hits its limit and agy, with ``percent`` left, is the first candidate."""
    author = make_author(world, COPILOT, REVIEW_MODEL)
    set_agy(world, percent)
    world.fake_cli.set("copilot", stdout=copilot_out(result()))
    world.fake_cli.set("codex", stdout="", stderr="You've hit your usage limit", exit=1)
    ask_chain(world, author, "codex_cli", AUTHOR_MODEL)
    return author


def test_a_candidate_under_its_pause_floor_waits_for_the_person_and_goes_on(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    candidates(world, monkeypatch, AGY)
    author = ask_with_a_limited_reviewer(world, PAUSE_FLOOR)
    assert where(world, author) == WAITING, chain.status(author)
    warning = chain.status(author)["quota_warning"]
    assert (warning["executor_id"], warning["band"], warning["step"]) == (AGY, "pause_floor", "reviewing")
    assert click_continue(world, author).status_code == 202
    assert where(world, author) == DONE, chain.status(author)    # its pause is still in force, and it is still read only
    assert pause_of(world) is not None and chain.status(author)["analysis_result"] is not None


def test_a_candidate_under_its_pause_floor_gives_way_to_the_next_one(agy, monkeypatch):
    world = agy
    candidates(world, monkeypatch, AGY, "claude_cli")
    author = ask_with_a_limited_reviewer(world, PAUSE_FLOOR)
    assert where(world, author) == DONE, world.services.review_chain.status(author)
    assert len(world.fake_cli.calls("claude")) == 1


def test_a_candidate_with_no_quota_stops_with_quota(agy, monkeypatch):
    candidates(agy, monkeypatch, AGY)
    author = ask_with_a_limited_reviewer(agy, 0)
    assert where(agy, author) == ("waiting_person", "quota")


def test_a_pause_never_makes_an_app_read_only(recipe_world, monkeypatch):
    pipe = RecipeFake(recipe_world.tmp / "pipe", "pipeagent")
    store_recipe(recipe_world.services, stdin_recipe(pipe.program), HELP_STDIN)
    activate(recipe_world.services, "recipe_pipeagent")
    services = recipe_world.services
    plan = {"continuity": {"mode": "auto", "candidates": {"recipe_pipeagent": "no_ask", "codex_cli": "no_ask"},
                           "max_handoffs": 1}}
    task = {"continuity": {"chain": ["recipe_pipeagent", "codex_cli"], "handoffs": 1}}
    monkeypatch.setattr(services.executors, "_pause_of", lambda _conn, _executor_id: {
        "until": None, "open_ended": True, "seq": 7, "payload": {"reason": "quota_exhausted"}})
    assert services.review_chain._allowed_candidate(task, "recipe_pipeagent", plan) is False
    assert services.review_requests.enforces_read_only("recipe_pipeagent") is False
    assert services.review_requests.enforces_read_only("codex_cli") is False      # who asks for a start still sees the pause
    assert services.review_requests.enforces_read_only("recipe_pipeagent", paused=True) is False
    monkeypatch.setattr(services.executors, "_executor", lambda executor_id: (_ for _ in ()).throw(ServiceError(
        "invalid_state", "Off", status=409, details={"reason": "executor_disabled"})))
    assert services.review_requests.enforces_read_only("codex_cli", paused=True) is False      # only a pause is overlooked
