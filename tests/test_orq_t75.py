# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""ORQ-T75: a review chain that waits keeps the person's click, never reviews old work and really stops.

The click that cannot start leaves the chain waiting for the same warning (B1), a step of an older attempt of the author
starts nothing (B2), a step with no free place says so (B3), «Stop» at the warning of a round also cancels that round (B4),
a click that lost a race writes no false stop (B7) and a plan is saved only for a result that can be reviewed, and never
handed back for another confirmation (A1). The apps are the fakes of ``test_gui_executor_launch``: no real CLI is started
and no quota is spent."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from threading import Event, current_thread

import pytest

from launch_click_helpers import approve_click, click_request
from multiagent.services import ServiceError
from test_executor_antigravity import MODEL
from test_executor_services import codex_out, copilot_out
from test_gui_executor_launch import allow_write, launch_body, post_launch, register_folder
from test_orq_t71b import AUTHOR_MODEL, GUI_LAUNCH, REVIEW_MODEL, make_author, world  # noqa: F401  (fixture)
from test_orq_t72a import wait_chain
from test_orq_t73a_backend import (AGY, COPILOT, LAUNCH_FLOOR, PAUSE_FLOOR, Script, agy, ask_chain,  # noqa: F401
                                   chain_to_warning, events_of, expected_of, kind_of, other_task, pause_of, result,
                                   set_agy)

ROOT = Path(__file__).resolve().parents[1]
WAITING = ("waiting_person", "quota_warning")


def click_continue(world, author):
    """«Accept the warning and go on», by its route and with the person's one-use click."""
    response = post_launch(world, {"confirmed": True}, f"{GUI_LAUNCH}/{author}/chain/continue")
    wait_chain()
    return response


def click_stop(world, author):
    response = world.client.post(f"{GUI_LAUNCH}/{author}/chain/stop", headers=world.auth, json={})
    assert response.status_code == 200, response.text
    return response.json()


def where(world, author) -> tuple:
    status = world.services.review_chain.status(author)
    return status["step"], status["stop"]


def stops(world, author) -> list:
    return [event["payload"].get("stop") for event in world.services.review_chain._events(author)]


def new_agy_pause(world, script, task_id: str) -> int:
    """The pause in force ends and another agy task, at the same low quota, writes a new one; returns its ``seq``."""
    old = pause_of(world)
    if old is not None:
        world.services.executors.lift_pause(AGY, actor="user:operator", reason="test: a new pause")
    set_agy(world, PAUSE_FLOOR)
    loose = other_task(world, task_id)
    assert script.real(loose, AGY, MODEL, actor="executor:antigravity_cli")["outcome"] == "quota_exhausted"
    seq = pause_of(world)["seq"]
    assert old is None or seq != old["seq"]
    return seq


def hold_place(world, app: str):
    """A concurrency mode with one place for ``app``, taken by another run; returns what gives it back."""
    world.services.gui_settings.set_concurrency({"selection": "manual", "manual": 4, "per_app": {app: 1}})
    turns = world.services.executors._turns
    held = turns.reserve({"app": app}, {"app": 1})
    assert not isinstance(held, dict)
    return lambda: turns.release(held, final=True)


def first_review_waits(world, monkeypatch, percent=PAUSE_FLOOR, *, rounds=0, verdicts=None):
    author = make_author(world)
    script = Script(world, monkeypatch, quota={"review": [percent]}, verdicts=verdicts)
    ask_chain(world, author, rounds=rounds)
    assert where(world, author) == WAITING
    return author, script


# --------------------------------------------------------------------------- B1: the click that cannot start

@pytest.mark.parametrize("percent", [LAUNCH_FLOOR, PAUSE_FLOOR])
@pytest.mark.parametrize("cause", ["another_pause", "app_off"])
def test_a_click_that_cannot_start_now_is_refused_with_its_cause_and_the_chain_keeps_waiting(agy, monkeypatch, cause,
                                                                                             percent):
    world, chain = agy, agy.services.review_chain
    author, script = first_review_waits(world, monkeypatch, percent)
    before = chain.status(author)
    if cause == "another_pause":
        new_agy_pause(world, script, "t75-loose")
    else:
        world.configure({"codex_cli", "copilot_cli", "claude_cli"})
    launched, runs = len(script.calls), len(world.fake_agy.runs())
    for _click in range(2):                                    # and it can be tried again: no dead end
        response = click_continue(world, author)
        assert response.status_code == 409, response.text
        detail = response.json()["detail"]
        assert detail["details"]["reason"] == ("executor_paused" if cause == "another_pause" else "executor_disabled")
        assert chain.status(author) == before                  # the same stop, the same warning
    assert len(script.calls) == launched and len(world.fake_agy.runs()) == runs

    if cause == "another_pause":
        world.services.executors.lift_pause(AGY, actor="user:operator", reason="test: the person lifts it")
    else:
        world.configure({"codex_cli", "copilot_cli", "claude_cli", AGY})
    assert click_continue(world, author).status_code == 202
    assert where(world, author) == ("waiting_person", None)
    assert chain.status(author)["analysis_result"] is not None


def test_stop_is_still_there_after_a_click_that_could_not_start(agy, monkeypatch):
    world = agy
    author, _script = first_review_waits(world, monkeypatch)
    world.configure({"codex_cli", "copilot_cli", "claude_cli"})
    assert click_continue(world, author).status_code == 409
    assert click_stop(world, author)["step"] == "stopped"
    assert world.services.tasks.get_task(f"{author}-review-1")["state"] == "cancelled"
    again = ask_chain(world, author, COPILOT, REVIEW_MODEL)    # and a stopped review can be asked again
    assert again.status_code == 200 and again.json()["created"] is True, again.text


@pytest.mark.parametrize("scope", ["one_step", "whole_chain"])
@pytest.mark.parametrize("failure", ["another_pause", "service_error", "crash"])
def test_a_start_that_fails_after_the_click_waits_again_with_a_warning_in_force(agy, monkeypatch, failure, scope):
    world, chain, executors = agy, agy.services.review_chain, agy.services.executors
    world.services.gui_settings.set_chain_quota_accept_scope(scope)
    author, script = first_review_waits(world, monkeypatch)
    warning = chain.status(author)["quota_warning"]
    wrapped, failed = executors.run_task, []

    def run(task_id, *args, **kwargs):
        if task_id == warning["task_id"] and not failed:       # after the state was written, before the app starts
            failed.append(where(world, author))
            if failure == "service_error":
                raise ServiceError("invalid_state", "Refused", status=409, details={"reason": "other"})
            if failure == "crash":
                raise RuntimeError("the launch broke")
            new_agy_pause(world, script, "t75-late")
        return wrapped(task_id, *args, **kwargs)

    monkeypatch.setattr(executors, "run_task", run)
    runs = len(world.fake_agy.runs())
    assert click_continue(world, author).status_code == 202
    assert failed == [("reviewing", None)]
    status = chain.status(author)
    assert (status["step"], status["stop"]) == WAITING, status
    assert status["quota_warning"] == warning and status["quota_acceptance"] is None    # nothing of the click is kept
    assert len(world.fake_agy.runs()) == runs
    assert world.services.tasks.get_task(warning["task_id"])["state"] == "paused"
    if failure == "another_pause":
        executors.lift_pause(AGY, actor="user:operator", reason="test")
    assert click_continue(world, author).status_code == 202                             # the warning is still good
    assert where(world, author) == ("waiting_person", None)


@pytest.mark.parametrize("policy", ["ask", "accept_on_confirm"])
@pytest.mark.parametrize("percent", [LAUNCH_FLOOR, PAUSE_FLOOR])
def test_a_restart_between_the_click_and_the_start_waits_for_the_click_again(agy, monkeypatch, percent, policy):
    world, chain = agy, agy.services.review_chain
    world.services.gui_settings.set_chain_quota_warning(policy)
    author, script = first_review_waits(world, monkeypatch, percent)
    warning = chain.status(author)["quota_warning"]
    real_step = chain._continue_step
    monkeypatch.setattr(chain, "_continue_step", lambda *args, **kwargs: None)          # the program ends here
    assert click_continue(world, author).status_code == 202
    assert where(world, author) == ("reviewing", None)
    monkeypatch.setattr(chain, "_continue_step", real_step)
    launched = len(script.calls)
    chain.close()
    chain.start_and_reconcile()
    wait_chain()
    assert where(world, author) == WAITING
    assert chain.status(author)["quota_warning"] == warning
    assert len(script.calls) == launched                       # nothing starts by itself
    assert click_continue(world, author).status_code == 202
    assert where(world, author) == ("waiting_person", None)


def test_a_restart_with_a_step_that_no_warning_paused_still_stops_with_restart(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    author = make_author(world)
    chain.plan(author, f"{author}-review-1", AGY, MODEL, actor="user:operator")
    world.services.review_requests.request_review(author, actor="user:operator")
    chain.reconcile()
    assert where(world, author) == ("waiting_person", "restart")


# --------------------------------------------------------------------------- B2: old work is not reviewed

def follow_up(world, author, executor_id="codex_cli", model=AUTHOR_MODEL):
    body = launch_body(executor_id, model=model, task="Do something else", follow_up_of=author)
    response = post_launch(world, body)
    if executor_id == AGY:                                     # agy never resumes: the person starts a new session
        assert world.services.tasks.get_task(author)["state"] == "needs_changes", response.text
        response = post_launch(world, {**body, "follow_up_mode": "new_session"})
    wait_chain()
    assert response.status_code == 200, response.text
    task = world.services.tasks.get_task(author)
    assert (task["state"], task["attempt"]) == ("submitted", 2)


@pytest.mark.parametrize("percent", [LAUNCH_FLOOR, PAUSE_FLOOR])
@pytest.mark.parametrize("step", ["reviewing", "analyzing"])
def test_a_click_on_a_step_of_an_older_attempt_starts_nothing(agy, monkeypatch, step, percent):
    world, chain = agy, agy.services.review_chain
    if step == "reviewing":
        author, script = first_review_waits(world, monkeypatch, percent, rounds=1,
                                            verdicts={"review": ["ready", "needs_changes"]})
        follow_up(world, author)
    else:
        author, script = chain_to_warning(world, monkeypatch, "analyzing", percent)
        if percent == PAUSE_FLOOR:                             # the author's app is paused: its own work has to wait too
            world.services.executors.lift_pause(AGY, actor="user:operator", reason="test")
        set_agy(world, 100)
        follow_up(world, author, AGY, MODEL)
    assert where(world, author) == WAITING
    launched = len(script.calls)
    response = click_continue(world, author)
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "chain_step_changed" and detail["details"]["stop"] == "out_of_plan"
    assert where(world, author) == ("waiting_person", "out_of_plan")
    assert len(script.calls) == launched
    task = world.services.tasks.get_task(author)
    assert (task["state"], task["attempt"]) == ("submitted", 2)          # the new work was not touched
    assert chain.status(author)["round"] == 0


def test_a_click_while_the_author_is_not_submitted_starts_nothing(agy, monkeypatch):
    world = agy
    author, script = first_review_waits(world, monkeypatch)
    world.services.tasks.transition(author, "request_changes", actor="user:operator", cause="More work")
    launched = len(script.calls)
    response = click_continue(world, author)
    assert response.status_code == 409 and response.json()["detail"]["details"]["stop"] == "out_of_plan", response.text
    assert where(world, author) == ("waiting_person", "out_of_plan") and len(script.calls) == launched


# --------------------------------------------------------------------------- B3: no free place

def test_an_accepted_step_with_no_free_place_waits_for_the_click_again(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    author, script = first_review_waits(world, monkeypatch)
    warning = chain.status(author)["quota_warning"]
    give_back = hold_place(world, "antigravity")
    runs = len(world.fake_agy.runs())
    assert click_continue(world, author).status_code == 202
    assert len(events_of(world, "executor.waiting_turn")) == 1           # the real limit, not a fake answer
    assert where(world, author) == WAITING
    assert chain.status(author)["quota_warning"] == warning
    launched = len(script.calls)
    give_back()
    wait_chain()
    assert len(script.calls) == launched and len(world.fake_agy.runs()) == runs   # a free place starts nothing
    assert click_continue(world, author).status_code == 202
    assert where(world, author) == ("waiting_person", None)


@pytest.mark.parametrize("step", ["analyzing", "applying", "reviewing"])
def test_an_automatic_step_with_no_free_place_stops_and_says_so(agy, monkeypatch, step):
    world, chain, executors = agy, agy.services.review_chain, agy.services.executors
    author = make_author(world)
    script = Script(world, monkeypatch, verdicts={"review": ["ready" if step == "analyzing" else "needs_changes"]})
    kind = {"analyzing": "analysis", "applying": "author", "reviewing": "review"}[step]
    wrapped, places = executors.run_task, []

    def run(task_id, *args, **kwargs):
        if kind_of(task_id) == kind and not places and not task_id.endswith("-review-1"):
            places.append(hold_place(world, "copilot" if step == "reviewing" else "codex"))
        return wrapped(task_id, *args, **kwargs)

    monkeypatch.setattr(executors, "run_task", run)
    assert ask_chain(world, author, COPILOT, REVIEW_MODEL, rounds=0 if step == "analyzing" else 1).status_code == 200
    assert len(places) == 1 and len(events_of(world, "executor.waiting_turn")) == 1
    assert where(world, author) == ("waiting_person", "no_free_place")
    assert chain.status(author)["quota_warning"] is None
    launched = len(script.calls)
    places[0]()
    wait_chain()
    assert len(script.calls) == launched and where(world, author) == ("waiting_person", "no_free_place")


def test_stop_wins_over_a_step_that_finds_no_free_place(agy, monkeypatch):
    world, chain, executors = agy, agy.services.review_chain, agy.services.executors
    author, _script = first_review_waits(world, monkeypatch)
    hold_place(world, "antigravity")
    wrapped, entered, release = executors.run_task, Event(), Event()

    def run(task_id, *args, **kwargs):
        answer = wrapped(task_id, *args, **kwargs)
        if answer["outcome"] == "waiting_turn":
            entered.set()
            assert release.wait(20)
        return answer

    monkeypatch.setattr(executors, "run_task", run)
    chain.continue_after_quota_warning(author, actor="user:operator", expected=expected_of(chain.status(author)))
    assert entered.wait(20)
    click_stop(world, author)
    release.set()
    wait_chain()
    assert where(world, author) == ("stopped", "stopped_by_person")
    assert world.services.tasks.get_task(f"{author}-review-1")["state"] == "cancelled"


def test_the_new_cause_has_its_sentence_in_both_languages_and_in_the_list_of_the_chat():
    static = ROOT / "multiagent" / "gui" / "static"
    found = {}
    for lang in ("en", "es"):
        source = (static / "i18n" / lang / "new-session.js").read_text(encoding="utf-8")
        keys = re.findall(r'^  "(new_session\.[^"]+)":', source, re.M)
        assert keys[keys.index("new_session.chain_stop.start_refused") + 1] == "new_session.chain_stop.no_free_place"
        found[lang] = re.search(r'"new_session\.chain_stop\.no_free_place": "([^"]+)"', source)[1]
    assert "no free place" in found["en"] and "Nothing" in found["en"]
    assert "no había una plaza libre" in found["es"] and "Nada" in found["es"]
    model = (static / "js" / "new-session-model.js").read_text(encoding="utf-8")
    assert '"no_free_place"' in re.search(r"CHAIN_STOP_REASONS = \[(.*?)\]", model, re.S)[1]


# --------------------------------------------------------------------------- B4: «Stop» at the warning of a round

@pytest.mark.parametrize("percent", [LAUNCH_FLOOR, PAUSE_FLOOR])
def test_stop_at_the_warning_of_a_round_cancels_that_round(agy, monkeypatch, tmp_path, percent):
    world, chain, executors = agy, agy.services.review_chain, agy.services.executors
    folder_id = register_folder(world, tmp_path / "workspace")
    allow_write(world, folder_id)
    response = post_launch(world, launch_body(AGY, model=MODEL, folder_id=folder_id))
    assert response.status_code == 200, response.text
    author = response.json()["task_id"]
    script = Script(world, monkeypatch, quota={"author": [percent]}, verdicts={"review": ["needs_changes"]})
    assert ask_chain(world, author, COPILOT, REVIEW_MODEL, rounds=1).status_code == 200
    assert where(world, author) == WAITING and chain.status(author)["quota_warning"]["step"] == "applying"
    assert world.services.tasks.get_task(author)["state"] == "paused"
    click_stop(world, author)
    assert where(world, author) == ("stopped", "stopped_by_person")
    assert world.services.tasks.get_task(author)["state"] == "cancelled"
    if percent == PAUSE_FLOOR:
        executors.lift_pause(AGY, actor="user:operator", reason="test")
    set_agy(world, 100)
    runs, launched = len(world.fake_agy.runs()), len(script.calls)
    assert executors.resume_due()["resumed"] == []
    wait_chain()
    assert len(world.fake_agy.runs()) == runs and len(script.calls) == launched


@pytest.mark.parametrize("step", ["reviewing", "analyzing"])
def test_stop_at_the_warning_of_a_read_step_leaves_the_work_of_the_author(agy, monkeypatch, step):
    world = agy
    author, _script = chain_to_warning(world, monkeypatch, step, PAUSE_FLOOR)
    click_stop(world, author)
    assert world.services.tasks.get_task(author)["state"] == "submitted"


# --------------------------------------------------------------------------- B7: no false stop after a race

def test_a_click_that_lost_the_race_with_a_resume_writes_no_stop(agy, monkeypatch):
    world, chain, executors = agy, agy.services.review_chain, agy.services.executors
    author, _script = first_review_waits(world, monkeypatch)
    reviewer = f"{author}-review-1"
    executors.lift_pause(AGY, actor="user:operator", reason="test")
    wrapped, real_step = executors.run_task, chain._continue_step
    analyzing, click_ended, resumed, seen = Event(), Event(), [], []

    def continue_step(*args, **kwargs):
        try:
            return real_step(*args, **kwargs)
        finally:
            seen.append(where(world, author))
            click_ended.set()

    def run(task_id, *args, **kwargs):
        if task_id == reviewer and not resumed:                # the resume delivers the review before this launch
            set_agy(world, 100)
            resumed.extend(item["outcome"] for item in executors.resume_due()["resumed"])
            assert analyzing.wait(20)
        elif kind_of(task_id) == "analysis":                   # the chain moved on; the lost click ends meanwhile
            analyzing.set()
            assert click_ended.wait(20)
        return wrapped(task_id, *args, **kwargs)

    monkeypatch.setattr(chain, "_continue_step", continue_step)
    monkeypatch.setattr(executors, "run_task", run)
    assert click_continue(world, author).status_code == 202
    assert resumed == ["submitted"] and seen == [("analyzing", None)]
    status = chain.status(author)
    assert (status["step"], status["stop"]) == ("waiting_person", None), status
    assert status["analysis_result"] is not None
    assert "start_refused" not in stops(world, author)


def test_a_click_that_finds_its_step_running_leaves_it_running(agy, monkeypatch):
    world, chain, executors = agy, agy.services.review_chain, agy.services.executors
    author, _script = first_review_waits(world, monkeypatch)
    reviewer = f"{author}-review-1"
    executors.lift_pause(AGY, actor="user:operator", reason="test")
    set_agy(world, 100)
    real_step, real_call = chain._continue_step, executors._call_adapter
    inside, release, jobs = Event(), Event(), []

    def call(adapter, request, session):
        if request.task_id == reviewer:
            inside.set()
            assert release.wait(30)
        return real_call(adapter, request, session)

    with ThreadPoolExecutor(1) as pool:
        def continue_step(*args, **kwargs):                    # the resume starts between the click and its launch
            jobs.append(pool.submit(executors.resume_due))
            assert inside.wait(20)
            return real_step(*args, **kwargs)

        monkeypatch.setattr(executors, "_call_adapter", call)
        monkeypatch.setattr(chain, "_continue_step", continue_step)
        try:
            assert click_continue(world, author).status_code == 202       # its thread has ended
            assert world.services.tasks.get_task(reviewer)["state"] == "running"
            assert where(world, author) == ("reviewing", None)
        finally:
            release.set()
        assert [item["outcome"] for item in jobs[0].result(timeout=60)["resumed"]] == ["submitted"]
    wait_chain()
    assert where(world, author) == ("waiting_person", None)
    assert chain.status(author)["analysis_result"] is not None and set(stops(world, author)) <= {None, "quota_warning"}


# --------------------------------------------------------------------------- A1: only a plan the person confirmed like that

def ask_while_running(world, monkeypatch, author, body) -> dict:
    """The author works on another attempt; meanwhile a stale tab asks for ``body`` with a real click."""
    executors, path, seen = world.services.executors, f"{GUI_LAUNCH}/{author}/review", {}
    world.services.tasks.transition(author, "request_changes", actor="user:operator", cause="More work")
    real_call = executors._call_adapter

    def call(adapter, request, session):
        if request.task_id == author and not seen:
            seen["first"] = world.client.post(path, headers=world.auth, json=body)
            details = click_request(seen["first"])
            assert details is not None
            seen["reply"] = world.client.post(path, headers=world.auth, json={
                **body, "approval_id": approve_click(world.services, details)})
        return real_call(adapter, request, session)

    monkeypatch.setattr(executors, "_call_adapter", call)
    executors.resume_task(author, actor="user:operator")
    wait_chain()
    return seen


def test_a_refused_chain_saves_no_plan_and_a_later_click_of_zero_rounds_never_launches_the_author(world, monkeypatch):
    chain, tasks = world.services.review_chain, world.services.tasks
    author = make_author(world)
    body = {"executor_id": COPILOT, "model": REVIEW_MODEL, "confirmed": True, "analyze": True, "rounds": 5}
    world.fake_cli.set("codex", stdout=codex_out(result()))
    reply = ask_while_running(world, monkeypatch, author, body)["reply"]
    assert reply.status_code == 409, reply.text
    detail = reply.json()["detail"]
    assert detail["code"] == "invalid_state" and detail["details"]["reason"] == "author_not_submitted"
    assert chain.status(author) is None                        # nothing was saved
    task = tasks.get_task(author)
    assert (task["state"], task["attempt"]) == ("submitted", 2)

    calls = []
    real_run = world.services.executors.run_task
    monkeypatch.setattr(world.services.executors, "run_task",
                        lambda task_id, *args, **kwargs: (calls.append(task_id), real_run(task_id, *args, **kwargs))[1])
    world.fake_cli.set("copilot", stdout=copilot_out(result("needs_changes")))
    response = post_launch(world, {**body, "rounds": 0}, f"{GUI_LAUNCH}/{author}/review")
    wait_chain()
    assert response.status_code == 200, response.text
    status = chain.status(author)
    assert status["rounds"] == 0 and (status["step"], status["stop"]) == ("waiting_person", None), status
    assert calls == [f"{author}-review-2", f"{author}-analysis-2"]       # 0 launches of the author
    assert tasks.get_task(author)["attempt"] == 2


def test_a_plan_is_refused_without_a_result_of_the_current_attempt(world, monkeypatch):
    chain = world.services.review_chain
    author = make_author(world)
    monkeypatch.setattr(world.services.review_requests, "_result", lambda _task_id, _attempt: None)
    with pytest.raises(ServiceError) as caught:
        chain.plan(author, f"{author}-review-1", COPILOT, REVIEW_MODEL, actor="user:operator", rounds=1)
    assert caught.value.status == 409 and caught.value.code == "invalid_state"
    assert caught.value.details["reason"] == "no_result"
    assert chain.status(author) is None


@pytest.mark.parametrize("asked", [
    {"rounds": 0}, {"executor_id": "claude_cli", "model": None}, {"model": "gpt-6.2-terra"}])
def test_a_live_plan_is_never_answered_for_another_confirmation(world, monkeypatch, asked):
    """A plan that an earlier version left alive after a refused request (5 rounds confirmed, nothing started)."""
    chain = world.services.review_chain
    author = make_author(world)
    chain.plan(author, f"{author}-review-1", COPILOT, REVIEW_MODEL, actor="user:operator", rounds=5)
    before = chain.status(author)
    calls = []
    monkeypatch.setattr(world.services.executors, "run_task", lambda task_id, *args, **kwargs: calls.append(task_id))
    body = {"executor_id": COPILOT, "model": REVIEW_MODEL, "confirmed": True, "analyze": True, "rounds": 5, **asked}
    response = post_launch(world, {key: value for key, value in body.items() if value is not None},
                           f"{GUI_LAUNCH}/{author}/review")
    wait_chain()
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["details"]["reason"] == "chain_plan_differs"
    assert calls == [] and chain.status(author) == before
    assert not any(task["id"] == f"{author}-review-1" for task in world.services.tasks.list_tasks())
    assert click_stop(world, author)["step"] == "stopped"                 # the way out is there


def test_a_live_plan_for_an_older_attempt_is_not_the_one_confirmed_now(world):
    chain = world.services.review_chain
    author = make_author(world)
    chain.plan(author, f"{author}-review-1", COPILOT, REVIEW_MODEL, actor="user:operator", rounds=1)
    with pytest.raises(ServiceError) as caught:
        chain.plan(author, f"{author}-review-2", COPILOT, REVIEW_MODEL, actor="user:operator", rounds=1)
    assert caught.value.status == 409 and caught.value.details["reason"] == "chain_plan_differs"


def test_the_same_confirmation_gets_the_live_plan_and_two_at_once_save_one(world, monkeypatch):
    chain = world.services.review_chain
    author = make_author(world)
    real_write, real_lock, inside, second_came, holder = chain._write, chain._chain_lock, Event(), Event(), []

    def write(author_id, kind, payload):
        if kind == "review_chain.planned" and not holder:       # the first one has read «no plan» and is about to save
            holder.append(current_thread())
            inside.set()
            assert second_came.wait(20)
        elif current_thread() not in holder:
            second_came.set()                                  # it got here without waiting: two plans are saved
        return real_write(author_id, kind, payload)

    def chain_lock(author_id):
        if holder and current_thread() not in holder:
            second_came.set()                                  # the second one asks for the lock the first one holds
        return real_lock(author_id)

    monkeypatch.setattr(chain, "_write", write)
    monkeypatch.setattr(chain, "_chain_lock", chain_lock)

    def plan(rounds):
        try:
            return chain.plan(author, f"{author}-review-1", COPILOT, REVIEW_MODEL, actor="user:operator",
                              rounds=rounds)["rounds"]
        except ServiceError as error:
            return error.details["reason"]

    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(plan, 5)
        assert inside.wait(20)
        second = pool.submit(plan, 0)
        assert first.result(timeout=20) == 5
        assert second.result(timeout=20) == "chain_plan_differs"
    assert plan(5) == 5
    assert len([event for event in chain._events(author) if event["type"] == "review_chain.planned"]) == 1


def test_a_finished_chain_does_not_refuse_the_next_review(world):
    """Not this card: a new plan after a chain that ended. Its next review is still asked and answered as before."""
    chain = world.services.review_chain
    author = make_author(world)
    world.fake_cli.set("copilot", stdout=copilot_out(result()))
    world.fake_cli.set("codex", stdout=codex_out(result()))
    assert ask_chain(world, author, COPILOT, REVIEW_MODEL).status_code == 200
    assert where(world, author) == ("waiting_person", None)
    follow_up(world, author)
    response = ask_chain(world, author, COPILOT, REVIEW_MODEL, rounds=2)
    assert response.status_code == 200 and response.json()["task_id"] == f"{author}-review-2", response.text
    assert chain.status(author)["rounds"] == 0 and world.services.tasks.get_task(author)["attempt"] == 2


# --------------------------------------------------------------------------- a plan saved by the earlier version

def test_a_plan_without_the_new_fields_still_waits_continues_and_restarts(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    real_write = chain._write

    def write(author_id, kind, payload):
        if kind == "review_chain.planned":
            payload = {key: value for key, value in payload.items()
                       if key not in ("quota_warning_policy", "quota_accept_scope")}
        return real_write(author_id, kind, payload)

    monkeypatch.setattr(chain, "_write", write)
    author, _script = first_review_waits(world, monkeypatch)
    assert "quota_warning_policy" not in chain.status(author)["plan"]
    give_back = hold_place(world, "antigravity")
    assert click_continue(world, author).status_code == 202
    assert where(world, author) == WAITING
    give_back()
    chain.close()
    chain.start_and_reconcile()
    assert where(world, author) == WAITING
    assert click_continue(world, author).status_code == 202
    assert where(world, author) == ("waiting_person", None)


def test_an_expired_pause_lets_the_same_warning_be_accepted(agy, monkeypatch):
    world, executors = agy, agy.services.executors
    author, _script = first_review_waits(world, monkeypatch)
    real_clock = executors.clock
    monkeypatch.setattr(executors, "clock", lambda: real_clock() + timedelta(days=4))
    assert pause_of(world) is None
    assert click_continue(world, author).status_code == 202
    assert where(world, author) == ("waiting_person", None)
