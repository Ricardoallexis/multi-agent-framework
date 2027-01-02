# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""SEC-T06: a run's tool call, its review before a function step and an egress review are approved only with the
person's click, the same one-use approval as «Aprobaciones» (hidden kind ``run_person_approve``); the GUI token alone
approves none of them.

Everything is synthetic: a test client, a seeded startup code for the approvals session, made-up runs and the Mock tools.
The browser module runs in Node (skipped without it) with a fake ``post`` that notes the routes; nothing here presses a
real button or opens a real browser. The budget cut has its own click tests in ``test_budget_cutoff.py``."""
from __future__ import annotations

import contextlib
import json
import re
import shutil
import subprocess
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from multiagent import cli
from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.gui import STATIC_DIR
from multiagent.gui.token import ensure_token
from multiagent.services import ApplicationServices, ServiceError
from multiagent.services import user_approvals as approvals_module
from multiagent.services.errors import INVALID_STATE
from test_gui_runs import CONTENT, env, guided_run, post  # noqa: F401  (``env`` is a fixture)
from test_tool_approvals import _other_call, setup

START_CODE = "synthetic-start-code"
JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


@pytest.fixture
def held(tmp_path):
    """The whole app over a real store: a run held on one pending tool request, and a seeded approvals startup code."""
    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False, mock_mode=True,
                        gemini_api_key="", openai_api_key="", openai_enabled=False,
                        gui_token_file=tmp_path / "gui-token")
    services = ApplicationServices.create(settings, dry_run=True)
    token = ensure_token(settings.gui_token_file)
    store, _, invoker, request, _ = setup(tmp_path / "unused", services=services)
    denied = invoker.invoke(request, grants={"tool:mock.delete"})
    store.hold_tool_approval(denied.permission_request)
    app = create_app(services=services)
    app.state.approval_sessions.bootstrap_code = START_CODE
    with TestClient(app, base_url="http://localhost") as client:
        yield SimpleNamespace(client=client, services=services, store=store, invoker=invoker, request=request,
                              permission=denied.permission_request, run_id=request.context.run_id, tmp_path=tmp_path,
                              headers={"Authorization": f"Bearer {token}"})
    services.runs.close()


def approve(env, body=None, run_id=None):
    return env.client.post(f"/gui/api/runs/{run_id or env.run_id}/approve", json=body if body is not None else {},
                           headers=env.headers)


def asked(response) -> dict:
    """The answer that asks for the click: 409 ``user_click_required`` with ``cause`` ``run_card_click``."""
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "invalid_state", detail
    details = detail["details"]
    assert details["reason"] == "user_click_required" and details["cause"] == "run_card_click", details
    return details


def refused(response, cause="approval_not_valid") -> None:
    assert response.status_code == 409, response.text
    details = response.json()["detail"]["details"]
    assert details["reason"] == "user_click_required" and details["cause"] == cause, details


def open_session(env) -> None:
    answer = env.client.post("/gui/api/approvals/session", json={"code": START_CODE}, headers=env.headers)
    assert answer.status_code == 200, answer.text


def click(env, approval_id: str, sha256: str) -> dict:
    """The person's click on the card: a challenge for that approval, then the decision with its code."""
    challenge = env.client.post(f"/gui/api/approvals/{approval_id}/challenge", json={}, headers=env.headers)
    assert challenge.status_code == 200, challenge.text
    assert challenge.json()["sha256"] == sha256
    decided = env.client.post(f"/gui/api/approvals/{approval_id}/decision", headers=env.headers,
                              json={"code": challenge.json()["code"], "decision": "approve"})
    assert decided.status_code == 200, decided.text
    return decided.json()


def tool_body(env, permission=None) -> dict:
    return {"permission_request_id": (permission or env.permission).permission_request_id}


def run_events(env, run_id=None) -> list[str]:
    return [event["event_type"] for event in env.store.get_run(run_id or env.run_id)["events"]]


def approval_events(env, approval_id: str) -> list[tuple[str, str]]:
    return [(event["type"], event["actor"]) for event in env.services.tasks.store.events(limit=500)
            if event["ref"] == approval_id]


def requested(env) -> list[dict]:
    return [event for event in env.services.tasks.store.events(limit=500) if event["type"] == "user_approval.requested"]


def hold_another(env, text="next"):
    """The run goes on and holds a second request of the same step: another ``permission_request_id``."""
    env.store.update_run(env.run_id, status="running")
    second = env.invoker.invoke(_other_call(env.request, text), grants={"tool:mock.delete"}).permission_request
    env.store.hold_tool_approval(second)
    return second


# --- the token alone ----------------------------------------------------------------------------------------------------

def test_the_token_alone_asks_for_the_click_and_approves_nothing(held):
    first = asked(approve(held, tool_body(held)))
    assert first["approval_id"] and re.fullmatch(r"[0-9a-f]{64}", first["sha256"])
    assert first["run_id"] == held.run_id and first["where"]
    again = asked(approve(held, tool_body(held)))
    assert (again["approval_id"], again["sha256"]) == (first["approval_id"], first["sha256"])   # the pending one again
    run = held.store.get_run(held.run_id)
    assert run["status"] == "waiting_human" and run["waiting_reason"] == "tool_approval"
    assert "tool_approval_approved" not in run_events(held)
    # the approval given back before anyone clicked it approves nothing either
    refused(approve(held, {**tool_body(held), "approval_id": first["approval_id"]}))
    assert held.services.user_approvals.peek(first["approval_id"])["state"] == "pending"
    assert held.store.get_run(held.run_id)["status"] == "waiting_human"
    assert "tool_approval_approved" not in run_events(held)


@pytest.mark.parametrize("named", [{"step_id": "another"}, {"attempt": 7}, {"waiting_reason": "review"}])
def test_no_click_is_asked_for_a_wait_that_is_no_longer_there(held, named):
    """ORQ-T83: a window that was left open names the wait it was showing; nobody is asked to approve the one of now."""
    shown = {"waiting_reason": "tool_approval", "step_id": held.request.context.step_id, "attempt": held.request.context.attempt}
    answer = approve(held, {**tool_body(held), **shown, **named})
    assert (answer.status_code, answer.json()["detail"]["code"]) == (409, "invalid_state"), answer.text
    assert "approval_id" not in json.dumps(answer.json())
    assert asked(approve(held, {**tool_body(held), **shown}))["approval_id"]


def test_a_wrong_permission_request_is_a_mismatch_and_makes_no_approval(held):
    for wrong in ({}, {"permission_request_id": "tpr_stale"}, {"permission_request_id": "tpr_stale", "approval_id": "x"}):
        answer = approve(held, wrong)
        assert answer.status_code == 409 and answer.json()["detail"]["details"]["reason"] == "permission_request_mismatch"
    assert requested(held) == []
    assert held.store.get_run(held.run_id)["status"] == "waiting_human"


def test_without_the_browser_session_the_click_cannot_be_given(held):
    details = asked(approve(held, tool_body(held)))
    base = f"/gui/api/approvals/{details['approval_id']}"
    for path, body in ((base + "/challenge", {}), (base + "/decision", {"code": "x", "decision": "approve"})):
        answer = held.client.post(path, json=body, headers=held.headers)
        assert answer.status_code == 409, answer.text
        got = answer.json()["detail"]["details"]
        assert got["reason"] == "user_click_required" and got["cause"] == "missing_or_invalid_session"
    assert held.services.user_approvals.peek(details["approval_id"])["state"] == "pending"
    assert held.store.get_run(held.run_id)["status"] == "waiting_human"


# --- the click ----------------------------------------------------------------------------------------------------------

def test_the_whole_click_approves_that_call_once(held):
    open_session(held)
    details = asked(approve(held, tool_body(held)))
    decided = click(held, details["approval_id"], details["sha256"])
    assert decided["state"] == "approved" and decided["kind"] == "run_person_approve"
    done = approve(held, {**tool_body(held), "approval_id": details["approval_id"]})
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "queued" and done.json()["tool_approval"] is None
    (event,) = [e for e in held.store.get_run(held.run_id)["events"] if e["event_type"] == "tool_approval_approved"]
    assert event["payload"]["channel"] == "gui"
    approval = held.services.user_approvals.peek(details["approval_id"])
    assert approval["state"] == "consumed"
    assert approval["destination"] == {"run_id": held.run_id, "wait": "tool_approval",
                                       "permission_request_id": held.permission.permission_request_id}
    assert approval["location"] == {"source": "run", "run_id": held.run_id, "step_id": "delete"}
    assert approval_events(held, details["approval_id"]) == [
        ("user_approval.requested", "system:approval"), ("user_approval.decided", "user:gui"),
        ("user_approval.consumed", "system:approval")]
    held.store.update_run(held.run_id, status="running")
    assert held.store.take_tool_approval(held.permission) is not None


def test_a_spent_approval_never_approves_the_next_request(held):
    open_session(held)
    details = asked(approve(held, tool_body(held)))
    click(held, details["approval_id"], details["sha256"])
    assert approve(held, {**tool_body(held), "approval_id": details["approval_id"]}).status_code == 200
    second = hold_another(held)
    refused(approve(held, {**tool_body(held, second), "approval_id": details["approval_id"]}))
    assert held.store.get_run(held.run_id)["status"] == "waiting_human"
    assert run_events(held).count("tool_approval_approved") == 1


def test_an_approval_for_one_request_does_not_approve_a_newer_one(held):
    open_session(held)
    details = asked(approve(held, tool_body(held)))
    click(held, details["approval_id"], details["sha256"])
    second = hold_another(held)          # a new request after the click: the approval named the old one
    old = approve(held, {**tool_body(held), "approval_id": details["approval_id"]})
    assert old.status_code == 409 and old.json()["detail"]["details"]["reason"] == "permission_request_mismatch"
    refused(approve(held, {**tool_body(held, second), "approval_id": details["approval_id"]}))
    assert held.services.user_approvals.peek(details["approval_id"])["state"] == "approved"     # not spent by a refusal
    assert held.store.get_run(held.run_id)["status"] == "waiting_human"
    assert "tool_approval_approved" not in run_events(held)


def test_an_approval_of_another_run_does_not_approve_this_one(held):
    open_session(held)
    other_store, _, other_invoker, other_request, _ = setup(held.tmp_path / "other", services=held.services)
    other = other_invoker.invoke(other_request, grants={"tool:mock.delete"}).permission_request
    other_store.hold_tool_approval(other)
    other_id = other_request.context.run_id
    details = asked(approve(held, tool_body(held)))
    click(held, details["approval_id"], details["sha256"])
    refused(approve(held, {"permission_request_id": other.permission_request_id, "approval_id": details["approval_id"]},
                    run_id=other_id))
    assert other_store.get_run(other_id)["status"] == "waiting_human"
    assert "tool_approval_approved" not in run_events(held, other_id)
    # the click still approves the call it was given for
    assert approve(held, {**tool_body(held), "approval_id": details["approval_id"]}).status_code == 200


def test_an_approved_approval_of_another_kind_with_the_same_fingerprint_is_refused(held):
    details = asked(approve(held, tool_body(held)))
    pending = held.services.user_approvals.peek(details["approval_id"])
    foreign = held.services.user_approvals.request(kind="osv_query", destination=pending["destination"],
                                                   location={"source": "synthetic"}, sha256=details["sha256"])
    held.services.user_approvals.decide(foreign["id"], "approve")
    refused(approve(held, {**tool_body(held), "approval_id": foreign["id"]}))
    assert held.services.user_approvals.peek(foreign["id"])["state"] == "approved"
    assert held.store.get_run(held.run_id)["status"] == "waiting_human"
    assert "tool_approval_approved" not in run_events(held)


def test_the_run_card_approval_is_hidden_from_approvals_and_pending(held):
    assert "run_person_approve" in approvals_module.KINDS and "run_person_approve" in approvals_module.HIDDEN_KINDS
    details = asked(approve(held, tool_body(held)))
    assert details["approval_id"] not in [item["id"] for item in held.services.user_approvals.pending()]
    listed = held.client.get("/gui/api/approvals", headers=held.headers).json()["items"]
    assert details["approval_id"] not in [item["id"] for item in listed]
    assert held.services.user_approvals.status(details["approval_id"])["state"] == "pending"   # still decidable by id


def test_a_failure_after_the_click_is_spent_keeps_the_run_waiting_and_asks_again(held, monkeypatch):
    open_session(held)
    details = asked(approve(held, tool_body(held)))
    click(held, details["approval_id"], details["sha256"])
    real = held.services.runs.approve
    failures = []

    def fails_once(*args, **kwargs):
        if not failures:
            failures.append(kwargs)
            raise ServiceError(INVALID_STATE, "Synthetic failure", status=409, details={"reason": "synthetic"})
        return real(*args, **kwargs)

    monkeypatch.setattr(held.services.runs, "approve", fails_once)
    failed = approve(held, {**tool_body(held), "approval_id": details["approval_id"]})
    assert failed.status_code == 409 and failed.json()["detail"]["details"]["reason"] == "synthetic"
    assert failures[0]["person"] is True                           # only the spent click releases a person's approval
    assert held.store.get_run(held.run_id)["status"] == "waiting_human"
    assert held.services.user_approvals.peek(details["approval_id"])["state"] == "consumed"
    fresh = asked(approve(held, tool_body(held)))
    assert fresh["approval_id"] != details["approval_id"]          # the person clicks again
    refused(approve(held, {**tool_body(held), "approval_id": details["approval_id"]}))
    assert "tool_approval_approved" not in run_events(held)


# --- the other waits ----------------------------------------------------------------------------------------------------

def test_the_review_before_a_function_step_needs_the_click_too(held):
    held.store.update_run(held.run_id, status="waiting_human", waiting_reason="function_review",
                          waiting_step="delete", waiting_attempt=1)
    open_session(held)
    details = asked(approve(held))
    approval = held.services.user_approvals.peek(details["approval_id"])
    assert approval["destination"] == {"run_id": held.run_id, "wait": "function_review", "permission_request_id": ""}
    assert held.store.get_run(held.run_id)["waiting_reason"] == "function_review"
    assert "function_review_approved" not in run_events(held)
    click(held, details["approval_id"], details["sha256"])
    done = approve(held, {"approval_id": details["approval_id"]})
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "queued"
    (event,) = [e for e in held.store.get_run(held.run_id)["events"] if e["event_type"] == "function_review_approved"]
    assert event["payload"]["channel"] == "gui"
    assert held.services.user_approvals.peek(details["approval_id"])["state"] == "consumed"


def test_a_tool_click_does_not_approve_a_function_review(held):
    open_session(held)
    details = asked(approve(held, tool_body(held)))
    click(held, details["approval_id"], details["sha256"])
    held.store.update_run(held.run_id, status="waiting_human", waiting_reason="function_review",
                          waiting_step="delete", waiting_attempt=1)
    refused(approve(held, {"approval_id": details["approval_id"]}))
    assert "function_review_approved" not in run_events(held)


def hold_function_review(env) -> None:
    """The step is held (again) for the review before its function: a new ``function_review_requested`` event."""
    env.store.update_run(env.run_id, status="waiting_human", waiting_reason="function_review", waiting_step="delete",
                         waiting_attempt=1)
    env.store.db.log_event(env.run_id, "function_review_requested", {"step_id": "delete", "attempt": 1})


def test_a_later_hold_of_the_same_function_review_needs_its_own_click(held):
    hold_function_review(held)
    open_session(held)
    first = asked(approve(held))
    click(held, first["approval_id"], first["sha256"])
    hold_function_review(held)                       # the same step and attempt is held again before the spend
    refused(approve(held, {"approval_id": first["approval_id"]}))
    assert held.services.user_approvals.peek(first["approval_id"])["state"] == "approved"   # not spent by a refusal
    again = asked(approve(held))
    assert again["approval_id"] != first["approval_id"] and again["sha256"] != first["sha256"]
    assert "function_review_approved" not in run_events(held)


def test_a_hold_that_moves_before_the_spend_keeps_the_approval_and_releases_nothing(held, monkeypatch):
    """The run is read again under the lock before the click is spent: a newer hold is refused, nothing is consumed."""
    hold_function_review(held)
    open_session(held)
    details = asked(approve(held))
    click(held, details["approval_id"], details["sha256"])
    real_get = held.services.runs.get
    reads = []

    def moving(run_id):
        run = real_get(run_id)
        if not reads:                                # right after the first read the step is held again
            held.store.db.log_event(run_id, "function_review_requested", {"step_id": "delete", "attempt": 1})
        reads.append(run_id)
        return run

    monkeypatch.setattr(held.services.runs, "get", moving)
    refused(approve(held, {"approval_id": details["approval_id"]}))
    assert held.services.user_approvals.peek(details["approval_id"])["state"] == "approved"
    assert held.store.get_run(held.run_id)["status"] == "waiting_human"
    assert "function_review_approved" not in run_events(held)


def test_an_egress_review_needs_the_click_and_the_command_line_refuses_it(held, monkeypatch, capsys):
    import multiagent.gui.token as token_module

    def refuse(*args, **kwargs):
        raise AssertionError("the command line read the GUI token")

    held.store.update_run(held.run_id, status="waiting_human", waiting_reason="egress_review", waiting_step="delete",
                          waiting_attempt=1)
    held.store.db.log_event(held.run_id, "call_paused", {
        "step_id": "delete", "attempt": 1, "guard": "egress", "waiting_reason": "egress_review",
        "model_id": "synthetic", "ordinal": 1, "message": "synthetic",
        "request": {"ordinal": 1, "text_sha256": "b" * 64, "findings": []}})
    details = asked(approve(held))
    assert held.store.get_run(held.run_id)["waiting_reason"] == "egress_review"
    monkeypatch.setattr(cli, "api_client", lambda: contextlib.nullcontext(held.client))
    monkeypatch.setattr(cli, "get_settings", lambda: held.services.settings)
    monkeypatch.setattr(token_module, "read_token", refuse)
    with pytest.raises(SystemExit) as failed:
        cli.main(["approve", held.run_id])
    assert failed.value.code == 1
    assert capsys.readouterr().err.startswith("ERROR: user_click_required: ")
    assert "egress_approved" not in run_events(held)
    open_session(held)
    click(held, details["approval_id"], details["sha256"])
    done = approve(held, {"approval_id": details["approval_id"]})
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "queued"
    (event,) = [e for e in held.store.get_run(held.run_id)["events"] if e["event_type"] == "egress_approved"]
    assert event["payload"]["channel"] == "gui"
    approval = held.services.user_approvals.peek(details["approval_id"])
    assert approval["state"] == "consumed"
    assert approval["destination"] == {"run_id": held.run_id, "wait": "egress_review", "permission_request_id": ""}


def test_a_secret_review_still_answers_with_approvals_and_makes_no_run_card_approval(held):
    held.store.update_run(held.run_id, status="waiting_human", waiting_reason="secret_review",
                          waiting_step="delete", waiting_attempt=1)
    answer = approve(held)
    assert answer.status_code == 409, answer.text
    details = answer.json()["detail"]["details"]
    assert details["reason"] == "user_click_required" and "Aprobaciones" in details["where"]
    assert details.get("cause") != "run_card_click"
    assert [event for event in requested(held) if event["payload"]["kind"] == "run_person_approve"] == []


def test_a_review_is_still_approved_with_the_token_alone(env):
    run_id = guided_run(env)
    assert post(env, f"/runs/{run_id}/human-submit", {"raw_response": json.dumps(CONTENT)}).status_code == 200
    answer = post(env, f"/runs/{run_id}/approve")
    assert answer.status_code == 200, answer.text
    assert [e for e in env.services.runs.get(run_id)["events"] if e["event_type"] == "human_approved"]


# The waits the token alone still approves from the GUI, with what each one needs in the run log to be settled.
TOKEN_WAITS = {
    "escalation_approval": ("escalation_requested", {"from_level": "low", "to_level": "high", "to_model": "synthetic"},
                            "escalation_approved"),
    "content_review": ("document_review_requested", {"part": "input", "original_sha256": "a" * 64},
                       "document_review_resolved"),
    "user_message": (None, {}, "user_message_resolved"),
}


@pytest.mark.parametrize("wait", sorted(TOKEN_WAITS))
def test_an_escalation_a_content_review_and_a_message_stop_are_still_approved_with_the_token_alone(held, wait):
    """The GUI calls these waits as ``recorded_only``: they are approved as before, with no click and no approval made."""
    held.store.update_run(held.run_id, status="waiting_human", waiting_reason=wait, waiting_step="delete",
                          waiting_attempt=1)
    hold, extra, settled = TOKEN_WAITS[wait]
    if hold:
        held.store.db.log_event(held.run_id, hold, {"step_id": "delete", "attempt": 1, **extra})
    answer = approve(held)
    assert answer.status_code == 200, answer.text
    assert answer.json()["status"] == "queued"
    assert settled in run_events(held)
    assert requested(held) == []                                     # no run_person_approve was asked for


def test_the_route_releases_a_person_only_after_the_click():
    route = (STATIC_DIR.parent / "runs.py").read_text(encoding="utf-8")
    click_module = (STATIC_DIR.parent / "run_click.py").read_text(encoding="utf-8")
    assert "person=True" not in route
    assert click_module.count("person=True") == 1
    assert click_module.index("approvals.consume_within(") < click_module.index("person=True")


# --- the browser --------------------------------------------------------------------------------------------------------

def node(body: str):
    head = (
        f"const ui = await import({json.dumps((JS / 'i18n.js').as_uri())});\n"
        f"const click = await import({json.dumps((JS / 'run-click.js').as_uri())});\n"
        f"const text = await import({json.dumps((JS / 'text.js').as_uri())});\n"
    )
    run = subprocess.run([NODE, "--input-type=module", "-e", head + body], capture_output=True, text=True,
                         encoding="utf-8", cwd=STATIC_DIR, timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout.strip().splitlines()[-1])


# A fake ``post(path, token, body)``: notes every call; ``answers`` maps a path ending to a list of answers in order.
FAKE = """
const calls = [];
const fail = (status, code, details) => Object.assign(new Error(code), {status, code, details});
const makePost = (answers) => async (path, token, body) => {
  calls.push({path, token, body});
  const key = Object.keys(answers).find((k) => path.endsWith(k));
  const list = answers[key];
  const answer = Array.isArray(list) ? list.shift() : list;
  if (answer instanceof Error) throw answer;
  return answer;
};
const ASK = fail(409, "invalid_state", {reason: "user_click_required", cause: "run_card_click", approval_id: "ap1",
                                        sha256: "h1", run_id: "r1", where: "x"});
"""


@needs_node
def test_approve_with_click_asks_the_code_decides_and_repeats_with_the_approval():
    result = node(FAKE + """
      const post = makePost({"/approve": [ASK, {id: "r1", status: "queued"}],
                             "/challenge": {code: "c1", expires_in: 120, sha256: "h1"}, "/decision": {state: "approved"}});
      const done = await click.approveWithClick("/gui/api/runs/r1/approve", "tok", {permission_request_id: "p1"}, post);
      console.log(JSON.stringify({done, calls}));
    """)
    assert result["done"] == {"id": "r1", "status": "queued"}
    assert [call["path"] for call in result["calls"]] == [
        "/gui/api/runs/r1/approve", "/gui/api/approvals/ap1/challenge", "/gui/api/approvals/ap1/decision",
        "/gui/api/runs/r1/approve"]
    assert result["calls"][2]["body"] == {"code": "c1", "decision": "approve"}
    assert result["calls"][3]["body"] == {"permission_request_id": "p1", "approval_id": "ap1"}
    assert {call["token"] for call in result["calls"]} == {"tok"}
    # the session is taken when the page loads (js/auth.js); this flow never repeats it
    assert not any(call["path"].endswith("/approvals/session") for call in result["calls"])


@needs_node
def test_approve_with_click_stops_when_the_request_changed_or_needs_no_click():
    result = node(FAKE + """
      const changed = makePost({"/approve": [ASK], "/challenge": {code: "c1", expires_in: 120, sha256: "other"}});
      let error = null;
      try { await click.approveWithClick("/gui/api/runs/r1/approve", "tok", {}, changed); } catch (e) { error = e; }
      const afterChanged = calls.splice(0).map((c) => c.path);
      const plain = await click.approveWithClick("/gui/api/runs/r1/approve", "tok", {}, makePost({"/approve": {status: "queued"}}));
      const afterPlain = calls.splice(0).map((c) => c.path);
      let other = null;
      const mismatch = fail(409, "invalid_state", {reason: "permission_request_mismatch", run_id: "r1"});
      try { await click.approveWithClick("/gui/api/runs/r1/approve", "tok", {}, makePost({"/approve": [mismatch]})); } catch (e) { other = e; }
      console.log(JSON.stringify({changed: {status: error.status, details: error.details}, afterChanged, plain, afterPlain,
        other: other.details.reason, afterOther: calls.map((c) => c.path)}));
    """)
    assert result["changed"] == {"status": 409, "details": {"reason": "user_click_required", "cause": "request_changed"}}
    assert result["afterChanged"] == ["/gui/api/runs/r1/approve", "/gui/api/approvals/ap1/challenge"]   # no decision
    assert result["plain"] == {"status": "queued"} and result["afterPlain"] == ["/gui/api/runs/r1/approve"]
    assert result["other"] == "permission_request_mismatch" and result["afterOther"] == ["/gui/api/runs/r1/approve"]


@needs_node
def test_the_click_failures_have_plain_texts_in_both_languages():
    result = node("""
      const err = (cause) => text.errorText({status: 409, code: "invalid_state", details: {reason: "user_click_required", cause}});
      const causes = ["missing_or_invalid_session", "approval_session_unavailable", "invalid_or_expired_code",
                      "request_changed", "approval_not_valid"];
      const out = {};
      for (const lang of ["en", "es"]) { ui.setLanguage(lang); out[lang] = causes.map(err); }
      ui.setLanguage("es");
      out.session = text.errorText({status: 409, code: "invalid_state", details: {reason: "approval_session_unavailable"}});
      out.plain = text.errorText({status: 409, code: "invalid_state", details: {}});
      console.log(JSON.stringify(out));
    """)
    assert result["en"] == [
        "To approve this, open the GUI from its start link: this window has no approvals session. Restart the GUI if needed.",
        "To approve this, open the GUI from its start link: this window has no approvals session. Restart the GUI if needed.",
        "The approval took too long. Approve again.",
        "The request changed before your approval. Read it again.",
        "That approval is no longer valid. Read the request again and approve again.",
    ]
    assert result["es"] == [
        "Para aprobar esto, abre la GUI desde su enlace de inicio: esta ventana no tiene la sesión de aprobaciones. "
        "Si hace falta, reiníciala.",
        "Para aprobar esto, abre la GUI desde su enlace de inicio: esta ventana no tiene la sesión de aprobaciones. "
        "Si hace falta, reiníciala.",
        "La aprobación tardó demasiado. Vuelve a aprobar.",
        "La petición cambió antes de tu aprobación. Vuelve a leerla.",
        "Esa aprobación ya no vale. Vuelve a leer la petición y aprueba otra vez.",
    ]
    assert result["session"] == result["es"][0]
    assert result["plain"] == "Esta acción ya no está disponible."      # other conflicts keep their text


def test_both_approve_buttons_go_through_the_click_and_the_module_stays_plain():
    module = (JS / "run-click.js").read_text(encoding="utf-8")
    actions = (JS / "human-actions.js").read_text(encoding="utf-8")
    thread = (JS / "thread.js").read_text(encoding="utf-8")
    assert re.findall(r"""\bfrom\s+["']([^"']+)["']""", module) == ["./api.js"]     # nothing from extensions/
    assert not re.search(r"innerHTML|dangerouslySetInnerHTML|insertAdjacentHTML|eval\(|new Function\(", module)
    assert 'import { approveWithClick } from "./run-click.js";' in actions
    assert 'path.endsWith("/approve") ? approveWithClick(path, token, body) : apiPost(path, token, body)' in actions
    assert 'import { approveWithClick } from "./run-click.js";' in thread
    assert 'if (action === "approve") await approveWithClick(runPath(runId, action), token, body);' in thread
    assert "apiPost(runPath(runId, action), token, body)" in thread                 # every other decision as before
