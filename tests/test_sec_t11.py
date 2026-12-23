# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""SEC-T11: an approved click on a run's card that nobody spent expires 120 s after the person's decision.

The browser approves the click of a held run and its second POST may never arrive (a closed tab, a lost network). That
approval can release the run only inside the window of the challenge, as the launch click does since SEC-T10. The clocks
are injected (``UserApprovalServices.clock`` and ``.monotonic``): nothing here sleeps. The runs and the tools are made up."""
from __future__ import annotations

from datetime import datetime, timedelta
import json

import pytest

from multiagent.gui.run_click import CLICK_WAITS
from multiagent.services.user_approvals import UserApprovalServices
from test_gui_run_approve_click import (FAKE, approve, asked, click, held, hold_another,  # noqa: F401  (a fixture)
                                        needs_node, node, open_session, refused, tool_body)

EXPIRED = "invalid_or_expired_code"           # the cause ``text.js`` shows as "The approval took too long. Approve again."


def _tool(env) -> dict:
    return tool_body(env)                     # the fixture already holds the run on its pending tool request


def _function(env) -> dict:
    env.store.update_run(env.run_id, status="waiting_human", waiting_reason="function_review", waiting_step="delete",
                         waiting_attempt=1)
    env.store.db.log_event(env.run_id, "function_review_requested", {"step_id": "delete", "attempt": 1})
    return {}


def _held_call(env, guard: str, wait: str, request: dict) -> dict:
    env.store.update_run(env.run_id, status="waiting_human", waiting_reason=wait, waiting_step="delete",
                         waiting_attempt=1)
    env.store.db.log_event(env.run_id, "call_paused", {
        "step_id": "delete", "attempt": 1, "guard": guard, "waiting_reason": wait, "model_id": "synthetic",
        "ordinal": 1, "message": "synthetic", "request": {"ordinal": 1, **request}})
    return {}


def _budget(env) -> dict:
    return _held_call(env, "budget", "budget_cut_approval", {"retry": 0, "breaches": [], "reasons": [], "estimate": {}})


def _egress(env) -> dict:
    return _held_call(env, "egress", "egress_review", {"text_sha256": "b" * 64, "findings": []})


# Each wait of the click: how the run is held, and the event that its approval writes.
WAITS = {"tool_approval": (_tool, "tool_approval_approved"), "function_review": (_function, "function_review_approved"),
         "budget_cut_approval": (_budget, "budget_cut_approved"), "egress_review": (_egress, "egress_approved")}
RECREATED = pytest.mark.parametrize("recreated", [False, True], ids=["same_service", "recreated_service"])


def ask_click(env, body) -> str:
    """The first POST of the card and the person's approval; the second POST is the test's."""
    details = asked(approve(env, body))
    click(env, details["approval_id"], details["sha256"])
    return details["approval_id"]


def spend(env, body, approval_id):
    return approve(env, {**body, "approval_id": approval_id})


def approval_log(env, approval_id) -> list[dict]:
    return [event for event in env.services.tasks.store.events(limit=500) if event["ref"] == approval_id]


def set_age(env, approval_id, seconds: float) -> None:
    """Both clocks say that ``seconds`` have passed since the decision."""
    approvals = env.services.user_approvals
    decided = next(datetime.fromisoformat(event["created_at"]) for event in approval_log(env, approval_id)
                   if event["type"] == "user_approval.decided")
    approvals.clock = lambda: decided + timedelta(seconds=seconds)
    known = approvals._decided_monotonic.get(approval_id)
    if known is not None:
        approvals.monotonic = lambda: known + seconds


def recreate(env, monkeypatch) -> None:
    """A new service over the same database, as after a restart: it knows only what the rows say."""
    monkeypatch.setattr(env.services, "user_approvals", UserApprovalServices(env.services))


def test_every_wait_of_the_click_is_covered_here():
    assert set(WAITS) == CLICK_WAITS


@RECREATED
@pytest.mark.parametrize("seconds", [120, 121, 86400])
@pytest.mark.parametrize("wait", WAITS)
def test_a_click_older_than_the_window_releases_nothing(held, monkeypatch, wait, seconds, recreated):  # noqa: F811
    body = WAITS[wait][0](held)
    open_session(held)
    approval_id = ask_click(held, body)
    if recreated:
        recreate(held, monkeypatch)
    set_age(held, approval_id, seconds)
    before = held.store.get_run(held.run_id)
    refused(spend(held, body, approval_id), EXPIRED)
    after = held.store.get_run(held.run_id)
    assert after == before                                            # the same row and the same events
    assert (after["status"], after["waiting_reason"]) == ("waiting_human", wait)


@RECREATED
@pytest.mark.parametrize("seconds", [0, 119, 119.999])
@pytest.mark.parametrize("wait", WAITS)
def test_a_click_inside_the_window_releases_that_hold_once(held, monkeypatch, wait, seconds, recreated):  # noqa: F811
    hold, approved_event = WAITS[wait]
    body = hold(held)
    open_session(held)
    approval_id = ask_click(held, body)
    if recreated:
        recreate(held, monkeypatch)
    set_age(held, approval_id, seconds)
    done = spend(held, body, approval_id)
    assert done.status_code == 200, done.text
    run = held.store.get_run(held.run_id)
    assert run["status"] == "queued"
    assert [event["event_type"] for event in run["events"]].count(approved_event) == 1
    spent = [event["payload"] for event in approval_log(held, approval_id) if event["type"] == "user_approval.consumed"]
    assert spent == [{}]                                              # spent, not closed as expired
    spend(held, body, approval_id)                                    # a double click approves nothing more
    events = [event["event_type"] for event in held.store.get_run(held.run_id)["events"]]
    assert events.count(approved_event) == 1


@RECREATED
@pytest.mark.parametrize("wait", WAITS)
def test_an_expired_click_is_never_valid_again(held, monkeypatch, wait, recreated):  # noqa: F811
    body = WAITS[wait][0](held)
    open_session(held)
    approval_id = ask_click(held, body)
    set_age(held, approval_id, 121)
    refused(spend(held, body, approval_id), EXPIRED)
    if recreated:
        recreate(held, monkeypatch)
    set_age(held, approval_id, 10)                                    # the clock goes back into the window
    refused(spend(held, body, approval_id), "approval_not_valid")
    approvals = held.services.user_approvals
    item = approvals.peek(approval_id)
    assert item["state"] == "consumed"
    assert not approvals.consume(approval_id, sha256=item["sha256"], destination=item["destination"])
    closed = [event["payload"] for event in approval_log(held, approval_id) if event["type"] == "user_approval.consumed"]
    assert closed == [{"expired": True}]
    assert held.store.get_run(held.run_id)["status"] == "waiting_human"


@pytest.mark.parametrize("wait", WAITS)
def test_the_next_click_after_an_expired_one_asks_again_and_works(held, wait):  # noqa: F811
    body = WAITS[wait][0](held)
    open_session(held)
    late = ask_click(held, body)
    set_age(held, late, 121)
    refused(spend(held, body, late), EXPIRED)
    again = ask_click(held, body)
    assert again != late
    set_age(held, again, 1)
    done = spend(held, body, again)
    assert done.status_code == 200, done.text
    assert held.store.get_run(held.run_id)["status"] == "queued"


def test_a_late_click_for_another_hold_is_not_valid_and_not_spent(held):  # noqa: F811
    """What the click names is checked before its age, as before: a foreign approval is refused and stays as it was."""
    open_session(held)
    approval_id = ask_click(held, tool_body(held))
    second = hold_another(held)
    set_age(held, approval_id, 121)
    refused(spend(held, tool_body(held, second), approval_id), "approval_not_valid")
    assert held.services.user_approvals.peek(approval_id)["state"] == "approved"
    assert held.store.get_run(held.run_id)["status"] == "waiting_human"


@needs_node
def test_the_card_says_that_the_approval_took_too_long_and_does_not_click_on_its_own():
    result = node(FAKE + f"""
      const late = fail(409, "invalid_state", {{reason: "user_click_required", cause: {json.dumps(EXPIRED)}, run_id: "r1"}});
      const post = makePost({{"/approve": [ASK, late], "/challenge": {{code: "c1", expires_in: 120, sha256: "h1"}},
                             "/decision": {{state: "approved"}}}});
      let error = null;
      try {{ await click.approveWithClick("/gui/api/runs/r1/approve", "tok", {{}}, post); }} catch (e) {{ error = e; }}
      ui.setLanguage("en");
      console.log(JSON.stringify({{text: text.errorText(error), paths: calls.map((c) => c.path)}}));
    """)
    assert result["text"] == "The approval took too long. Approve again."
    assert result["paths"] == ["/gui/api/runs/r1/approve", "/gui/api/approvals/ap1/challenge",
                               "/gui/api/approvals/ap1/decision", "/gui/api/runs/r1/approve"]
