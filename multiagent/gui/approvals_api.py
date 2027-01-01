# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Browser-only decision routes for one-use user approvals."""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from ..services.errors import INVALID_STATE, ServiceError
from ..services.user_approvals import GROUP_AUTHORIZE, RECENT_DAYS, RECENT_LIMIT
from .security import APPROVAL_COOKIE, APPROVAL_COOKIE_PATH, require_approval_session

_logger = logging.getLogger(__name__)


class SessionBody(BaseModel):
    code: str = Field(min_length=1, max_length=256)


class DecisionBody(BaseModel):
    code: str = Field(default="", max_length=256)
    decision: Literal["approve", "reject"]
    risk_ack: bool = False


def add_approval_routes(api: APIRouter, services: Any) -> None:
    """``api`` already requires the GUI bearer token and JSON for writes."""

    @api.get("/approvals")
    def pending():
        return {"items": [_with_agent(services, _with_hint(services, _with_clash(services, item)))
                          for item in services.user_approvals.pending()]}

    # GUI5-T51: the approvals decided in the last 7 days, 20 at most, for «Decided recently». Read only: it writes nothing.
    @api.get("/approvals/recent")
    def recent():
        return {"items": [_with_agent(services, item) for item in services.user_approvals.recent()],
                "days": RECENT_DAYS, "limit": RECENT_LIMIT}

    @api.post("/approvals/session")
    def session(body: SessionBody, request: Request, response: Response):
        value = request.app.state.approval_sessions.exchange(body.code)
        response.set_cookie(APPROVAL_COOKIE, value, httponly=True, samesite="strict",
                            path=APPROVAL_COOKIE_PATH, secure=request.url.scheme == "https")
        response.headers["Cache-Control"] = "no-store"
        return {"active": True}

    @api.post("/approvals/{approval_id}/challenge")
    def challenge(approval_id: str, request: Request,
                  browser_session: str = Depends(require_approval_session)):
        approval = services.user_approvals.status(approval_id)
        if approval["state"] != "pending":
            raise ServiceError(INVALID_STATE, "Approval is no longer pending", status=409)
        code = request.app.state.approval_sessions.challenge(approval_id, approval["sha256"], browser_session)
        return {"code": code, "expires_in": 120, "sha256": approval["sha256"]}

    @api.post("/approvals/{approval_id}/decision")
    def decision(approval_id: str, body: DecisionBody, request: Request,
                 browser_session: str = Depends(require_approval_session)):
        approval = services.user_approvals.status(approval_id)
        location = approval.get("location")
        risk_ack_required = (approval["kind"] == "bundle_load"
                             or approval["kind"] == "office_install" and isinstance(location, dict)
                             and location.get("risk_ack_required") is True)
        if risk_ack_required and body.decision == "approve" and body.risk_ack is not True:
            message = ("Acknowledge the office install risk" if approval["kind"] == "office_install"
                       else "Acknowledge the bundle load risk")
            raise ServiceError("risk_ack_required", message, status=422)
        request.app.state.approval_sessions.verify(approval_id, approval["sha256"], browser_session, body.code)
        decided = services.user_approvals.decide(approval_id, body.decision, risk_ack=body.risk_ack)
        if decided.get("kind") == GROUP_AUTHORIZE:
            return _authorize_group(services, decided)
        return _check_task_hold(services, decided)


# GUI5-T51: a hint only. When the masked sample of a held send (its first and last three characters) fits the start and the end
# of the path of a file in the project folder of the task, the card says so. The approval stays pending and is decided the
# same way; the full value is never stored, so only the sample and the file names are compared and no name is sent back.
_HINT_FILES = 5000
_HINT_SECONDS = 0.5
_HINT_SKIP = frozenset({".git", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache"})


def _sample_edges(sample: str) -> list[tuple[str, str]]:
    edges = []
    for entry in str(sample or "").split("; "):
        head, mark, tail = entry.split(": ", 1)[-1].partition("…")
        if mark and len(head) == 3 and len(tail) == 3:
            edges.append((head, tail))
    return edges


def _project_paths(root: str):
    """The paths below ``root`` (as written with ``/`` and ``\\``, with and without the extension), bounded."""
    deadline, seen = time.monotonic() + _HINT_SECONDS, 0
    for base, dirs, files in os.walk(root, followlinks=False):
        seen += 1 + len(dirs)                    # directories count too, so a tree of empty folders is bounded as well
        if seen > _HINT_FILES or time.monotonic() > deadline:
            return
        dirs[:] = [name for name in dirs if name not in _HINT_SKIP]
        for name in files:
            seen += 1
            if seen > _HINT_FILES or time.monotonic() > deadline:
                return
            relative = os.path.relpath(os.path.join(base, name), root).replace("\\", "/")
            stem = relative.rsplit(".", 1)[0] if "." in name else relative
            for candidate in {relative, stem}:
                yield candidate
                yield candidate.replace("/", "\\")


def _looks_like_project_file(services: Any, item: dict[str, Any]) -> bool:
    location = item.get("location")
    if item.get("kind") != "secret_send" or not isinstance(location, dict) or location.get("source") != "task":
        return False
    edges = _sample_edges(item.get("masked_sample", ""))
    if not edges:
        return False
    try:
        task = services.tasks.get_task(str(location.get("task_id") or ""))
        folder_id = (task.get("continuity") or {}).get("folder_id")
        root = services.project_folders.resolve_for_launch(folder_id)["path"] if folder_id else ""
        return bool(root) and any(len(path) >= 9 and path.startswith(head) and path.endswith(tail)
                                  for path in _project_paths(root) for head, tail in edges)
    except Exception:  # noqa: BLE001 - a hint only: without it the card is the same
        return False


def _with_hint(services: Any, item: dict[str, Any]) -> dict[str, Any]:
    if item.get("kind") != "secret_send":
        return item
    return {**item, "looks_like_project_file": _looks_like_project_file(services, item)}


# SEC-T22: a message held in a live conversation names the agent that would receive it. The approval stores only the id of an
# own agent; its name is read here, so the card says the one of today. A removed agent has none, and the card says so in words.
def _with_agent(services: Any, item: dict[str, Any]) -> dict[str, Any]:
    location = item.get("location")
    if item.get("kind") != "secret_send" or not isinstance(location, dict) or location.get("source") != "acp":
        return item
    if not location.get("agent"):
        return item
    try:
        return {**item, "agent_name": services.acp_agents.get(str(location["agent"]))["name"]}
    except ServiceError:
        return item


# MEM-T02: the card of a memory_trust that clashes with an entry the person confirmed shows both, read by id
# (cut to a fixed size; the approval itself holds only the ids). The texts are data: the browser shows them as text.
def _with_clash(services: Any, item: dict[str, Any]) -> dict[str, Any]:
    location, destination = item.get("location"), item.get("destination")
    if (item.get("kind") != "memory_trust" or not isinstance(location, dict) or not isinstance(destination, dict)
            or not location.get("conflicts_with")):
        return item
    pair = services.memory.conflict_pair(str(destination.get("memory")), str(location["conflicts_with"]))
    return {**item, "conflict": pair} if pair else item


# ORQ-T70: the person's click on a group authorization applies it at once, in one transaction with the spend. A
# group that changed since the request is not authorized and the answer says so (409 ``group_changed``).
def _authorize_group(services: Any, decided: dict[str, Any]) -> dict[str, Any]:
    if decided.get("state") != "approved":
        return decided
    destination = decided.get("destination") if isinstance(decided.get("destination"), dict) else {}
    group = services.tasks.authorize_group_with_approval(str(destination.get("group_id") or ""), str(decided["id"]))
    current = services.user_approvals.peek(str(decided["id"])) or decided
    return {**current, "authorization": {"state": "authorized", "group_id": group["id"],
                                         "revision": group["revision"]}}


# SEC-T03: after the click, the task the gate held is checked at once instead of waiting for a watcher.
def _check_task_hold(services: Any, decided: dict[str, Any]) -> dict[str, Any]:
    location = decided.get("location")
    if (decided.get("kind") != "secret_send" or not isinstance(location, dict)
            or location.get("source") != "task" or not location.get("task_id")):
        return decided
    outcome: dict[str, Any] = {}

    def check() -> None:
        try:
            done = services.executors.resume_met(task_id=str(location["task_id"]))
            outcome["resume"] = {"state": "checked", "resumed": [item.get("outcome") for item in done.get("resumed", [])]}
        except Exception as exc:  # noqa: BLE001 - the decision stands; the next check can still launch
            _logger.warning("the check of the held task after the decision failed: %s", type(exc).__name__)
            outcome["resume"] = {"state": "error", "code": str(getattr(exc, "code", None) or type(exc).__name__)}

    worker = threading.Thread(target=check, name="secret-gate-resume", daemon=True)
    worker.start()
    worker.join(2.0)           # a run can take minutes: answer now and let the thread go on
    return {**decided, "resume": outcome.get("resume", {"state": "running"})}
