# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Read-only aggregation for the GUI pending inbox."""
from __future__ import annotations

from typing import Any
from urllib.parse import quote

from fastapi import APIRouter

from .continuity_api import build_cards
from .runs import app_step_state, office_run_names, run_job_state

TEAM_FILE = "team.yaml"
MAX_ITEMS = 500


def _short(value: Any, fallback: str) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if not text:
        return fallback
    return text if len(text) <= 160 else text[:157].rstrip() + "…"


def _item(kind: str, source_id: str, title: str, reason: str, since: Any, href: str, *, code: str,
          subject: Any = None, **extra: Any) -> dict[str, Any]:
    # UX-T03: ``reason_code`` names the reason so the GUI can word it in the person's language; ``reason`` keeps its
    # text for whoever reads it today. ``subject`` is the item's own readable name (a project, a plan goal, a task or
    # note title), or None when it has only an id: simple mode shows it instead of a title that may be an id. ``extra``
    # adds the facts a title is built from (a team's bundle and version).
    return {"id": f"{kind}:{source_id}", "type": kind, "title": _short(title, kind),
            "reason": _short(reason, ""), "reason_code": code, "subject": _short(subject, "") or None,
            "since": since if isinstance(since, str) else None, "href": href, **extra}


# MEM-T01: what a person reads in "Pending" for the two memory approvals (the entry title is data, shown as text)
_MEMORY_REASONS = {"memory_trust": "Confirm that this note is yours so it can be treated as trusted",
                   "memory_delete": "Confirm that this note should be deleted; this cannot be undone"}
# MEM-T02: a new note that contradicts one the person confirmed
_MEMORY_CLASH_REASON = ("This note contradicts one you confirmed. If you approve it, this note becomes trusted "
                        "and yours remains in Pending for deletion")


def _recovery_text(approval: dict[str, Any]) -> tuple[str, str]:
    """ORQ-T69: the title and reason of a ``result_recover`` approval, from its task, attempt and executor."""
    destination = approval.get("destination") if isinstance(approval.get("destination"), dict) else {}
    location = approval.get("location") if isinstance(approval.get("location"), dict) else {}
    task_id, attempt = destination.get("task_id"), destination.get("attempt")
    executor = location.get("executor") if isinstance(location.get("executor"), str) else ""
    title = "Recover a task result" + (f": {task_id}, attempt {attempt}" if task_id and attempt else "")
    return title, (f"The result of {executor.strip() or 'an executor'} was not recorded. Approve it in Approvals "
                   "to record it once for this task")


def _group_text(approval: dict[str, Any]) -> tuple[str, str]:
    """ORQ-T70: the title and reason of a ``group_authorize`` approval, from the group's title and its tasks."""
    destination = approval.get("destination") if isinstance(approval.get("destination"), dict) else {}
    location = approval.get("location") if isinstance(approval.get("location"), dict) else {}
    name = location.get("title") if isinstance(location.get("title"), str) else ""
    name = name.strip() or str(destination.get("group_id") or "")
    count = location.get("tasks")
    tasks = (f"Its {count} task will be able to start" if count == 1 else
             f"Its {count} tasks will be able to start" if isinstance(count, int) and not isinstance(count, bool)
             else "Its tasks will be able to start")
    return ("Authorize the group" + (f": {name}" if name else ""),
            f"{tasks}. Approve it in Approvals to authorize it once")


def _approval_item(approval: dict[str, Any]) -> dict[str, Any]:
    approval_id = str(approval["id"])
    kind = str(approval["kind"])
    title, reason, code, subject = "Approval required", kind, kind, None
    if kind == "result_recover":
        title, reason = _recovery_text(approval)
    if kind == "group_authorize":
        title, reason = _group_text(approval)
        location = approval.get("location")
        subject = location.get("title") if isinstance(location, dict) else None   # the group's name, never its id
    if kind in _MEMORY_REASONS:
        location = approval.get("location")
        entry = location.get("title") if isinstance(location, dict) else None
        title = "Project note" + (": " + entry if isinstance(entry, str) and entry.strip() else "")
        reason, subject = _MEMORY_REASONS[kind], entry
        if kind == "memory_trust" and isinstance(location, dict) and location.get("conflicts_with"):
            reason, code = _MEMORY_CLASH_REASON, "memory_conflict"   # UX-T03: its own code, so simple mode says so
    return _item("approval", approval_id, title, reason, approval.get("created_at"),
                 "#approvals/" + quote(approval_id, safe=""), code=code, subject=subject)


def _team_bundles(services: Any) -> list[str]:
    names = []
    for bundle in services.definitions.list_bundles():
        name = bundle["name"]
        try:
            has_team = (services.bundle_path(name) / TEAM_FILE).is_file()
        except Exception:
            has_team = False
        if has_team:
            names.append(name)
    return names


def pending_items(services: Any) -> list[dict[str, Any]]:
    """Project existing read services into the compact shape used by the inbox."""
    items = []
    for approval in services.user_approvals.pending():
        items.append(_approval_item(approval))
    waiting_runs = services.runs.list(limit=MAX_ITEMS, status="waiting_human")
    names = office_run_names(services, waiting_runs)
    for run in waiting_runs:
        if run.get("status") != "waiting_human":
            continue
        run_id = str(run["id"])
        waiting = run.get("waiting_reason") or ""
        job = run_job_state(services, run)
        if job == "working":                    # an app writes its text: it is in the background, and asks for nobody
            continue
        name = names.get(run.get("bundle"))
        items.append(_item("run", run_id, name or run.get("project_name") or run.get("workflow_id") or run_id,
                           waiting or "Human review",
                           run.get("updated_at") or run.get("created_at"),
                           "#new/run/" + quote(run_id, safe=""), code=str(waiting) or "human_review",
                           subject=name or run.get("project_name"), job_state=job,
                           **({"attempt": run.get("waiting_attempt")} if app_step_state(services, run) == "delivered" else {})))

    for bundle in _team_bundles(services):
        for version in services.teams.list(bundle, status="proposed")["versions"]:
            version_id = str(version["id"])
            title = f"{bundle} · v{version.get('version') or version_id}"
            items.append(_item("team", version_id, title, "Proposed team version",
                               version.get("proposed_at") or version.get("created_at"),
                               # CHT-T05: the team card thread, one stop with Approve and Reject.
                               "#new/team/" + quote(version_id, safe=""), code="team_proposed",
                               # UX-T03: the simple mode builds «Team <name>, version <n>» from these two
                               bundle=bundle, version=version.get("version")))

    for proposal in services.plan_proposals.list(status="proposed"):
        proposal_id = str(proposal["id"])
        # CHT-T06: the plan thread, one stop with Approve and Reject.
        items.append(_item("plan", proposal_id, proposal.get("goal") or proposal_id, "Proposed plan",
                           proposal.get("created_at"), "#new/plan/" + quote(proposal_id, safe=""), code="plan_proposed",
                           subject=proposal.get("goal")))

    for card in build_cards(services):
        if card.get("decision", "pending") != "pending":
            continue
        task_id = str(card["task_id"])
        reason = "Usage limit" + (f" · {card['reason']}" if card.get("reason") else "")
        items.append(_item("continuity", task_id, card.get("title") or task_id, reason, card.get("since"), "#continuity",
                           code="usage_limit", subject=card.get("title")))

    # This is the same task read and user-wait filter used by the task_waiting API/view.
    for task in services.tasks.list_tasks():
        waiting = task.get("waiting")
        if not isinstance(waiting, dict) or waiting.get("who") != "user":
            continue
        task_id = str(task["id"])
        items.append(_item("task", task_id, task.get("title") or task_id,
                           waiting.get("question") or "Waiting for your decision", waiting.get("since"), "#task_waiting",
                           code="question" if waiting.get("question") else "user_decision", subject=task.get("title")))

    return items


def add_pending_routes(api: APIRouter, services: Any) -> None:
    """Register the token-protected, read-only pending inbox endpoint."""

    @api.get("/pending")
    def pending():
        items = pending_items(services)
        return {"items": items, "count": len(items)}

    # AVA-T05: active runs have their own section; the existing pending contract stays intact.
    @api.get("/pending/background")
    def background_runs():
        runs = [*services.runs.list(limit=MAX_ITEMS, status="running"),
                *services.runs.list(limit=MAX_ITEMS, status="queued"),
                *(run for run in services.runs.list(limit=MAX_ITEMS, status="waiting_human")
                  if run_job_state(services, run) == "working")]
        names = office_run_names(services, runs)
        items = [_item("run", str(run["id"]),
                       names.get(run.get("bundle")) or run.get("project_name") or run.get("workflow_id") or str(run["id"]),
                       "Running" if run.get("status") in {"running", "waiting_human"} else "Queued",
                       run.get("updated_at") or run.get("created_at"),
                       "#new/run/" + quote(str(run["id"]), safe=""),
                       code="running" if run.get("status") == "waiting_human" else str(run.get("status")),
                       subject=names.get(run.get("bundle")) or run.get("project_name"))
                 for run in runs if run.get("status") in {"running", "queued", "waiting_human"}]
        return {"items": items, "count": len(items)}


__all__ = ["add_pending_routes", "pending_items"]
