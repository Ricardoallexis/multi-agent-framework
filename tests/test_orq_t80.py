# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""ORQ-T80: a round of changes is applied only to the work that was reviewed, and with the author's own effort.

A message to the author while its review or its analysis runs leaves newer work. The step that read the older one then
stops the chain with ``out_of_plan``: no analysis, no round and no other review start from it, and the person decides.
And ``applying`` launches the author with the effort of its last run, also after the person accepts a quota warning. The
apps are the fakes of ``test_gui_executor_launch``: no real CLI is started and no quota is spent."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import pytest

from multiagent.services import ServiceError
from multiagent.tasks.envelopes import result_ref
from test_executor_antigravity import MODEL
from test_gui5_t71 import accept
from test_gui_executor_launch import launch_body, post_launch, register_folder
from test_orq_t71b import AUTHOR_MODEL, REVIEW_MODEL, make_author, world  # noqa: F401  (fixture)
from test_orq_t72a import wait_chain
from test_orq_t73a_backend import (AGY, COPILOT, LAUNCH_FLOOR, PAUSE_FLOOR, Script, agy, ask_chain,  # noqa: F401
                                   kind_of)
from test_orq_t75 import WAITING, click_continue, where
from test_orq_t76 import DONE, WAIT, Gates, candidates, short, state_of

STALE = ("waiting_person", "out_of_plan")


def message(world, author):
    """The person writes to the author while a step of the chain runs; it delivers attempt 2."""
    response = post_launch(world, launch_body("codex_cli", model=AUTHOR_MODEL, task="Make the footer blue",
                                              follow_up_of=author))
    assert response.status_code == 200, response.text
    assert work_of(world, author) == ("submitted", 2)


def work_of(world, author) -> tuple:
    task = world.services.tasks.get_task(author)
    return task["state"], task["attempt"]


@contextmanager
def held_step(world, monkeypatch, author, step, **values):
    """A chain whose ``step`` is inside its app during the block, and whose end is dispatched when the block ends."""
    task_id = f"{author}-{'review' if step == 'reviewing' else 'analysis'}-1"
    gates = Gates(world, monkeypatch, task_id)
    with ThreadPoolExecutor(1) as pool:
        try:
            asked = pool.submit(ask_chain, world, author, COPILOT, REVIEW_MODEL, **values)
            gates.inside(task_id)
            assert world.services.review_chain.status(author)["step"] == step
            yield task_id
        finally:
            gates.open()
        assert asked.result(timeout=WAIT).status_code == 200
    wait_chain()


# --------------------------------------------------------------------------- 1: the work changed while a step read it

@pytest.mark.parametrize("after", ["accept", "review"])
@pytest.mark.parametrize("step, rounds, verdict", [("reviewing", 1, "needs_changes"), ("reviewing", 0, "ready"),
                                                   ("analyzing", 0, "ready")])
def test_a_message_to_the_author_while_a_step_reads_its_work_stops_the_chain(agy, monkeypatch, step, rounds, verdict,
                                                                              after):
    world, chain = agy, agy.services.review_chain
    author = make_author(world)
    script = Script(world, monkeypatch, verdicts={"review": [verdict]})
    with held_step(world, monkeypatch, author, step, rounds=rounds) as task_id:
        message(world, author)
        launched = len(script.calls)
    assert state_of(world, task_id) == "submitted"                       # the step itself delivered
    status = chain.status(author)
    assert (status["step"], status["stop"]) == STALE, status
    assert status["detail"] == "The author delivered newer work than the one this step read."
    assert status["round"] == 0 and len(script.calls) == launched        # nothing started from it
    assert work_of(world, author) == ("submitted", 2)                    # and the new work was not sent back
    if step == "reviewing":
        assert status["analysis_task_id"] is None
    if after == "accept":
        response = accept(world, author)
        assert response.status_code == 200 and state_of(world, author) == "accepted", response.text
        return
    response = ask_chain(world, author, COPILOT, REVIEW_MODEL, rounds=0)
    assert response.status_code == 200, response.text
    assert short(author, script.calls[launched:]) == ["-review-2", "-analysis-2"] and where(world, author) == DONE


@pytest.mark.parametrize("cause, stop, detail", [
    ("group_closed", "out_of_plan", "The task group closed."), ("author_paused", "quota", None),
    ("author_cancelled", "stopped_by_person", None), ("permission", "permission", None)])
def test_a_cause_with_its_own_stop_keeps_it_also_with_newer_work(agy, monkeypatch, tmp_path, cause, stop, detail):
    world, chain = agy, agy.services.review_chain
    folder_id = register_folder(world, tmp_path / "project")
    author = post_launch(world, launch_body("codex_cli", model=AUTHOR_MODEL, folder_id=folder_id)).json()["task_id"]
    script = Script(world, monkeypatch, verdicts={"review": ["needs_changes"]})
    tasks, folders = world.services.tasks, world.services.project_folders
    get_task, get_group, folder = tasks.get_task, tasks.get_group, folders.resolve_for_launch
    with held_step(world, monkeypatch, author, "reviewing", rounds=1):
        message(world, author)
        launched = len(script.calls)
        if cause == "group_closed":
            monkeypatch.setattr(tasks, "get_group", lambda *args, **kwargs: {
                **get_group(*args, **kwargs), "lifecycle_state": "closed"})
        elif cause == "permission":
            monkeypatch.setattr(folders, "resolve_for_launch", lambda *args: {**folder(*args), "permission": "write"})
        else:
            state = cause.removeprefix("author_")
            monkeypatch.setattr(tasks, "get_task", lambda task_id, *args, **kwargs: {
                **get_task(task_id, *args, **kwargs), **({"state": state} if task_id == author else {})})
    assert where(world, author) == ("waiting_person", stop) and chain.status(author)["detail"] == detail
    assert len(script.calls) == launched


@pytest.mark.parametrize("newer", [False, True])
def test_a_review_of_older_work_that_met_the_quota_is_not_handed_to_another_app(agy, monkeypatch, newer):
    """The quota keeps its own stop; without newer work the read-only candidate takes the review, as always."""
    world = agy
    candidates(world, monkeypatch, "claude_cli")
    author = make_author(world)
    Script(world, monkeypatch)
    handed, real = [], world.services.executors.handoff_task

    def handoff(task_id, candidate, **kwargs):
        handed.append((task_id, candidate))
        return real(task_id, candidate, **kwargs)

    monkeypatch.setattr(world.services.executors, "handoff_task", handoff)
    with held_step(world, monkeypatch, author, "reviewing") as reviewer:
        if newer:
            message(world, author)
        world.fake_cli.set("copilot", stdout="", stderr="You've hit your usage limit", exit=1)
    if newer:
        assert handed == [] and where(world, author) == ("waiting_person", "quota")
        assert work_of(world, author) == ("submitted", 2) and state_of(world, reviewer) == "cancelled"
    else:
        assert handed == [(reviewer, "claude_cli")] and where(world, author) == DONE     # its review is of the same work


# --------------------------------------------------------------------------- 2: the normal path is the same

@pytest.mark.parametrize("rounds", [0, 1, 2])
def test_each_review_of_a_chain_reads_the_attempt_of_its_round(agy, monkeypatch, rounds):
    world, chain = agy, agy.services.review_chain
    author = make_author(world)
    script = Script(world, monkeypatch, verdicts={"review": ["needs_changes"] * rounds})
    assert ask_chain(world, author, COPILOT, REVIEW_MODEL, rounds=rounds).status_code == 200
    expected = ["-review-1", *[item for number in range(2, rounds + 2) for item in ("", f"-review-{number}")],
                f"-analysis-{rounds + 1}"]
    assert short(author, script.calls) == expected
    assert where(world, author) == DONE and chain.status(author)["detail"] is None
    assert chain.status(author)["round"] == rounds and work_of(world, author) == ("submitted", rounds + 1)
    for number in range(1, rounds + 2):
        refs = world.services.envelopes.store.task_context(f"{author}-review-{number}")["context_refs"]
        assert result_ref(author, number) in refs


# --------------------------------------------------------------------------- 3: the effort of the author

def author_with(world, executor_id, model, effort) -> str:
    response = post_launch(world, launch_body(executor_id, model=model, effort=effort))
    assert response.status_code == 200, response.text
    return response.json()["task_id"]


def efforts(world, task_id) -> list:
    return [item.get("effort") for item in world.services.executors.status(task_id)["task"]["routings"]]


@pytest.mark.parametrize("effort", ["high", None])
def test_every_round_runs_with_the_effort_the_person_chose(agy, monkeypatch, effort):
    world = agy
    author = author_with(world, "codex_cli", AUTHOR_MODEL, effort)
    script = Script(world, monkeypatch, verdicts={"review": ["needs_changes", "needs_changes"]})
    assert ask_chain(world, author, COPILOT, REVIEW_MODEL, rounds=2).status_code == 200
    assert where(world, author) == DONE
    assert efforts(world, author) == [effort] * 3
    assert [kwargs.get("effort") for kwargs in script.of(author)] == [effort] * 2
    others = [kwargs for task_id, kwargs in script.calls if task_id != author]
    assert len(others) == 4 and all("effort" not in kwargs for kwargs in others)      # the reviews and the analysis


@pytest.mark.parametrize("percent", [LAUNCH_FLOOR, PAUSE_FLOOR])
def test_the_effort_stays_when_the_person_accepts_the_quota_warning_of_a_round(agy, monkeypatch, percent):
    """Only agy has a warning to accept, and today it takes no effort: here its evidence lets one through."""
    world, executors = agy, agy.services.executors
    real = executors._check_effort
    monkeypatch.setattr(executors, "_check_effort", lambda executor_id, *args, **kwargs: (
        None if executor_id == AGY else real(executor_id, *args, **kwargs)))
    author = author_with(world, AGY, MODEL, "high")
    script = Script(world, monkeypatch, quota={"author": [percent, percent]}, verdicts={"review": ["needs_changes"]})
    assert ask_chain(world, author, COPILOT, REVIEW_MODEL, rounds=1).status_code == 200
    assert where(world, author) == WAITING
    assert world.services.review_chain.status(author)["quota_warning"]["step"] == "applying"
    assert click_continue(world, author).status_code == 202
    assert [kwargs.get("effort") for kwargs in script.of(author)] == ["high", "high"]
    assert work_of(world, author)[0] == "submitted" and set(efforts(world, author)) == {"high"}


def test_an_effort_the_app_no_longer_takes_does_not_stop_the_round(agy, monkeypatch):
    """Before, the round ran with the app's default: a level that is gone since then must not stop it."""
    world, executors = agy, agy.services.executors
    author = author_with(world, "codex_cli", AUTHOR_MODEL, "high")
    script = Script(world, monkeypatch, verdicts={"review": ["needs_changes"]})
    real = executors._check_effort

    def check(executor_id, descriptor, model, effort, **kwargs):
        if effort == "high":
            raise ServiceError("invalid_state", "refused", status=409, details={"reason": "effort_not_supported"})
        return real(executor_id, descriptor, model, effort, **kwargs)

    monkeypatch.setattr(executors, "_check_effort", check)
    assert ask_chain(world, author, COPILOT, REVIEW_MODEL, rounds=1).status_code == 200
    assert where(world, author) == DONE and efforts(world, author) == ["high", None]
    assert [kwargs.get("effort") for kwargs in script.of(author)] == ["high", None]
    assert [kind_of(task_id) for task_id, _kwargs in script.calls].count("review") == 2


@pytest.mark.parametrize("percent", [LAUNCH_FLOOR, PAUSE_FLOOR])
def test_a_refused_effort_after_the_click_keeps_the_acceptance_and_starts_one_attempt(agy, monkeypatch, percent):
    """The app stopped taking the level while the round waited: the second call has the same acceptance and no effort."""
    world, executors, gone = agy, agy.services.executors, []
    real = executors._check_effort

    def check(executor_id, descriptor, model, effort, **kwargs):
        if executor_id != AGY:
            return real(executor_id, descriptor, model, effort, **kwargs)
        if gone and effort:
            raise ServiceError("invalid_state", "refused", status=409, details={"reason": "effort_not_supported"})

    monkeypatch.setattr(executors, "_check_effort", check)
    author = author_with(world, AGY, MODEL, "high")
    script = Script(world, monkeypatch, quota={"author": [percent] * 3}, verdicts={"review": ["needs_changes"]})
    assert ask_chain(world, author, COPILOT, REVIEW_MODEL, rounds=1).status_code == 200
    assert where(world, author) == WAITING
    attempts = len(executors.status(author)["task"]["attempts"])
    gone.append(True)
    assert click_continue(world, author).status_code == 202
    _first, refused, started = script.of(author)
    assert refused.pop("effort") == "high" and refused == started and started["accept_quota_warning"] is True
    assert len(executors.status(author)["task"]["attempts"]) == attempts + 1 and work_of(world, author)[0] == "submitted"
