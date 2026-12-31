# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T39: the one rule that says how a job is doing, for every list, screen and drawing.

A run keeps its status in the database, but a run that waits in ``execute_step`` says nothing about the app that may be writing
its text: only the memory of this server knows (``OfficeAppStepServices.status_of``). ``job_state`` puts both together, so no
screen has to guess:

========================================================  ===============  ============
the run                                                   its app          the job is
========================================================  ===============  ============
``queued``                                                any              ``queued``
``running``                                               any              ``working``
``waiting_human``, ``execute_step``                       working          ``working``
``waiting_human``, ``execute_step``                       delivered (1)    ``working``
``waiting_human``, ``execute_step``                       idle, failed     ``decision``
``waiting_human``, a result to read (REVIEW_REASONS)      any              ``review``
``waiting_human``, any other reason                       any              ``decision``
``paused``                                                any              ``paused``
``completed``                                             any              ``done``
``failed``, ``interrupted``                               any              ``failed``
``cancelled``, ``rejected``                               any              ``cancelled``
a status this version does not know                       any              ``""``
========================================================  ===============  ============

(1) The run was read a moment before the text of the app reached it: the next read says ``review``.

After a restart nobody remembers the app, so its state is ``idle`` and the job says ``decision``: it never stays «working» for
an app that is gone. The words of each state live in the page (``js/job-state.js``).
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

JOB_STATES = ("queued", "working", "review", "decision", "paused", "done", "failed", "cancelled")

# The reasons to wait that come with a result to read. An empty one is what older runs have: they only waited for a review.
# ``function_review`` and ``content_review`` are not here in spite of their names: they ask before a function or a model runs.
REVIEW_REASONS = frozenset({"", "review", "approval_pending", "budget_exhausted"})

_APP_AT_WORK = frozenset({"working", "delivered"})
_OF_STATUS = {"queued": "queued", "running": "working", "paused": "paused", "completed": "done", "failed": "failed",
              "interrupted": "failed", "cancelled": "cancelled", "rejected": "cancelled"}


def job_state(run: Mapping[str, Any], app_state: str = "idle") -> str:
    """One of ``JOB_STATES`` for this run (``""`` for a status nobody knows); ``app_state`` is what its app is doing."""
    status = str(run.get("status") or "")
    if status != "waiting_human":
        return _OF_STATUS.get(status, "")
    reason = str(run.get("waiting_reason") or "")
    if reason == "execute_step" and app_state in _APP_AT_WORK:
        return "working"
    return "review" if reason in REVIEW_REASONS else "decision"
