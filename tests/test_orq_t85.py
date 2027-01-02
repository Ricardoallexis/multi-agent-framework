# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""ORQ-T85: the public API and the command line can say which wait a decision is for, as the page does (ORQ-T83), and the
rejection of a tool call names the call, so that it never falls on the next one."""
from __future__ import annotations

from contextlib import nullcontext
import json

import pytest

from multiagent import cli

from test_gui5_t81 import needs_node, review_scene
from test_gui_run_approve_click import held, hold_another  # noqa: F401 - ``held`` is a fixture
from test_gui_runs import CONTENT, env, guided_run, post, process  # noqa: F401 - ``env`` is a fixture

DECISIONS = {"approve": {}, "changes": {"feedback": "Shorter"}, "regenerate": {}, "reject": {"feedback": "Not this one"}}


def written(env, run_id):
    """The person's answer is saved and the run waits for its review: the wait that a client reads then."""
    view = post(env, f"/runs/{run_id}/human-submit", {"raw_response": json.dumps(CONTENT)}).json()
    assert view["waiting"]["reason"] == "review"
    return {"waiting_reason": "review", "step_id": view["waiting"]["step_id"], "attempt": view["waiting"]["attempt"]}


def redone(env):
    """A run under review whose text was written again: the wait of before and the one of now."""
    run_id = guided_run(env)
    shown = written(env, run_id)
    assert post(env, f"/runs/{run_id}/changes", {"feedback": "Another ending"}).status_code == 200
    process(env)
    return run_id, shown, written(env, run_id)


def public(env, run_id, decision, body=None):
    return env.client.post(f"/api/v1/runs/{run_id}/{decision}", **({} if body is None else {"json": body}))


def refusal(response):
    assert response.status_code == 409, response.text
    return response.json()["detail"]


# --- fault 3: the API and the command line name the wait -----------------------------------------------------------------------

@pytest.mark.parametrize("decision", DECISIONS)
def test_the_api_decides_only_on_the_wait_it_was_told(env, decision):
    run_id, shown, now = redone(env)
    before, body = env.services.runs.get(run_id), DECISIONS[decision]
    for old in (shown, {"attempt": shown["attempt"]}, {**now, "waiting_reason": "execute_step"}, {**now, "step_id": "another"}):
        refused = refusal(public(env, run_id, decision, {**body, **old}))
        assert refused == refusal(post(env, f"/runs/{run_id}/{decision}", {**body, **old}))     # as the page is told
        assert refused["code"] == "invalid_state"
    assert env.services.runs.get(run_id) == before
    taken = public(env, run_id, decision, {**body, **now})
    assert taken.status_code == 200, taken.text
    assert env.services.runs.get(run_id) != before


@pytest.mark.parametrize("decision", DECISIONS)
def test_a_client_that_names_no_wait_decides_on_the_one_of_now(env, decision):
    run_id, _, _ = redone(env)
    before = env.services.runs.get(run_id)
    taken = public(env, run_id, decision, DECISIONS[decision] or None)       # approve and regenerate: no body at all
    assert taken.status_code == 200, taken.text
    assert env.services.runs.get(run_id) != before


@pytest.mark.parametrize("decision", DECISIONS)
def test_a_name_that_the_api_does_not_know_is_told_and_decides_nothing(env, decision):
    """Ignored, the client would take for checked a wait that nobody compared."""
    run_id, _, now = redone(env)
    before = env.services.runs.get(run_id)
    assert public(env, run_id, decision, {**DECISIONS[decision], "step": now["step_id"]}).status_code == 422
    assert env.services.runs.get(run_id) == before


@pytest.mark.parametrize("wait", ["tool_approval", "budget_cut_approval", "egress_review", "function_review"])
def test_naming_the_wait_gives_the_api_no_approval_that_needs_a_person(held, wait):
    held.store.update_run(held.run_id, waiting_reason=wait)
    run = held.store.get_run(held.run_id)
    named = {"waiting_reason": wait, "step_id": run["waiting_step"], "attempt": run["waiting_attempt"]}
    refused = refusal(public(held, held.run_id, "approve", named))
    assert refused["details"]["reason"] == "person_required"
    assert held.store.get_run(held.run_id) == run


COMMANDS = {"approve": ["approve", "run-1"], "changes": ["changes", "run-1", "Shorter"], "regenerate": ["regenerate", "run-1"],
            "reject": ["reject", "run-1", "--feedback", "Not this one"]}


@pytest.mark.parametrize("decision", COMMANDS)
def test_the_commands_name_the_wait_only_when_they_are_told_to(monkeypatch, decision):
    """A server that was not updated yet refuses a request with words it does not know."""
    sent = []
    monkeypatch.setattr(cli, "_api_json", lambda method, path, **kwargs: sent.append((method, path, kwargs)) or {})
    for named in ([], ["--step", "draft"], ["--attempt", "2"], ["--waiting-reason", "review", "--step", "draft", "--attempt", "2"]):
        cli.main([*COMMANDS[decision], *named])
    assert {(method, path) for method, path, _ in sent} == {("POST", f"/api/v1/runs/run-1/{decision}")}
    plain = {"changes": {"feedback": "Shorter", "comments": []}, "reject": {"feedback": "Not this one"}}.get(decision)
    assert sent[0][2] == {"json_body": plain}                 # approve and regenerate: no body at all
    assert [kwargs["json_body"] for _, _, kwargs in sent[1:]] == [
        {**(plain or {}), **names} for names in ({"step_id": "draft"}, {"attempt": 2},
                                                 {"waiting_reason": "review", "step_id": "draft", "attempt": 2})]


@pytest.mark.parametrize("decision", COMMANDS)
def test_a_command_about_a_text_that_was_redone_fails_and_changes_nothing(env, monkeypatch, capsys, decision):
    run_id, shown, now = redone(env)
    monkeypatch.setattr(cli, "api_client", lambda: nullcontext(env.client))
    command = [run_id if word == "run-1" else word for word in COMMANDS[decision]]
    before = env.services.runs.get(run_id)
    with pytest.raises(SystemExit) as failed:
        cli.main([*command, "--step", shown["step_id"], "--attempt", str(shown["attempt"])])
    assert failed.value.code == 1 and "no longer waits" in capsys.readouterr().err
    assert env.services.runs.get(run_id) == before
    cli.main([*command, "--step", now["step_id"], "--attempt", str(now["attempt"])])
    assert env.services.runs.get(run_id) != before


# --- fault 9: the rejection of a tool call names the call ----------------------------------------------------------------------

def went_on(held):
    """Another window approved the call on the screen; the run goes on and waits on the next call of the same step and attempt."""
    shown = held.permission.permission_request_id
    held.services.runs.approve(held.run_id, person=True, permission_request_id=shown)
    return shown, hold_another(held).permission_request_id


def page(held, decision, body):
    return held.client.post(f"/gui/api/runs/{held.run_id}/{decision}", json=body, headers=held.headers)


def api(held, decision, body):
    return public(held, held.run_id, decision, body)


@pytest.mark.parametrize("door", [page, api])
def test_rejecting_a_call_that_was_already_answered_never_rejects_the_next_one(held, door):
    shown, pending = went_on(held)
    before = held.store.get_run(held.run_id)
    named = {"waiting_reason": "tool_approval", "step_id": before["waiting_step"], "attempt": before["waiting_attempt"]}
    refused = refusal(door(held, "reject", {"feedback": "Not this one", "permission_request_id": shown, **named}))
    approval = refusal(page(held, "approve", {"permission_request_id": shown, **named}))     # the same as for an old approval
    assert (refused["code"], refused["details"]) == (approval["code"], approval["details"])
    assert refused["details"] == {"reason": "permission_request_mismatch", "run_id": held.run_id}
    assert held.store.get_run(held.run_id) == before
    taken = door(held, "reject", {"feedback": "Not this one", "permission_request_id": pending, **named})
    assert taken.status_code == 200, taken.text
    assert held.store.get_run(held.run_id)["status"] == "failed"


@pytest.mark.parametrize("door", [page, api])
def test_a_call_answered_while_the_rejection_was_on_its_way_does_not_pass_it_to_the_next_one(held, monkeypatch, door):
    """The run goes on after the service read it and before the rejection is saved."""
    settle, now = held.store.finish_tool_approval, []

    def late(run, **kwargs):
        monkeypatch.setattr(held.store, "finish_tool_approval", settle)
        went_on(held)
        now.append(held.store.get_run(held.run_id))
        return settle(run, **kwargs)

    monkeypatch.setattr(held.store, "finish_tool_approval", late)
    shown = held.permission.permission_request_id
    refused = refusal(door(held, "reject", {"feedback": "Not this one", "permission_request_id": shown}))
    assert refused["details"] == {"reason": "permission_request_mismatch", "run_id": held.run_id}
    assert [held.store.get_run(held.run_id)] == now and now[0]["status"] == "waiting_human"


@pytest.mark.parametrize("door", [page, api])
@pytest.mark.parametrize("unnamed", [{}, {"permission_request_id": None}])
def test_a_rejection_that_names_no_call_rejects_the_one_that_waits(held, door, unnamed):
    went_on(held)
    assert door(held, "reject", {"feedback": "", **unnamed}).status_code == 200
    assert held.store.get_run(held.run_id)["status"] == "failed"


@pytest.mark.parametrize("door", [page, api])
@pytest.mark.parametrize("wait", ["review", "budget_cut_approval", "user_message", "function_review"])
def test_a_rejection_that_names_a_call_never_falls_on_a_wait_of_another_kind(held, door, wait):
    held.store.update_run(held.run_id, waiting_reason=wait)
    before = held.store.get_run(held.run_id)
    call = {"permission_request_id": held.permission.permission_request_id}
    whole = {**call, "waiting_reason": "tool_approval", "step_id": "an earlier one", "attempt": 1}   # all that the client read
    for body in (call, whole):
        refused = refusal(door(held, "reject", body))
        assert refused["details"] == {"reason": "permission_request_mismatch", "run_id": held.run_id}
    assert held.store.get_run(held.run_id) == before


def test_the_command_rejects_only_the_call_it_names(held, monkeypatch, capsys):
    monkeypatch.setattr(cli, "api_client", lambda: nullcontext(held.client))
    shown, pending = went_on(held)
    before = held.store.get_run(held.run_id)
    with pytest.raises(SystemExit) as failed:
        cli.main(["reject", held.run_id, "--permission-request", shown])
    assert failed.value.code == 1 and "permission_request_mismatch" in capsys.readouterr().err
    assert held.store.get_run(held.run_id) == before
    cli.main(["reject", held.run_id, "--permission-request", pending])
    assert held.store.get_run(held.run_id)["status"] == "failed"


@needs_node
def test_the_page_names_the_call_it_rejects_and_no_call_when_it_rejects_a_text():
    out = review_scene(r"""
      const { root, show } = start();
      for (const view of [toolCall("call-1"), review("draft", 2)]) {
        await show(view);
        for (const name of ["Reject", "Reject run"]) await press(root, name);
      }
      console.log(JSON.stringify(sent));
      render(null, root);
    """)
    assert out == [
        ["reject", {"feedback": "", "permission_request_id": "call-1", "waiting_reason": "tool_approval", "step_id": "write", "attempt": 1}],
        ["reject", {"feedback": "", "waiting_reason": "review", "step_id": "draft", "attempt": 2}]]
