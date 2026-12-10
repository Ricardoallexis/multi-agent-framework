# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Token-protected, explicitly approved launches from "Single session"."""
from __future__ import annotations

from uuid import uuid4

import anyio
from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from ..services.errors import INVALID_REQUEST, ServiceError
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
    executor_id: str = Field(min_length=1, max_length=64)
    model: str | None = Field(default=None, max_length=128)
    effort: str | None = Field(default=None, max_length=32)
    confirmed: StrictBool = False
    accept_quota_warning: StrictBool = False
    # GUI5-T26: the registered project folder the app works in; checked live before any task is made.
    folder_id: str | None = Field(default=None, min_length=1, max_length=64)
    # GUI5-T39a: the name the page gives this launch (32 lowercase hex), so it can read the task while this POST is still
    # open. Only a name: it grants nothing, and a name already used is refused before anything is made.
    launch_ref: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")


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
    def launch_status(task_id: str):
        status = services.executors.status(task_id)
        results = services.envelopes.list_results(task_id, latest_only=True)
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
                             "effort": routing.get("effort"), "folder_id": continuity.get("folder_id")}
        return status

    @api.post("/executors/launch")
    async def launch(body: ExecutorLaunchBody, response: Response):
        task = body.task.strip()
        if not task:
            raise ServiceError(INVALID_REQUEST, "task must not be empty", status=422, details={"field": "task"})
        if body.confirmed is not True:
            raise ServiceError("confirmation_required", "Confirm the executor, model and quota before launching.",
                               status=409, details={"field": "confirmed"})
        if body.executor_id not in _EXECUTORS:
            raise ServiceError(INVALID_REQUEST, "Unknown executor", status=422,
                               details={"field": "executor_id", "executor_id": body.executor_id})
        model = body.model.strip() if body.model is not None else None
        effort = body.effort.strip() if body.effort is not None else None
        if body.model is not None and not model:
            raise ServiceError(INVALID_REQUEST, "model must not be empty", status=422, details={"field": "model"})
        if body.effort is not None and not effort:
            raise ServiceError(INVALID_REQUEST, "effort must not be empty", status=422, details={"field": "effort"})
        if body.executor_id == "copilot_cli" and not model:
            raise ServiceError("model_required", "Copilot CLI requires an explicit model.", status=422,
                               details={"executor_id": body.executor_id})

        continuity: dict[str, str] = {"mode": "manual"}
        file_scope: list[str] = []
        if body.folder_id is not None:
            # GUI5-T26: the folder must exist, be reachable and not be a link now, and a catalog work folder that names
            # another folder is refused (workdir_conflict): nothing is created or started. The services check it again
            # before every launch and resume. Write permission (set only by the person) gives the whole folder. A drive
            # that does not answer must not hold the page's other requests, so the check runs off the event loop.
            folder = await anyio.to_thread.run_sync(lambda: services.executors.project_folder_workdir(
                body.executor_id, body.folder_id))
            continuity["folder_id"] = body.folder_id
            file_scope = ["."] if folder.get("permission") == "write" else []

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
            launches.append({"task_id": task_id, "title": task_title(task), "state": task["state"], "status": task["status"],
                             "folder_id": continuity.get("folder_id"),
                             "executor_id": routed.get(task_id) or hold.get("executor_id") or None,
                             "created_at": task["created_at"], "updated_at": task["updated_at"]})
        return {"launches": launches}
