# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Token-protected routes of task groups, tasks and the person's review (ORQ-T68) under ``/gui/api``.

The project view (``project_api``) serves the tasks of a project only. These serve every group: the stages of a
project, a group whose tasks were launched in a registered project folder (``folder_id`` in the task's continuity)
and a group made from the CLI or the executor view without a project. Every field has its source in
``services.tasks`` and ``services.envelopes``, and every rule and error is the service's own:

* ``GET /task-groups`` (``folder_id``, ``project_id``): groups with counts and label, most recent activity first;
* ``GET /tasks`` (``group_id``, ``folder_id``, ``project_id``) and ``GET /tasks/{task_id}``: the task with its label,
  dependencies, latest ``result`` and the history of its ``reviews``;
* ``POST /tasks/{task_id}/review``: the review and its transition in one operation (``accept`` or
  ``request_changes``, which needs the observations in ``cause`` and may attach ``result_refs`` for the next attempt).
  A task whose review by another app is under way is not accepted (409 ``review_in_progress``, GUI5-T71).

As in the project view, the actor is fixed by the server (``user:operator``, the person holding the token) and the
body cannot name one; the page says which revision it showed (``expected_revision``), so a review never lands on a
result the reviewer did not see (409).
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Annotated, Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from ..services import tasks as task_services
from ..services.errors import INVALID_REQUEST, NOT_FOUND, ServiceError
from ..tasks.envelopes import MAX_REFERENCE_CHARS, MAX_REVIEW_RESULT_REFS

if TYPE_CHECKING:
    from ..services import ApplicationServices

REVIEWER = "user:operator"     # who the token holder is for the services; never taken from the request
_FILTER_CHARS = task_services.MAX_FILTER_CHARS


class ReviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["accept", "request_changes"]
    expected_revision: StrictInt = Field(ge=1)
    cause: str = Field("", max_length=500)
    result_refs: list[Annotated[str, Field(max_length=MAX_REFERENCE_CHARS)]] = Field(
        default_factory=list, max_length=MAX_REVIEW_RESULT_REFS)


@contextmanager
def accepting(services: ApplicationServices, task_id: str, action: str) -> Iterator[None]:
    """GUI5-T71: the person's ``accept`` runs inside; it is refused while a review chain of this task is open.

    Open is a chain that runs a step or waits for the answer to a quota warning (409 ``review_in_progress``, nothing
    changes). One that stopped, ended or waits for the decision blocks nothing, so «Stop» always opens the way. The chain's
    lock is held until the task is accepted: a review confirmed at the same moment comes before or after, never in between.
    ``request_changes`` passes as always."""
    if action != "accept":
        yield
        return
    with services.review_chain._chain_lock(task_id):
        chain = services.review_chain.open_chain(task_id)
        if chain is not None:
            raise ServiceError("review_in_progress", "This work is being reviewed: wait for the review or stop it, then accept",
                               status=409, details={"task_id": task_id, "step": chain["step"], "stop": chain["stop"]})
        yield


def add_task_routes(api: APIRouter, services: ApplicationServices) -> None:
    @api.get("/task-groups")
    def list_task_groups(folder_id: str | None = Query(None, min_length=1, max_length=_FILTER_CHARS),
                         project_id: str | None = Query(None, min_length=1, max_length=_FILTER_CHARS)
                         ) -> dict[str, Any]:
        """Groups with ``counts``, ``label``, ``last_activity_seq`` and ``last_activity_at``, most recent first."""
        return {"groups": task_services.list_task_groups(services.tasks, folder_id=folder_id, project_id=project_id)}

    @api.get("/tasks")
    def list_tasks(group_id: str | None = Query(None, min_length=1, max_length=_FILTER_CHARS),
                   folder_id: str | None = Query(None, min_length=1, max_length=_FILTER_CHARS),
                   project_id: str | None = Query(None, min_length=1, max_length=_FILTER_CHARS)
                   ) -> dict[str, Any]:
        """Task views of the groups that pass every filter given, in creation order."""
        return {"tasks": task_services.list_task_views(services.tasks, group_id=group_id, folder_id=folder_id,
                                                       project_id=project_id)}

    @api.get("/tasks/{task_id}")
    def get_task(task_id: str) -> dict[str, Any]:
        """One task with ``label``, ``depends_on`` (``satisfied``), ``dependents``, the latest result envelope as
        ``result`` (``None`` before the first delivery) and its ``reviews``, oldest first."""
        task = services.tasks.get_task(task_id)
        try:
            result = services.envelopes.get_result(task_id)
        except ServiceError as error:
            if error.code != NOT_FOUND:
                raise
            result = None
        return {**task, "result": result, "reviews": task_services.review_history(services.tasks, task_id)}

    @api.post("/tasks/{task_id}/review")
    def review_task(task_id: str, body: ReviewBody) -> dict[str, Any]:
        """Approve (``accept``) or ask for changes (``request_changes``, with the observations in ``cause``).

        ``accept`` is a 409 ``review_in_progress`` while a review chain of the task is open (``accepting``)."""
        if body.action == "request_changes" and not body.cause.strip():
            raise ServiceError(INVALID_REQUEST, "Asking for changes needs the observations in cause", status=422,
                               details={"field": "cause"})
        with accepting(services, task_id, body.action):
            return task_services.review_task(services.tasks, task_id, body.action, actor=REVIEWER,
                                             cause=body.cause.strip(), expected_revision=body.expected_revision,
                                             result_refs=body.result_refs)
