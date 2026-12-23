# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""ORQ-T79: accepting the warning of one agy quota does not accept the one of the other.

agy has two quotas, Gemini and Claude and GPT. With ``whole_chain`` the person's click under the pause floor also covers
the next agy steps of the chain, but only those that use the quota that warning was about. A step that uses the other one
goes on only while a recent reading of ``agy /usage`` says that quota is in no warning; otherwise the chain stops with
«quota», says why and starts nothing. The apps are the fakes of ``test_gui_executor_launch``: no real CLI is started and
no quota is spent."""
from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

import pytest

from multiagent.services import usage as usage_module
from multiagent.services.review_chain import ReviewChainServices
from test_executor_antigravity import MODEL, service_run
from test_executor_services import codex_out, copilot_out
from test_orq_t71b import REVIEW_MODEL, make_author, world  # noqa: F401  (the fixture is used by name)
from test_orq_t73a_backend import (AGY, COPILOT, agy, ask_chain, continue_chain, events_of, kind_of,  # noqa: F401
                                   pause_of, result, wait_chain)

GEMINI, CLAUDE = MODEL, "claude-sonnet-5-5-high"
SIBLING = {GEMINI: "gemini-4-argon-low", CLAUDE: "gpt-oss-120b-medium"}        # another model of that same quota
DONE, NO_QUOTA = ("waiting_person", None), ("waiting_person", "quota")
OTHER = {"gemini": "claude_gpt", "claude_gpt": "gemini"}


def two_quotas(gemini: float, claude: float, argon: float | None = None) -> str:
    """The agy ``/usage`` text with what is left of each quota."""
    soon = (datetime.now(timezone.utc) + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    week = (datetime.now(timezone.utc) + timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return (f"Gemini Models\tWeekly Limit Remaining\t{gemini}%\t{week}\n"
            f"Gemini Models\tFive Hour Limit Remaining\t{gemini}%\t{soon}\n"
            f"Claude and GPT models\tWeekly Limit Remaining\t{claude}%\t{week}\n"
            f"Claude and GPT models\tFive Hour Limit Remaining\t{claude}%\t{soon}\n"
            f"Gemini 4 Argon\tGemini 4 Argon Weekly Limit\t{gemini if argon is None else argon}%\t{week}\n")


class Quotas:
    """One account for the fake agy and for «Usage»: both read ``text``. ``verdicts`` are those of the reviews, in order."""

    def __init__(self, world, monkeypatch, tmp_path, *, gemini: float, claude: float, verdicts=(), readable: bool = True):
        self.world, self.verdicts, self.calls, self.readings = world, list(verdicts), [], 0
        self.text, self.reading = two_quotas(gemini, claude), None
        which = usage_module.shutil.which
        monkeypatch.setattr(usage_module.shutil, "which",
                            lambda name, *args, **kwargs: "C:/bin/agy.exe" if name == "agy" else which(name, *args, **kwargs))
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "no-local-appdata"))     # never the real Copilot cache
        monkeypatch.setattr(world.services.settings, "apps_signals_real", readable)
        monkeypatch.setattr(world.services.usage, "agy_runner", self.read)
        real = world.services.executors.run_task

        def run(task_id, *args, **kwargs):
            self.calls.append((kind_of(task_id), args[1] if len(args) > 1 else None, dict(kwargs)))
            verdict = self.verdicts.pop(0) if kind_of(task_id) == "review" and self.verdicts else "ready"
            world.fake_agy.set(usage={"stdout": self.text}, run=service_run(result(verdict)))
            world.fake_cli.set("codex", stdout=codex_out(result(verdict)))
            world.fake_cli.set("copilot", stdout=copilot_out(result(verdict)))
            return real(task_id, *args, **kwargs)

        monkeypatch.setattr(world.services.executors, "run_task", run)

    def read(self, _argv, _timeout):
        self.readings += 1
        return 0, self.text if self.reading is None else self.reading

    def models(self) -> list[str | None]:
        """The model of every real agy run, in order (never the ``/usage`` probes)."""
        return [argv[argv.index("--model") + 1] if "--model" in argv else None
                for argv in (call["argv"] for call in self.world.fake_agy.runs())]


def author_with(world, model: str | None) -> str:
    """An agy author that already delivered, made while both quotas were full."""
    world.fake_agy.set(usage={"stdout": two_quotas(100, 100)}, run=service_run(result()))
    return make_author(world, AGY, model)


def accepted_review(world, author, *, reviewer: str | None = GEMINI, rounds: int = 0, scope: str = "whole_chain"):
    """A chain whose first review agy refused under 10 %, and the person's click on that warning."""
    chain = world.services.review_chain
    world.services.gui_settings.set_chain_quota_accept_scope(scope)
    assert ask_chain(world, author, model=reviewer, rounds=rounds).status_code == 409
    warned = chain.status(author)
    assert warned["stop"] == "quota_warning" and warned["quota_warning"]["band"] == "pause_floor", warned
    continue_chain(world, author)
    return warned["quota_warning"], chain.status(author)


def where(status: dict) -> tuple:
    return status["step"], status["stop"]


def acceptance_of(world, author) -> dict:
    kept = [event["payload"]["quota_acceptance"] for event in world.services.review_chain._events(author)
            if event["payload"].get("quota_acceptance")]
    assert len(kept) == 1, kept
    return kept[0]


# --------------------------------------------------------------------------- 1: the other quota is not accepted

@pytest.mark.parametrize("reviewer, author_model, left, family", [
    (GEMINI, CLAUDE, {"gemini": 8, "claude": 3}, "gemini"), (CLAUDE, GEMINI, {"gemini": 3, "claude": 8}, "claude_gpt"),
    (GEMINI, CLAUDE, {"gemini": 8, "claude": 12}, "gemini"), (GEMINI, CLAUDE, {"gemini": 8, "claude": 0}, "gemini")],
    ids=["claude_at_3", "gemini_at_3", "claude_at_12", "claude_at_0"])
@pytest.mark.parametrize("rounds, verdict", [(0, "ready"), (1, "needs_changes")], ids=["analysis", "changes"])
def test_the_authors_step_on_the_other_quota_is_not_launched_accepted(agy, monkeypatch, tmp_path, reviewer, author_model,
                                                                      left, family, rounds, verdict):
    world = agy
    author = author_with(world, author_model)
    quotas = Quotas(world, monkeypatch, tmp_path, verdicts=["ready", verdict], **left)
    runs = len(quotas.models())
    warning, status = accepted_review(world, author, reviewer=reviewer, rounds=rounds)
    assert where(status) == NO_QUOTA, status
    assert quotas.models()[runs:] == [reviewer]                       # the accepted review, and nothing else
    assert acceptance_of(world, author)["quota_family"] == family
    assert all(kwargs.get("accept_quota_warning") is not True for kind, _model, kwargs in quotas.calls if kind != "review")
    percent = left["claude" if family == "gemini" else "gemini"]
    assert f"«{family}»" in status["detail"] and f"«{OTHER[family]}»" in status["detail"]     # it says why
    assert f"{percent} %" in status["detail"]
    assert status["quota_acceptance"] is None
    assert pause_of(world)["seq"] == warning["pause_seq"] and events_of(world, "executor.pause_lifted") == []


# --------------------------------------------------------------------------- 2: the same quota, as before

@pytest.mark.parametrize("model, left", [(GEMINI, {"gemini": 8, "claude": 3}), (CLAUDE, {"gemini": 3, "claude": 8})],
                         ids=["gemini", "claude"])
def test_the_same_quota_stays_covered_and_needs_no_reading(agy, monkeypatch, tmp_path, model, left):
    world = agy
    author = author_with(world, model)
    sibling = SIBLING[model]
    quotas = Quotas(world, monkeypatch, tmp_path, verdicts=["ready", "needs_changes"], **left)
    runs = len(quotas.models())
    warning, status = accepted_review(world, author, reviewer=sibling, rounds=1)
    assert where(status) == DONE and status["analysis_result"] is not None, status
    assert quotas.models()[runs:] == [sibling, model, sibling, model]
    assert quotas.readings == 0
    assert all(kwargs["quota_pause_seq"] == warning["pause_seq"] and kwargs["quota_chain_id"] == author
               for _kind, _model, kwargs in quotas.calls[2:])


def test_zero_percent_of_the_accepted_quota_always_stops(agy, monkeypatch, tmp_path):
    world = agy
    author = author_with(world, GEMINI)
    quotas = Quotas(world, monkeypatch, tmp_path, gemini=8, claude=100)
    wrapped = world.services.executors.run_task

    def run(task_id, *args, **kwargs):
        if kind_of(task_id) == "analysis":
            quotas.text = two_quotas(0, 100)
        return wrapped(task_id, *args, **kwargs)

    monkeypatch.setattr(world.services.executors, "run_task", run)
    runs = len(quotas.models())
    _warning, status = accepted_review(world, author, reviewer=SIBLING[GEMINI])
    assert where(status) == NO_QUOTA and quotas.models()[runs:] == [SIBLING[GEMINI]]


def test_with_one_step_nothing_changes(agy, monkeypatch, tmp_path):
    world = agy
    author = author_with(world, CLAUDE)
    quotas = Quotas(world, monkeypatch, tmp_path, gemini=8, claude=80)
    runs = len(quotas.models())
    _warning, status = accepted_review(world, author, scope="one_step")
    assert where(status) == NO_QUOTA and status["detail"] is None
    assert quotas.models()[runs:] == [GEMINI] and quotas.readings == 0


# --------------------------------------------------------------------------- 3: the other quota, known to be in no warning

@pytest.mark.parametrize("left", [80, 15])
def test_the_other_quota_with_room_goes_on_without_asking(agy, monkeypatch, tmp_path, left):
    world = agy
    author = author_with(world, CLAUDE)
    quotas = Quotas(world, monkeypatch, tmp_path, gemini=8, claude=left, verdicts=["ready", "needs_changes"])
    runs = len(quotas.models())
    warning, status = accepted_review(world, author, rounds=1)
    assert where(status) == DONE and status["analysis_result"] is not None, status
    assert quotas.models()[runs:] == [GEMINI, CLAUDE, GEMINI, CLAUDE]
    assert quotas.readings >= 1
    assert pause_of(world)["seq"] == warning["pause_seq"] and events_of(world, "executor.pause_lifted") == []


@pytest.mark.parametrize("case", ["not_readable", "fails", "no_window", "no_number", "window_reset", "old", "breaks"])
def test_a_quota_that_is_not_known_now_stops_the_chain(agy, monkeypatch, tmp_path, case):
    """80 % is left, but no recent reading says so: nothing starts."""
    world = agy
    author = author_with(world, CLAUDE)
    quotas = Quotas(world, monkeypatch, tmp_path, gemini=8, claude=80, readable=case != "not_readable")
    lines = quotas.text.splitlines(keepends=True)
    if case == "fails":
        monkeypatch.setattr(world.services.usage, "agy_runner", lambda *_args: (1, "boom"))
    elif case == "no_window":
        quotas.reading = "".join(line for line in lines if not line.startswith("Claude and GPT models\tFive"))
    elif case == "no_number":
        quotas.reading = quotas.text.replace("Claude and GPT models\tWeekly Limit Remaining\t80%",
                                             "Claude and GPT models\tWeekly Limit Remaining\t?%")
    elif case == "window_reset":
        quotas.reading = "".join(line.rsplit("\t", 1)[0] + "\t2026-01-01T00:00:00Z\n" if line.startswith("Claude") else line
                                 for line in lines)
    elif case in ("old", "breaks"):
        real = world.services.usage.plans

        def plans():
            if case == "breaks":
                raise RuntimeError("no plans")
            answer = real()
            for entry in answer["apps"]:
                if entry["app"] == "antigravity":
                    entry["source"]["observed_at"] = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
            return answer

        monkeypatch.setattr(world.services.usage, "plans", plans)
    runs = len(quotas.models())
    _warning, status = accepted_review(world, author)
    assert where(status) == NO_QUOTA, status
    assert quotas.models()[runs:] == [GEMINI]
    assert "«claude_gpt»" in status["detail"] and "not known" in status["detail"]


def test_a_quota_that_fell_after_the_first_look_is_not_crossed(agy, monkeypatch, tmp_path):
    """The executors ask the chain again right before the launch: a newer reading in warning wins."""
    world = agy
    author = author_with(world, CLAUDE)
    quotas = Quotas(world, monkeypatch, tmp_path, gemini=8, claude=80)
    wrapped = world.services.executors.run_task

    def run(task_id, *args, **kwargs):
        if kind_of(task_id) == "analysis":
            assert kwargs["accept_quota_warning"] is True
            quotas.text = two_quotas(8, 3)
            world.services.usage._agy_cache = None
        return wrapped(task_id, *args, **kwargs)

    monkeypatch.setattr(world.services.executors, "run_task", run)
    runs = len(quotas.models())
    _warning, status = accepted_review(world, author)
    assert where(status) == NO_QUOTA and "3 %" in status["detail"], status
    assert quotas.models()[runs:] == [GEMINI]


def test_the_reason_of_the_look_that_decided_is_kept(agy, monkeypatch, tmp_path):
    """The quota was in warning when the chain decided: a later reading with room does not leave that stop without a reason."""
    world = agy
    author = author_with(world, CLAUDE)
    quotas = Quotas(world, monkeypatch, tmp_path, gemini=8, claude=3, verdicts=["ready", "needs_changes"])
    wrapped = world.services.executors.run_task

    def run(task_id, *args, **kwargs):
        if kind_of(task_id) == "author":
            assert kwargs.get("accept_quota_warning") is not True
            quotas.text = two_quotas(8, 80)
            world.services.usage._agy_cache = None
        return wrapped(task_id, *args, **kwargs)

    monkeypatch.setattr(world.services.executors, "run_task", run)
    runs = len(quotas.models())
    _warning, status = accepted_review(world, author, rounds=1)
    assert where(status) == NO_QUOTA and "3 %" in (status["detail"] or ""), status
    assert quotas.models()[runs:] == [GEMINI]


@pytest.mark.parametrize("rounds, verdict", [(0, "ready"), (1, "needs_changes")], ids=["analysis", "changes"])
def test_stop_does_not_wait_for_the_reading_and_the_reading_starts_nothing(agy, monkeypatch, tmp_path, rounds, verdict):
    """«Stop» pressed while agy is asked for its usage answers at once, and that answer then launches nothing."""
    world, chain = agy, agy.services.review_chain
    author = author_with(world, CLAUDE)
    quotas = Quotas(world, monkeypatch, tmp_path, gemini=8, claude=80, verdicts=["ready", verdict])
    stopped: list = []

    def read(_argv, _timeout):
        if not stopped:
            stopper = threading.Thread(target=lambda: stopped.append(chain.stop(author)["step"]), daemon=True)
            stopper.start()
            stopper.join(20)
            stopped.append(stopper.is_alive())
        return 0, quotas.text

    monkeypatch.setattr(world.services.usage, "agy_runner", read)
    runs = len(quotas.models())
    _warning, status = accepted_review(world, author, rounds=rounds)
    assert stopped == ["stopped", False]
    assert where(status) == ("stopped", "stopped_by_person"), status
    assert quotas.models()[runs:] == [GEMINI]


@pytest.mark.parametrize("claude, launched", [(3, True), (0, False)])
def test_the_known_gap_between_the_reading_and_the_start(agy, monkeypatch, tmp_path, claude, launched):
    """Decided and in the guide: the other quota fell below 15 % after the reading, so the step starts; at 0 % it never does."""
    world = agy
    author = author_with(world, CLAUDE)
    quotas = Quotas(world, monkeypatch, tmp_path, gemini=8, claude=claude)
    quotas.reading = two_quotas(8, 80)
    runs = len(quotas.models())
    _warning, status = accepted_review(world, author)
    assert where(status) == (DONE if launched else NO_QUOTA), status
    assert quotas.models()[runs:] == [GEMINI, *([CLAUDE] if launched else [])]


# --------------------------------------------------------------------------- no model: agy looks at both quotas

@pytest.mark.parametrize("claude, launched", [(80, True), (12, False)])
def test_a_step_with_no_model_needs_the_other_quota_out_of_warning(agy, monkeypatch, tmp_path, claude, launched):
    world = agy
    author = author_with(world, None)
    quotas = Quotas(world, monkeypatch, tmp_path, gemini=8, claude=claude)
    runs = len(quotas.models())
    _warning, status = accepted_review(world, author)
    assert where(status) == (DONE if launched else NO_QUOTA), status
    assert quotas.models()[runs:] == [GEMINI, *([None] if launched else [])]


@pytest.mark.parametrize("left, family, author_model, launched", [
    ({"gemini": 8, "claude": 80}, "gemini", GEMINI, True), ({"gemini": 80, "claude": 8}, "claude_gpt", CLAUDE, True),
    ({"gemini": 8, "claude": 3}, "claude_gpt", GEMINI, False)])
def test_a_warning_of_a_step_with_no_model_is_about_the_quota_that_refused_it(agy, monkeypatch, tmp_path, left, family,
                                                                              author_model, launched):
    world = agy
    author = author_with(world, author_model)
    quotas = Quotas(world, monkeypatch, tmp_path, **left)
    runs = len(quotas.models())
    _warning, status = accepted_review(world, author, reviewer=None)
    assert acceptance_of(world, author)["quota_family"] == family
    assert where(status) == (DONE if launched else NO_QUOTA), status
    assert quotas.models()[runs:] == [None, *([author_model] if launched else [])]


def test_a_second_warning_of_a_step_with_no_model_still_says_its_quota(agy, monkeypatch, tmp_path):
    """The same step refused again with the same work records no new limit: the quota comes from the hold of the task."""
    world, chain = agy, agy.services.review_chain
    author = author_with(world, GEMINI)
    quotas = Quotas(world, monkeypatch, tmp_path, gemini=8, claude=80)
    world.services.gui_settings.set_chain_quota_accept_scope("whole_chain")
    assert ask_chain(world, author, model=None).status_code == 409
    first = chain.status(author)["quota_warning"]
    world.services.executors.lift_pause(AGY, actor="user:operator", reason="test: the reset came")
    world.fake_agy.set(usage={"stdout": quotas.text})
    assert [item["outcome"] for item in world.services.executors.resume_due()["resumed"]] == ["quota_exhausted"]
    wait_chain()
    second = chain.status(author)["quota_warning"]
    assert second["task_id"] == first["task_id"] and second["attempt_seq"] > first["attempt_seq"]
    continue_chain(world, author)
    assert acceptance_of(world, author)["quota_family"] == "gemini"
    assert where(chain.status(author)) == DONE


# --------------------------------------------------------------------------- 4: a restart, and a chain from before

@pytest.mark.parametrize("claude, crosses", [(3, False), (80, True)])
def test_a_restart_and_an_acceptance_from_before_this_change(agy, monkeypatch, tmp_path, claude, crosses):
    """While the author's step starts, a service made again over the same store answers the same. Without the quota in the
    acceptance (saved by an earlier version) it covers no later step."""
    world, chain = agy, agy.services.review_chain
    author = author_with(world, CLAUDE)
    quotas = Quotas(world, monkeypatch, tmp_path, gemini=8, claude=claude, verdicts=["ready", "needs_changes"])
    seen: list = []
    wrapped = world.services.executors.run_task

    def run(task_id, *args, **kwargs):
        if kind_of(task_id) == "author" and not seen:
            again = ReviewChainServices(world.services)
            world.services.usage._agy_cache = None                    # nothing in memory outlives a restart
            seq = again.accepted_pause(author, task_id, AGY)
            seen.append((chain.accepted_pause(author, task_id, AGY), seq))
            state = again.status(author)["quota_acceptance"]
            old = {key: value for key, value in state.items() if key != "quota_family"}
            for acceptance in (old, {**state, "quota_family": None}, {**state, "quota_family": "something"}):
                chain._write(author, "review_chain.state", {"step": "applying", "quota_acceptance": acceptance})
                seen.append(again.accepted_pause(author, task_id, AGY))
            chain._write(author, "review_chain.state", {"step": "applying", "quota_acceptance": state})
        return wrapped(task_id, *args, **kwargs)

    monkeypatch.setattr(world.services.executors, "run_task", run)
    runs = len(quotas.models())
    world.services.gui_settings.set_chain_quota_accept_scope("whole_chain")
    assert ask_chain(world, author, model=GEMINI, rounds=1).status_code == 409
    seq = chain.status(author)["quota_warning"]["pause_seq"]
    continue_chain(world, author)
    expected = seq if crosses else None
    assert seen == [(expected, expected), None, None, None]
    assert where(chain.status(author)) == (DONE if crosses else NO_QUOTA)
    assert quotas.models()[runs:] == ([GEMINI, CLAUDE, GEMINI, CLAUDE] if crosses else [GEMINI])


def test_an_old_acceptance_of_the_same_model_covers_only_its_step(agy, monkeypatch, tmp_path):
    world, chain = agy, agy.services.review_chain
    author = author_with(world, GEMINI)
    quotas = Quotas(world, monkeypatch, tmp_path, gemini=8, claude=80)
    write = chain._write

    def old_write(author_id, kind, payload):
        if payload.get("quota_acceptance"):
            payload = {**payload, "quota_acceptance": {key: value for key, value in payload["quota_acceptance"].items()
                                                       if key != "quota_family"}}
        write(author_id, kind, payload)

    monkeypatch.setattr(chain, "_write", old_write)
    runs = len(quotas.models())
    _warning, status = accepted_review(world, author, reviewer=SIBLING[GEMINI])
    assert where(status) == NO_QUOTA and status["detail"], status
    assert quotas.models()[runs:] == [SIBLING[GEMINI]]


# --------------------------------------------------------------------------- the texts

def test_the_guides_say_which_quota_the_acceptance_covers():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    executors = " ".join((root / "docs" / "EXECUTORS.md").read_text(encoding="utf-8").split())
    gui = " ".join((root / "docs" / "GUI.md").read_text(encoding="utf-8").split())
    static = root / "multiagent" / "gui" / "static"
    assert "`quota_family`" in executors and "ORQ-T79" in executors and "ORQ-T79" in gui
    assert "between that reading and the start, the step starts anyway; at 0% it stops" in executors
    assert "between the reading and the start, the step starts anyway; at 0 % it stops" in gui
    for path, words in ((static / "i18n" / "en" / "customize.js", "Gemini, or Claude and GPT"),
                        (static / "i18n" / "es" / "customize.js", "Gemini, o Claude y GPT"),
                        (static / "js" / "help-text-shell.js", "Gemini, or Claude and GPT"),
                        (static / "i18n" / "es" / "shell.js", "Gemini, o Claude y GPT")):
        assert words in path.read_text(encoding="utf-8"), path.name
