# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""ORQ-T74: a review chain does not give up on a step that still works in the background.

With the availability policy on and no concurrency mode saved, ``run_task`` answers «running» and tells the chain that the
attempt ended while its program still runs; the real end comes later. These tests go through the real ``run_task`` (the
route of the chat and the chain's own launches); only the call to the adapter waits at a barrier. No real CLI is started."""
from __future__ import annotations

import json
from threading import Event, Thread, enumerate as active_threads

import pytest

from multiagent.services import ServiceError
from multiagent.services.availability import AvailabilityPolicy
from test_executor_services import RESULT, claude_out, codex_out, copilot_out
from test_gui_executor_launch import post_launch
from test_orq_t71b import GUI_LAUNCH, REVIEW_MODEL, make_author, world  # noqa: F401  (the fixture is used by name)
from test_orq_t72a import wait_chain

WAIT = 30
SHORT = AvailabilityPolicy(enabled=True, max_wait_seconds=1, heartbeat_seconds=5)
LONG = AvailabilityPolicy(enabled=True, max_wait_seconds=WAIT, heartbeat_seconds=5)
LIMIT = {"stdout": "", "stderr": "You've hit your usage limit", "exit": 1}


def result(verdict: str = "ready") -> dict:
    return {**RESULT, "verdict": verdict}


class Steps:
    """The launches of a chain: what the fake app answers in each, and a barrier in the adapter call of the held ones.

    ``answers`` gives, per task suffix (``""`` is the author), the scenario of the fake program. A task in ``held`` stops
    before its program starts until ``finish`` is called: its attempt is then really in progress. With the policy on, only
    the held ones answer «running»; the others end within the wait, so each test meets the notice of its own step."""

    def __init__(self, world, monkeypatch, author, *, held=(), answers=None):
        self.world, self.author = world, author
        self.held = {author + suffix: (Event(), Event()) for suffix in held}
        self.answers = {author + suffix: value for suffix, value in (answers or {}).items()}
        self.launched: list[str] = []
        self.returned: dict[str, str] = {}
        self.notices: list[str] = []
        self.dispatched: list[str] = []
        executors, chain = world.services.executors, world.services.review_chain
        real_run, real_call = executors.run_task, executors._call_adapter
        real_after, real_dispatch = chain.after_attempt, chain._dispatch

        def run(task_id, *args, **kwargs):
            self.launched.append(task_id)
            if executors.availability is not None:
                executors.availability = SHORT if task_id in self.held else LONG
            answer = real_run(task_id, *args, **kwargs)
            self.returned[task_id] = answer["outcome"]
            return answer

        def call(adapter, request, *args, **kwargs):
            task_id = request.task_id
            if task_id in self.held:
                started, release = self.held[task_id]
                started.set()
                assert release.wait(WAIT), f"{task_id} was never released"
            answer = self.answers.get(task_id, {})
            world.fake_cli.set("codex", **(answer or {"stdout": codex_out(result())}))
            world.fake_cli.set("copilot", **(answer or {"stdout": copilot_out(result())}))
            return real_call(adapter, request, *args, **kwargs)

        def after(task_id):
            self.notices.append(task_id)
            return real_after(task_id)

        def dispatch(author_id, task_id):
            self.dispatched.append(task_id)
            return real_dispatch(author_id, task_id)

        monkeypatch.setattr(executors, "run_task", run)
        monkeypatch.setattr(executors, "_call_adapter", call)
        monkeypatch.setattr(chain, "after_attempt", after)
        monkeypatch.setattr(chain, "_dispatch", dispatch)

    def ask(self, rounds: int = 0):
        response = post_launch(self.world, {"executor_id": "copilot_cli", "model": REVIEW_MODEL, "confirmed": True,
                                            "analyze": True, "rounds": rounds}, f"{GUI_LAUNCH}/{self.author}/review")
        assert response.status_code in (200, 202), response.text
        return response

    def wait_running(self, suffix: str) -> dict:
        """Wait until the held step works and its early notice was handled; the chain as it is then."""
        task_id = self.author + suffix
        assert self.held[task_id][0].wait(WAIT), f"{task_id} never started: {self.chain()}"
        wait_chain()
        assert self.returned[task_id] == "running"
        assert task_id in self.notices                       # the notice that came while the program still runs
        assert self.world.services.tasks.get_task(task_id)["state"] == "running"
        return self.chain()

    def finish(self, suffix: str) -> None:
        self.held[self.author + suffix][1].set()

    def settle(self) -> dict:
        """Wait until no attempt and no dispatch is left; the chain as it ended."""
        background = self.world.services.executors.background
        while True:
            assert background.join(WAIT), "a background attempt did not end"
            wait_chain()
            if not background.active():
                return self.chain()

    def chain(self) -> dict:
        return self.world.services.review_chain.status(self.author)


@pytest.fixture
def background(world):
    """Turns the availability policy on (after the author's own launch); ``Steps`` picks the wait of each launch."""
    def turn_on() -> None:
        world.services.executors.availability = LONG

    yield turn_on
    world.services.executors.background.shutdown(10)


def at(chain: dict) -> tuple:
    return chain["step"], chain["stop"], chain["round"]


# --------------------------------------------------------------------------- a step that still works

def test_a_reviewer_in_the_background_keeps_the_chain_and_advances_it_once_when_it_ends(world, monkeypatch, background):
    author = make_author(world)
    steps = Steps(world, monkeypatch, author, held=["-review-1"])
    background()
    assert steps.ask().status_code == 202
    assert at(steps.wait_running("-review-1")) == ("reviewing", None, 0)
    assert steps.launched == [f"{author}-review-1"]
    steps.finish("-review-1")
    chain = steps.settle()
    assert at(chain) == ("waiting_person", None, 0) and chain["analysis_result"] is not None
    assert steps.launched == [f"{author}-review-1", f"{author}-analysis-1"]


def test_an_analysis_in_the_background_keeps_the_chain_until_it_ends(world, monkeypatch, background):
    author = make_author(world)
    steps = Steps(world, monkeypatch, author, held=["-analysis-1"])
    background()
    steps.ask()
    assert at(steps.wait_running("-analysis-1")) == ("analyzing", None, 0)
    steps.finish("-analysis-1")
    chain = steps.settle()
    assert at(chain) == ("waiting_person", None, 0) and chain["analysis_result"] is not None
    assert steps.launched.count(f"{author}-analysis-1") == 1


def test_a_round_of_changes_in_the_background_keeps_the_chain_until_the_author_ends(world, monkeypatch, background):
    author = make_author(world)
    steps = Steps(world, monkeypatch, author, held=[""],
                  answers={"-review-1": {"stdout": copilot_out(result("needs_changes"))}})
    background()
    steps.ask(rounds=1)
    assert at(steps.wait_running("")) == ("applying", None, 1)
    steps.finish("")
    chain = steps.settle()
    assert at(chain) == ("waiting_person", None, 1) and chain["analysis_result"] is not None
    assert steps.launched[:3] == [f"{author}-review-1", author, f"{author}-review-2"]
    assert len(steps.launched) == 4 and "-analysis-" in steps.launched[3]


# --------------------------------------------------------------------------- what still stops the chain

@pytest.mark.parametrize("answer, stop", [
    ({"stdout": copilot_out("no envelope here")}, "reviewer_failed"),
    (LIMIT, "quota"),
], ids=["failed", "quota"])
def test_a_reviewer_that_really_ends_badly_in_the_background_still_stops_the_chain(world, monkeypatch, background,
                                                                                   answer, stop):
    author = make_author(world)
    steps = Steps(world, monkeypatch, author, held=["-review-1"], answers={"-review-1": answer})
    background()
    steps.ask()
    assert at(steps.wait_running("-review-1")) == ("reviewing", None, 0)
    steps.finish("-review-1")
    assert at(steps.settle()) == ("waiting_person", stop, 0)
    assert steps.launched == [f"{author}-review-1"]


def test_the_stop_of_the_person_ends_a_reviewer_in_the_background(world, monkeypatch, background):
    author = make_author(world)
    steps = Steps(world, monkeypatch, author, held=["-review-1"])
    background()
    steps.ask()
    steps.wait_running("-review-1")
    answer = world.services.review_chain.stop(author)
    assert answer["stopped"] is True and answer["running_elsewhere"] is False
    steps.finish("-review-1")
    assert at(steps.settle()) == ("stopped", "stopped_by_person", 0)
    assert world.services.tasks.get_task(f"{author}-review-1")["state"] == "cancelled"
    assert steps.launched == [f"{author}-review-1"]


def test_a_step_left_running_with_no_attempt_behind_it_still_fails(world, monkeypatch):
    """Only a live attempt of this server will tell its end: without one the chain must not wait for ever."""
    author = make_author(world)
    reviewer, chain = f"{author}-review-1", world.services.review_chain
    chain.plan(author, reviewer, "copilot_cli", REVIEW_MODEL, actor="user:operator")
    world.services.review_requests.request_review(author, actor="user:operator")

    def broken(*_args, **_kwargs):
        raise RuntimeError("the watch broke before the attempt was settled")

    monkeypatch.setattr(world.services.executors, "_call_with_watch", broken)
    with pytest.raises(RuntimeError):
        world.services.executors.run_task(reviewer, "copilot_cli", REVIEW_MODEL, actor="user:operator")
    wait_chain()
    assert world.services.tasks.get_task(reviewer)["state"] == "running"
    assert at(chain.status(author)) == ("waiting_person", "reviewer_failed", 0)


# --------------------------------------------------------------------------- two notices of one end

def test_an_attempt_that_ends_within_the_wait_gives_two_notices_and_one_advance(world, monkeypatch, background):
    author = make_author(world)
    steps = Steps(world, monkeypatch, author, answers={"-review-1": {"stdout": copilot_out(result("needs_changes"))}})
    background()
    steps.ask(rounds=1)
    chain = steps.settle()
    assert at(chain) == ("waiting_person", None, 1) and chain["analysis_result"] is not None
    assert steps.notices.count(f"{author}-review-1") == 2 and steps.notices.count(author) == 2
    assert len(steps.launched) == len(set(steps.launched)) == 4, steps.launched


def auto_continuity(world, monkeypatch) -> None:
    """The Continuity on «auto», with one read-only candidate that may take a step held by a usage limit."""
    real_resolve = world.services.gui_settings.resolve

    def continuity(kind):
        value = real_resolve(kind)
        if kind == "continuity":
            return {**value, "mode": "auto", "candidates": {"claude_cli": "no_ask"}, "max_handoffs": 1}
        return value

    monkeypatch.setattr(world.services.gui_settings, "resolve", continuity)
    world.fake_cli.set("claude", stdout=claude_out(json.dumps(result())))


def test_two_notices_of_a_quota_stop_hand_the_analysis_over_once(world, monkeypatch, background):
    """The second notice arrives while the first one is handing the step over: it must not stop the chain with «quota»."""
    author = make_author(world)
    analysis = f"{author}-analysis-1"
    auto_continuity(world, monkeypatch)
    steps = Steps(world, monkeypatch, author, answers={"-analysis-1": LIMIT})
    executors, chain = world.services.executors, world.services.review_chain
    noticed, handoffs = Event(), []
    real_handoff, after = executors.handoff_task, chain.after_attempt

    def handoff(task_id, *args, **kwargs):
        handoffs.append(task_id)
        assert noticed.wait(WAIT), "the second notice never came"
        return real_handoff(task_id, *args, **kwargs)

    def twice(task_id):
        after(task_id)
        if steps.notices.count(analysis) == 2:
            noticed.set()

    monkeypatch.setattr(executors, "handoff_task", handoff)
    monkeypatch.setattr(chain, "after_attempt", twice)
    background()
    steps.ask()
    ended = steps.settle()
    assert at(ended) == ("waiting_person", None, 0), ended
    assert ended["analysis_result"] is not None
    assert handoffs == [analysis] and len(world.fake_cli.calls("claude")) == 1


def test_a_second_notice_after_the_hand_off_and_before_the_candidate_starts_is_ignored(world, monkeypatch, background):
    """The analysis ends within the wait of the dispatch that launched it, so its second notice comes in a dispatch thread,
    with the task already changed by the hand-off: it is still the end already told, not a refused candidate."""
    author = make_author(world)
    analysis = f"{author}-analysis-1"
    auto_continuity(world, monkeypatch)
    steps = Steps(world, monkeypatch, author, answers={"-analysis-1": LIMIT})
    executors, chain = world.services.executors, world.services.review_chain
    handed, noticed = Event(), Event()
    real_preflight, after = executors._preflight, chain.after_attempt

    def preflight(plan, *args, **kwargs):
        if plan.executor_id == "claude_cli":            # the hand-off is written and the candidate has no attempt yet
            handed.set()
            assert noticed.wait(WAIT), "the second notice never came"
        return real_preflight(plan, *args, **kwargs)

    def second_waits(task_id):
        second = task_id == analysis and steps.notices.count(analysis) == 1
        if second:
            assert handed.wait(WAIT), "the hand-off never came"
        before = active_threads()
        after(task_id)
        if second:
            for thread in set(active_threads()) - set(before):       # a dispatch of this notice would judge the step now
                thread.join(WAIT)
            noticed.set()

    monkeypatch.setattr(executors, "_preflight", preflight)
    monkeypatch.setattr(chain, "after_attempt", second_waits)
    background()
    steps.ask()
    ended = steps.settle()
    assert at(ended) == ("waiting_person", None, 0), ended
    assert ended["analysis_result"] is not None and len(world.fake_cli.calls("claude")) == 1
    assert steps.dispatched.count(analysis) == 2                     # the end of the first app and the one of the candidate


def test_an_attempt_refused_while_a_dispatch_steps_aside_for_it_does_not_leave_the_chain_waiting(world, monkeypatch):
    """The dispatch sees another attempt of the step in progress, which ends unstarted before the dispatch steps aside."""
    author = make_author(world)
    reviewer, chain = f"{author}-review-1", world.services.review_chain
    attempts = world.services.executors.background
    chain.plan(author, reviewer, "copilot_cli", REVIEW_MODEL, actor="user:operator")
    world.services.review_requests.request_review(author, actor="user:operator")
    real_advance, real_working = chain._advance, chain._working
    refused = []

    def advance(author_id, task_id):
        if not refused:
            refused.append(attempts.reserve(task_id, "copilot_cli"))
        return real_advance(author_id, task_id)

    def working(task_id):
        answer = real_working(task_id)
        if answer and len(refused) == 1:
            refused.append(None)
            attempts.release(refused[0])
            told = Thread(target=chain.after_attempt, args=(task_id,))
            told.start()
            told.join(WAIT)
            assert not told.is_alive()
        return answer

    monkeypatch.setattr(chain, "_advance", advance)
    monkeypatch.setattr(chain, "_working", working)
    world.fake_cli.set("copilot", stdout=copilot_out("no envelope here"))
    world.services.executors.run_task(reviewer, "copilot_cli", REVIEW_MODEL, actor="user:operator")
    wait_chain()
    assert len(refused) == 2
    assert at(chain.status(author)) == ("waiting_person", "reviewer_failed", 0)


def test_an_attempt_that_ends_while_a_dispatch_steps_aside_for_it_advances_the_chain_once(world, monkeypatch):
    """The dispatch of an old end sees a new attempt in progress; that one ends, and is told, before it steps aside."""
    author = make_author(world)
    reviewer, chain = f"{author}-review-1", world.services.review_chain
    chain.plan(author, reviewer, "copilot_cli", REVIEW_MODEL, actor="user:operator")
    world.services.review_requests.request_review(author, actor="user:operator")
    steps = Steps(world, monkeypatch, author, answers={reviewer[len(author):]: {"stdout": copilot_out("no envelope here")}})
    real_advance, real_working = chain._advance, chain._working
    dispatching, again = [], []

    def run_reviewer():
        world.services.executors.run_task(reviewer, "copilot_cli", REVIEW_MODEL, actor="user:operator")

    def advance(author_id, task_id):
        dispatching.append(task_id)
        return real_advance(author_id, task_id)

    def working(task_id):
        if dispatching and not again:
            steps.answers.clear()                                    # this time the review is ready
            again.append(Thread(target=run_reviewer))
            again[0].start()
            again[0].join(WAIT)
            assert not again[0].is_alive()
            return True                                              # what the dispatch read before that attempt ended
        return real_working(task_id)

    monkeypatch.setattr(chain, "_advance", advance)
    monkeypatch.setattr(chain, "_working", working)
    run_reviewer()
    wait_chain()
    assert at(chain.status(author)) == ("waiting_person", None, 0)
    assert steps.dispatched.count(reviewer) == 2                     # the old end and the new one, each once
    assert steps.launched == [reviewer, reviewer, f"{author}-analysis-1"]


@pytest.mark.parametrize("policy", [False, True], ids=["policy_off", "policy_on"])
def test_a_candidate_refused_before_its_attempt_still_stops_the_chain(world, monkeypatch, background, policy):
    """The hand-off stood but the delegate never started: no attempt is new, and the chain must not wait for one."""
    author = make_author(world)
    auto_continuity(world, monkeypatch)
    steps = Steps(world, monkeypatch, author, answers={"-analysis-1": LIMIT})
    executors = world.services.executors
    real_preflight = executors._preflight

    def preflight(plan, *args, **kwargs):
        if plan.executor_id == "claude_cli":
            raise ServiceError("invalid_state", "The delegate is not ready.", status=409)
        return real_preflight(plan, *args, **kwargs)

    monkeypatch.setattr(executors, "_preflight", preflight)
    if policy:
        background()
    steps.ask()
    chain = steps.settle()
    assert chain["step"] == "waiting_person" and chain["stop"], chain
    assert world.fake_cli.calls("claude") == []


def test_with_the_policy_off_each_attempt_gives_one_notice_and_one_dispatch(world, monkeypatch):
    author = make_author(world)
    steps = Steps(world, monkeypatch, author, answers={"-review-1": {"stdout": copilot_out(result("needs_changes"))}})
    assert steps.ask(rounds=1).status_code == 200
    chain = steps.settle()
    assert at(chain) == ("waiting_person", None, 1) and chain["analysis_result"] is not None
    assert steps.notices == steps.dispatched == steps.launched
    assert len(steps.launched) == len(set(steps.launched)) == 4
