# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""One-use browser approval for an exact GUI executor operation."""
from __future__ import annotations

import hashlib
import json
from contextlib import asynccontextmanager
from threading import Lock
from typing import Any

import anyio

from ..services.errors import INVALID_STATE, ServiceError
from .security import APPROVAL_WINDOW_SECONDS


KIND = "executor_launch_click"
_lock = Lock()


def _digest(operation: str, task_id: str, fields: dict[str, Any]) -> str:
    canonical = json.dumps({"operation": operation, "task_id": task_id, "fields": fields},
                           sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _error(cause: str, **details: Any) -> ServiceError:
    return ServiceError(INVALID_STATE, "Confirm this launch in the chat", status=409,
                        details={"reason": "user_click_required", "cause": cause, **details})


@asynccontextmanager
async def launch_click(services: Any, approval_id: str | None, *, operation: str, task_id: str,
                       fields: dict[str, Any]):
    """Check and spend the click under one lock, then run the operation outside it.

    The approval is spent in one storage transaction, so two POSTs with one click make
    one effect; the lock also keeps two challenges for one request from making two
    approvals. It is released before the operation starts: a launch POST stays open
    while its app runs, and another chat must still get its own click or refusal (an
    app already running, no free place) instead of waiting for that run to end.

    SEC-T10: an approved click can be spent only during ``APPROVAL_WINDOW_SECONDS`` after the decision, the window of
    its challenge. A later one is closed and answers the cause of an expired challenge, which the chat already shows
    as "approve again"; the next send asks for a new click.
    """
    digest = _digest(operation, task_id, fields)
    destination = {"operation": operation, "task_id": task_id}
    approvals = services.user_approvals
    await anyio.to_thread.run_sync(_lock.acquire)
    try:
        if task_id and fields.get("author_revision") is not None:
            current = services.tasks.get_task(task_id)
            if current["revision"] != fields["author_revision"]:
                raise _error("request_changed")
        if not approval_id:
            found = approvals.pending_like(KIND, sha256=digest, destination=destination)
            if found is None:
                found = approvals.request(kind=KIND, destination=destination,
                                          location={"source": "executor_launch", "operation": operation,
                                                    "task_id": task_id}, sha256=digest)
            raise _error(KIND, approval_id=found["id"], sha256=digest)
        item = approvals.peek(approval_id)
        if (item is None or item.get("kind") != KIND or item.get("state") != "approved"
                or approvals.decided_by(approval_id) != "user:gui"):
            raise _error("approval_not_valid")
        spent = approvals.consume_within(approval_id, sha256=digest, destination=destination,
                                         seconds=APPROVAL_WINDOW_SECONDS)
        if spent != "consumed":
            raise _error("invalid_or_expired_code" if spent == "expired" else "approval_not_valid")
    finally:
        _lock.release()
    yield
