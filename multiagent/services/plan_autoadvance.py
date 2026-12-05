# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""ARR3-T03: the plan of an approved proposal advances by itself when one of its runs finishes.

``run_finished`` is called by the worker (system and bundle workers) once a run is released, and by ``RunServices``
after ``approve``, ``reject`` and ``cancel``, which end a run outside the worker. It advances the plan once, with the
actor ``system:worker`` and the channel ``worker``, and leaves a team event: ``plan.advanced`` or ``plan.advance_failed``.
Runs that were recovered at start-up do not come here; for them "Advance the plan" stays.

ORQ-T59: ``report_orchestrator_context`` takes a measurement the orchestrator reports of its own context window for
an explicitly named plan proposal and orchestrator session. It only records the advisory threshold crossing
(``plan.delegation_proposed``) and its rearm (``plan.delegation_rearmed``) as team events; it never delegates.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import threading
from datetime import datetime
from typing import TYPE_CHECKING, Any

from .availability import (DEFAULT_DELEGATION_COOLDOWN_SECONDS, DELEGATION_PROPOSED_EVENT,
                           DELEGATION_REARMED_EVENT, AvailabilityPolicyError,
                           orchestrator_delegation_proposal, policy_from_settings)
from .errors import INVALID_REQUEST, INVALID_STATE, ServiceError
from .plan_proposals import SYSTEM_ACTOR

if TYPE_CHECKING:
    from . import ApplicationServices

logger = logging.getLogger(__name__)

ACTOR = SYSTEM_ACTOR
CHANNEL = "worker"
ADVANCED_EVENT = "plan.advanced"
FAILED_EVENT = "plan.advance_failed"
FINISHED = {"completed", "failed", "cancelled", "rejected"}
_MAX_LISTED = 20
_MAX_PAYLOAD_BYTES = 1900       # the team event payload limit is 2048


def notify_run_finished(services: Any, run_id: str) -> None:
    """Tell the plan that a run ended. Never raises: a failing hook must not change the answer or the run."""
    try:
        autoadvance = getattr(services, "plan_autoadvance", None)
        if autoadvance is not None:
            autoadvance.run_finished(run_id)
    except Exception:   # noqa: BLE001 - see the docstring
        logger.exception("The plan hook failed for run %s", run_id)


def notify_task_accepted(services: Any, task_id: str) -> None:
    """Tell the plan that a task was accepted (``accept`` or a passed gate). Never raises; call it after the commit."""
    try:
        autoadvance = getattr(services, "plan_autoadvance", None)
        if autoadvance is not None:
            autoadvance.task_finished(task_id)
    except Exception:   # noqa: BLE001 - see notify_run_finished
        logger.exception("The plan hook failed for task %s", task_id)


def _fits(payload: dict[str, Any]) -> bool:
    return len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) <= _MAX_PAYLOAD_BYTES


class PlanAutoAdvance:
    def __init__(self, services: "ApplicationServices"):
        self._services = services
        self._guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}
        self._local = threading.local()
        worker = getattr(getattr(services, "system", None), "worker", None)
        if worker is not None:
            worker.on_finished = self.notify

    def notify(self, run_id: str) -> None:
        notify_run_finished(self._services, run_id)

    def _lock(self, group_id: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(group_id, threading.Lock())

    def report_orchestrator_context(self, proposal_id: str, *, scope: str, used_tokens: int,
                                    window_tokens: int, source: str, orchestrator_session: str,
                                    measured_at: str, model: str | None = None, actor: str | None = None,
                                    now: datetime | None = None,
                                    cooldown_seconds: float = DEFAULT_DELEGATION_COOLDOWN_SECONDS) -> dict[str, Any]:
        """Record only the advisory threshold crossing and rearm for an explicitly named plan and session."""
        if not isinstance(proposal_id, str) or not proposal_id.strip():
            raise ServiceError(INVALID_REQUEST, "proposal_id is required", status=422)
        if (not isinstance(orchestrator_session, str) or not 1 <= len(orchestrator_session) <= 128
                or not orchestrator_session.isprintable() or not orchestrator_session.strip()):
            raise ServiceError(INVALID_REQUEST, "orchestrator_session must be printable text of 1 to 128 characters",
                               status=422)
        if actor is not None and (not isinstance(actor, str) or not 1 <= len(actor) <= 128
                                  or not actor.isprintable() or not actor.strip()):
            raise ServiceError(INVALID_REQUEST, "actor must be printable text of 1 to 128 characters", status=422)
        if (isinstance(cooldown_seconds, bool) or not isinstance(cooldown_seconds, (int, float))
                or not math.isfinite(cooldown_seconds) or cooldown_seconds < 0):
            raise ServiceError(INVALID_REQUEST, "cooldown_seconds must be a non-negative finite number", status=422)
        try:
            policy = policy_from_settings(self._services.settings)
            decision = orchestrator_delegation_proposal(
                policy, {"scope": scope, "used_tokens": used_tokens, "window_tokens": window_tokens,
                         "source": source, "measured_at": measured_at, "model": model}, now=now)
        except AvailabilityPolicyError as exc:
            raise ServiceError(INVALID_REQUEST, str(exc), status=422) from exc
        proposal = self._services.plan_proposals.get(proposal_id)
        if proposal["status"] not in {"proposed", "approved"}:
            raise ServiceError(INVALID_STATE, "The plan proposal is rejected", status=409)
        proposal_id = proposal["id"]        # the stored ID, so a padded one shares the same history
        group_id = proposal["group_id"]
        result = {"proposal_id": proposal_id, "group_id": group_id,
                  "orchestrator_session": orchestrator_session, "evaluated": decision is not None,
                  "threshold": decision["threshold"] if decision else None,
                  "used_ratio": decision["used_ratio"] if decision else None,
                  "decision": "disabled", "emitted": False, "event_seq": None,
                  "requires_human_decision": False}   # True only while an advisory of this session is open
        if decision is None:
            return result
        store = self._services.tasks.store
        session_hash = hashlib.sha256(orchestrator_session.encode("utf-8")).hexdigest()[:24]
        with store.transaction() as conn:
            rows = conn.execute(
                "SELECT type, payload_json FROM team_events WHERE group_id=? AND ref=? "
                "AND type IN (?, ?) ORDER BY seq",
                (group_id, f"proposal:{proposal_id}", DELEGATION_PROPOSED_EVENT, DELEGATION_REARMED_EVENT)).fetchall()
            history = [(row["type"], json.loads(row["payload_json"])) for row in rows]
            history = [(kind, payload) for kind, payload in history
                       if payload.get("orchestrator_session") == orchestrator_session]
            last_kind, last = history[-1] if history else (None, None)
            measured = datetime.fromisoformat(decision["measured_at"])
            if last and measured < datetime.fromisoformat(last["measured_at"]):
                result["decision"] = "suppressed_stale"
                result["requires_human_decision"] = last_kind == DELEGATION_PROPOSED_EVENT
                return result
            episode = (last["episode"] + 1 if last and last_kind == DELEGATION_REARMED_EVENT
                       else last["episode"] if last else 1)
            if decision["should_propose"]:
                if last_kind == DELEGATION_PROPOSED_EVENT:
                    result["decision"] = "suppressed_duplicate"
                    result["requires_human_decision"] = True
                    return result
                if last and (measured - datetime.fromisoformat(last["measured_at"])).total_seconds() < cooldown_seconds:
                    result["decision"] = "suppressed_cooldown"
                    return result
                event, cause = DELEGATION_PROPOSED_EVENT, f"orchestrator_threshold:{proposal_id}:{session_hash}:ep{episode}"
                payload = {key: decision[key] for key in ("scope", "used_tokens", "window_tokens", "used_ratio",
                                                            "threshold", "source", "model", "measured_at",
                                                            "requires_human_decision")}
                payload.update(proposal_id=proposal_id, orchestrator_session=orchestrator_session, episode=episode)
                result["decision"] = "proposed"
                result["requires_human_decision"] = True
            elif last_kind == DELEGATION_PROPOSED_EVENT:
                event, cause = DELEGATION_REARMED_EVENT, f"orchestrator_rearm:{proposal_id}:{session_hash}:ep{episode}"
                payload = {"proposal_id": proposal_id, "orchestrator_session": orchestrator_session,
                           "episode": episode, "measured_at": decision["measured_at"]}
                result["decision"] = "below_threshold"
            else:
                result["decision"] = "below_threshold"
                return result
            if not _fits(payload):
                raise ServiceError(INVALID_REQUEST, "Event payload exceeds 1900 bytes", status=422)
            if conn.execute("SELECT 1 FROM team_events WHERE type=? AND cause=? LIMIT 1", (event, cause)).fetchone():
                result["decision"] = "suppressed_duplicate"
                result["requires_human_decision"] = event == DELEGATION_PROPOSED_EVENT
                return result
            result["event_seq"] = store.append_event(conn, event, actor=actor or ACTOR,
                                                      group_id=group_id, ref=f"proposal:{proposal_id}",
                                                      cause=cause, payload=payload)
            result["emitted"] = True
        return result

    def run_finished(self, run_id: str) -> dict[str, Any] | None:
        """Advance the plan of the run's task once. ``None`` when the run is not of an approved plan or not over."""
        run = self._services.runs.get(run_id)
        task_id = (run.get("request") or {}).get("task_id")
        if run.get("status") not in FINISHED or not task_id:
            return None
        return self.task_finished(task_id, run_id=run_id)

    def task_finished(self, task_id: str, run_id: str = "") -> dict[str, Any] | None:
        """Advance the plan of an approved proposal of the task's group once (a run ended, or the task was accepted).

        Not re-entrant: the transitions the advance itself makes (a ``submit`` also accepts an activity) never come back.
        """
        if getattr(self._local, "inside", False):
            return None
        services = self._services
        group_id = services.tasks.get_task(task_id)["group_id"]
        approved = services.plan_proposals.list(group_id=group_id, status="approved")
        if not approved:
            return None
        proposal_id = approved[-1]["id"]
        with self._lock(group_id):
            error: Exception | None = None
            self._local.inside = True
            try:
                for _attempt in range(2):
                    try:
                        result = services.plan_proposals.advance(proposal_id, actor=ACTOR, channel=CHANNEL)
                    except ServiceError as exc:
                        error = exc
                        if exc.status == 409:
                            continue
                        break
                    except Exception as exc:   # noqa: BLE001 - recorded below
                        error = exc
                        break
                    if not result.get("nothing_to_advance"):
                        self._record(ADVANCED_EVENT, group_id, task_id, run_id, proposal_id,
                                     advanced=result.get("advanced") or [])
                    return result
            finally:
                self._local.inside = False
            self._record(FAILED_EVENT, group_id, task_id, run_id, proposal_id, reason=self._reason(error))
            return None

    @staticmethod
    def _reason(error: Exception | None) -> str:
        if isinstance(error, ServiceError):
            return f"{error.code}: {error.message}"[:300]
        return type(error).__name__

    def _record(self, event: str, group_id: str, task_id: str, run_id: str, proposal_id: str, *,
                advanced: list[dict[str, Any]] | None = None, reason: str = "") -> None:
        payload: dict[str, Any] = {"proposal_id": proposal_id}
        if run_id:
            payload["run_id"] = run_id
        if event == ADVANCED_EVENT:
            listed = [dict(item) for item in (advanced or [])[:_MAX_LISTED]]
            payload["advanced"] = listed
            while listed and not _fits(payload):
                listed.pop()
        else:
            payload["reason"] = reason
        store = self._services.tasks.store
        try:
            with store.transaction() as conn:
                store.append_event(conn, event, actor=ACTOR, group_id=group_id, task_id=task_id, payload=payload)
        except Exception:   # noqa: BLE001 - the event is a record, never a reason to fail
            logger.exception("Could not record %s for run %s", event, run_id)
