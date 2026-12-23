# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""One-use human approvals persisted as team events, without the content being sent."""
from __future__ import annotations

import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from .errors import INVALID_REQUEST, INVALID_STATE, NOT_FOUND, ServiceError

_HASH = re.compile(r"[0-9a-f]{64}\Z")
KINDS = frozenset({"secret_send", "osv_query", "bundle_load", "executor_activate", "memory_trust", "memory_delete",
                   "office_privacy_change", "office_install", "folder_write", "result_recover", "run_person_approve",
                   "group_authorize", "effort_check", "executor_launch_click"})
# ORQ-T69: ``result_recover`` (a person records a task result its executor produced and the framework did not) is
# visible: it shows in "Approvals" and "Pending" and is decided there like any other.
# ORQ-T70: ``group_authorize`` (a person lets the tasks of a group start) is visible too; the click applies it at once.
GROUP_AUTHORIZE = "group_authorize"
# A decision recorded by one of these actors is not a person's (ORQ-T69 uses the same prefixes).
NOT_PERSONS = ("system:", "executor:", "agent:")
# EJE-T01: decided only by the fixed note of "Activate", never listed in "Approvals" or "Pending" (Decision 20).
# SEN-T01: lowering the privacy level of an office area is decided only in "Privacy" (Decision 14), also hidden.
# OFI-T04: an office install is decided on its card, not in the general approval list.
# CAR-T01: write permission for a project folder is decided on its folder flow, not in the general approval list.
# SEC-T06: a run's tool call, its function review, a budget cut and an egress review are decided on the run's card.
# EXA-T20c: a «Check efforts» run is decided on its Apps card only, never in the general list.
HIDDEN_KINDS = frozenset({"executor_activate", "office_privacy_change", "office_install", "folder_write",
                          "run_person_approve", "effort_check", "executor_launch_click"})
# MEM-T01: a person confirms the trust and the deletion of a memory entry; both show in "Pending"
MEMORY_KINDS = frozenset({"memory_trust", "memory_delete"})
EVENTS = frozenset({"user_approval.requested", "user_approval.decided", "user_approval.consumed"})
# GUI5-T51: the list of decided approvals shows the last 7 days, 20 at most. Only the list is cut; the log is not.
RECENT_DAYS = 7
RECENT_LIMIT = 20
ACTOR = "user:gui"
# SEC-T10: stored stamps never repeat (``db.database.utcnow`` adds microseconds), so a decision may read a hair later than
# the clock. When only the stored time is left (a restart), a decision further in the future than this means that the
# clock went back, and its age is unknown.
CLOCK_SLACK_SECONDS = 1.0


def _approval_error(reason: str, approval_id: str = "") -> ServiceError:
    return ServiceError(INVALID_STATE, "Approval is no longer valid", status=409,
                        details={"reason": reason, "approval_id": approval_id})


def _utc(stamp: str) -> str:
    """The same instant as an ISO string in UTC, so two stamps compare as text."""
    value = datetime.fromisoformat(stamp)
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).isoformat()


def _new_id() -> str:
    """A fresh id that starts with a letter or digit, so a task condition accepts it as its ``approval`` token (SEC-T03)."""
    while True:
        token = secrets.token_urlsafe(24)
        if token[0].isalnum():
            return token


class UserApprovalServices:
    """The event log is authoritative; only a matching approved request can be consumed.

    ``destination`` and ``location`` are short, JSON-ready descriptions, never content.
    The caller supplies a masked sample and SHA-256 of the exact content. ``request``
    always creates a fresh id, even for an identical digest and destination.
    """

    def __init__(self, services: Any):
        # SEC-T02: read the stores when used, so a facade without a database (team schema, task services) still builds
        self._services = services
        # SEC-T10: the wall clock is compared with the stored decision; the monotonic one cannot be set back, so it
        # decides for the decisions this process took, the only ones it knows.
        self.clock = lambda: datetime.now(timezone.utc)
        self.monotonic = time.monotonic
        self._decided_monotonic: dict[str, float] = {}

    @property
    def _store(self):
        return self._services.tasks.store

    @property
    def _run_store(self):
        return self._services.system.store

    def _sync_run_reviews(self) -> None:
        """Materialize durable run pauses as browser approvals when they are queried."""
        with self._run_store.db.connect() as conn:
            rows = conn.execute("SELECT id FROM runs WHERE status='waiting_human' "
                                "AND waiting_reason='secret_review'").fetchall()
        known = self._all()
        for row in rows:
            run = self._run_store.get_run(row["id"])
            paused = next((event["payload"] for event in reversed(run["events"])
                           if event["event_type"] == "call_paused"
                           and event["payload"].get("guard") == "secret"), None)
            request = paused.get("request", {}) if paused else {}
            approval_id = request.get("approval_id")
            if (not isinstance(approval_id, str) or approval_id in known or
                    paused.get("step_id") != run.get("waiting_step") or
                    paused.get("attempt") != run.get("waiting_attempt")):
                continue
            self.request(kind="secret_send", destination=request["destination"],
                         location={"source": "run", "run_id": run["id"]},
                         secret_types=request["secret_types"], masked_sample=request["masked_sample"],
                         sha256=request["sha256"], approval_id=approval_id)
            known[approval_id] = True

    def _events(self, *, conn=None):
        after = 0
        while True:
            batch = self._store.events(after=after, limit=500, conn=conn)
            for event in batch:
                if event["type"] in EVENTS:
                    yield event
            if len(batch) < 500:
                return
            after = batch[-1]["seq"]

    def _all(self, *, conn=None) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        for event in self._events(conn=conn):
            approval_id = event["ref"]
            payload = event["payload"]
            if event["type"] == "user_approval.requested":
                result[approval_id] = {"id": approval_id, **payload,
                                       "state": "pending", "created_at": event["created_at"]}
            elif approval_id in result:
                result[approval_id]["state"] = (payload["decision"] if event["type"] == "user_approval.decided"
                                                 else "consumed")
                if event["type"] == "user_approval.decided":
                    result[approval_id]["risk_ack"] = payload.get("risk_ack", False)
        return result

    def recent(self, *, now: datetime | None = None, days: int = RECENT_DAYS,
               limit: int = RECENT_LIMIT) -> list[dict[str, Any]]:
        """GUI5-T51: the approvals decided in the last ``days`` days, newest decision first, ``limit`` at most. Read only.

        It never reads the run pauses (``_sync_run_reviews`` writes) and never returns the digest: only what the person saw
        (kind, destination, location, masked sample) and what happened (decision, when, whether it was used).
        """
        cutoff = ((now or datetime.now(timezone.utc)) - timedelta(days=days)).isoformat()
        rows: dict[str, dict[str, Any]] = {}
        for event in self._events():
            approval_id, payload = event["ref"], event["payload"]
            if event["type"] == "user_approval.requested":
                rows[approval_id] = {
                    "id": approval_id, "kind": payload.get("kind"), "destination": payload.get("destination"),
                    "location": payload.get("location"), "secret_types": payload.get("secret_types", []),
                    "masked_sample": payload.get("masked_sample", ""), "created_at": event["created_at"],
                    "state": "pending", "decided_at": None, "consumed": False, "consumed_at": None}
            elif approval_id in rows and event["type"] == "user_approval.decided":
                rows[approval_id].update(state=payload["decision"], decided_at=event["created_at"])
            elif approval_id in rows:
                rows[approval_id].update(consumed=True, consumed_at=event["created_at"])
        shown = [row for row in rows.values() if row["decided_at"] and row["kind"] not in HIDDEN_KINDS
                 and _utc(row["decided_at"]) >= cutoff]
        shown.sort(key=lambda row: row["decided_at"], reverse=True)
        return shown[:limit]

    def request(self, *, kind: str, destination: str | dict[str, str], location: str | dict[str, str],
                secret_types: list[str] | tuple[str, ...] = (), masked_sample: str = "",
                sha256: str, approval_id: str | None = None) -> dict[str, Any]:
        if kind not in KINDS or not _HASH.fullmatch(sha256):
            raise ServiceError(INVALID_REQUEST, "Invalid approval kind or SHA-256", status=422)
        if not isinstance(destination, (str, dict)) or not isinstance(location, (str, dict)):
            raise ServiceError(INVALID_REQUEST, "Invalid approval destination or location", status=422)
        if len(str(destination)) > 300 or len(str(location)) > 300 or len(masked_sample) > 160:
            raise ServiceError(INVALID_REQUEST, "Approval description is too long", status=422)
        if masked_sample and not any(mark in masked_sample for mark in ("*", "…", "••")):
            raise ServiceError(INVALID_REQUEST, "The sample must be masked", status=422)
        if len(secret_types) > 16 or any(not isinstance(item, str) or len(item) > 60 for item in secret_types):
            raise ServiceError(INVALID_REQUEST, "Invalid secret types", status=422)
        approval_id = approval_id or _new_id()
        payload = {"kind": kind, "destination": destination, "location": location,
                   "secret_types": list(secret_types), "masked_sample": masked_sample, "sha256": sha256}
        with self._store.transaction() as conn:
            if approval_id in self._all(conn=conn):
                raise _approval_error("duplicate_id", approval_id)
            self._store.append_event(conn, "user_approval.requested", actor="system:approval",
                                     ref=approval_id, payload=payload)
            return self._all(conn=conn)[approval_id]

    def status(self, approval_id: str) -> dict[str, Any]:
        self._sync_run_reviews()
        item = self._all().get(approval_id)
        if item is None:
            raise ServiceError(NOT_FOUND, "Approval not found", status=404)
        return item

    def pending(self) -> list[dict[str, Any]]:
        self._sync_run_reviews()
        return [item for item in self._all().values()
                if item["state"] == "pending" and item["kind"] not in HIDDEN_KINDS]

    def pending_like(self, kind: str, *, sha256: str, destination: str | dict[str, str]) -> dict[str, Any] | None:
        """The newest pending approval of ``kind`` for this exact digest and destination, hidden kinds included (EJE-T01)."""
        found = None
        for item in self._all().values():
            if (item["state"] == "pending" and item["kind"] == kind and item["sha256"] == sha256
                    and item["destination"] == destination):
                found = item
        return found

    def decide(self, approval_id: str, decision: str, *, actor: str = ACTOR,
               risk_ack: bool = False) -> dict[str, Any]:
        self._sync_run_reviews()
        if decision not in {"approve", "reject"}:
            raise ServiceError(INVALID_REQUEST, "Decision must be approve or reject", status=422)
        with self._store.transaction() as conn:
            item = self._all(conn=conn).get(approval_id)
            if item is None:
                raise ServiceError(NOT_FOUND, "Approval not found", status=404)
            if item["state"] != "pending":
                raise _approval_error("already_decided", approval_id)
            location = item.get("location")
            office_ack = (item["kind"] == "office_install" and isinstance(location, dict)
                          and location.get("risk_ack_required") is True)
            if ((item["kind"] == "bundle_load" or office_ack) and decision == "approve"
                    and risk_ack is not True):
                message = "Acknowledge the office install risk" if office_ack else "Acknowledge the bundle load risk"
                raise ServiceError("risk_ack_required", message, status=422)
            payload = {"decision": "approved" if decision == "approve" else "rejected"}
            if (item["kind"] == "bundle_load" or office_ack) and decision == "approve":
                payload["risk_ack"] = True
            self._decided_monotonic[approval_id] = self.monotonic()
            self._store.append_event(conn, "user_approval.decided", actor=actor, ref=approval_id,
                                     payload=payload)
            decided = self._all(conn=conn)[approval_id]
        if decision == "approve" and decided.get("kind") in MEMORY_KINDS:
            self._services.memory.apply_approval(decided)       # MEM-T01: the person's click is what trusts or deletes
            return self._all()[approval_id]
        location = decided.get("location")
        if decided.get("kind") == "secret_send" and isinstance(location, dict) and location.get("source") == "run":
            run = self._run_store.get_run(location["run_id"])
            if decision == "approve" and not self.consume(
                    approval_id, sha256=decided["sha256"], destination=decided["destination"]):
                raise _approval_error("not_consumable", approval_id)
            self._run_store.finish_secret_review(run, approval_id=approval_id, sha256=decided["sha256"],
                                                 destination=decided["destination"],
                                                 approve=decision == "approve")
            return self._all()[approval_id]
        return decided

    # SEC-T03: task approvals. The click only approves; the next check of the task's hold consumes it and launches once.
    def peek(self, approval_id: str, *, conn=None) -> dict[str, Any] | None:
        """One approval as the event log shows it, or ``None``; unlike ``status`` it never reads the run pauses."""
        return self._all(conn=conn).get(approval_id)

    def decided_by(self, approval_id: str, *, conn=None) -> str:
        """The actor of the newest decision of this approval, or ``""`` when nobody decided it (ORQ-T70)."""
        actor = ""
        for event in self._events(conn=conn):
            if event["type"] == "user_approval.decided" and event["ref"] == approval_id:
                actor = str(event.get("actor") or "")
        return actor

    def for_task(self, task_id: str, *, sha256: str, destination: str | dict[str, str]) -> dict[str, Any] | None:
        """The newest ``secret_send`` of this task for this exact digest and destination that is still pending or approved."""
        found = None
        for item in self._all().values():
            location = item.get("location")
            if (item.get("kind") == "secret_send" and isinstance(location, dict) and location.get("source") == "task"
                    and location.get("task_id") == task_id and item.get("sha256") == sha256
                    and item.get("destination") == destination and item["state"] in ("pending", "approved")):
                found = item
        return found

    def consume(self, approval_id: str, *, sha256: str, destination: str | dict[str, str], conn=None) -> bool:
        """Atomically spend approval for one exact content digest and destination.

        ``conn`` spends it inside the caller's write transaction, so what the approval allows happens in the same one
        (ORQ-T70); without it the spend is its own transaction.
        """
        if conn is not None:
            return self._consume(conn, approval_id, sha256=sha256, destination=destination)
        with self._store.transaction() as own:
            return self._consume(own, approval_id, sha256=sha256, destination=destination)

    def consume_within(self, approval_id: str, *, sha256: str, destination: str | dict[str, str],
                       seconds: float) -> str:
        """SEC-T10: ``consume``, but only during the ``seconds`` that follow the decision.

        Answers ``consumed``, ``refused`` (what ``consume`` refuses; nothing is written) or ``expired``. An expired
        approval is closed in the same transaction (a ``user_approval.consumed`` event with ``expired``), so no later
        clock and no other caller can spend it. Its age must be known to be accepted: a decision without a readable
        time counts as expired, and so does one of an earlier process that is ahead of the clock.
        """
        with self._store.transaction() as conn:
            fresh = self._decided_within(conn, approval_id, seconds)
            if not self._consume(conn, approval_id, sha256=sha256, destination=destination,
                                 payload={} if fresh else {"expired": True}):
                return "refused"
        self._decided_monotonic.pop(approval_id, None)
        return "consumed" if fresh else "expired"

    def _decided_within(self, conn, approval_id: str, seconds: float) -> bool:
        """Whether fewer than ``seconds`` passed since the first decision, by the stored time and by this process.

        After the computer corrects its clock backwards, ``utcnow`` keeps the new stamps ahead of the clock until it
        catches up. A decision of this process is then measured by the monotonic clock alone; otherwise every launch
        would be refused for that whole time.
        """
        stamp = next((event["created_at"] for event in self._events(conn=conn)
                      if event["type"] == "user_approval.decided" and event["ref"] == approval_id), None)
        try:
            decided = datetime.fromisoformat(stamp)
            if decided.tzinfo is None:                     # every stamp is written with its zone; without it, no guess
                return False
            age = (self.clock() - decided).total_seconds()
        except (TypeError, ValueError, OverflowError):
            return False
        if age >= seconds:
            return False
        known = self._decided_monotonic.get(approval_id)
        if known is None:
            return age >= -CLOCK_SLACK_SECONDS
        return self.monotonic() - known < seconds

    def _consume(self, conn, approval_id: str, *, sha256: str, destination: str | dict[str, str],
                 payload: dict[str, Any] | None = None) -> bool:
        item = self._all(conn=conn).get(approval_id)
        if item is None or item["state"] != "approved":
            return False
        if not secrets.compare_digest(item["sha256"], sha256) or item["destination"] != destination:
            return False
        self._store.append_event(conn, "user_approval.consumed", actor="system:approval",
                                 ref=approval_id, payload=payload or {})
        return True
