# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""ORQ-T73a: a confirmed review chain that meets the quota warning of agy.

By default (5A, ``chain_quota_warning`` ``ask``) the step stops, the plan is kept and the person accepts the warning in
the chat for that step only (``continue_after_quota_warning``). Under 10 % that one acceptance crosses only the pause the
refused attempt of that same task wrote, and wakes nobody else. The opt-in 5B (``accept_on_confirm``) accepts the agy
warnings of every step when the chain is confirmed; 0 % always stops. The apps are the fakes of
``test_gui_executor_launch``: no real CLI is started and no quota is spent."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event

import pytest

from multiagent.services import ServiceError
from multiagent.services import availability
from multiagent.services.availability import AvailabilityPolicy
from test_executor_antigravity import MODEL, service_run
from test_executor_services import RESULT, codex_out, copilot_out
from test_gui_executor_launch import post_launch
from test_orq_t71b import GUI_LAUNCH, REVIEW_MODEL, make_author, world  # noqa: F401  (the fixture is used by name)
from test_orq_t72a import wait_chain

AGY = "antigravity_cli"
COPILOT = "copilot_cli"
LAUNCH_FLOOR, PAUSE_FLOOR = 12, 8          # 10 % <= left < 15 % asks; 0 % < left < 10 % also pauses the app


def usage(percent: int) -> str:
    """The agy ``/usage`` text with ``percent`` left on the Gemini pool and resets in the future of the real clock."""
    soon = (datetime.now(timezone.utc) + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    week = (datetime.now(timezone.utc) + timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return (f"Gemini Models\tWeekly Limit Remaining\t{percent}%\t{week}\n"
            f"Gemini Models\tFive Hour Limit Remaining\t{percent}%\t{soon}\n"
            f"Claude and GPT models\tWeekly Limit Remaining\t100%\t{week}\n"
            f"Claude and GPT models\tFive Hour Limit Remaining\t100%\t{soon}\n"
            f"Gemini 4 Argon\tGemini 4 Argon Weekly Limit\t{percent}%\t{week}\n")


def result(verdict: str = "ready") -> dict:
    return {**RESULT, "verdict": verdict}


def kind_of(task_id: str) -> str:
    return "review" if "-review-" in task_id else "analysis" if "-analysis-" in task_id else \
        "author" if task_id.startswith("gui-executor-") else "other"


def set_agy(world, percent: int, verdict: str = "ready") -> None:
    world.fake_agy.set(usage={"stdout": usage(percent)}, run=service_run(result(verdict)))


class Script:
    """Wraps ``run_task``: before each launch it sets the fake apps for that step and records what was asked.

    ``quota`` and ``verdicts`` give, per kind of step (``review``, ``analysis``, ``author``), the agy quota and the verdict
    of each launch in order; past the list it is 100 % and ``ready``."""

    def __init__(self, world, monkeypatch, *, quota=None, verdicts=None):
        self.calls: list[tuple[str, dict]] = []
        self.quota = {kind: list(values) for kind, values in (quota or {}).items()}
        self.verdicts = {kind: list(values) for kind, values in (verdicts or {}).items()}
        self.real = world.services.executors.run_task

        def run(task_id, *args, **kwargs):
            kind = kind_of(task_id)
            self.calls.append((task_id, dict(kwargs)))
            percents, verdicts = self.quota.get(kind) or [], self.verdicts.get(kind) or []
            verdict = verdicts.pop(0) if verdicts else "ready"
            set_agy(world, percents.pop(0) if percents else 100, verdict)
            world.fake_cli.set("codex", stdout=codex_out(result(verdict)))
            world.fake_cli.set("copilot", stdout=copilot_out(result(verdict)))
            return self.real(task_id, *args, **kwargs)

        monkeypatch.setattr(world.services.executors, "run_task", run)

    def of(self, task_id: str) -> list[dict]:
        return [kwargs for called, kwargs in self.calls if called == task_id]


@pytest.fixture
def agy(world):
    world.configure({"codex_cli", "copilot_cli", "claude_cli", AGY})
    set_agy(world, 100)
    world.fake_cli.set("codex", stdout=codex_out(result()))
    return world


def ask_chain(world, author, executor_id=AGY, model=MODEL, rounds=0, **values):
    response = post_launch(world, {"executor_id": executor_id, "model": model, "confirmed": True, "analyze": True,
                                   "rounds": rounds, **values}, f"{GUI_LAUNCH}/{author}/review")
    wait_chain()
    return response


def last_attempt(world, task_id: str) -> dict:
    return world.services.executors.status(task_id)["task"]["attempts"][-1]


def pause_of(world, executor_id: str = AGY):
    with world.services.tasks.store.db.connect() as conn:
        return world.services.executors._pause_of(conn, executor_id)


def events_of(world, kind: str) -> list[dict]:
    return [event for event in world.services.tasks.store.events(limit=5000) if event["type"] == kind]


def expected_of(chain: dict) -> dict:
    warning = chain["quota_warning"]
    return {"task_id": warning["task_id"], "attempt_seq": warning["attempt_seq"], "pause_seq": warning["pause_seq"],
            "round": chain["round"]}


def chain_to_warning(world, monkeypatch, step: str, percent: int, *, policy: str = "ask"):
    """A chain whose ``step`` meets agy at ``percent`` left; returns ``(author, script, response)``.

    ``reviewing``: a codex author, an agy reviewer and one round, so the warning comes at the second review.
    ``analyzing``: an agy author and a copilot reviewer. ``applying``: the same with one round, so it comes at the change."""
    if policy != "ask":
        world.services.gui_settings.set_chain_quota_warning(policy)
    if step == "reviewing":
        author = make_author(world)
        script = Script(world, monkeypatch, quota={"review": [100, percent, percent]},
                        verdicts={"review": ["needs_changes"]})
        response = ask_chain(world, author, rounds=1)
    elif step == "analyzing":
        author = make_author(world, AGY, MODEL)
        script = Script(world, monkeypatch, quota={"analysis": [percent, percent]})
        response = ask_chain(world, author, COPILOT, REVIEW_MODEL)
    else:
        author = make_author(world, AGY, MODEL)
        script = Script(world, monkeypatch, quota={"author": [percent, percent], "analysis": [percent, percent]},
                        verdicts={"review": ["needs_changes"]})
        response = ask_chain(world, author, COPILOT, REVIEW_MODEL, rounds=1)
    assert response.status_code in (200, 202), response.text
    return author, script


def continue_chain(world, author, actor="user:operator", expected=None):
    chain = world.services.review_chain.status(author)
    answer = world.services.review_chain.continue_after_quota_warning(
        author, actor=actor, expected=expected if expected is not None else expected_of(chain))
    wait_chain()
    return answer


# --------------------------------------------------------------------------- 5A: stop, keep the plan, ask

@pytest.mark.parametrize("percent", [LAUNCH_FLOOR, PAUSE_FLOOR])
@pytest.mark.parametrize("step", ["reviewing", "analyzing", "applying"])
def test_a_step_that_meets_the_warning_waits_for_the_person_and_continues_once_accepted(agy, monkeypatch, step,
                                                                                        percent):
    world, chain = agy, agy.services.review_chain
    author, script = chain_to_warning(world, monkeypatch, step, percent)
    status = chain.status(author)
    assert status["plan"]["quota_warning_policy"] == "ask"
    assert (status["step"], status["stop"]) == ("waiting_person", "quota_warning"), status
    assert status["round"] == (0 if step == "analyzing" else 1)
    warning = status["quota_warning"]
    paused = warning["task_id"]
    band = "launch_floor" if percent == LAUNCH_FLOOR else "pause_floor"
    assert warning["step"] == step and warning["band"] == band and warning["executor_id"] == AGY
    assert kind_of(paused) == {"reviewing": "review", "analyzing": "analysis", "applying": "author"}[step]
    assert warning["attempt_seq"] == last_attempt(world, paused)["seq"]
    task = world.services.tasks.get_task(paused)
    assert task["state"] == "paused"
    if band == "pause_floor":
        assert warning["pause_seq"] == task["continuity"]["hold"]["pause_seq"] == pause_of(world)["seq"]
    else:
        assert warning["pause_seq"] is None and pause_of(world) is None
    launched = len(script.calls)

    chain.reconcile()                         # a restart relaunches nothing: the person decides
    wait_chain()
    assert chain.status(author)["stop"] == "quota_warning" and len(script.calls) == launched

    continue_chain(world, author)
    accepted = script.of(paused)[-1]
    assert accepted["accept_quota_warning"] is True and accepted["actor"] == task["assignee"]
    assert accepted.get("quota_pause_seq") == warning["pause_seq"]
    assert world.services.tasks.get_task(paused)["state"] == "submitted"
    assert script.calls[launched][0] == paused             # one use: the steps after it follow the plan again
    assert all(kwargs.get("accept_quota_warning") is not True for _task, kwargs in script.calls[launched + 1:])
    status = chain.status(author)
    if step == "applying":                    # the next step (the agy analysis) meets agy again
        if band == "launch_floor":
            assert status["stop"] == "quota_warning" and status["quota_warning"]["step"] == "analyzing"
            continue_chain(world, author)
            status = chain.status(author)
        else:                                 # the pause written by the change is still in force
            assert status["stop"] == "quota"
            return
    assert (status["step"], status["stop"]) == ("waiting_person", None), status
    assert status["quota_warning"] is None and status["analysis_result"] is not None


@pytest.mark.parametrize("policy", ["ask", "accept_on_confirm"])
# ORQ-T73b: under 10 % the first review also waits for the person (the route keeps its paused reviewer); 0 % stops.
@pytest.mark.parametrize("percent, stop, code", [(LAUNCH_FLOOR, "quota_warning", 200),
                                                 (PAUSE_FLOOR, "quota_warning", 409), (0, "quota", 409)])
def test_the_first_review_stops_on_its_own_quota_whatever_the_policy(agy, monkeypatch, policy, percent, stop, code):
    world, chain = agy, agy.services.review_chain
    if policy != "ask":
        world.services.gui_settings.set_chain_quota_warning(policy)
    author = make_author(world)
    script = Script(world, monkeypatch, quota={"review": [percent, percent]})
    response = ask_chain(world, author)
    assert response.status_code == code, response.text
    status = chain.status(author)
    assert status["plan"]["quota_warning_policy"] == policy
    assert (status["step"], status["stop"]) == ("waiting_person", stop), status
    reviewer = status["reviewer_task_id"]
    assert len(script.of(reviewer)) == 1
    if stop == "quota":
        assert response.json()["detail"]["code"] == "limit_reached"
        assert status["quota_warning"] is None
        assert world.services.tasks.get_task(reviewer)["state"] == "cancelled"
        return
    warning = status["quota_warning"]
    paused = pause_of(world) if percent == PAUSE_FLOOR else None
    assert warning == {"step": "reviewing", "task_id": reviewer, "attempt_seq": last_attempt(world, reviewer)["seq"],
                       "band": "pause_floor" if paused else "launch_floor", "pause_seq": paused["seq"] if paused else None,
                       "executor_id": AGY}
    if paused:
        assert world.services.tasks.get_task(reviewer)["state"] == "paused"
    continue_chain(world, author)
    assert script.of(reviewer)[-1]["accept_quota_warning"] is True
    assert script.of(reviewer)[-1]["actor"] == "user:operator"
    assert (chain.status(author)["step"], chain.status(author)["stop"]) == ("waiting_person", None)


@pytest.mark.parametrize("background", [False, True], ids=["foreground", "background"])
@pytest.mark.parametrize("percent, stop", [(LAUNCH_FLOOR, "quota_warning"), (0, "quota")])   # ORQ-T73b: 0 %, not 10 %
def test_the_first_review_stop_is_written_before_the_route_cancels_its_reviewer(agy, monkeypatch, percent, stop,
                                                                                background):
    """The order, 20 times: the stop is in the log when ``run_task`` returns and when ``_start`` cancels the reviewer,
    no dispatch and no hand-off ran, and the route's ``start_refused`` changes nothing, with the Continuity on «auto»
    and a read-only candidate that could take the step."""
    world, chain = agy, agy.services.review_chain
    if background:
        monkeypatch.setattr(availability, "MIN_MAX_WAIT_SECONDS", 0.1)
        monkeypatch.setattr(availability, "MIN_HEARTBEAT_SECONDS", 0.1)
        world.services.executors.availability = AvailabilityPolicy(enabled=True, max_wait_seconds=30,
                                                                   heartbeat_seconds=0.2)
    real_resolve = world.services.gui_settings.resolve

    def continuity(kind):
        value = real_resolve(kind)
        if kind == "continuity":
            return {**value, "mode": "auto", "candidates": {"claude_cli": "no_ask"}, "max_handoffs": 1}
        return value

    monkeypatch.setattr(world.services.gui_settings, "resolve", continuity)
    handoffs, dispatches, at_return = [], [], []
    real_handoff, real_dispatch = world.services.executors.handoff_task, chain._dispatch

    def handoff(*args, **kwargs):
        handoffs.append(args)
        return real_handoff(*args, **kwargs)

    def dispatch(*args):
        dispatches.append(args)
        return real_dispatch(*args)

    monkeypatch.setattr(world.services.executors, "handoff_task", handoff)
    monkeypatch.setattr(chain, "_dispatch", dispatch)
    current = {"author": None}
    real_run = world.services.executors.run_task

    def run(task_id, *args, **kwargs):
        answer = real_run(task_id, *args, **kwargs)
        if "-review-" in task_id:
            at_return.append((chain.status(current["author"])["stop"], len(handoffs), len(dispatches)))
        return answer

    monkeypatch.setattr(world.services.executors, "run_task", run)
    entered, release = Event(), Event()
    real_transition = world.services.tasks.transition

    def transition(task_id, action, *args, **kwargs):
        if action == "cancel" and kwargs.get("actor") == "user:operator" and "-review-" in task_id:
            entered.set()
            assert release.wait(20)
        return real_transition(task_id, action, *args, **kwargs)

    monkeypatch.setattr(world.services.tasks, "transition", transition)
    for _repetition in range(20):
        if pause_of(world) is not None:
            world.services.executors.lift_pause(AGY, actor="user:operator", reason="next repetition")
        set_agy(world, 100)
        author = current["author"] = make_author(world)
        set_agy(world, percent)
        entered.clear()
        release.clear()
        handoffs.clear()
        dispatches.clear()
        at_return.clear()
        with ThreadPoolExecutor(1) as pool:
            job = pool.submit(ask_chain, world, author)
            if stop == "quota":
                assert entered.wait(30), "the route did not cancel the reviewer"
                assert chain.status(author)["stop"] == "quota"        # already written when the cancel comes
                assert handoffs == [] and dispatches == []
            release.set()
            response = job.result(timeout=60)
        assert response.status_code == (409 if stop == "quota" else 200), response.text
        assert at_return == [(stop, 0, 0)]
        status = chain.status(author)
        assert (status["step"], status["stop"]) == ("waiting_person", stop)
        assert handoffs == [] and dispatches == []
        assert world.fake_cli.calls("claude") == []


def test_a_restart_relaunches_nothing_and_another_stop_is_not_waiting(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    author, script = chain_to_warning(world, monkeypatch, "reviewing", LAUNCH_FLOOR)
    chain.close()
    chain.start_and_reconcile()
    wait_chain()
    assert chain.status(author)["stop"] == "quota_warning"
    chain.stop(author)
    launched = len(script.calls)
    with pytest.raises(ServiceError) as caught:
        continue_chain(world, author, expected={"task_id": "x", "attempt_seq": 1, "pause_seq": None, "round": 1})
    assert caught.value.status == 409 and caught.value.code == "chain_not_waiting"
    assert len(script.calls) == launched


@pytest.mark.parametrize("change", ["attempt_seq", "pause_seq", "round", "task_id"])
def test_a_stale_acceptance_continues_nothing(agy, monkeypatch, change):
    world, chain = agy, agy.services.review_chain
    author, script = chain_to_warning(world, monkeypatch, "reviewing", PAUSE_FLOOR)
    expected = expected_of(chain.status(author))
    expected[change] = (expected[change] + 1) if change != "task_id" else expected[change] + "-other"
    launched = len(script.calls)
    with pytest.raises(ServiceError) as caught:
        continue_chain(world, author, expected=expected)
    assert caught.value.status == 409 and caught.value.code == "chain_step_changed"
    assert len(script.calls) == launched
    assert chain.status(author)["stop"] == "quota_warning"


def test_a_folder_permission_changed_while_waiting_stops_the_chain_instead(agy, monkeypatch, tmp_path):
    from test_gui_executor_launch import allow_write, launch_body, register_folder

    world, chain = agy, agy.services.review_chain
    folder_id = register_folder(world, tmp_path / "workspace")
    allow_write(world, folder_id)
    response = post_launch(world, launch_body("codex_cli", model="gpt-6.1-sol", folder_id=folder_id))
    assert response.status_code == 200, response.text
    author = response.json()["task_id"]
    script = Script(world, monkeypatch, quota={"review": [100, LAUNCH_FLOOR, LAUNCH_FLOOR]},
                    verdicts={"review": ["needs_changes"]})
    assert ask_chain(world, author, rounds=1).status_code == 200
    assert chain.status(author)["stop"] == "quota_warning"
    real_folder = world.services.project_folders.resolve_for_launch
    monkeypatch.setattr(world.services.project_folders, "resolve_for_launch",
                        lambda folder: {**real_folder(folder), "permission": "read"})
    launched = len(script.calls)
    with pytest.raises(ServiceError) as caught:
        continue_chain(world, author)
    assert caught.value.status == 409 and caught.value.details.get("stop") == "permission"
    assert chain.status(author)["stop"] == "permission" and len(script.calls) == launched


def test_only_the_coordinator_continues(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    author, script = chain_to_warning(world, monkeypatch, "reviewing", LAUNCH_FLOOR)
    expected = expected_of(chain.status(author))
    chain.close()
    monkeypatch.setattr(chain, "start", lambda: False)
    chain._started = True
    with pytest.raises(ServiceError) as caught:
        chain.continue_after_quota_warning(author, actor="user:operator", expected=expected)
    assert caught.value.code == "chain_coordinator_busy"


# --------------------------------------------------------------------------- under 10 %: one pause, one task, nobody woken

def held_like(world, task_id: str, hold: dict) -> None:
    """Another agy task held by the same pause, as a second run that ended at the same limit leaves it."""
    tasks = world.services.tasks
    tasks.transition(task_id, "claim", actor=hold["actor"])
    tasks.transition(task_id, "start", actor=hold["actor"])
    tasks.transition(task_id, "pause", actor=hold["actor"], cause="held by the same limit",
                     continuity={"hold": dict(hold)})


def other_task(world, task_id: str = "t73a-other") -> str:
    tasks = world.services.tasks
    if not any(group["id"] == "T73aOther" for group in tasks.list_groups()):
        tasks.create_group("T73aOther", "Other agy work", actor="user:operator", authorized=True)
    tasks.create_task("T73aOther", task_id, "Other agy work", actor="user:operator", objective="Other work.",
                      file_scope=[])
    return task_id


def test_accepting_under_the_pause_floor_wakes_no_other_task(agy, monkeypatch):
    world, chain, executors = agy, agy.services.review_chain, agy.services.executors
    author, script = chain_to_warning(world, monkeypatch, "reviewing", PAUSE_FLOOR)
    warning = chain.status(author)["quota_warning"]
    pause = pause_of(world)
    assert pause["seq"] == warning["pause_seq"]
    step_hold = world.services.tasks.get_task(warning["task_id"])["continuity"]["hold"]
    other = other_task(world)
    held_like(world, other, step_hold)
    assert {item["task_id"] for item in executors.resume_due(dry_run=True)["waiting"]} == {other, warning["task_id"]}
    runs = len(world.fake_agy.runs())

    continue_chain(world, author)
    assert len(world.fake_agy.runs()) == runs + 1                      # the accepted step, and only it
    assert chain.status(author)["stop"] is None
    assert pause_of(world)["seq"] == pause["seq"]                      # the same pause is still in force
    assert events_of(world, "executor.pause_lifted") == []
    assert world.services.tasks.get_task(other)["state"] == "paused"
    assert world.services.tasks.get_task(other)["continuity"]["hold"]["pause_seq"] == pause["seq"]
    assert [item["task_id"] for item in executors.resume_due(dry_run=True)["waiting"]] == [other]
    assert executors.resume_due()["resumed"] == []
    for call in (lambda: script.real(other, AGY, MODEL, actor=step_hold["actor"]),
                 lambda: script.real(other, AGY, MODEL, actor=step_hold["actor"], accept_quota_warning=True)):
        with pytest.raises(ServiceError) as caught:
            call()
        assert caught.value.details.get("reason") == "executor_paused"
    assert len(world.fake_agy.runs()) == runs + 1
    assert world.services.tasks.get_task(other)["state"] == "paused"


def test_no_resume_or_hand_off_inherits_the_acceptance(agy, monkeypatch):
    """Each automatic path, called directly after the person accepted a step under 10 %, still meets the pause: a resume
    of a session (``resume_task``), the resume of a hold (``_resume_one``, behind ``resume_due``), the watcher
    (``resume_met``) and the delegate of a hand-off (``_handoff_delegate``). None of them takes a ``quota_pause_seq``."""
    world, chain, executors = agy, agy.services.review_chain, agy.services.executors
    author, _script = chain_to_warning(world, monkeypatch, "reviewing", PAUSE_FLOOR)
    pause = pause_of(world)
    other = other_task(world)
    held_like(world, other, world.services.tasks.get_task(chain.status(author)["quota_warning"]["task_id"])
              ["continuity"]["hold"])
    continue_chain(world, author)
    assert chain.status(author)["stop"] is None and pause_of(world)["seq"] == pause["seq"]
    runs = len(world.fake_agy.runs())
    real_session = executors._stored_session
    monkeypatch.setattr(executors, "_stored_session", lambda task_id: {
        "session_id": "t73a-other-session", "executor_id": AGY, "model": MODEL} if task_id == other
        else real_session(task_id))
    task = world.services.tasks.get_task(other)
    hold = task["continuity"]["hold"]
    for call in (lambda: executors.resume_task(other, actor=task["assignee"]),
                 lambda: executors._resume_one({"task_id": other}, hold, None, trigger="auto"),
                 lambda: executors._handoff_delegate(task, AGY, automatic=False)):
        with pytest.raises(ServiceError) as caught:
            call()
        assert caught.value.details.get("reason") == "executor_paused"
        assert caught.value.details.get("pause_seq") == pause["seq"]
    assert executors.resume_met(task_id=other)["resumed"] == []
    assert executors.resume_due(task_id=other)["resumed"] == []
    assert len(world.fake_agy.runs()) == runs
    assert world.services.tasks.get_task(other)["state"] == "paused"
    assert world.services.tasks.get_task(other)["continuity"]["hold"]["pause_seq"] == pause["seq"]
    assert events_of(world, "executor.pause_lifted") == []


def test_the_pause_seq_crosses_only_the_hold_of_that_same_task(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    author, script = chain_to_warning(world, monkeypatch, "reviewing", PAUSE_FLOOR)
    warning = chain.status(author)["quota_warning"]
    seq = warning["pause_seq"]
    runs = len(world.fake_agy.runs())
    stranger = other_task(world, "t73a-stranger")                      # another agy task with no hold at all
    elsewhere = other_task(world, "t73a-elsewhere")                    # one held by another pause
    held_like(world, elsewhere, {**world.services.tasks.get_task(warning["task_id"])["continuity"]["hold"],
                                 "pause_seq": seq + 1000})
    for task_id, actor in ((stranger, "executor:antigravity_cli"), (elsewhere, warning_actor(world, elsewhere)),
                           (warning["task_id"], None)):
        given = seq if task_id != warning["task_id"] else seq + 1     # the step itself with a seq not in its hold
        with pytest.raises(ServiceError) as caught:
            script.real(task_id, AGY, MODEL, actor=actor or world.services.tasks.get_task(task_id)["assignee"],
                        accept_quota_warning=True, quota_pause_seq=given)
        assert caught.value.details.get("reason") == "executor_paused", task_id
        assert caught.value.details.get("pause_seq") == seq
    assert len(world.fake_agy.runs()) == runs
    for value, accept in ((seq, False), (True, True), (False, True), (0, True), (str(seq), True)):
        with pytest.raises(ServiceError) as caught:
            script.real(warning["task_id"], AGY, MODEL, actor="system:review_chain", accept_quota_warning=accept,
                        quota_pause_seq=value)
        assert caught.value.status == 422 and caught.value.code == "invalid_request"
    assert len(world.fake_agy.runs()) == runs
    assert world.services.tasks.get_task(warning["task_id"])["state"] == "paused"


def warning_actor(world, task_id: str) -> str:
    return world.services.tasks.get_task(task_id)["assignee"]


@pytest.mark.parametrize("pause, executor_id", [
    ({"open_ended": True, "reason": "quota_exhausted"}, AGY),
    ({"open_ended": False, "reason": "credits"}, AGY),
    ({"open_ended": False, "reason": "quota_exhausted"}, "codex_cli"),
])
def test_only_a_timed_quota_pause_of_agy_with_the_same_seq_is_crossed(agy, monkeypatch, pause, executor_id):
    executors = agy.services.executors
    seq = 77

    def crafted(_conn, _executor_id):
        return {"until": None if pause["open_ended"] else datetime.now(timezone.utc) + timedelta(hours=1),
                "open_ended": pause["open_ended"], "seq": seq, "payload": {"reason": pause["reason"]}}

    monkeypatch.setattr(executors, "_pause_of", crafted)
    with pytest.raises(ServiceError) as caught:
        executors._executor(executor_id, quota_pause_seq=seq)
    assert caught.value.details["reason"] == "executor_paused" and caught.value.details["pause_seq"] == seq
    with pytest.raises(ServiceError):
        executors._executor(AGY, quota_pause_seq=seq + 1)
    with pytest.raises(ServiceError):
        executors._executor(AGY)
    monkeypatch.setattr(executors, "_pause_of", lambda _conn, _executor_id: {
        "until": datetime.now(timezone.utc) + timedelta(hours=1), "open_ended": False, "seq": seq,
        "payload": {"reason": "quota_exhausted"}})
    assert executors._executor(AGY, quota_pause_seq=seq)[1] is not None


def test_a_step_that_meets_a_pause_already_in_force_stops_with_quota(agy, monkeypatch):
    """5B never crosses a pause of the app: the step finds it at launch and the chain stops with «quota», not «failed»."""
    world, chain = agy, agy.services.review_chain
    world.services.gui_settings.set_chain_quota_warning("accept_on_confirm")
    author = make_author(world)
    other = other_task(world)
    script = Script(world, monkeypatch, quota={"review": [100, 100]}, verdicts={"review": ["needs_changes"]})
    real_run = world.services.executors.run_task

    def run(task_id, *args, **kwargs):
        if task_id == author:                 # while the author changes its work, another agy run hits 0 %
            set_agy(world, 0)
            assert script.real(other, AGY, MODEL, actor="executor:antigravity_cli")["outcome"] == "quota_exhausted"
        return real_run(task_id, *args, **kwargs)

    monkeypatch.setattr(world.services.executors, "run_task", run)
    assert ask_chain(world, author, rounds=1).status_code == 200
    status = chain.status(author)
    assert (status["step"], status["stop"]) == ("waiting_person", "quota"), status
    second = status["reviewer_task_id"]
    assert second != f"{author}-review-1"
    assert script.of(second)[-1]["accept_quota_warning"] is True and "quota_pause_seq" not in script.of(second)[-1]
    assert world.services.tasks.get_task(second)["attempt"] == 0


def test_at_zero_the_accepted_step_ends_at_the_limit_and_the_chain_stops_with_quota(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    author, script = chain_to_warning(world, monkeypatch, "reviewing", LAUNCH_FLOOR)
    script.quota["review"] = [0]
    continue_chain(world, author)
    status = chain.status(author)
    assert (status["step"], status["stop"]) == ("waiting_person", "quota"), status
    assert last_attempt(world, status["reviewer_task_id"])["outcome"] == "quota_exhausted"


# --------------------------------------------------------------------------- Stop before the accepted step starts

@pytest.mark.parametrize("window", ["before_check", "before_run"])
def test_a_stop_before_the_accepted_step_starts_launches_nothing(agy, monkeypatch, window):
    world, chain = agy, agy.services.review_chain
    author, script = chain_to_warning(world, monkeypatch, "reviewing", LAUNCH_FLOOR)
    paused = chain.status(author)["quota_warning"]["task_id"]
    attempts = len(world.services.executors.status(paused)["task"]["attempts"])
    runs = len(world.fake_agy.runs())
    entered, release = Event(), Event()
    if window == "before_check":
        real_step = chain._launch_step

        def launch_step(*args, **kwargs):
            entered.set()
            assert release.wait(20)
            return real_step(*args, **kwargs)

        monkeypatch.setattr(chain, "_launch_step", launch_step)
    else:
        wrapped = world.services.executors.run_task

        def run(task_id, *args, **kwargs):
            if task_id == paused:
                entered.set()
                assert release.wait(20)
            return wrapped(task_id, *args, **kwargs)

        monkeypatch.setattr(world.services.executors, "run_task", run)
    chain.continue_after_quota_warning(author, actor="user:operator", expected=expected_of(chain.status(author)))
    assert entered.wait(20)
    chain.stop(author)
    release.set()
    wait_chain()
    assert len(world.fake_agy.runs()) == runs
    assert len(world.services.executors.status(paused)["task"]["attempts"]) == attempts
    assert world.services.tasks.get_task(paused)["state"] == "cancelled"
    assert chain.status(author)["step"] == "stopped"


# --------------------------------------------------------------------------- 5B: accept the agy warnings at confirmation

@pytest.mark.parametrize("percent", [LAUNCH_FLOOR, PAUSE_FLOOR])
def test_with_accept_on_confirm_the_steps_cross_the_warning_and_never_stop_for_it(agy, monkeypatch, percent):
    world, chain = agy, agy.services.review_chain
    author, script = chain_to_warning(world, monkeypatch, "applying", percent, policy="accept_on_confirm")
    status = chain.status(author)
    assert status["plan"]["quota_warning_policy"] == "accept_on_confirm"
    assert (status["step"], status["stop"]) == ("waiting_person", None), status
    route, *inner = script.calls          # the first review is the route's; the chain launches the rest
    assert route[0] == f"{author}-review-1" and len(inner) == 3
    assert all(kwargs.get("accept_quota_warning") is True for _task, kwargs in inner)
    assert all("quota_pause_seq" not in kwargs for _task, kwargs in inner)
    assert pause_of(world) is None


def test_with_accept_on_confirm_zero_still_stops_with_quota(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    author, script = chain_to_warning(world, monkeypatch, "analyzing", 0, policy="accept_on_confirm")
    status = chain.status(author)
    assert (status["step"], status["stop"]) == ("waiting_person", "quota"), status
    analysis = status["analysis_task_id"]
    assert script.of(analysis)[-1]["accept_quota_warning"] is True
    assert last_attempt(world, analysis)["outcome"] == "quota_exhausted"
