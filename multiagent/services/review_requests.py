# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Ask another model to review a task (ORQ-T71a): create the reviewer task with its context, and launch nothing.

A reviewer is an ordinary task that depends on the task it reviews with ``requires="submitted"`` (ORQ-T68): its
envelope carries the author's latest ``result_ref`` in that dependency, and when a review sends the author back, the
author's next attempt receives the reviewer's result in ``review_feedback``. ``request_review`` creates that task so
nobody has to write its context by hand:

- only for an author that is ``submitted`` with a result of its current attempt (otherwise ``invalid_state``);
- one reviewer per attempt of the author, ``<author>-review-<attempt>``, or ``review-<16 hex of the sha256 of the author
  id>-<attempt>`` when that is longer than a task id may be; asking again for the same attempt returns the same task,
  unchanged;
- in the author's group, read-only (``file_scope=[]``), and in the author's registered folder when the author has one
  (``continuity.folder_id``);
- with a fixed English objective that names the author's title. The author's own text goes only to ``constraints``,
  cut to the envelope limits, where the executor's secret gate reads it before any launch;
- with ``result://<author>/<attempt>`` in ``context_refs``.

Nothing is launched, authorized or reopened: the reviewer waits for its group's authorization like any other task, and
a closed group stays closed (``invalid_state``). Available as ``ApplicationServices.review_requests``; the HTTP route is
``POST /api/v1/tasks/{task_id}/review-request`` and the command ``multiagent task review-request``.
"""
from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any

from ..tasks.envelopes import MAX_CONSTRAINT_CHARS, MAX_CONSTRAINTS, result_ref
from .errors import INVALID_STATE, NOT_FOUND, ServiceError, service_errors
from .tasks import _text

if TYPE_CHECKING:
    from . import ApplicationServices

__all__ = [
    "CHANGED_PREFIX", "MAX_REVIEW_ID_CHARS", "REVIEW_OBJECTIVE", "REVIEW_TITLE", "ReviewRequestServices",
    "SUMMARY_PREFIX", "VERDICT_PREFIX", "review_constraints", "review_task_id",
]

MAX_REVIEW_ID_CHARS = 128            # the longest task id (``services.tasks._TASK_ID``)
MAX_REVIEW_ROUNDS = 20               # reviewers of one attempt that may be cancelled and asked again
MAX_TITLE_CHARS = 200                # the longest task title (``services.tasks.create_task``)
REVIEW_REQUIRES = "submitted"
REVIEW_OBJECTIVE = ('Review the result of the task "{title}". Read the referenced result and the files it lists. '
                    "Reply with a verdict (approve or request changes), the risks you found, and what should change. "
                    "Do not modify any file.")
REVIEW_TITLE = "Review: {title}"
SUMMARY_PREFIX = "Author summary: "
VERDICT_PREFIX = "Author verdict: "
CHANGED_PREFIX = "Author changed: "
CUT_MARK = "…"
_DIGEST_CHARS = 16


def _conflict(message: str, reason: str, **details: Any) -> ServiceError:
    return ServiceError(INVALID_STATE, message, status=409, details={"reason": reason, **details})


def _one_line(value: Any) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _cut_end(text: str, limit: int) -> str:
    """``text`` within ``limit`` characters: its start, and the cut mark when something was left out."""
    return text if len(text) <= limit else text[:limit - len(CUT_MARK)].rstrip() + CUT_MARK


def review_task_id(author_task_id: str, attempt: int, round: int = 1) -> str:
    """The id of the reviewer of one attempt: ``<author>-review-<attempt>``, or a short form when that is too long.

    A reviewer that was cancelled is replaced by a new one of the same attempt: round 2 adds ``-2``, round 3 ``-3``."""
    suffix = f"-{round}" if round > 1 else ""
    plain = f"{author_task_id}-review-{attempt}{suffix}"
    if len(plain) <= MAX_REVIEW_ID_CHARS:
        return plain
    digest = hashlib.sha256(author_task_id.encode("utf-8")).hexdigest()[:_DIGEST_CHARS]
    return f"review-{digest}-{attempt}{suffix}"


def _changed_files(result: Mapping[str, Any]) -> list[str]:
    """The files of the patch, then the files of ``paths`` (not its ``report://`` references), each once."""
    patch = result.get("patch")
    files = patch.get("files") if isinstance(patch, Mapping) else None
    paths = result.get("paths")
    found: list[str] = []
    for group in (files, paths):
        if isinstance(group, Iterable) and not isinstance(group, (str, bytes, Mapping)):
            found += [path for path in map(_one_line, group) if path and "://" not in path]
    return list(dict.fromkeys(found))


def _changed(path: str) -> str:
    """``Author changed: <path>``; a path too long for one constraint keeps its end, where the file name is."""
    text = CHANGED_PREFIX + path
    if len(text) <= MAX_CONSTRAINT_CHARS:
        return text
    room = MAX_CONSTRAINT_CHARS - len(CHANGED_PREFIX) - len(CUT_MARK)
    return CHANGED_PREFIX + CUT_MARK + path[-room:].lstrip()


def review_constraints(result: Mapping[str, Any]) -> list[str]:
    """The constraints of a reviewer, from the author's result, within the envelope limits.

    ``Author summary: …`` (one line, cut), ``Author verdict: …`` when the result has one, and one ``Author changed:
    <path>`` per file until there are :data:`MAX_CONSTRAINTS`; each one has at most :data:`MAX_CONSTRAINT_CHARS`
    characters. The whole result stays readable through the ``result://`` reference.
    """
    items: list[str] = []
    summary = _one_line(result.get("summary"))
    if summary:
        items.append(_cut_end(SUMMARY_PREFIX + summary, MAX_CONSTRAINT_CHARS))
    verdict = _one_line(result.get("verdict"))
    if verdict:
        items.append(_cut_end(VERDICT_PREFIX + verdict, MAX_CONSTRAINT_CHARS))
    for path in _changed_files(result):
        if len(items) >= MAX_CONSTRAINTS:
            break
        items.append(_changed(path))
    return items[:MAX_CONSTRAINTS]


class ReviewRequestServices:
    def __init__(self, services: ApplicationServices):
        self._services = services

    def enforces_read_only(self, executor_id: str, *, paused: bool = False) -> bool:
        """Whether the selected built-in adapter enforces a read-only run.

        Generic recipes are deliberately excluded: their flags have no verified
        semantics. A prompt alone is likewise insufficient evidence.

        An app that cannot start now is ``False``. ``paused=True`` (ORQ-T76) asks about the adapter of an app that already
        took a step: a pause does not change what its adapter enforces, so only the pause is overlooked.
        """
        from ..executors.antigravity import AntigravityAdapter
        from ..executors.claude import ClaudeAdapter
        from ..executors.codex import CodexExecutorAdapter
        from ..executors.copilot import CopilotAdapter

        try:
            _descriptor, adapter, _declaration = self._services.executors._executor(executor_id)
        except ServiceError as error:
            if not paused or (error.details or {}).get("reason") != "executor_paused":
                return False
            adapter = self._services.executors.registry.resolve(executor_id)
        return type(adapter) in (AntigravityAdapter, ClaudeAdapter, CodexExecutorAdapter, CopilotAdapter)

    def _result(self, task_id: str, attempt: int) -> dict[str, Any] | None:
        if attempt < 1:
            return None
        try:
            return self._services.envelopes.get_result(task_id, attempt=attempt)
        except ServiceError as error:
            if error.code == NOT_FOUND:
                return None
            raise

    def _existing(self, review_id: str, author_id: str, group_id: str) -> dict[str, Any] | None:
        """The reviewer with this id, or None; ``invalid_state`` when the id belongs to another task."""
        try:
            task = self._services.tasks.get_task(review_id)
        except ServiceError as error:
            if error.code == NOT_FOUND:
                return None
            raise
        reviews = any(dep["task_id"] == author_id and dep["requires"] == REVIEW_REQUIRES for dep in task["depends_on"])
        if task["group_id"] != group_id or not reviews:
            raise _conflict(f"Task {review_id} exists and is not the reviewer of {author_id}", "review_id_taken",
                            task_id=author_id, review_task_id=review_id)
        return task

    @service_errors
    def request_review(self, task_id: str, *, actor: str) -> dict[str, Any]:
        """Create the reviewer of the author's current attempt, or return the one that exists; launch nothing.

        Returns ``{review_task_id, author_task_id, author_attempt, created}``. Errors: ``not_found`` (the author),
        ``invalid_request`` (``actor``), ``invalid_state`` with ``details.reason`` ``author_not_submitted``,
        ``no_result`` (no result of the current attempt), ``group_closed`` (the group is not reopened) or
        ``review_id_taken`` (another task has the reviewer's id), and the errors of ``create_task`` (an archived
        project).
        """
        actor = _text("actor", actor, maximum=100)
        tasks, envelopes = self._services.tasks, self._services.envelopes
        author, result, review_id, found = self.next_reviewer(task_id)
        attempt, group_id = author["attempt"], author["group_id"]
        answer = {"review_task_id": review_id, "author_task_id": task_id, "author_attempt": attempt}
        if found is not None:
            return {**answer, "created": False}
        folder = (author.get("continuity") or {}).get("folder_id")
        title = author["title"]
        try:
            tasks.create_task(
                group_id, review_id, _cut_end(REVIEW_TITLE.format(title=title), MAX_TITLE_CHARS), actor=actor,
                objective=REVIEW_OBJECTIVE.format(title=title),
                depends_on=[{"task_id": task_id, "requires": REVIEW_REQUIRES}], file_scope=[],
                context_refs=[result_ref(task_id, attempt)],
                continuity={"folder_id": folder} if isinstance(folder, str) and folder else None)
        except ServiceError as error:
            # Two requests at once: the other one created it first.
            if error.code == INVALID_STATE and self._existing(review_id, task_id, group_id):
                return {**answer, "created": False}
            raise
        constraints = review_constraints(result)
        if constraints:
            envelopes.set_task_context(review_id, actor=actor, constraints=constraints)
        return {**answer, "created": True}

    def next_reviewer(self, task_id: str) -> tuple[dict[str, Any], dict[str, Any], str, dict[str, Any] | None]:
        """``(author, result, review_task_id, reviewer)`` that ``request_review`` would use now; read only (ORQ-T76).

        ``reviewer`` is the task when it exists already. A review chain reads it before it saves its plan, so that the plan
        names the reviewer that will really run and nothing is saved when none could: same errors as ``request_review``."""
        author = self._services.tasks.get_task(task_id)
        attempt = author["attempt"]
        if author["state"] != "submitted":
            raise _conflict(f"Task {task_id} is {author['state']}; a review is asked for a submitted task",
                            "author_not_submitted", task_id=task_id, status=author["state"])
        result = self._result(task_id, attempt)
        if result is None:
            raise _conflict(f"Task {task_id} has no result of attempt {attempt} to review", "no_result",
                            task_id=task_id, attempt=attempt)
        group_id = author["group_id"]
        for number in range(1, MAX_REVIEW_ROUNDS + 1):
            candidate = review_task_id(task_id, attempt, number)
            found = self._existing(candidate, task_id, group_id)
            if found is None:
                break
            if found["state"] != "cancelled":      # a cancelled reviewer is replaced by the next round; any other is returned
                return author, result, candidate, found
        else:
            raise _conflict(f"Task {task_id} has {MAX_REVIEW_ROUNDS} cancelled reviews for attempt {attempt}",
                            "too_many_reviews", task_id=task_id, attempt=attempt)
        if self._services.tasks.get_group(group_id).get("lifecycle_state") == "closed":
            raise _conflict(f"Group {group_id} is closed; it is not reopened for a review", "group_closed",
                            task_id=task_id, group_id=group_id)
        return author, result, candidate, None
