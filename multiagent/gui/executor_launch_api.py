# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Token-protected, explicitly approved launches from "Single session"."""
from __future__ import annotations

import json
import re
from uuid import uuid4

import anyio
from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, StrictInt, StrictStr

from ..executors.effort_levels import valid_model_shape
from ..executors.recipe import RECIPE_ID_PREFIX
from ..services import tasks as task_services
from ..services.chat_context import ChatContextServices
from ..services.errors import INVALID_REQUEST, ServiceError
from ..services.executor_progress import MAX_TOKENS, PROGRESS_EVENT, STEP_CODES, UNKNOWN
from ..services.executors import ROUTING_EVENT
from ..services.limits import LIMIT_REASONS, limit_notice
from ..services.review_requests import MAX_REVIEW_ROUNDS, REVIEW_REQUIRES, review_task_id
from ..services.session_titles import short_title, task_title
from ..tasks.envelopes import result_ref
from .launch_click import launch_click

_EXECUTORS = frozenset({"claude_cli", "codex_cli", "copilot_cli", "antigravity_cli"})
_SESSION_SOURCES = {"claude_cli": "claude", "codex_cli": "codex", "copilot_cli": "copilot",
                    "antigravity_cli": "antigravity"}
# GUI5-T39c: every launch makes its own group «GuiExec-<ref>» with one task «gui-executor-<ref>» (see ``launch`` below).
LAUNCH_GROUP_PREFIX = "GuiExec-"
LAUNCH_LIST_DEFAULT = 50
LAUNCH_LIST_MAX = 100
REVIEW_ACTOR = "user:operator"      # ORQ-T71b: who the token holder is for the services; never taken from the request
_AUTHOR_ID = re.compile(r"^gui-executor-[0-9a-f]{32}$")


class PreviousChatBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: StrictStr = Field(pattern=r"^gui-executor-[0-9a-f]{32}$")
    mode: StrictStr = Field(pattern=r"^(summary|full)$")
    text: StrictStr = Field(min_length=1, max_length=24000)
    expected_revision: StrictInt = Field(ge=1)


class ExecutorLaunchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task: str = Field(min_length=1, max_length=4000)
    executor_id: str = Field(min_length=0, max_length=64)
    model: str | None = Field(default=None, max_length=128)
    effort: str | None = Field(default=None, max_length=32)
    confirmed: StrictBool = False
    approval_id: StrictStr | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{16,64}$")
    accept_quota_warning: StrictBool = False
    # GUI5-T26: the registered project folder the app works in; checked live before any task is made.
    folder_id: str | None = Field(default=None, min_length=1, max_length=64)
    # GUI5-T39a: the name the page gives this launch (32 lowercase hex), so it can read the task while this POST is still
    # open. Only a name: it grants nothing, and a name already used is refused before anything is made.
    launch_ref: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    follow_up_of: str | None = Field(default=None, pattern=r"^gui-executor-[0-9a-f]{32}$")
    follow_up_mode: str = Field(default="resume", pattern=r"^(resume|new_session)$")
    previous_chat: PreviousChatBody | None = None


class ExecutorReviewBody(BaseModel):
    """ORQ-T71b: ask another app (or the same app with another model) to review the result of a launch."""
    model_config = ConfigDict(extra="forbid")

    executor_id: str = Field(min_length=1, max_length=64)
    model: str | None = Field(default=None, max_length=128)
    effort: str | None = Field(default=None, max_length=32)
    # The name the page gives this launch, as in ``ExecutorLaunchBody``. The reviewer's id comes from the author's, so it
    # is only checked for its shape here; it grants nothing and names nothing.
    launch_ref: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    confirmed: StrictBool = False
    approval_id: StrictStr | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{16,64}$")
    analyze: StrictBool = False
    rounds: StrictInt = Field(default=0, ge=0, le=5)
    accept_quota_warning: StrictBool = False


class ExecutorReviewDecisionBody(BaseModel):
    """ORQ-T71b: the person's decision on the author, with the reviewer's result in view. No actor: it is the token holder."""
    model_config = ConfigDict(extra="forbid")

    action: str = Field(pattern=r"^(accept|request_changes)$")
    expected_revision: StrictInt = Field(ge=1)       # the author's revision the page showed
    cause: str = Field(default="", max_length=500)


class ExecutorSeenWarning(BaseModel):
    """SEC-T14: the quota warning that was on the person's screen, as the launch status gave it."""
    model_config = ConfigDict(extra="forbid")

    task_id: StrictStr = Field(min_length=1, max_length=128)
    attempt_seq: StrictInt
    pause_seq: StrictInt | None
    round: StrictInt
    remaining_percent: StrictFloat | None = Field(ge=0, le=100)


class ExecutorChainContinueBody(BaseModel):
    """ORQ-T73a: the person accepts, in the chat, the quota warning that stopped one step of a review chain."""
    model_config = ConfigDict(extra="forbid")

    confirmed: StrictBool = False
    approval_id: StrictStr | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{16,64}$")
    seen: ExecutorSeenWarning | None = None


def _launch_ref_used() -> ServiceError:
    return ServiceError("launch_ref_used", "This launch reference was already used; nothing was started.", status=409,
                        details={"field": "launch_ref"})


def _task_exists(services, task_id: str) -> bool:
    try:
        services.tasks.get_task(task_id)
    except ServiceError as exc:
        if exc.status == 404:
            return False
        raise
    return True


def add_executor_launch_routes(api: APIRouter, services) -> None:
    def _executor_label(executor_id: object) -> str | None:
        """EXA-T21c: the name of a CLI recipe for the chat and the history; its id once the recipe is gone. None for any app of
        the house (the page already knows their names). The recipes are read at each call, never kept."""
        if not isinstance(executor_id, str) or not executor_id.startswith(RECIPE_ID_PREFIX):
            return None
        try:
            return services.cli_recipes.name_of(executor_id)
        except ServiceError:
            return executor_id

    def _changes(task_id: str) -> list[dict]:
        with services.tasks.store.db.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT seq, cause, created_at FROM team_events WHERE task_id=? AND type=? ORDER BY seq",
                (task_id, "task.changes_requested"))]

    def _progress(task_id: str, attempt: object) -> dict | None:
        """UX-T17b: the last ``executor.progress`` of the attempt in course, as ``{step, tokens_in, tokens_out, at}``, or None.

        Read only. The step is one code of the closed list and the tokens are whole numbers in range; anything else is
        passed on as ``unknown`` or null, never as it came. The event's own fields are never copied.
        """
        def _tokens(value: object) -> int | None:
            return value if type(value) is int and 0 <= value <= MAX_TOKENS else None

        with services.tasks.store.db.connect() as conn:
            rows = conn.execute("SELECT payload_json, created_at FROM team_events WHERE task_id=? AND type=? ORDER BY seq DESC",
                                (task_id, PROGRESS_EVENT))
            for row in rows:
                try:
                    payload = json.loads(row["payload_json"])
                except ValueError:
                    continue
                if not isinstance(payload, dict) or payload.get("attempt") != attempt:
                    continue
                step = payload.get("step")
                return {"step": step if step in STEP_CODES else UNKNOWN,
                        "tokens_in": _tokens(payload.get("tokens_in")), "tokens_out": _tokens(payload.get("tokens_out")),
                        "at": row["created_at"]}
        return None

    def _review_status(task_id: str, task: dict) -> dict | None:
        """ORQ-T71b: ``{task_id, state, executor_id, verdict}`` of the author's latest reviewer, ``{reviews: <author>}`` on a
        reviewer, else None. Read only. The reviewer of attempt N is ``<author>-review-N``; it counts only when it depends on
        the author with ``requires="submitted"``, as ORQ-T71a makes it."""
        reviewer = _newest_reviewer(task_id, task)
        if reviewer is not None:
            reviewer_id = reviewer["id"]
            try:
                verdict = services.envelopes.get_result(reviewer_id).get("verdict") or None
            except ServiceError as exc:
                if exc.status != 404:
                    raise
                verdict = None
            with services.tasks.store.db.connect() as conn:
                row = conn.execute("SELECT ref FROM team_events WHERE task_id=? AND type=? ORDER BY seq DESC LIMIT 1",
                                   (reviewer_id, ROUTING_EVENT)).fetchone()
            return {"task_id": reviewer_id, "state": reviewer["state"],
                    "executor_id": row["ref"] if row else None, "verdict": verdict}
        for dep in task.get("depends_on") or ():
            if dep.get("requires") == REVIEW_REQUIRES and re.fullmatch(
                    re.escape(str(dep.get("task_id"))) + r"-review-[0-9]+(-[0-9]+)?", task_id):
                return {"reviews": dep["task_id"]}
        return None

    def _newest_reviewer(task_id: str, author: dict, *, current_only: bool = False) -> dict | None:
        """The newest reviewer of the latest attempt that has one (a cancelled one is followed by ``-2``, ``-3``…).

        ``current_only``: look at the author's current attempt only, never at an older one (the routes that launch or decide)."""
        current = author.get("attempt") or 0
        for number in range(current, current - 1 if current_only else 0, -1):
            found = None
            for round_ in range(1, MAX_REVIEW_ROUNDS + 1):
                try:
                    reviewer = services.tasks.get_task(review_task_id(task_id, number, round_))
                except ServiceError as exc:
                    if exc.status == 404:
                        break
                    raise
                if not _reviews(reviewer, task_id, author):
                    break
                found = reviewer
            if found is not None:
                return found
        return None

    def _review_started(reviewer: dict) -> bool:
        return (reviewer["state"] != "open" or reviewer["attempt"] > 0
                or bool((reviewer.get("continuity") or {}).get("hold")))

    def _started_review(task_id: str, reviewer: dict, response: Response) -> dict:
        """The answer for a reviewer that already runs, waits or delivered: its status; nothing is launched or saved."""
        if reviewer["state"] == "running":
            response.status_code = 202
        return {"task_id": reviewer["id"], "author_task_id": task_id, "created": False, "launch": None,
                "status": launch_status(reviewer["id"]), "limit": None}

    def _reviews(reviewer: dict, author_id: str, author: dict) -> bool:
        return reviewer["group_id"] == author["group_id"] and any(
            dep["task_id"] == author_id and dep["requires"] == REVIEW_REQUIRES for dep in reviewer["depends_on"])

    def launch_status(task_id: str):
        status = services.executors.status(task_id)
        all_results = services.envelopes.list_results(task_id, latest_only=False)
        results = all_results[:1]
        latest = results[0] if results else None
        if latest is None:
            status["latest_result"] = None
        else:
            result = {key: latest[key] for key in ("summary", "attempt", "ref")}
            full = services.envelopes.get_result(latest["task_id"], attempt=latest["attempt"])
            optional = {key: full[key] for key in ("verdict", "risks", "usage", "paths") if full.get(key)}
            if optional:
                result.update(task_id=full["task_id"], **optional)
            status["latest_result"] = result
        for session in status["task"]["sessions"]:
            source = _SESSION_SOURCES.get(session.get("executor_id"))
            session["readable"] = False
            if source and session.get("session_id"):
                try:
                    services.sessions.get_session(f"{source}:{session['session_id']}")
                except ServiceError:
                    pass
                else:
                    session["readable"] = True
        # GUI5-T39b: what the person asked for, so the chat of this launch can be opened again from its address: the title
        # (a short one from the text when the task kept the old fixed title), the text, and the app, model and effort of
        # the last attempt's routing. Read only: nothing is written, and the text goes into no event.
        task = services.tasks.get_task(status["task"]["task_id"])
        routings = status["task"].get("routings") or []
        routing = routings[-1] if routings else {}
        continuity = status["task"].get("continuity") or {}
        status["request"] = {"title": task_title(task), "objective": task.get("objective") or "",
                             "executor_id": routing.get("executor_id"), "model": routing.get("model"),
                             "effort": routing.get("effort"), "folder_id": continuity.get("folder_id"),
                             "executor_label": _executor_label(routing.get("executor_id"))}
        # UX-T17b: the step the app is on now (read only; null when the app gives none), for the line of the chat.
        status["progress"] = _progress(task_id, task.get("attempt"))
        status["review"] = _review_status(task_id, task)      # ORQ-T71b: the reviewer of this task, or whom it reviews
        status["chain"] = services.review_chain.status(task_id)
        parent = services.review_chain._author_of(task_id)
        if parent:
            parent_chain = services.review_chain.status(parent)
            if parent_chain and parent_chain["analysis_task_id"] == task_id:
                status["review"] = {"analyzes": parent,
                                    "review": parent_chain["plan"]["reviewer"]["task_id"]}
        changes = _changes(task_id)
        turns = [{"by": "person", "text": task.get("objective") or "", "at": task["created_at"]}]
        attempts = {item.get("attempt"): item for item in status["task"]["attempts"]}
        # Results come newest first. A change belongs before the following attempt.
        for result in reversed(all_results):
            if result["attempt"] > 1 and changes:
                change = changes.pop(0)
                turns.append({"by": "person", "text": change["cause"], "at": change["created_at"]})
            turns.append({"by": "app", "attempt": result["attempt"],
                          "outcome": attempts.get(result["attempt"], {}).get("outcome") or "submitted",
                          "summary": result["summary"], "at": result["created_at"]})
        turns.extend({"by": "person", "text": change["cause"], "at": change["created_at"]}
                     for change in changes)
        status["turns"] = turns
        return status

    def _routing(executor_id: str, model: str | None, effort: str | None) -> tuple[str | None, str | None]:
        """The app, model and effort of a launch, checked before any group or task exists: ``(model, effort)`` stripped."""
        if executor_id not in _EXECUTORS and executor_id not in services.cli_recipes.ids():
            # EXA-T21c: the four apps and the ids of the recipes the person saved. Whether a recipe is on, paused or valid is
            # decided by ``run_task`` as for any app (it refuses with the reason; this route cancels the task it made).
            raise ServiceError(INVALID_REQUEST, "Unknown executor", status=422,
                               details={"field": "executor_id", "executor_id": executor_id})
        if executor_id.startswith(RECIPE_ID_PREFIX):
            services.cli_recipes.require_valid(executor_id)     # EXA-T21c: a recipe that is not valid makes no task
        stripped = model.strip() if model is not None else None
        effort = effort.strip() if effort is not None else None
        if model is not None and not stripped:
            raise ServiceError(INVALID_REQUEST, "model must not be empty", status=422, details={"field": "model"})
        if effort is not None and not effort:
            raise ServiceError(INVALID_REQUEST, "effort must not be empty", status=422, details={"field": "effort"})
        if stripped is not None and not valid_model_shape(stripped):
            # EXA-T20d: the shape of a model is checked before the group and the task exist, so a bad one leaves nothing.
            raise ServiceError(INVALID_REQUEST, "model has the wrong shape", status=422, details={"field": "model"})
        if executor_id == "copilot_cli" and not stripped:
            raise ServiceError("model_required", "Copilot CLI requires an explicit model.", status=422,
                               details={"executor_id": executor_id})
        return stripped, effort

    async def _start(task_id: str, executor_id: str, model: str | None, effort: str | None, accept_quota_warning: bool,
                     *, only_unstarted: bool = False, keep_quota_paused: bool = False):
        """Launch a task this route made and return the outcome. A refusal cancels only that task and reaches the page.

        ``only_unstarted`` (the reviewer): when the start fails, the task is read again; one that another request started
        in the meantime is left alone and the answer is None (its status is the answer), never a refusal.

        ``keep_quota_paused`` (ORQ-T73b, the first reviewer of a review chain): a reviewer that did not start because its
        app is under its pause floor is not cancelled. It stays paused with its own hold, so the person's click in the chat
        («Accept the warning and go on») relaunches it; the answer is the same 409 ``limit_reached``. Any other
        refusal still cancels it."""
        try:
            result = await anyio.to_thread.run_sync(lambda: services.executors.run_task(
                task_id, executor_id, model, effort, actor="user:operator",
                accept_quota_warning=accept_quota_warning))
        except ServiceError as exc:
            # A refused launch (disabled executor, quota floor, agy busy) leaves no open task behind; the refusal and
            # its reason still reach the page unchanged.
            if only_unstarted:
                now = services.tasks.get_task(task_id)
                if now["state"] != "open" or now["attempt"] > 0:
                    return None
            try:
                services.tasks.transition(task_id, "cancel", actor="user:operator",
                                          cause=f"executor launch refused: {exc.code}")
            except ServiceError:
                pass
            reason = str(exc.details.get("reason") or exc.details.get("code") or "")
            if reason in LIMIT_REASONS or "quota" in reason:
                raise ServiceError(exc.code, exc.message, status=exc.status,
                                   details={**exc.details, "limit": limit_notice(services, executor_id)}) from exc
            raise
        if isinstance(result, dict) and result.get("outcome") == "waiting_turn":
            # PAR-T03: no place for this launch now. The single-session task is born here and nothing started, so it is
            # retired instead of left open; the page is told why and the person launches again when a place frees.
            try:
                services.tasks.transition(task_id, "cancel", actor="user:operator", cause="executor launch waiting for a turn")
            except ServiceError:
                pass
            waiting = dict(result.get("waiting") or {})
            raise ServiceError("waiting_turn", f"No free place now: {waiting.get('reason') or 'concurrency limit reached'}. "
                               "Nothing was started; launch again when a running session ends.", status=409,
                               details={"reason": "waiting_turn", "waiting": waiting, "task_id": None})
        if isinstance(result, dict) and str(result.get("reason") or "") in LIMIT_REASONS:
            raise ServiceError("limit_reached", "Executor limit reached.", status=409,
                               details={"limit": limit_notice(services, executor_id)})
        if isinstance(result, dict) and result.get("outcome") == "quota_exhausted" and any(
            str(note).startswith("not_started:") for note in result.get("notes") or []
        ):
            notes = [str(note) for note in result.get("notes") or []]
            if not (keep_quota_paused and "not_started: quota under the pause floor" in notes):
                try:
                    services.tasks.transition(task_id, "cancel", actor="user:operator",
                                              cause="executor launch refused: limit_reached")
                except ServiceError:
                    pass
            raise ServiceError("limit_reached", "Executor limit reached.", status=409,
                               details={"task_id": task_id,
                                        "limit": limit_notice(services, executor_id,
                                                              retry_at=(result.get("hold") or {}).get("reset_at"))})
        return result

    async def _executor_ready(executor_id: str, model: str | None) -> None:
        # Read-only checks shared by a new launch, a follow-up and a review. A model
        # rejected by a closed catalog must not spend the person's approval.
        def check():
            descriptor, _, _ = services.executors._executor(executor_id)
            services.executors._check_model(executor_id, descriptor, model, REVIEW_ACTOR)
        await anyio.to_thread.run_sync(check)

    async def _folder_scope(executor_id: str, folder_id: str | None) -> list[str]:
        if folder_id is None:
            return []
        # A registered folder is checked live before every launch or follow-up. Only the person can set write access.
        folder = await anyio.to_thread.run_sync(
            lambda: services.executors.project_folder_workdir(executor_id, folder_id))
        return ["."] if folder.get("permission") == "write" else []

    async def _follow_up(body: ExecutorLaunchBody, task: str, response: Response):
        task_id = body.follow_up_of
        if len(task) > 500:
            raise ServiceError("follow_up_too_long", "A follow-up is limited to 500 characters.",
                               status=422, details={"limit": 500})
        if body.launch_ref is not None or body.folder_id is not None:
            raise ServiceError(INVALID_REQUEST, "A follow-up cannot change its launch or folder.",
                               status=422, details={"field": "launch_ref" if body.launch_ref else "folder_id"})
        try:
            current = services.tasks.get_task(task_id)
        except ServiceError as exc:
            if exc.status == 404:
                raise ServiceError("not_found", "Launch not found.", status=404) from exc
            raise
        if current["group_id"] != LAUNCH_GROUP_PREFIX + task_id.removeprefix("gui-executor-"):
            raise ServiceError("not_found", "Launch not found.", status=404)
        state = current["state"]
        if body.follow_up_mode == "new_session":
            if state != "needs_changes":
                raise ServiceError("follow_up_not_ready", "No follow-up awaits a new session.",
                                   status=409, details={"status": current["status"]})
            changes = _changes(task_id)
            if not changes or changes[-1]["cause"] != task:
                raise ServiceError("follow_up_not_ready", "The pending follow-up text differs.",
                                   status=409, details={"status": current["status"]})
        elif state != "submitted":
            code = "follow_up_busy" if state in {"needs_changes", "running"} else "follow_up_not_ready"
            raise ServiceError(code, "This launch cannot take a follow-up now.",
                               status=409, details={"status": current["status"]})
        route_status = services.executors.status(task_id)["task"]
        routes = route_status.get("routings") or []
        if not routes:
            raise ServiceError("follow_up_not_ready", "This launch has no previous routing.",
                               status=409, details={"status": current["status"]})
        route = routes[-1]
        executor_id, model, effort = (route.get(key) for key in ("executor_id", "model", "effort"))
        for field, supplied, previous in (("executor_id", body.executor_id, executor_id),
                                          ("model", body.model, model), ("effort", body.effort, effort)):
            if supplied and supplied.strip() != (previous or ""):
                raise ServiceError(INVALID_REQUEST, "A follow-up cannot change its routing.",
                                   status=422, details={"field": field})
        folder_id = (current.get("continuity") or {}).get("folder_id")
        file_scope = await _folder_scope(executor_id, folder_id)
        await _executor_ready(executor_id, model)
        async with launch_click(services, body.approval_id, operation="follow_up_" + body.follow_up_mode,
                                task_id=task_id, fields={"body": body.model_dump(exclude={"approval_id"}),
                                "task": task, "author_revision": current["revision"], "author_state": state,
                                "author_attempt": current["attempt"], "route": route, "folder_id": folder_id,
                                "file_scope": file_scope}):
            return await _run_follow_up(body, task, response, task_id, executor_id, model, effort)

    async def _run_follow_up(body, task, response, task_id, executor_id, model, effort):
        if body.follow_up_mode == "resume":
            try:
                services.tasks.transition(task_id, "request_changes", actor="user:operator", cause=task)
            except ServiceError as exc:
                if exc.status == 409 and services.tasks.get_task(task_id)["state"] in {"needs_changes", "running"}:
                    raise ServiceError("follow_up_busy", "This launch already has a follow-up.",
                                       status=409) from exc
                raise
        try:
            if body.follow_up_mode == "resume":
                result = await anyio.to_thread.run_sync(
                    lambda: services.executors.resume_task(task_id, actor="user:operator"))
            else:
                result = await anyio.to_thread.run_sync(
                    lambda: services.executors.run_task(
                        task_id, executor_id, model, effort, actor="user:operator",
                        accept_quota_warning=body.accept_quota_warning))
        except ServiceError as exc:
            if body.follow_up_mode == "resume" and exc.code in {
                    "no_stored_session", "session_retired", "session_open_in_app"}:
                raise ServiceError("resume_unavailable", "This session cannot be resumed.",
                                   status=409, details={"reason": exc.code}) from exc
            if body.follow_up_mode == "new_session" and exc.status == 409:
                if services.tasks.get_task(task_id)["state"] == "running":
                    raise ServiceError("follow_up_busy", "This launch already has a follow-up.",
                                       status=409) from exc
            raise
        if isinstance(result, dict) and result.get("outcome") == "running":
            response.status_code = 202
        return {"task_id": task_id, "launch": result, "status": launch_status(task_id),
                "limit": (limit_notice(services, executor_id,
                                       retry_at=(result.get("hold") or {}).get("reset_at"))
                          if isinstance(result, dict) and result.get("outcome") == "quota_exhausted" else None)}

    @api.post("/executors/launch")
    async def launch(body: ExecutorLaunchBody, response: Response):
        task = body.task.strip()
        if not task:
            raise ServiceError(INVALID_REQUEST, "task must not be empty", status=422, details={"field": "task"})
        if body.follow_up_of is None and not body.executor_id:
            raise ServiceError(INVALID_REQUEST, "executor_id must not be empty", status=422,
                               details={"field": "executor_id"})
        if body.confirmed is not True:
            raise ServiceError("confirmation_required", "Confirm the executor, model and quota before launching.",
                               status=409, details={"field": "confirmed"})
        if body.follow_up_of is not None:
            if body.previous_chat is not None:
                raise ServiceError(INVALID_REQUEST, "previous_chat requires a new launch", status=422,
                                   details={"field": "previous_chat"})
            return await _follow_up(body, task, response)
        if body.follow_up_mode != "resume":
            raise ServiceError(INVALID_REQUEST, "follow_up_mode requires follow_up_of", status=422,
                               details={"field": "follow_up_mode"})
        model, effort = _routing(body.executor_id, body.model, body.effort)

        continuity: dict[str, str] = {"mode": "manual"}
        file_scope: list[str] = []
        if body.folder_id is not None:
            file_scope = await _folder_scope(body.executor_id, body.folder_id)
            continuity["folder_id"] = body.folder_id

        await _executor_ready(body.executor_id, model)
        if body.previous_chat is not None:
            continuity["previous_chat"] = ChatContextServices(services).check_previous_chat(
                body.previous_chat.model_dump(), body.executor_id, model)
        if body.launch_ref is not None and _task_exists(services, "gui-executor-" + body.launch_ref):
            raise _launch_ref_used()
        async with launch_click(services, body.approval_id, operation="new", task_id="",
                                fields={"body": body.model_dump(exclude={"approval_id"}), "task": task,
                                        "model": model, "effort": effort, "file_scope": file_scope,
                                        "folder_id": body.folder_id}):
            return await _run_new(body, task, response, model, effort, continuity, file_scope)

    async def _run_new(body, task, response, model, effort, continuity, file_scope):
        identity = body.launch_ref or uuid4().hex   # GUI5-T39a: the page's name for this launch, else a random one
        group_id = "GuiExec-" + identity
        task_id = "gui-executor-" + identity
        title = short_title(task) or "Single session with executor"  # GUI5-T31a: the person's own words, short
        if body.launch_ref is not None and _task_exists(services, task_id):
            raise _launch_ref_used()
        try:
            services.tasks.create_group(group_id, title, actor="user:operator", authorized=True)
        except ServiceError as exc:
            # GUI5-T39a: the group is made in one transaction that checks it is new, so a name used before (or by two POSTs
            # at once) is refused here and nothing is created, started or changed.
            if body.launch_ref is not None and exc.status == 409:
                raise _launch_ref_used() from exc
            raise
        services.tasks.create_task(group_id, task_id, title, actor="user:operator",
                                   objective=task, continuity=continuity, file_scope=file_scope)
        if body.previous_chat is not None:
            try:
                ChatContextServices(services).store_previous_chat(
                    body.previous_chat.text, continuity["previous_chat"])
            except ServiceError:
                services.tasks.transition(task_id, "cancel", actor="user:operator",
                                          cause="previous chat context was not saved")
                raise
        result = await _start(task_id, body.executor_id, model, effort, body.accept_quota_warning)
        status = launch_status(task_id)
        if isinstance(result, dict) and result.get("outcome") == "running":
            response.status_code = 202
        return {"task_id": task_id, "launch": result, "status": status,
                "limit": (limit_notice(services, body.executor_id,
                                       retry_at=(result.get("hold") or {}).get("reset_at"))
                          if isinstance(result, dict) and result.get("outcome") == "quota_exhausted" else None)}

    def _launch_author(task_id: str) -> dict:
        """The task of a launch of this page (``gui-executor-<hex>`` in its own ``GuiExec-<hex>`` group), else 404."""
        missing = ServiceError("not_found", "Launch not found.", status=404)
        if not _AUTHOR_ID.fullmatch(task_id):
            raise missing
        try:
            task = services.tasks.get_task(task_id)
        except ServiceError as exc:
            if exc.status == 404:
                raise missing from exc
            raise
        if task["group_id"] != LAUNCH_GROUP_PREFIX + task_id.removeprefix("gui-executor-"):
            raise missing
        return task

    @api.post("/executors/launch/{task_id}/review")
    async def request_launch_review(task_id: str, body: ExecutorReviewBody, response: Response):
        """ORQ-T71b: have another app review the result of a launch. The person's click, with the token.

        Makes (ORQ-T71a) and launches the reviewer, read only, in the author's group, and answers its status. The reviewer
        must be another app, or the same app with another model: the same pair is a 422 ``same_model_review`` and makes
        nothing. A reviewer that already ran or runs is not launched again (``launch`` is null). A refusal cancels only the
        reviewer; the author stays ``submitted``. Nothing here decides the review: that is ``.../review/decision``."""
        if body.confirmed is not True:
            raise ServiceError("confirmation_required", "Confirm the executor, model and quota before launching.",
                               status=409, details={"field": "confirmed"})
        if body.rounds and not body.analyze:
            raise ServiceError(INVALID_REQUEST, "Automatic rounds require an analyzed review chain.", status=422,
                               details={"field": "analyze"})
        author = _launch_author(task_id)
        model, effort = _routing(body.executor_id, body.model, body.effort)
        reviewer = _newest_reviewer(task_id, author, current_only=True) if author["attempt"] else None
        if reviewer is not None and reviewer["state"] != "cancelled" and _review_started(reviewer):
            return _started_review(task_id, reviewer, response)
        routes = services.executors.status(task_id)["task"].get("routings") or []
        if routes and (routes[-1].get("executor_id"), routes[-1].get("model") or None) == (body.executor_id, model or None):
            raise ServiceError("same_model_review", "Pick another app, or another model, to review this result.",
                               status=422, details={"field": "model", "executor_id": body.executor_id})
        file_scope = await _folder_scope(body.executor_id, (author.get("continuity") or {}).get("folder_id"))
        # What is known before a task exists (app off, not activated, paused, without adapter) is refused here with the
        # error ``run_task`` gives, so nothing is created: the reviewer's id is fixed per attempt and a cancelled one could
        # never be asked again. Quota and a busy agy are only known by the start itself, which cancels the reviewer; but a
        # chain keeps a reviewer that its app paused under the pause floor, for the person's click (ORQ-T73b).
        await _executor_ready(body.executor_id, model)
        if body.analyze and not services.review_requests.enforces_read_only(body.executor_id):
            raise ServiceError("no_read_only", "This executor cannot enforce a read-only review.", status=409)
        # SEC-T14: what the chain's plan will freeze (the folder with its path and permission, the continuity and the two
        # quota settings) is read once: the click is bound to it and the plan keeps that, not a second reading. And what
        # would be refused after the click is refused here, so no click is asked or spent for it; it is checked again after.
        def ready():
            if not body.analyze:
                services.review_chain.check_plain_review(task_id)
                return None
            terms = services.review_chain.terms(task_id)
            services.review_chain.check_plan(task_id, review_task_id(task_id, author["attempt"]), body.executor_id, model,
                                             rounds=body.rounds, confirmed=terms)
            return terms

        terms = await anyio.to_thread.run_sync(ready)
        async with launch_click(services, body.approval_id, operation="review_chain" if body.analyze else "review",
                                task_id=task_id, fields={"body": body.model_dump(exclude={"approval_id"}),
                                "author_revision": author["revision"], "author_state": author["state"],
                                "author_attempt": author["attempt"], "author_id": task_id,
                                "reviewer_id": review_task_id(task_id, author["attempt"]),
                                "route": routes[-1] if routes else None, "model": model, "effort": effort,
                                "folder_id": (author.get("continuity") or {}).get("folder_id"),
                                "file_scope": file_scope, "terms": terms}):
            return await _run_review(task_id, body, response, author, model, effort, terms)

    async def _run_review(task_id, body, response, author, model, effort, terms):
        if body.analyze:
            services.review_chain.plan(task_id, review_task_id(task_id, author["attempt"]),
                                       body.executor_id, model, actor=REVIEW_ACTOR, confirmed_ref=body.launch_ref,
                                       rounds=body.rounds, confirmed=terms)
            if not services.review_requests.enforces_read_only(body.executor_id):
                services.review_chain.stop_reason(task_id, "no_read_only")
                raise ServiceError("no_read_only", "This executor cannot enforce a read-only review.", status=409)
            asked = services.review_requests.request_review(task_id, actor=REVIEW_ACTOR)
        else:
            asked = services.review_chain.request_plain_review(task_id, actor=REVIEW_ACTOR)
        made = services.tasks.get_task(asked["review_task_id"])
        # SEC-T14: another request started it after this click. It is answered as it is: launched once, by that request, and
        # when it started before ``plan`` no chain was saved for this click.
        if _review_started(made):
            return _started_review(task_id, made, response)
        try:
            result = await _start(asked["review_task_id"], body.executor_id, model, effort, body.accept_quota_warning,
                                  only_unstarted=True, keep_quota_paused=body.analyze)
        except ServiceError as exc:
            if body.analyze:
                services.review_chain.stop_reason(task_id, "start_refused", exc.code)
            raise
        if body.analyze and services.tasks.get_task(asked["review_task_id"])["attempt"] == 0:
            services.review_chain.stop_reason(task_id, "start_refused")
        if (isinstance(result, dict) and result.get("outcome") == "running") or (
                result is None and services.tasks.get_task(asked["review_task_id"])["state"] == "running"):
            response.status_code = 202
        return {"task_id": asked["review_task_id"], "author_task_id": task_id, "created": asked["created"],
                "launch": result, "status": launch_status(asked["review_task_id"]),
                "limit": (limit_notice(services, body.executor_id, retry_at=(result.get("hold") or {}).get("reset_at"))
                          if isinstance(result, dict) and result.get("outcome") == "quota_exhausted" else None)}

    @api.post("/executors/launch/{task_id}/review/decision")
    def decide_launch_review(task_id: str, body: ExecutorReviewDecisionBody):
        """ORQ-T71b: the person's decision on the author once the reviewer has answered; the token holder is the actor.

        ``accept`` accepts the reviewer and then the author. ``request_changes`` accepts the reviewer (its work was read)
        and sends the author back with the reviewer's result as feedback for its next attempt (ORQ-T68). Each step is its
        own review event: if the second fails, the answer says the reviewer was accepted (``reviewer_accepted``) and the
        first is not undone. A stale ``expected_revision`` (the author's) is a 409 before anything changes."""
        author = _launch_author(task_id)
        cause = body.cause.strip()
        if body.action == "request_changes" and not cause:
            raise ServiceError(INVALID_REQUEST, "Asking for changes needs the observations in cause", status=422,
                               details={"field": "cause"})
        reviewer = _newest_reviewer(task_id, author, current_only=True)
        if reviewer is None or reviewer["state"] not in {"submitted", "accepted"} or author["state"] != "submitted":
            raise ServiceError("invalid_state", "There is no finished review to decide on.", status=409,
                               details={"reason": "review_not_ready", "task_id": task_id,
                                        "review_task_id": reviewer["id"] if reviewer else None})
        if author["revision"] != body.expected_revision:
            raise ServiceError("invalid_state", "The task changed since it was shown; read it again.", status=409,
                               details={"reason": "stale_revision", "revision": author["revision"]})
        reviewer_id = reviewer["id"]
        refs: list[str] = []
        if body.action == "request_changes":
            try:
                refs = [result_ref(reviewer_id, services.envelopes.get_result(reviewer_id)["attempt"])]
            except ServiceError as exc:
                if exc.status != 404:
                    raise
                raise ServiceError("invalid_state", "The review has no result to send back.", status=409,
                                   details={"reason": "review_not_ready", "review_task_id": reviewer_id}) from exc
            chain = services.review_chain.status(task_id)
            if chain and chain.get("analysis_result"):
                analysis = chain["analysis_result"]
                refs.append(result_ref(chain["analysis_task_id"], analysis["attempt"]))
        if reviewer["state"] == "submitted":
            task_services.review_task(services.tasks, reviewer_id, "accept", actor=REVIEW_ACTOR,
                                      expected_revision=reviewer["revision"])
        try:
            task_services.review_task(services.tasks, task_id, body.action, actor=REVIEW_ACTOR, cause=cause,
                                      expected_revision=body.expected_revision, result_refs=refs)
        except ServiceError as exc:
            raise ServiceError(exc.code, exc.message, status=exc.status,
                               details={**exc.details, "reviewer_accepted": True, "review_task_id": reviewer_id}) from exc
        return {"task_id": task_id, "review_task_id": reviewer_id, "action": body.action, "status": launch_status(task_id)}

    @api.post("/executors/launch/{task_id}/chain/stop")
    def stop_launch_chain(task_id: str):
        _launch_author(task_id)
        return services.review_chain.stop(task_id)

    @api.post("/executors/launch/{task_id}/chain/continue", status_code=202)
    async def continue_launch_chain(task_id: str, body: ExecutorChainContinueBody):
        """ORQ-T73a: accept the quota warning that stopped one step of the chain and launch that step once.

        The person's one-use click (SEC-T09) is bound to this stop: the author's revision, the round, the paused task,
        its attempt, its pause, the step and the band; a click asked for another stop continues nothing. A chain that
        does not wait for a quota warning is refused before any click is asked or spent. The work is the chain's
        ``continue_after_quota_warning``, which checks the same stop again under the chain's lock.

        SEC-T14: with ``seen`` (the warning on the screen) another warning than the one of now is a 409
        ``chain_step_changed`` before the click, and so is everything else that could not start."""
        author = _launch_author(task_id)
        if body.confirmed is not True:
            raise ServiceError("confirmation_required", "Confirm before accepting the quota warning.", status=409,
                               details={"field": "confirmed"})
        chain = services.review_chain.status(task_id)
        if chain is None:
            raise ServiceError("chain_not_found", "This launch has no review chain.", status=404)
        warning = chain.get("quota_warning")
        if chain["step"] != "waiting_person" or warning is None:
            raise ServiceError("chain_not_waiting", "This chain is not waiting for a quota warning.", status=409,
                               details={"stop": chain["stop"]})
        expected = {"task_id": warning["task_id"], "attempt_seq": warning["attempt_seq"],
                    "pause_seq": warning["pause_seq"], "round": chain["round"],
                    "remaining_percent": chain["quota_remaining_percent"]}
        if body.seen is not None and body.seen.model_dump() != expected:
            raise ServiceError("chain_step_changed", "The stop changed since it was shown; read it again.", status=409,
                               details={"stop": chain["stop"]})
        await anyio.to_thread.run_sync(lambda: services.review_chain.check_continue(task_id, expected=expected))
        async with launch_click(services, body.approval_id, operation="chain_continue", task_id=task_id,
                                fields={"author_revision": author["revision"], "round": chain["round"],
                                        "paused_task_id": warning["task_id"], "attempt_seq": warning["attempt_seq"],
                                        "pause_seq": warning["pause_seq"], "step": warning["step"],
                                        "band": warning["band"], "remaining_percent": expected["remaining_percent"],
                                        "seen": body.seen is not None}):
            answer = await anyio.to_thread.run_sync(lambda: services.review_chain.continue_after_quota_warning(
                task_id, actor=REVIEW_ACTOR, expected=expected, approval_id=body.approval_id))
        return {"task_id": task_id, "chain": answer, "status": launch_status(task_id)}

    @api.get("/executors/launch/{task_id}")
    def get_launch_status(task_id: str):
        """Return the task, attempt and latest submitted result without launching anything."""
        return launch_status(task_id)

    @api.get("/executors/launches")
    def list_launches(limit: int = Query(LAUNCH_LIST_DEFAULT, ge=1, le=LAUNCH_LIST_MAX)):
        """GUI5-T39c: the launches of "Single session", newest first, for the history on the left. Read only.

        Only the tasks of the launch groups (``GuiExec-``, case counts) are picked, in SQL, before any task view is built,
        so the other tasks cost nothing. A launch refused before it started (cancelled with no attempt: the page gave the
        text back to the box) is no chat and is left out. ``executor_id`` is the app the last attempt was routed to, or
        the one its hold names, else ``None``."""
        with services.tasks.store.db.connect() as conn:
            ids = [row["id"] for row in conn.execute(
                "SELECT id FROM tasks WHERE group_id GLOB ? AND NOT (state='cancelled' AND attempt=0) "
                "ORDER BY rowid DESC LIMIT ?", (LAUNCH_GROUP_PREFIX + "*", limit))]
            routed: dict[str, str] = {}
            if ids:
                marks = ",".join("?" * len(ids))
                for row in conn.execute(f"SELECT task_id, ref FROM team_events WHERE type=? AND task_id IN ({marks}) "
                                        "ORDER BY seq", (ROUTING_EVENT, *ids)):
                    routed[row["task_id"]] = row["ref"]
        launches = []
        for task_id in ids:
            task = services.tasks.get_task(task_id)
            continuity = task.get("continuity") or {}
            hold = continuity.get("hold") if isinstance(continuity.get("hold"), dict) else {}
            executor_id = routed.get(task_id) or hold.get("executor_id") or None
            parent_task_id = services.review_chain._author_of(task_id)
            chain = services.review_chain.status(parent_task_id) if parent_task_id else None
            role = ("review" if chain and chain["plan"]["reviewer"]["task_id"] == task_id else
                    "analysis" if chain else None)
            if role is None:
                match = re.fullmatch(r"(.+)-review-[0-9]+(?:-[0-9]+)?", task_id)
                if match and _task_exists(services, match.group(1)):
                    parent_task_id, role = match.group(1), "review"
            launches.append({"task_id": task_id, "title": task_title(task), "state": task["state"], "status": task["status"],
                             "parent_task_id": parent_task_id, "role": role,
                             "folder_id": continuity.get("folder_id"),
                             "executor_id": executor_id, "executor_label": _executor_label(executor_id),
                             "created_at": task["created_at"], "updated_at": task["updated_at"]})
        return {"launches": launches}
