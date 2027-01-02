# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""SEC-T06: the person's click on a run's card, for the waits that release a call or a spend.

A run's tool call (``tool_approval``), its review before a function step (``function_review``), a budget cut
(``budget_cut_approval``) and an egress review (``egress_review``, held by the same guard path as the cut) are approved
only with the person's click. The click is the same one-use approval as "Approvals" (hidden kind ``run_person_approve``):
it is decided through the approvals session of the browser and its 120 s challenge (``/gui/api/approvals``). The GUI
token alone approves none of these waits, and the command line does not approve them either.

The flow is request, click, spend:

1. Without ``approval_id`` the approve route asks for the click. It reuses the pending approval of exactly this wait, or
   requests one, and answers 409 ``invalid_state`` with ``details.reason`` ``user_click_required``, ``cause``
   ``run_card_click``, the ``approval_id`` and its ``sha256``. Nothing is approved.
2. The browser asks the challenge of that approval and sends the person's decision with its code.
3. With ``approval_id`` the route spends that approval for the same wait (digest and destination) and only then approves
   the run as a person. A pending, spent, other-kind, other-run or stale approval answers 409 with ``cause``
   ``approval_not_valid`` and approves nothing. If the approval fails after the spend, the run stays waiting and the
   person clicks again.

SEC-T11: an approved click can be spent only during ``APPROVAL_WINDOW_SECONDS`` after the decision, the window of its
challenge, as a launch click (SEC-T10). A later one is closed, approves nothing and answers 409 with the cause of an
expired challenge, ``invalid_or_expired_code``, which the card already shows as "approve again"; the run stays waiting
and the next click asks for a new approval.

The digest names the exact hold: the run, the wait, its step and attempt, plus the pending tool request (id, tool,
version and arguments digest) or the ``seq`` of the event that held the step. A click given for one hold never approves
a later one. Every other wait (a review, an escalation, a content review, a person's message) is approved with the
token as before; it is called as ``recorded_only`` so that a run that has just moved into one of the waits above is not
approved without the click."""
from __future__ import annotations

import hashlib
import json
import threading
from typing import Any

from ..run_service import WaitSeen
from ..services.errors import INVALID_STATE, ServiceError, service_errors
from ..services.runs import pending_tool_approval
from .security import APPROVAL_WINDOW_SECONDS

APPROVAL_KIND = "run_person_approve"
CLICK_WAITS = frozenset({"tool_approval", "function_review", "budget_cut_approval", "egress_review"})
WHERE = "the run's card in the GUI"
# The event that holds a step on each wait; a tool wait is named by its pending request instead.
_HOLD_EVENTS = {"function_review": "function_review_requested", "budget_cut_approval": "call_paused",
                "egress_review": "call_paused"}
# One pending approval per hold, even with two clicks at once, and one spend-and-approve at a time: a click of another
# tab cannot release the run between the read of its hold and the approval.
_lock = threading.Lock()


def click_wait(run: dict[str, Any]) -> str:
    """The wait of ``run`` that needs the person's click, or ``""``."""
    if run.get("status") != "waiting_human":
        return ""
    wait = run.get("waiting_reason") or ""
    return wait if wait in CLICK_WAITS else ""


def _held_seq(run: dict[str, Any], wait: str) -> int | None:
    """The ``seq`` of the latest event that held this step and attempt on ``wait``."""
    kind = _HOLD_EVENTS.get(wait)
    found = None
    for event in run.get("events") or []:
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        if (event.get("event_type") == kind and payload.get("step_id") == run.get("waiting_step")
                and payload.get("attempt") == run.get("waiting_attempt")
                and (kind != "call_paused" or payload.get("waiting_reason") == wait)):
            found = event.get("seq")
    return found


def _mismatch(run_id: str) -> ServiceError:
    return ServiceError(INVALID_STATE, "The approval does not name the pending tool request", status=409,
                        details={"reason": "permission_request_mismatch", "run_id": run_id})


def hold_of(run: dict[str, Any], wait: str, permission_request_id: str | None) -> tuple[str, dict[str, str],
                                                                                         dict[str, str]]:
    """The digest, destination and location of the click for this hold.

    A tool wait must name its pending request (as before, ``permission_request_mismatch`` otherwise); a budget cut or an
    egress review never takes a request id; the review before a function step ignores it, as ``RunService.approve``
    does."""
    run_id = run["id"]
    fields: dict[str, Any] = {"kind": APPROVAL_KIND, "wait": wait, "run_id": run_id,
                              "step_id": run.get("waiting_step") or "", "attempt": run.get("waiting_attempt")}
    request_id = ""
    if wait == "tool_approval":
        pending = pending_tool_approval(run)
        if pending is None or permission_request_id != pending["permission_request_id"]:
            raise _mismatch(run_id)
        request_id = pending["permission_request_id"]
        fields.update(permission_request_id=request_id, tool_id=pending["tool_id"],
                      tool_version=pending["tool_version"], arguments_sha256=pending["arguments_sha256"])
    else:
        if permission_request_id is not None and wait != "function_review":
            raise _mismatch(run_id)
        fields["held_seq"] = _held_seq(run, wait)
    digest = hashlib.sha256(json.dumps(fields, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                                       default=str).encode("utf-8")).hexdigest()
    destination = {"run_id": run_id, "wait": wait, "permission_request_id": request_id}
    location = {"source": "run", "run_id": run_id, "step_id": str(run.get("waiting_step") or "")[:120]}
    return digest, destination, location


def approve_run(services: Any, run_id: str, *, permission_request_id: str | None, approval_id: str | None,
                by: str, seen: WaitSeen = WaitSeen()) -> None:
    """Approve ``run_id`` from the GUI: a wait in ``CLICK_WAITS`` only with a spent click, every other one as before.

    ``seen`` is the wait the page was showing (ORQ-T83): nobody is asked to click for another one."""
    run = services.runs.get(run_id)
    wait = click_wait(run)
    if not wait:
        services.runs.approve(run_id, by=by, channel="gui", recorded_only=True,
                              permission_request_id=permission_request_id, seen=seen)
        return
    service_errors(seen.check)(run)
    digest, destination, location = hold_of(run, wait, permission_request_id)
    approvals = services.user_approvals
    if not approval_id:
        with _lock:
            found = approvals.pending_like(APPROVAL_KIND, sha256=digest, destination=destination)
            if found is None:
                found = approvals.request(kind=APPROVAL_KIND, destination=destination, location=location,
                                          sha256=digest)
        raise ServiceError(INVALID_STATE, "Approve it on the run's card in the GUI: this needs the person's click",
                           status=409, details={"reason": "user_click_required", "cause": "run_card_click",
                                                "approval_id": found["id"], "sha256": digest, "run_id": run_id,
                                                "wait": wait, "where": WHERE})
    with _lock:
        # Read the hold again under the lock: a run that moved to another hold since the first read is refused before
        # the click is spent.
        current = services.runs.get(run_id)
        same = click_wait(current) == wait and hold_of(current, wait, permission_request_id)[0] == digest
        item = approvals.peek(approval_id) if same else None
        spent = "refused"
        if item is not None and item.get("kind") == APPROVAL_KIND and item.get("state") == "approved":
            spent = approvals.consume_within(approval_id, sha256=digest, destination=destination,
                                             seconds=APPROVAL_WINDOW_SECONDS)
        if spent != "consumed":
            cause = "invalid_or_expired_code" if spent == "expired" else "approval_not_valid"
            raise ServiceError(INVALID_STATE, "That approval is no longer valid: approve again on the run's card",
                               status=409, details={"reason": "user_click_required", "cause": cause,
                                                    "run_id": run_id, "where": WHERE})
        # The click is spent: only now is the approval a person's. A failure from here keeps the run waiting.
        services.runs.approve(run_id, by=by, channel="gui", person=True,
                              permission_request_id=destination["permission_request_id"] or None, seen=seen)
