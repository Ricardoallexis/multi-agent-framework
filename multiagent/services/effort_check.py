# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""EXA-T20c: «Check efforts», a check of the unverified effort levels of one app and model that only a person starts.

Each level is one short, read-only run of the app in a folder the framework makes, so it spends the app's quota. That
is why nothing here may start by itself:

* The module is imported only by ``gui/effort_check_api.py``. No watcher, schedule, flow, agent or resume path calls it.
* A run needs an approval of kind ``effort_check`` that a person decided (not ``system:``, ``executor:`` or ``agent:``),
  that is tied to the exact plan (app, model and levels) and that was never used. The approval is spent before any run.
* Every level has its own group ``EffortCheck-<ref>`` and task, read-only, with an empty ``file_scope`` and no project
  folder. The task is closed when the level ends, so continuity never resumes it. The groups are not ``GuiExec-``, so
  the launches list never shows them.
* The result of each level is read back from what EXA-T20b recorded (``executor.effort_observed``). This module writes
  no event of its own.
"""
from __future__ import annotations

import hashlib
import json
import threading
from typing import Any
from uuid import uuid4

from ..executors import effort_levels
from .errors import INVALID_REQUEST, INVALID_STATE, NOT_FOUND, ServiceError
from .executors import _passes_effort
from .limits import LIMIT_REASONS
from .user_approvals import NOT_PERSONS

KIND = "effort_check"
GROUP_PREFIX = "EffortCheck-"
TASK_PREFIX = "effort-check-"
TIMEOUT_SECONDS = 120
ACTOR = "user:operator"
ACCEPTED, REJECTED, NO_RESULT, NOT_RUN = "accepted", "rejected", "no_result", "not_run"
# The fixed goal of every run: it carries nothing of the person and asks for nothing but a result envelope.
OBJECTIVE = ("Framework effort check. Do not read, create or change any file and do not run any command. "
             "Reply only with the result envelope, with the summary \"ok\".")
NOTE = ("Each level is one short read-only run, in a folder the framework creates. It spends quota of the app. "
        "It does not touch your folders.")
NOTE_ES = ("Cada nivel es una ejecución corta de solo lectura, en una carpeta que crea el framework. Gasta cupo de la "
           "app. No toca tus carpetas.")
UNKNOWN_QUOTA = "quota unknown"
UNKNOWN_QUOTA_ES = "cupo desconocido"


# The order the levels are run and listed in: weakest to strongest (the executors' help and catalog order). A level not
# named here goes last, alphabetically; ``_effort_view`` itself returns the catalog's levels sorted by name.
LEVEL_ORDER = ("none", "minimal", "low", "medium", "high", "xhigh", "max")


def _level_key(level: str) -> tuple[int, str]:
    return (LEVEL_ORDER.index(level) if level in LEVEL_ORDER else len(LEVEL_ORDER), level)


def _conflict(reason: str, message: str, **details: Any) -> ServiceError:
    return ServiceError(INVALID_STATE, message, status=409, details={"reason": reason, **details})


def _number(value: float) -> str:
    return f"{round(float(value), 1):g}"


def quota_text(row: Any) -> dict[str, Any]:
    """The quota the Apps row already holds, as ``{known, windows, text, text_es}``. Nothing is measured here.

    ``text`` is the binding (most used) window: «X % used (Y % left)» and, in Spanish, «X % usado (queda Y %)»; with no
    number to show, «quota unknown» and «cupo desconocido»."""
    windows = []
    quota = row.get("quota") if isinstance(row, dict) else None
    for item in (quota or {}).get("windows") or []:
        used = item.get("used_percent") if isinstance(item, dict) else None
        if isinstance(used, bool) or not isinstance(used, (int, float)):
            continue
        used = min(max(float(used), 0.0), 100.0)
        windows.append({"window": item.get("window"), "group": item.get("group"), "used_percent": used,
                        "remaining_percent": 100.0 - used, "resets_at": item.get("resets_at")})
    if not windows:
        return {"known": False, "windows": [], "text": UNKNOWN_QUOTA, "text_es": UNKNOWN_QUOTA_ES}
    binding = max(windows, key=lambda item: item["used_percent"])
    used, left = _number(binding["used_percent"]), _number(binding["remaining_percent"])
    return {"known": True, "windows": windows, "text": f"{used} % used ({left} % left)",
            "text_es": f"{used} % usado (queda {left} %)"}


def _digest(executor_id: str, model: str, levels: list[str]) -> str:
    body = json.dumps({"kind": KIND, "executor_id": executor_id, "model": model, "levels": levels},
                      sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


class EffortCheckServices:
    """The plan, the approval and the run of one check. Built by the GUI route module only."""

    def __init__(self, services: Any):
        self._services = services
        self._lock = threading.Lock()
        self._stops: dict[str, threading.Event] = {}        # executor id -> stop flag of the check running now

    # -------- the plan (reads only) --------
    def _target(self, executor_id: str, model: str | None) -> tuple[Any, str, list[str]]:
        """``(descriptor, model, unverified levels)`` for an active app whose adapter passes the level."""
        if model is not None:
            model = model.strip()
            if not model:
                raise ServiceError(INVALID_REQUEST, "model must not be empty", status=422, details={"field": "model"})
        if executor_id == "copilot_cli" and not model:
            raise ServiceError("model_required", "Copilot CLI requires an explicit model.", status=422,
                               details={"executor_id": executor_id})
        executors = self._services.executors
        descriptor, adapter, _declaration = executors._executor(executor_id)     # 404 unknown, 409 not active
        if not _passes_effort(adapter):
            raise ServiceError(NOT_FOUND, "This app does not take an effort level.", status=404,
                               details={"reason": "effort_check_unavailable", "executor_id": executor_id})
        view = executors._effort_view(executor_id, descriptor, model)
        if view is None:
            raise ServiceError(NOT_FOUND, "This app has no closed list of effort levels.", status=404,
                               details={"reason": "effort_check_unavailable", "executor_id": executor_id})
        levels = sorted((level for level in view.levels if view.states.get(level) == effort_levels.UNVERIFIED), key=_level_key)
        return descriptor, model or "", levels

    def plan(self, executor_id: str, model: str | None = None) -> dict[str, Any]:
        """What a check would do. It launches nothing and measures no quota (the Apps row already holds it)."""
        _descriptor, model, levels = self._target(executor_id, model)
        rows = getattr(getattr(self._services, "connections", None), "_last", None)
        row = dict(rows).get(executor_id) if isinstance(rows, dict) else None
        return {"executor_id": executor_id, "model": model, "levels": levels, "runs": len(levels),
                "quota": quota_text(row), "note": NOTE, "note_es": NOTE_ES, "sha256": _digest(executor_id, model, levels)}

    def request_approval(self, executor_id: str, model: str | None = None) -> dict[str, Any]:
        """Ask for the one-use approval of this exact plan. Only a person decides it, on the card."""
        plan = self.plan(executor_id, model)
        if not plan["levels"]:
            raise _conflict("nothing_to_check", "Every level of this model is checked already.",
                            executor_id=executor_id)
        approval = self._services.user_approvals.request(
            kind=KIND, destination={"executor_id": executor_id, "model": plan["model"]},
            location={"source": "effort_check", "levels": plan["levels"]}, sha256=plan["sha256"])
        return {"approval_id": approval["id"], "state": approval["state"], "plan": plan}

    # -------- the run --------
    def _check_approval(self, approval_id: str | None, plan: dict[str, Any]) -> dict[str, Any]:
        approvals = self._services.user_approvals
        item = approvals.peek(approval_id) if isinstance(approval_id, str) and approval_id else None
        if item is None:
            raise _conflict("approval_required", "A person must approve this check first.")
        if item.get("kind") != KIND:
            raise _conflict("approval_other_plan", "This approval is for something else.", approval_id=approval_id)
        if item["state"] == "consumed":
            raise _conflict("approval_used", "This approval was already used.", approval_id=approval_id)
        if item["state"] != "approved":
            raise _conflict("approval_not_approved", "This approval is not approved.", approval_id=approval_id)
        if (item.get("sha256") != plan["sha256"]
                or item.get("destination") != {"executor_id": plan["executor_id"], "model": plan["model"]}):
            raise _conflict("approval_other_plan", "This approval is for another plan.", approval_id=approval_id)
        actor = approvals.decided_by(approval_id)
        if not actor or actor.startswith(NOT_PERSONS):
            raise _conflict("approval_not_person", "Only a person can approve this check.", approval_id=approval_id)
        return item

    def run(self, executor_id: str, model: str | None, approval_id: str | None) -> dict[str, Any]:
        """Run the unverified levels one after another. Needs an approval a person decided and nobody used."""
        plan = self.plan(executor_id, model)
        self._check_approval(approval_id, plan)
        if not plan["levels"]:
            raise _conflict("nothing_to_check", "Every level of this model is checked already.",
                            executor_id=executor_id)
        with self._lock:
            if executor_id in self._stops:
                raise _conflict("effort_check_running", "A check of this app is running.", executor_id=executor_id)
            stop = self._stops[executor_id] = threading.Event()
        try:
            if not self._services.user_approvals.consume(
                    approval_id, sha256=plan["sha256"], destination={"executor_id": executor_id, "model": plan["model"]}):
                raise _conflict("approval_used", "This approval was already used.", approval_id=approval_id)
            return self._run_levels(plan, approval_id, stop)
        finally:
            with self._lock:
                self._stops.pop(executor_id, None)

    def stop(self, executor_id: str) -> dict[str, Any]:
        """The person pressed «Stop»: the level running now ends and the rest are not run."""
        with self._lock:
            event = self._stops.get(executor_id)
        if event is not None:
            event.set()
        return {"executor_id": executor_id, "stopping": event is not None}

    def _run_levels(self, plan: dict[str, Any], approval_id: str, stop: threading.Event) -> dict[str, Any]:
        executor_id, model = plan["executor_id"], plan["model"]
        results: list[dict[str, str]] = []
        stopped: dict[str, str] | None = None
        for level in plan["levels"]:
            if stopped is None and stop.is_set():
                stopped = {"reason": "stopped_by_person"}
            if stopped is not None:
                results.append({"level": level, "outcome": NOT_RUN})
                continue
            outcome, stopped = self._one(executor_id, model, level)
            results.append({"level": level, "outcome": outcome})
        return {"executor_id": executor_id, "model": model, "approval_id": approval_id, "results": results,
                "stopped": stopped}

    def _one(self, executor_id: str, model: str, level: str) -> tuple[str, dict[str, str] | None]:
        """One level in its own group and task. Returns its result and, when the check must stop, why."""
        services = self._services
        ref = uuid4().hex
        group_id, task_id = GROUP_PREFIX + ref, TASK_PREFIX + ref
        services.tasks.create_group(group_id, f"Effort check {level}", actor=ACTOR, authorized=True)
        services.tasks.create_task(group_id, task_id, f"Effort check {level}", actor=ACTOR, objective=OBJECTIVE,
                                   continuity={"mode": "manual"}, file_scope=[])
        stopped: dict[str, str] | None = None
        try:
            try:
                result = services.executors.run_task(task_id, executor_id, model or None, level, actor=ACTOR,
                                                     timeout_seconds=TIMEOUT_SECONDS, wait=True)
            except ServiceError as exc:
                reason = str(exc.details.get("reason") or exc.details.get("code") or exc.code)
                stopped = {"reason": "limit" if reason in LIMIT_REASONS or "quota" in reason else reason}
                return NO_RESULT, stopped
            kind = result.get("outcome") if isinstance(result, dict) else None
            if kind == "quota_exhausted" or str((result or {}).get("reason") or "") in LIMIT_REASONS:
                stopped = {"reason": "limit"}
            elif kind == "waiting_turn":
                stopped = {"reason": "waiting_turn"}
            return self._result_of(executor_id, model, level), stopped
        finally:
            try:       # never left waiting: a paused or submitted task is closed so continuity cannot resume it
                services.tasks.transition(task_id, "cancel", actor=ACTOR, cause="effort check finished")
            except ServiceError:
                pass

    def _result_of(self, executor_id: str, model: str, level: str) -> str:
        """What EXA-T20b recorded for this level and model: accepted, rejected (hidden for this version) or nothing."""
        executors = self._services.executors
        try:
            descriptor = executors._executor(executor_id)[0]
        except ServiceError:        # paused or turned off meanwhile: nothing to read
            return NO_RESULT
        view = executors._effort_view(executor_id, descriptor, model or None)
        if view is None:
            return NO_RESULT
        if level in view.refused:
            return REJECTED
        return ACCEPTED if view.states.get(level) == effort_levels.CHECKED else NO_RESULT
