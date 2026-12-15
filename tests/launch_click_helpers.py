# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""SEC-T09: send a GUI executor launch, follow-up or review the way the chat does after the person's click.

The chat posts its body and the server answers 409 ``user_click_required`` with the cause ``executor_launch_click``,
an ``approval_id`` and the request's SHA-256. The person approves that one-use approval in the browser and the chat
posts the same body again with the ``approval_id``. ``post_with_click`` follows that real path for tests whose subject
is what happens after the click. It acts only on that exact cause: any other answer (401, 422, the confirmation, the
app, the folder, the secret gate, the quota, a stale request, an approval that is not valid) comes back unchanged, so
a test of a refusal still sees its refusal and its absence of effects.
"""
from __future__ import annotations

from typing import Any

CLICK_KIND = "executor_launch_click"


def click_request(response) -> dict[str, Any] | None:
    """The details of a 409 that asks for the launch click, or ``None`` for any other answer."""
    if response.status_code != 409:
        return None
    try:
        detail = response.json().get("detail")
    except ValueError:
        return None
    details = detail.get("details") if isinstance(detail, dict) else None
    if (isinstance(details, dict) and details.get("reason") == "user_click_required"
            and details.get("cause") == CLICK_KIND):
        return details
    return None


def approve_click(services, details: dict[str, Any]) -> str:
    """The person's approval of the one-use click the server asked for (as ``tests/test_sec_t09.py``)."""
    approvals = services.user_approvals
    asked = approvals.peek(details["approval_id"])
    # The browser compares the challenge's SHA-256 with the 409's before it decides; the same check here.
    assert asked is not None and asked["kind"] == CLICK_KIND and asked["state"] == "pending", asked
    assert asked["sha256"] == details["sha256"], (asked["sha256"], details["sha256"])
    approvals.decide(details["approval_id"], "approve")
    return details["approval_id"]


def post_with_click(client, services, path: str, *, json: dict[str, Any], **kwargs):
    """POST ``json``; if the answer asks for the launch click, approve it and post the same body once more."""
    response = client.post(path, json=json, **kwargs)
    details = click_request(response)
    if details is None:
        return response
    approval_id = approve_click(services, details)
    return client.post(path, json={**json, "approval_id": approval_id}, **kwargs)
