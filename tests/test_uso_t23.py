# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""USO-T23: an attempt that resumes a session stores what it spent, not what the whole session spent.

Claude Code counts the cost of a resumed session from its first turn, and Codex every one of its figures. The pairs of
numbers are real (Claude Code 2.1.346 and Codex CLI 0.165.0); the programs are the fakes of ``test_executor_services``.
"""
from __future__ import annotations

import json

import pytest

from multiagent.executors.claude import ClaudeAdapter
from multiagent.executors.codex import CodexExecutorAdapter
from multiagent.services import executors as executor_module
from test_executor_services import (  # noqa: F401  (the fixtures are used by name)
    RESULT, THREAD, attempt_events, claude_out, never_a_real_cli, world,
)

CLAUDE_TURN = {"input_tokens": 2, "cache_creation_input_tokens": 6763, "cache_read_input_tokens": 49492,
               "output_tokens": 1162}
CODEX_FIRST = {"input_tokens": 18661, "cached_input_tokens": 12672, "output_tokens": 5}
CODEX_SECOND = {"input_tokens": 37340, "cached_input_tokens": 31330, "output_tokens": 10}


def claude_says(world, cost, **extra) -> None:
    world.fake.set("claude", stdout=claude_out(**{"usage": CLAUDE_TURN, "total_cost_usd": cost, **extra}))


def codex_says(world, usage, *, answer=True) -> None:
    lines = [{"type": "thread.started", "thread_id": THREAD}]
    if answer:
        lines.append({"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(RESULT)}})
    if usage is not None:
        lines.append({"type": "turn.completed", "usage": usage})
    world.fake.set("codex", stdout=[json.dumps(line) for line in lines])


def first_run(world, executor_id: str) -> dict:
    """The first attempt, in a task whose gate will ask for changes, so the same session can go on."""
    world.services.gates.set_task_gate("T1", ["review"], actor="user")
    return world.services.executors.run_task("T1", executor_id)


def go_on(world) -> dict:
    """Ask for changes and resume the session: one more attempt in it."""
    services = world.services
    if services.tasks.get_task("T1")["state"] == "submitted":
        services.gates.review("T1", actor="reviewer", approved=False, comment="not enough")
        services.gates.run_gate("T1", actor="user")
    out = services.executors.resume_task("T1")
    assert out["mode"] == "resume"
    return out


def costs(world) -> list:
    return [item["usage"]["cost_usd"] for item in attempt_events(world.services, "T1")]


# --------------------------------------------------------------------------- the two real pairs

def test_a_resumed_claude_attempt_stores_its_own_cost_and_keeps_the_one_of_the_session_apart(world):
    claude_says(world, 0.333807)
    first = first_run(world, "claude_cli")
    claude_says(world, 0.421057)

    again = go_on(world)

    assert again["session_id"] == first["session_id"]
    launched, resumed = attempt_events(world.services, "T1")
    assert launched["usage"]["cost_usd"] == 0.333807 and "session_usage" not in launched
    assert resumed["usage"]["cost_usd"] == 0.08725 and resumed["session_usage"] == {"cost_usd": 0.421057}
    assert {name: resumed["usage"][name] for name in CLAUDE_TURN} == CLAUDE_TURN      # these are of the turn already
    assert again["usage"] == resumed["usage"]                                         # what the caller is told, too
    assert world.services.executors.status("T1")["task"]["attempts"][1]["usage"] == resumed["usage"]


def test_a_resumed_codex_attempt_stores_its_own_tokens(world):
    codex_says(world, CODEX_FIRST)
    first_run(world, "codex_cli")
    codex_says(world, CODEX_SECOND)

    again = go_on(world)

    launched, resumed = attempt_events(world.services, "T1")
    assert launched["usage"] == {**CODEX_FIRST, "total_tokens": 18666}
    assert resumed["usage"] == again["usage"] == {"input_tokens": 18679, "cached_input_tokens": 18658,
                                                  "output_tokens": 5, "total_tokens": 18684}
    assert resumed["session_usage"] == {**CODEX_SECOND, "total_tokens": 37350}


def test_every_resume_subtracts_what_the_session_had_and_not_what_the_last_attempt_spent(world):
    claude_says(world, 0.30)
    first_run(world, "claude_cli")
    for cost in (0.40, 0.45):
        claude_says(world, cost)
        go_on(world)

    assert costs(world) == [0.30, 0.10, 0.05] and sum(costs(world)) == pytest.approx(0.45)


# --------------------------------------------------------------------------- what came before

def test_a_record_from_before_this_card_is_the_figure_of_the_session(world):
    claude_says(world, 0.30)
    first = first_run(world, "claude_cli")
    world.services.executors._append(                       # a resume as it was stored: the whole session as its own
        "executor.attempt_finished", actor="executor:claude_cli", task=world.services.tasks.get_task("T1"),
        ref=first["session_id"], payload={"executor_id": "claude_cli", "attempt": 2, "usage": {"cost_usd": 0.40}})
    claude_says(world, 0.45)

    assert go_on(world)["usage"]["cost_usd"] == 0.05


def test_a_turn_that_ended_without_figures_is_counted_in_the_next_one(world):
    codex_says(world, CODEX_FIRST)
    first_run(world, "codex_cli")
    codex_says(world, None, answer=False)
    lost = go_on(world)
    codex_says(world, CODEX_SECOND)

    again = go_on(world)

    assert lost["usage"] is None and attempt_events(world.services, "T1")[1]["usage"] is None
    assert again["usage"]["input_tokens"] == 37340 - 18661


def test_a_turn_that_reported_only_zeros_does_not_hide_what_the_session_had(world):
    claude_says(world, 0.30)
    first_run(world, "claude_cli")
    claude_says(world, 0.0, is_error=True, result="API Error")
    go_on(world)
    claude_says(world, 0.45)
    go_on(world)

    assert costs(world) == [0.30, 0.0, 0.15]


@pytest.mark.parametrize("change", ["session", "executor"])
def test_only_the_whole_session_id_and_the_same_app_count(world, change):
    claude_says(world, 0.30)
    session = first_run(world, "claude_cli")["session_id"]
    other = session[:-1] + ("0" if session[-1] != "0" else "1")
    world.services.executors._append(
        "executor.attempt_finished", actor="user", task=world.services.tasks.get_task("T1"),
        ref=other if change == "session" else session,
        payload={"executor_id": "claude_cli" if change == "session" else "codex_cli", "usage": {"cost_usd": 0.39}})
    claude_says(world, 0.40)

    assert go_on(world)["usage"]["cost_usd"] == 0.10


# --------------------------------------------------------------------------- an app that reports the turn alone

def test_figures_smaller_than_before_are_of_the_turn_alone(world):
    codex_says(world, CODEX_FIRST)
    first_run(world, "codex_cli")
    alone = {"input_tokens": 20000, "cached_input_tokens": 15000, "output_tokens": 3}      # one went down: none is a sum
    codex_says(world, alone)

    go_on(world)

    resumed = attempt_events(world.services, "T1")[1]
    assert resumed["usage"] == {**alone, "total_tokens": 20003} and "session_usage" not in resumed


@pytest.mark.parametrize("version, cost", [("2.1.276", 0.40), ("2.1.277", 0.10), ("2.2.0", 0.10), (None, 0.10)])
def test_an_older_claude_reports_each_run_alone(world, version, cost):
    world.services.connections._last["claude_cli"] = {"id": "claude_cli", "version": version}
    claude_says(world, 0.30)
    first_run(world, "claude_cli")
    claude_says(world, 0.40)

    assert go_on(world)["usage"]["cost_usd"] == cost


def test_a_new_session_subtracts_nothing(world):
    codex_says(world, CODEX_FIRST, answer=False)
    world.services.executors.run_task("T1", "codex_cli")
    codex_says(world, CODEX_SECOND)

    again = world.services.executors.run_task("T1", "codex_cli")             # launched again, not resumed

    assert again["mode"] == "launch" and again["usage"]["input_tokens"] == 37340


# --------------------------------------------------------------------------- the pieces

def test_each_adapter_names_the_figures_that_add_up_in_a_session():
    assert ClaudeAdapter().session_totals("2.1.346") == ("cost_usd",) and ClaudeAdapter().session_totals("2.1.200") == ()
    assert "input_tokens" in CodexExecutorAdapter().session_totals(None)


def test_a_record_that_is_too_large_loses_its_own_usage_before_the_one_of_the_session():
    big = {f"k{number}": "x" * 100 for number in range(18)}
    kept = executor_module._fit({"usage": {"cost_usd": 0.1, **big}, "session_usage": {"cost_usd": 0.4}, "notes": []})
    assert kept == {"session_usage": {"cost_usd": 0.4}}
