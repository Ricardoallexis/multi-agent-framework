# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Read-only progress data for segmented project and task-group work."""
from __future__ import annotations

import json
from typing import Any

from ..tasks import labels
from .errors import INVALID_REQUEST, ServiceError

MAX_SEGMENTS = 300


def _item(ref: dict[str, Any]) -> dict[str, str]:
    return {"task_id": ref["id"], "title": ref["title"]}


def _blocker(item: dict[str, Any]) -> dict[str, Any]:
    return {"task_id": item.get("task_id"),
            "state": item.get("state", (item.get("prerequisite") or {}).get("state")),
            "requires": item.get("requires", item.get("threshold"))}


def _scope_rows(conn, *, project_id: str | None, group_id: str | None, table: str) -> list[Any]:
    if project_id is not None:
        condition = "g.project_id=? AND g.kind='stage'"
        value = project_id
    else:
        condition = "g.id=?"
        value = group_id
    if table == "events":
        return conn.execute(
            "SELECT e.seq,e.type,e.task_id,e.payload_json,e.created_at FROM team_events e "
            "JOIN task_groups g ON g.id=e.group_id WHERE " + condition + " ORDER BY e.seq", (value,)
        ).fetchall()
    if table == "results":
        return conn.execute(
            "SELECT r.task_id,r.result_json FROM task_results r "
            "JOIN tasks t ON t.id=r.task_id JOIN task_groups g ON g.id=t.group_id WHERE "
            + condition + " ORDER BY r.attempt DESC,r.id DESC", (value,)
        ).fetchall()
    return conn.execute(
        "SELECT t.id,t.waiting_json FROM tasks t JOIN task_groups g ON g.id=t.group_id WHERE "
        + condition, (value,)
    ).fetchall()


def build_work_progress(services, *, project_id: str | None = None,
                        group_id: str | None = None) -> dict[str, Any]:
    """Build a safe, read-only progress view from the existing task services and records."""
    if (project_id is None) == (group_id is None):
        raise ServiceError(INVALID_REQUEST, "Choose exactly one project or group", status=422)

    if project_id is not None:
        project = services.projects.get(project_id)
        stages = project["stages"]
        refs = [task for stage in stages for task in stage["tasks"]]
        groups = {stage["group_id"]: stage for stage in stages}
        scope = {"kind": "project", "id": project["id"], "title": project["title"],
                 "authorized": all(stage["authorized"] for stage in stages)}
        percent = project["progress_weighted"]["percent"]
        blocked = {ref["id"]: ref.get("blockers", []) for ref in project["attention"]["blocked"]}
        last_change = project["last_change"]
    else:
        group = services.tasks.get_group(group_id)
        refs = services.tasks.list_tasks(group_id=group_id)
        groups = {group["id"]: group}
        scope = {"kind": "group", "id": group["id"], "title": group["title"],
                 "authorized": bool(group["authorized"])}
        percent = labels.progress_weighted(
            (ref["state"], ref["state"] == "submitted" and ref["label"]["key"] == "done")
            for ref in refs
        )["percent"]
        blocked = {ref["id"]: ref.get("blockers", []) for ref in refs if ref["label"]["key"] == "blocked"}
        last_change = None

    if len(refs) < 2:
        return {"segmented": False}

    segments = []
    for ref in refs[:MAX_SEGMENTS]:
        key = ref["label"]["key"]
        released = ref["state"] == "submitted" and key == "done"
        segments.append({**_item(ref), "key": key,
                         "weight": labels.weight_of(ref["state"], released=released),
                         "unauthorized": not bool(groups[ref["group_id"]]["authorized"])})

    with services.tasks.store.db.connect() as conn:
        events = _scope_rows(conn, project_id=project_id, group_id=group_id, table="events")
        results = _scope_rows(conn, project_id=project_id, group_id=group_id, table="results")
        waits = _scope_rows(conn, project_id=project_id, group_id=group_id, table="waits")

    route_of: dict[str, dict[str, Any]] = {}
    started_at: dict[str, str] = {}
    for event in events:
        task_id = event["task_id"]
        if event["type"] == "executor.routing_selected":
            route_of[task_id] = json.loads(event["payload_json"])
        elif event["type"] in {"task.started", "task.resumed"}:
            started_at[task_id] = event["created_at"]
    if group_id is not None and events:
        last = events[-1]
        last_change = {"seq": last["seq"], "created_at": last["created_at"]}

    notes: dict[str, str] = {}
    for row in results:
        if row["task_id"] not in notes:
            summary = json.loads(row["result_json"]).get("summary")
            if isinstance(summary, str) and summary:
                notes[row["task_id"]] = summary[:160]
    waiting = {row["id"] for row in waits
               if row["waiting_json"] and json.loads(row["waiting_json"]).get("who") == "user"}

    now = []
    for ref in refs:
        if ref["label"]["key"] == "doing":
            route = route_of.get(ref["id"], {})
            now.append({**_item(ref), "app": route.get("executor_id"), "model": route.get("model"),
                        "since": started_at.get(ref["id"])})
    next_tasks = [_item(ref) for key in ("ready", "todo") for ref in refs if ref["label"]["key"] == key][:5]
    approvals = [{"group_id": group["id"], "title": group["title"]}
                 for group in groups.values() if not group["authorized"]]
    for_you = {
        "reviews": [_item(ref) for ref in refs if ref["label"]["key"] == "review"],
        "approvals": approvals,
        "waiting": [_item(ref) for ref in refs if ref["id"] in waiting],
        "blocked": [{**_item(ref), "blockers": [_blocker(item) for item in blocked.get(ref["id"], [])]}
                    for ref in refs if ref["label"]["key"] == "blocked"],
    }
    return {"segmented": True, "scope": scope, "segments": segments, "percent": percent,
            "truncated": len(refs) > MAX_SEGMENTS, "now": now, "next": next_tasks,
            "for_you": for_you, "notes": notes, "goal": scope["title"], "last_change": last_change}
