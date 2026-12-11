# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Token-protected, explicitly approved launches from "Single session"."""
from __future__ import annotations

import json
from uuid import uuid4

import anyio
from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from ..executors.effort_levels import valid_model_shape
from ..executors.recipe import RECIPE_ID_PREFIX
from ..services.errors import INVALID_REQUEST, ServiceError
from ..services.executor_progress import MAX_TOKENS, PROGRESS_EVENT, STEP_CODES, UNKNOWN
from ..services.executors import ROUTING_EVENT
from ..services.limits import LIMIT_REASONS, limit_notice
from ..services.session_titles import short_title, task_title

_EXECUTORS = frozenset({"claude_cli", "codex_cli", "copilot_cli", "antigravity_cli"})
_SESSION_SOURCES = {"claude_cli": "claude", "codex_cli": "codex", "copilot_cli": "copilot",
                    "antigravity_cli": "antigravity"}
# GUI5-T39c: every launch makes its own group «GuiExec-<ref>» with one task «gui-executor-<ref>» (see ``launch`` below).
LAUNCH_GROUP_PREFIX = "GuiExec-"
LAUNCH_LIST_DEFAULT = 50
LAUNCH_LIST_MAX = 100


class ExecutorLaunchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task: str = Field(min_length=1, max_length=4000)
    executor_id: str = Field(min_length=0, max_length=64)
    model: str | None = Field(default=None, max_length=128)
    effort: str | None = Field(default=None, max_length=32)
    confirmed: StrictBool = False
    accept_quota_warning: StrictBool = False
    # GUI5-T26: the registered project folder the app works in; checked live before any task is made.
    folder_id: str | None = Field(default=None, min_length=1, max_length=64)
    # GUI5-T39a: the name the page gives this launch (32 lowercase hex), so it can read the task while this POST is still
    # open. Only a name: it grants nothing, and a name already used is refused before anything is made.
    launch_ref: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    follow_up_of: str | None = Field(default=None, pattern=r"^gui-executor-[0-9a-f]{32}$")
    follow_up_mode: str = Field(default="resume", pattern=r"^(resume|new_session)$")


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
        await _folder_scope(executor_id, (current.get("continuity") or {}).get("folder_id"))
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
            return await _follow_up(body, task, response)
        if body.follow_up_mode != "resume":
            raise ServiceError(INVALID_REQUEST, "follow_up_mode requires follow_up_of", status=422,
                               details={"field": "follow_up_mode"})
        if body.executor_id not in _EXECUTORS and body.executor_id not in services.cli_recipes.ids():
            # EXA-T21c: the four apps and the ids of the recipes the person saved. Whether a recipe is on, paused or valid is
            # decided by ``run_task`` as for any app (it refuses with the reason; this route cancels the task it made).
            raise ServiceError(INVALID_REQUEST, "Unknown executor", status=422,
                               details={"field": "executor_id", "executor_id": body.executor_id})
        if body.executor_id.startswith(RECIPE_ID_PREFIX):
            services.cli_recipes.require_valid(body.executor_id)     # EXA-T21c: a recipe that is not valid makes no task
        model = body.model.strip() if body.model is not None else None
        effort = body.effort.strip() if body.effort is not None else None
        if body.model is not None and not model:
            raise ServiceError(INVALID_REQUEST, "model must not be empty", status=422, details={"field": "model"})
        if body.effort is not None and not effort:
            raise ServiceError(INVALID_REQUEST, "effort must not be empty", status=422, details={"field": "effort"})
        if model is not None and not valid_model_shape(model):
            # EXA-T20d: the shape of a model is checked before the group and the task exist, so a bad one leaves nothing.
            raise ServiceError(INVALID_REQUEST, "model has the wrong shape", status=422, details={"field": "model"})
        if body.executor_id == "copilot_cli" and not model:
            raise ServiceError("model_required", "Copilot CLI requires an explicit model.", status=422,
                               details={"executor_id": body.executor_id})

        continuity: dict[str, str] = {"mode": "manual"}
        file_scope: list[str] = []
        if body.folder_id is not None:
            file_scope = await _folder_scope(body.executor_id, body.folder_id)
            continuity["folder_id"] = body.folder_id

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
        try:
            result = await anyio.to_thread.run_sync(lambda: services.executors.run_task(
                task_id, body.executor_id, model, effort, actor="user:operator",
                accept_quota_warning=body.accept_quota_warning))
        except ServiceError as exc:
            # A refused launch (disabled executor, quota floor, agy busy) leaves no open task behind; the refusal and
            # its reason still reach the page unchanged.
            try:
                services.tasks.transition(task_id, "cancel", actor="user:operator",
                                          cause=f"executor launch refused: {exc.code}")
            except ServiceError:
                pass
            reason = str(exc.details.get("reason") or exc.details.get("code") or "")
            if reason in LIMIT_REASONS or "quota" in reason:
                raise ServiceError(exc.code, exc.message, status=exc.status,
                                   details={**exc.details, "limit": limit_notice(services, body.executor_id)}) from exc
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
                               details={"limit": limit_notice(services, body.executor_id)})
        if isinstance(result, dict) and result.get("outcome") == "quota_exhausted" and any(
            str(note).startswith("not_started:") for note in result.get("notes") or []
        ):
            try:
                services.tasks.transition(task_id, "cancel", actor="user:operator",
                                          cause="executor launch refused: limit_reached")
            except ServiceError:
                pass
            raise ServiceError("limit_reached", "Executor limit reached.", status=409,
                               details={"task_id": task_id,
                                        "limit": limit_notice(services, body.executor_id,
                                                              retry_at=(result.get("hold") or {}).get("reset_at"))})
        status = launch_status(task_id)
        if isinstance(result, dict) and result.get("outcome") == "running":
            response.status_code = 202
        return {"task_id": task_id, "launch": result, "status": status,
                "limit": (limit_notice(services, body.executor_id,
                                       retry_at=(result.get("hold") or {}).get("reset_at"))
                          if isinstance(result, dict) and result.get("outcome") == "quota_exhausted" else None)}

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
            launches.append({"task_id": task_id, "title": task_title(task), "state": task["state"], "status": task["status"],
                             "folder_id": continuity.get("folder_id"),
                             "executor_id": executor_id, "executor_label": _executor_label(executor_id),
                             "created_at": task["created_at"], "updated_at": task["updated_at"]})
        return {"launches": launches}
