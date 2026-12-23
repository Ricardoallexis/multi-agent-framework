# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""ORQ-T73b: one acceptance under agy's pause floor in a confirmed review chain, and how far it reaches.

By default (``chain_quota_accept_scope`` ``one_step``) the person's click covers one attempt: the next agy step of the
chain meets the pause in force and the chain stops with ``quota``. The opt-in ``whole_chain``, frozen in the plan when the
chain is confirmed, lets the next agy steps of that same chain (and only its step in course) cross that same pause while
the chain runs (``quota_chain_id``). Nothing is lifted and nobody else is woken. The apps are the fakes of
``test_gui_executor_launch``: no real CLI is started and no quota is spent."""
from __future__ import annotations

from threading import Event

import pytest

from multiagent.services import ServiceError
from test_executor_antigravity import MODEL
from test_orq_t71b import REVIEW_MODEL, make_author, world  # noqa: F401  (the fixture is used by name)
from test_orq_t72a import wait_chain
from test_orq_t73a_backend import (AGY, COPILOT, LAUNCH_FLOOR, PAUSE_FLOOR, Script, agy, ask_chain,  # noqa: F401
                                   chain_to_warning, continue_chain, events_of, held_like, kind_of, last_attempt,
                                   other_task, pause_of, set_agy)


def acceptances(world, author: str) -> list:
    """Every ``quota_acceptance`` the chain of ``author`` wrote, in order (``None`` where a write cleared it)."""
    return [event["payload"]["quota_acceptance"] for event in world.services.review_chain._events(author)
            if "quota_acceptance" in event["payload"]]


def refusal(call) -> str | None:
    try:
        call()
    except ServiceError as caught:
        return caught.details.get("reason") or caught.code
    return None


# --------------------------------------------------------------------------- the frozen scope

def test_the_plan_freezes_the_accept_scope(agy, monkeypatch):
    world, chain, settings = agy, agy.services.review_chain, agy.services.gui_settings
    author = make_author(world)
    Script(world, monkeypatch)
    ask_chain(world, author)
    assert chain.status(author)["plan"]["quota_accept_scope"] == "one_step"
    settings.set_chain_quota_accept_scope("whole_chain")
    assert chain.status(author)["plan"]["quota_accept_scope"] == "one_step"   # a confirmed chain keeps what it froze
    other = make_author(world)
    ask_chain(world, other)
    assert chain.status(other)["plan"]["quota_accept_scope"] == "whole_chain"
    settings.set_chain_quota_accept_scope("one_step")
    assert chain.status(other)["plan"]["quota_accept_scope"] == "whole_chain"
    assert chain.status(author)["quota_acceptance"] is None


# --------------------------------------------------------------------------- off (default): one attempt

@pytest.mark.parametrize("changed_after", [False, True], ids=["default", "turned_on_after_confirming"])
def test_with_one_step_the_next_agy_step_stops_with_quota_and_calls_no_app(agy, monkeypatch, changed_after):
    world, chain = agy, agy.services.review_chain
    author, script = chain_to_warning(world, monkeypatch, "applying", PAUSE_FLOOR)
    if changed_after:                         # turning it on after confirming does not change this chain
        world.services.gui_settings.set_chain_quota_accept_scope("whole_chain")
    status = chain.status(author)
    assert status["plan"]["quota_accept_scope"] == "one_step"
    assert status["stop"] == "quota_warning" and status["quota_warning"]["band"] == "pause_floor"
    seq = status["quota_warning"]["pause_seq"]
    runs = len(world.fake_agy.runs())
    continue_chain(world, author)
    status = chain.status(author)
    assert (status["step"], status["stop"]) == ("waiting_person", "quota"), status
    assert len(world.fake_agy.runs()) == runs + 1                      # the accepted change, and nothing else
    assert status["quota_acceptance"] is None and all(item is None for item in acceptances(world, author))
    assert [task for task, _kwargs in script.calls if kind_of(task) == "analysis"] == []
    assert all("quota_chain_id" not in kwargs for _task, kwargs in script.calls)
    assert pause_of(world)["seq"] == seq and events_of(world, "executor.pause_lifted") == []


# --------------------------------------------------------------------------- on: the steps of that chain, and only them

def test_with_whole_chain_only_the_next_steps_of_that_chain_cross_the_accepted_pause(agy, monkeypatch):
    """Chain A meets the pause floor at its change; chain B, confirmed after, stops with «quota» at its own change; a loose
    agy task is held by the same pause. After the click in A, A's agy analysis crosses that pause; B's step, the loose
    task and every automatic path still meet it, and nothing is lifted."""
    world, chain, executors = agy, agy.services.review_chain, agy.services.executors
    world.services.gui_settings.set_chain_quota_accept_scope("whole_chain")
    first = make_author(world, AGY, MODEL)
    second = make_author(world, AGY, MODEL)
    script = Script(world, monkeypatch, quota={"author": [PAUSE_FLOOR] * 3, "analysis": [PAUSE_FLOOR]},
                    verdicts={"review": ["needs_changes", "needs_changes"]})
    assert ask_chain(world, first, COPILOT, REVIEW_MODEL, rounds=1).status_code == 200
    status = chain.status(first)
    assert status["plan"]["quota_accept_scope"] == "whole_chain"
    assert status["stop"] == "quota_warning" and status["quota_warning"]["band"] == "pause_floor"
    warning = status["quota_warning"]
    seq = warning["pause_seq"]
    assert ask_chain(world, second, COPILOT, REVIEW_MODEL, rounds=1).status_code == 200
    assert chain.status(second)["stop"] == "quota"                     # B's change met the pause A's step wrote
    loose = other_task(world)
    hold = world.services.tasks.get_task(first)["continuity"]["hold"]
    held_like(world, loose, hold)
    stranger = other_task(world, "t73b-stranger")    # an agy task outside the chain with no hold of that pause
    seen: dict = {}
    wrapped = executors.run_task

    def run(task_id, *args, **kwargs):
        if kind_of(task_id) == "analysis" and not seen:
            before = len(world.fake_agy.runs())
            seen.update(
                status=chain.status(first)["quota_acceptance"],
                mine=chain.accepted_pause(first, task_id, AGY),
                earlier=chain.accepted_pause(first, first, AGY),
                other_app=chain.accepted_pause(first, task_id, COPILOT),
                other_chain=chain.accepted_pause(second, second, AGY),
                wrong_chain=chain.accepted_pause(second, task_id, AGY),
                stranger=refusal(lambda: script.real(stranger, AGY, MODEL, actor="executor:antigravity_cli",
                                                     accept_quota_warning=True, quota_pause_seq=seq,
                                                     quota_chain_id=first)),
                b_step=refusal(lambda: script.real(second, AGY, MODEL,
                                                   actor=world.services.tasks.get_task(second)["assignee"],
                                                   accept_quota_warning=True, quota_pause_seq=seq,
                                                   quota_chain_id=first)),
                b_own=refusal(lambda: script.real(second, AGY, MODEL,
                                                  actor=world.services.tasks.get_task(second)["assignee"],
                                                  accept_quota_warning=True, quota_pause_seq=seq,
                                                  quota_chain_id=second)),
                runs=len(world.fake_agy.runs()) - before)
        return wrapped(task_id, *args, **kwargs)

    monkeypatch.setattr(executors, "run_task", run)
    runs = len(world.fake_agy.runs())
    continue_chain(world, first)

    status = chain.status(first)
    assert (status["step"], status["stop"]) == ("waiting_person", None), status
    assert status["analysis_result"] is not None
    analysis = status["analysis_task_id"]
    assert script.of(analysis)[-1] == {"actor": "system:review_chain", "accept_quota_warning": True,
                                       "quota_pause_seq": seq, "quota_chain_id": first}
    assert len(world.fake_agy.runs()) == runs + 2                      # the accepted change and A's analysis
    accepted = {"pause_seq": seq, "executor_id": AGY, "attempt_seq": warning["attempt_seq"],
                "accepted_by": "user:operator", "quota_family": "gemini"}      # ORQ-T79: the quota of that warning
    assert seen == {"status": accepted, "mine": seq, "earlier": None, "other_app": None, "other_chain": None,
                    "wrong_chain": None, "stranger": "executor_paused", "b_step": "executor_paused",
                    "b_own": "executor_paused", "runs": 0}
    assert accepted in acceptances(world, first)
    assert status["quota_acceptance"] is None                         # the final wait ends it
    assert chain.accepted_pause(first, analysis, AGY) is None
    assert refusal(lambda: script.real(stranger, AGY, MODEL, actor="executor:antigravity_cli",
                                       accept_quota_warning=True, quota_pause_seq=seq,
                                       quota_chain_id=first)) == "executor_paused"
    # B is untouched; the pause is the same one and nobody was woken.
    assert chain.status(second)["stop"] == "quota" and chain.status(second)["quota_acceptance"] is None
    assert pause_of(world)["seq"] == seq and events_of(world, "executor.pause_lifted") == []
    task = world.services.tasks.get_task(loose)
    assert task["state"] == "paused" and task["continuity"]["hold"]["pause_seq"] == seq
    waiting = [item for item in executors.resume_due(dry_run=True)["waiting"] if item["task_id"] == loose]
    assert len(waiting) == 1 and waiting[0]["why"] == "executor_paused"
    assert {"task_id", "reason", "executor_id", "resume_after", "open_ended", "why"} <= set(waiting[0])
    due = executors.resume_due()
    assert due["resumed"] == [] and loose in {item["task_id"] for item in due["waiting"]}
    assert {item["why"] for item in due["waiting"] if item["task_id"] == loose} == {"executor_paused"}
    real_session = executors._stored_session
    monkeypatch.setattr(executors, "_stored_session", lambda task_id: {
        "session_id": "t73b-loose-session", "executor_id": AGY, "model": MODEL} if task_id == loose
        else real_session(task_id))
    assert refusal(lambda: executors.resume_task(loose, actor=task["assignee"])) == "executor_paused"
    assert refusal(lambda: executors._handoff_delegate(task, AGY, automatic=False)) == "executor_paused"
    assert refusal(lambda: script.real(loose, AGY, MODEL, actor=hold["actor"])) == "executor_paused"
    assert len(world.fake_agy.runs()) == runs + 2
    assert world.services.tasks.get_task(loose)["state"] == "paused"
    assert events_of(world, "executor.pause_lifted") == []


@pytest.mark.parametrize("scope", ["one_step", "whole_chain"])
def test_a_first_review_accepted_under_the_pause_floor_reaches_the_next_review_only_when_on(agy, monkeypatch, scope):
    """A codex author, an agy reviewer and one round: the first review meets the pause floor and the chain waits; the click
    relaunches that same reviewer. With ``whole_chain`` the second review crosses the same pause; with ``one_step`` it
    stops with «quota» without calling the app."""
    world, chain = agy, agy.services.review_chain
    if scope == "whole_chain":
        world.services.gui_settings.set_chain_quota_accept_scope(scope)
    author = make_author(world)
    script = Script(world, monkeypatch, quota={"review": [PAUSE_FLOOR] * 3},
                    verdicts={"review": ["needs_changes", "needs_changes"]})
    response = ask_chain(world, author, rounds=1)
    assert response.status_code == 409 and response.json()["detail"]["code"] == "limit_reached", response.text
    status = chain.status(author)
    reviewer = f"{author}-review-1"
    assert (status["step"], status["stop"]) == ("waiting_person", "quota_warning"), status
    warning = status["quota_warning"]
    assert warning["task_id"] == reviewer and warning["band"] == "pause_floor" and warning["step"] == "reviewing"
    assert world.services.tasks.get_task(reviewer)["state"] == "paused"
    runs = len(world.fake_agy.runs())
    continue_chain(world, author)
    assert script.of(reviewer)[-1]["quota_pause_seq"] == warning["pause_seq"]
    assert "quota_chain_id" not in script.of(reviewer)[-1]           # its own hold is what it crosses
    status = chain.status(author)
    second = status["reviewer_task_id"]
    assert second != reviewer and kind_of(second) == "review"
    if scope == "one_step":
        assert (status["step"], status["stop"]) == ("waiting_person", "quota"), status
        assert len(world.fake_agy.runs()) == runs + 1
        assert world.services.tasks.get_task(second)["attempt"] == 0
        return
    assert (status["step"], status["stop"]) == ("waiting_person", None), status
    assert status["analysis_result"] is not None
    assert script.of(second)[-1]["quota_chain_id"] == author
    assert script.of(second)[-1]["quota_pause_seq"] == warning["pause_seq"]
    assert len(world.fake_agy.runs()) == runs + 2
    assert pause_of(world)["seq"] == warning["pause_seq"] and events_of(world, "executor.pause_lifted") == []


def test_a_pause_with_another_seq_stops_the_chain_with_quota(agy, monkeypatch):
    world, chain, executors = agy, agy.services.review_chain, agy.services.executors
    world.services.gui_settings.set_chain_quota_accept_scope("whole_chain")
    author, script = chain_to_warning(world, monkeypatch, "applying", PAUSE_FLOOR)
    seq = chain.status(author)["quota_warning"]["pause_seq"]
    loose = other_task(world, "t73b-new-pause")
    wrapped = executors.run_task

    def run(task_id, *args, **kwargs):
        if task_id == f"{author}-review-2":   # while the second review runs, the pause is lifted and another one begins
            executors.lift_pause(AGY, actor="user:operator", reason="test: a new pause")
            set_agy(world, PAUSE_FLOOR)
            assert script.real(loose, AGY, MODEL, actor="executor:antigravity_cli")["outcome"] == "quota_exhausted"
        return wrapped(task_id, *args, **kwargs)

    monkeypatch.setattr(executors, "run_task", run)
    continue_chain(world, author)
    status = chain.status(author)
    assert pause_of(world)["seq"] != seq
    assert (status["step"], status["stop"]) == ("waiting_person", "quota"), status
    analysis = status["analysis_task_id"]
    assert script.of(analysis)[-1]["quota_pause_seq"] == seq          # the accepted one, which no longer is in force
    assert world.services.tasks.get_task(analysis)["attempt"] == 0
    assert status["quota_acceptance"] is None


def test_a_click_in_the_launch_floor_band_creates_no_acceptance(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    world.services.gui_settings.set_chain_quota_accept_scope("whole_chain")
    author, script = chain_to_warning(world, monkeypatch, "applying", LAUNCH_FLOOR)
    continue_chain(world, author)
    status = chain.status(author)
    assert status["stop"] == "quota_warning" and status["quota_warning"]["step"] == "analyzing"   # asks again
    assert all(item is None for item in acceptances(world, author))
    assert all("quota_chain_id" not in kwargs for _task, kwargs in script.calls)


def test_a_chain_id_goes_only_with_an_acceptance_and_a_pause_seq(agy, monkeypatch):
    world, executors = agy, agy.services.executors
    author, _script = chain_to_warning(world, monkeypatch, "reviewing", PAUSE_FLOOR)
    task = world.services.review_chain.status(author)["quota_warning"]["task_id"]
    seq = world.services.review_chain.status(author)["quota_warning"]["pause_seq"]
    runs = len(world.fake_agy.runs())
    for kwargs in ({"quota_chain_id": author}, {"accept_quota_warning": True, "quota_chain_id": author},
                   {"quota_pause_seq": seq, "quota_chain_id": author},
                   {"accept_quota_warning": True, "quota_pause_seq": seq, "quota_chain_id": ""},
                   {"accept_quota_warning": True, "quota_pause_seq": seq, "quota_chain_id": "   "},
                   {"accept_quota_warning": True, "quota_pause_seq": seq, "quota_chain_id": 5}):
        with pytest.raises(ServiceError) as caught:
            executors.run_task(task, AGY, MODEL, actor="system:review_chain", **kwargs)
        assert caught.value.status == 422 and caught.value.code == "invalid_request", kwargs
    assert len(world.fake_agy.runs()) == runs
    assert world.services.tasks.get_task(task)["state"] == "paused"


def test_a_stop_before_the_next_step_starts_calls_no_app(agy, monkeypatch):
    world, chain, executors = agy, agy.services.review_chain, agy.services.executors
    world.services.gui_settings.set_chain_quota_accept_scope("whole_chain")
    author = make_author(world)
    Script(world, monkeypatch, quota={"review": [PAUSE_FLOOR] * 3}, verdicts={"review": ["needs_changes"] * 2})
    assert ask_chain(world, author, rounds=1).status_code == 409
    second = f"{author}-review-2"
    entered, release = Event(), Event()
    wrapped = executors.run_task

    def run(task_id, *args, **kwargs):
        if task_id == second:                 # past the check of ``_launch_step``, before ``run_task`` does anything
            entered.set()
            assert release.wait(20)
        return wrapped(task_id, *args, **kwargs)

    monkeypatch.setattr(executors, "run_task", run)
    expected = chain.status(author)["quota_warning"]
    chain.continue_after_quota_warning(author, actor="user:operator", expected={
        "task_id": expected["task_id"], "attempt_seq": expected["attempt_seq"], "pause_seq": expected["pause_seq"],
        "round": 0})
    assert entered.wait(20)
    runs = len(world.fake_agy.runs())
    assert chain.status(author)["quota_acceptance"]["pause_seq"] == expected["pause_seq"]
    chain.stop(author)
    assert chain.accepted_pause(author, second, AGY) is None
    release.set()
    wait_chain()
    assert len(world.fake_agy.runs()) == runs
    assert world.services.tasks.get_task(second)["state"] == "cancelled"
    assert world.services.tasks.get_task(second)["attempt"] == 0
    status = chain.status(author)
    assert status["step"] == "stopped" and status["quota_acceptance"] is None
