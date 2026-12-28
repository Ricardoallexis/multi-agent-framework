# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Durable, single-coordinator review and author-analysis chain.

The event log is the authority. A claimed step is recorded before its task is
launched, so a crash leaves work for a person to resume, never an automatic
launch on the next start.

ORQ-T76: an author may have several chains, one after the other. Each saved plan
begins one, and only the events from the last plan on are read. Whatever a thread
of an earlier chain still does carries the ``plan_ref`` (the ``seq`` of its plan),
so it launches nothing and writes nothing over the chain of now.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from ..executors.antigravity import LAUNCH_FLOOR_PERCENT, applicable_limits, bag_of, lock_file, unlock_file
from ..tasks.envelopes import result_ref
from .errors import ServiceError
from .review_requests import _changed_files, _conflict, review_task_id

_LOG = logging.getLogger(__name__)
_ACTOR = "system:review_chain"
_PLANNED = "review_chain.planned"
_STATE = "review_chain.state"
_STOPPED = "review_chain.stopped"
_CONFIG_NAMES = {"pyproject.toml", "package.json", ".gitignore"}
# ORQ-T73a: the notes of an attempt that a quota warning of its app refused before it started. The engine reads only these
# notes and the hold; which app writes them is the adapter's business.
_LAUNCH_FLOOR_NOTE = "launch_refused: quota_below_launch_floor"
_PAUSE_FLOOR_NOTE = "not_started: quota under the pause floor"
_WARNING_BANDS = ("launch_floor", "pause_floor")
_ATTEMPT_FINISHED, _LIMIT_DETECTED = "executor.attempt_finished", "continuity.limit_detected"
# SEC-T14: how a plan saved before these two settings existed behaves; a plan without any other key is not compared on it.
_OLD_PLAN = {"quota_warning_policy": "ask", "quota_accept_scope": "one_step"}
_RUNNING_STEPS = ("reviewing", "analyzing", "applying")
_DISPATCH_THREAD = "review-chain-dispatch"
_CANCEL_TRIES = 5      # ORQ-T76: a step whose program ends while the Stop cancels it is read again
# ORQ-T79: how old a reading of an app's quota may be to count as now.
_QUOTA_READING_MAX_AGE = timedelta(minutes=2)
# ORQ-T80: the detail of a stop because the author went on while a step read its earlier work.
_NEWER_WORK = "The author delivered newer work than the one this step read."
_TAKEN_STATES = ("running", "submitted", "accepted")      # ORQ-T75: another launch of the step's task runs or delivered
# SEC-T14: how much quota was left, in the evidence that the refused attempt (or the limit it recorded) keeps.
_REMAINING = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?(?:e[+-]?\d+)?)% remaining")


def sensitive_paths(result: dict[str, Any], data_dir: Path | None = None) -> list[str]:
    """Return sensitive changed paths, preserving their reported spelling."""
    found = []
    for original in _changed_files(result):
        path = original.replace("\\", "/").casefold().removeprefix("./").lstrip("/")
        name = path.rsplit("/", 1)[-1]
        important = (name.startswith(".env") or name.startswith("id_rsa") or
                     name.endswith((".pem", ".key")) or "credential" in name or "secret" in name or
                     name in _CONFIG_NAMES or name.startswith("requirements") and name.endswith(".txt") or
                     name.startswith("dockerfile") or ".config." in name or name.startswith("settings.") or
                     "lock" in name and ("package" in name or name.endswith(".lock")) or
                     path.startswith(".github/workflows/") or path.startswith((".local/", "data/")) or
                     name in ("gui-token", "gui-token.json", "offices.json", "apps.json"))
        if data_dir is not None:
            root = str(data_dir).replace("\\", "/").casefold().rstrip("/")
            important = important or path.startswith(root + "/")
        if important and original not in found:
            found.append(original)
    return found


class ReviewChainServices:
    def __init__(self, services):
        self.services = services
        self._descriptor: int | None = None
        self._started = False
        self._chain_locks: dict[str, threading.RLock] = {}
        self._locks_lock = threading.Lock()
        self._ends: dict[str, tuple[tuple[Any, ...], int]] = {}    # ORQ-T74: the last end dispatched, per chain
        # ORQ-T74: ``end``, the one the dispatch of this thread handles; ORQ-T76: ``plan_ref``, the chain it was told to
        self._told = threading.local()

    def _chain_lock(self, author_id: str) -> threading.RLock:
        with self._locks_lock:
            return self._chain_locks.setdefault(author_id, threading.RLock())

    @property
    def coordinator(self) -> bool:
        return self._descriptor is not None

    def start(self) -> bool:
        """Take one nonblocking OS lock for the lifetime of this service."""
        if self._started:
            return self.coordinator
        self._started = True
        path = Path(self.services.settings.db_path).parent / "review-chain.lock"
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        if not lock_file(descriptor):
            os.close(descriptor)
            return False
        if os.name != "nt":
            held, named = os.fstat(descriptor), os.stat(path)
            if (held.st_dev, held.st_ino) != (named.st_dev, named.st_ino):
                unlock_file(descriptor)
                os.close(descriptor)
                return False
        self._descriptor = descriptor
        return True

    def close(self) -> None:
        """Release the OS lock; services that outlive one app may take it again at the next start."""
        if self._descriptor is not None:
            unlock_file(self._descriptor)
            os.close(self._descriptor)
            self._descriptor = None
        self._started = False

    def start_and_reconcile(self) -> None:
        if self.start():
            self.reconcile()

    def require_coordinator(self) -> None:
        if not self._started:
            self.start()
        if not self.coordinator:
            raise ServiceError("chain_coordinator_busy", "Another server coordinates review chains for this store.",
                               status=409)

    @staticmethod
    def _plan_seq(conn, author_id: str) -> int | None:
        """The ``seq`` of the last plan of this author, which begins its chain of now; ``None`` without a chain."""
        return conn.execute("SELECT MAX(seq) AS seq FROM team_events WHERE task_id=? AND type=?",
                            (author_id, _PLANNED)).fetchone()["seq"]

    @staticmethod
    def _last_event(conn, author_id: str, since: int | None, kinds: tuple[str, ...]) -> tuple[str | None, dict[str, Any]]:
        """The type and payload of the last event of ``kinds`` in the chain that begins at ``since``."""
        row = conn.execute(f"SELECT type, payload_json FROM team_events WHERE task_id=? AND seq>? AND type IN "
                           f"({','.join('?' * len(kinds))}) ORDER BY seq DESC LIMIT 1",
                           (author_id, since or 0, *kinds)).fetchone()
        return (row["type"], json.loads(row["payload_json"] or "{}")) if row else (None, {})

    def _events(self, author_id: str) -> list[dict[str, Any]]:
        """The events of the chain of now, its plan first (ORQ-T76: never those of an earlier chain of this author)."""
        with self.services.tasks.store.db.connect() as conn:
            rows = conn.execute("SELECT seq, type, payload_json FROM team_events WHERE task_id=? AND type IN (?,?,?) "
                                "AND seq>=(SELECT MAX(seq) FROM team_events WHERE task_id=? AND type=?) ORDER BY seq",
                                (author_id, _PLANNED, _STATE, _STOPPED, author_id, _PLANNED)).fetchall()
        return [{"seq": row["seq"], "type": row["type"], "payload": json.loads(row["payload_json"] or "{}")}
                for row in rows]

    def _stopped(self, author_id: str, plan_ref: int) -> bool:
        """Whether the person stopped the chain of ``plan_ref``, also when another one was confirmed after it."""
        with self.services.tasks.store.db.connect() as conn:
            row = conn.execute("SELECT type FROM team_events WHERE task_id=? AND type IN (?,?) AND seq>? ORDER BY seq "
                               "LIMIT 1", (author_id, _PLANNED, _STOPPED, plan_ref)).fetchone()
        return row is not None and row["type"] == _STOPPED

    def status(self, author_id: str) -> dict[str, Any] | None:
        events = self._events(author_id)
        if not events:
            return None
        planned = events[0]["payload"]
        state = {"step": "reviewing", "stop": None, "detail": None}
        for event in events:
            if event["type"] in (_STATE, _STOPPED):
                state.update(event["payload"])
        analysis_id = state.get("analysis_task_id")
        result = None
        if analysis_id:
            try:
                result = self.services.envelopes.get_result(analysis_id)
            except ServiceError as error:
                if error.status != 404:
                    raise
        warning = state.get("quota_warning") if state.get("stop") == "quota_warning" else None
        return {"plan": planned, "plan_ref": events[0]["seq"], "step": state["step"], "stop": state.get("stop"),
                "round": state.get("round", 0), "rounds": planned.get("rounds", 0),
                "reviewer_task_id": state.get("reviewer_task_id", planned["reviewer"]["task_id"]),
                "detail": state.get("detail"), "sensitive": state.get("sensitive") or [],
                "analysis_task_id": analysis_id, "analysis_result": result,
                # ORQ-T73a: the step a quota warning stopped, only while the chain waits for the person's acceptance
                "quota_warning": warning,
                # SEC-T14: the quota left in that warning (``None`` when it was not recorded), for the person to see
                "quota_remaining_percent": self._remaining_percent(warning) if warning else None,
                # ORQ-T73b: the acceptance under the pause floor that also covers the next steps, only while a step runs
                "quota_acceptance": (state.get("quota_acceptance") if state.get("stop") is None
                                     and state["step"] in _RUNNING_STEPS else None)}

    def open_chain(self, author_id: str) -> dict[str, Any] | None:
        """GUI5-T71, read only: the chain of now of this author while it runs a step or waits for the answer to a quota warning.

        ``None`` without a chain, and for one that stopped, ended or waits for the person's decision: nothing goes on there.
        Also for one whose saved rows cannot be read: nothing can go on from it, and «Stop» could not open the way either."""
        try:
            chain = self.status(author_id)
        except (ServiceError, ValueError, KeyError, TypeError, AttributeError):
            _LOG.warning("The review chain of %s cannot be read; it does not hold its work", author_id, exc_info=True)
            return None
        if chain is None:
            return None
        running = chain["stop"] is None and chain["step"] in _RUNNING_STEPS
        return chain if running or chain["quota_warning"] else None

    def _remaining_percent(self, warning: dict[str, Any]) -> float | None:
        """SEC-T14, read only: the percent of quota left that made this warning, from the events of its own attempt."""
        with self.services.tasks.store.db.connect() as conn:
            rows = conn.execute("SELECT seq, type, payload_json FROM team_events WHERE task_id=? AND seq>=? AND type IN "
                                "(?,?) ORDER BY seq", (warning["task_id"], warning["attempt_seq"], _ATTEMPT_FINISHED,
                                                       _LIMIT_DETECTED)).fetchall()
        texts = []
        for row in rows:
            if row["type"] == _ATTEMPT_FINISHED and row["seq"] != warning["attempt_seq"]:
                break
            texts.append(json.loads(row["payload_json"] or "{}").get("evidence"))
        hold = (self.services.tasks.get_task(warning["task_id"]).get("continuity") or {}).get("hold") or {}
        if warning["pause_seq"] is not None and hold.get("pause_seq") == warning["pause_seq"]:
            texts.append(hold.get("evidence"))       # a second stop with the same work records no new limit
        for text in texts:
            found = _REMAINING.search(text) if isinstance(text, str) else None
            if found:
                return float(found.group(1))
        return None

    def _write(self, author_id: str, kind: str, payload: dict[str, Any]) -> None:
        """Append one event. A state goes to the chain of now: nothing is written after its Stop, nor (ORQ-T76) when its
        ``plan_ref`` is the one of an earlier chain."""
        store = self.services.tasks.store
        with store.transaction() as conn:
            task = store.get_task(author_id, conn=conn)
            if task is None:
                return
            if kind == _STATE:
                plan_ref = self._plan_seq(conn, author_id)
                if payload.get("plan_ref", plan_ref) != plan_ref:
                    return
                if self._last_event(conn, author_id, plan_ref, (_STATE, _STOPPED))[0] == _STOPPED:
                    return
                previous = self._last_event(conn, author_id, plan_ref, (_STATE,))[1]
                payload = {"round": previous.get("round", 0), "plan_ref": plan_ref, **payload}
            store.append_event(conn, kind, actor=_ACTOR, group_id=task["group_id"], task_id=author_id,
                               payload=payload)

    def terms(self, author_id: str) -> dict[str, Any]:
        """SEC-T14, read only: what a plan of this author would freeze now, besides the reviewer and the rounds.

        The person's click is bound to these values and ``plan`` receives the same ones as ``confirmed``."""
        task = self.services.tasks.get_task(author_id)
        folder_id = (task.get("continuity") or {}).get("folder_id")
        permission = "write" if task["file_scope"] else "read"
        folder_path = None
        if folder_id:
            folder = self.services.project_folders.resolve_for_launch(folder_id)
            permission, folder_path = folder["permission"], folder["path"]
        settings = self.services.gui_settings
        return {"folder_id": folder_id, "folder_path": folder_path, "permission": permission,
                "continuity": settings.resolve("continuity"),
                # ORQ-T73a: «ask» (stop the step and ask in the chat) or «accept_on_confirm», frozen at confirmation
                "quota_warning_policy": settings.chain_quota_warning()["mode"],
                # ORQ-T73b: «one_step» or «whole_chain»: how far one acceptance under the pause floor reaches, frozen too
                "quota_accept_scope": settings.chain_quota_accept_scope()["mode"]}

    def plan(self, author_id: str, reviewer_id: str, reviewer_executor_id: str, reviewer_model: str | None,
             *, actor: str, confirmed_ref: str | None = None, rounds: int = 0,
             confirmed: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """Save what the person confirmed, once, and return the chain's status.

        ORQ-T75: only for an author ``request_review`` would take (``submitted``, with a result of its current attempt), with
        the same 409 otherwise and nothing saved: a plan left alive by a refused request would run under a later click. A
        chain that is still open is returned only for the same reviewer task, app, model and rounds; anything else is a 409
        ``chain_plan_differs``.

        ORQ-T76: open is a chain that runs or waits at a quota warning. After one that stopped or ended, this saves a new
        plan and the chain begins again: no stop, round, warning or acceptance of the earlier one is kept. The first id of
        the attempt's reviewer (``<author>-review-<attempt>``) stands for the one ``request_review`` will use, ``-2``,
        ``-3``… after a cancelled one. When that reviewer already started or delivered, nothing would move a new plan:
        none is saved and the answer is the chain as it is (``None`` without one).

        SEC-T14: ``confirmed`` is the answer of ``terms`` that the person's click was bound to. The plan freezes those
        values, not the ones of now; if the folder, its path or its permission is another one by now, nothing is saved (409),
        and an open chain that froze other values is not the one confirmed. Without it, the values of now are frozen."""
        self.require_coordinator()
        with self._chain_lock(author_id):
            return self._plan(author_id, reviewer_id, reviewer_executor_id, reviewer_model, actor=actor,
                              confirmed_ref=confirmed_ref, rounds=rounds, confirmed=confirmed)

    def check_plan(self, author_id: str, reviewer_id: str, reviewer_executor_id: str, reviewer_model: str | None,
                   *, rounds: int, confirmed: dict[str, Any]) -> None:
        """SEC-T14, read only: raise what ``plan`` would refuse now, before the person's click is asked or spent."""
        self.require_coordinator()
        with self._chain_lock(author_id):
            self._reviewable(author_id, (reviewer_id, reviewer_executor_id, reviewer_model, rounds), confirmed)

    def check_plain_review(self, author_id: str) -> None:
        """SEC-T14, read only: raise what ``request_plain_review`` would refuse now."""
        with self._chain_lock(author_id):
            self._reviewable(author_id, None)

    def request_plain_review(self, author_id: str, *, actor: str) -> dict[str, Any]:
        """SEC-T14: ``request_review`` for a review without a chain, never while a chain of this author is open: its end would
        move a plan that this request did not confirm. A reviewer that already started is returned as always."""
        with self._chain_lock(author_id):
            self._reviewable(author_id, None)
            return self.services.review_requests.request_review(author_id, actor=actor)

    def _reviewable(self, author_id: str, asked: tuple[str, str, str | None, int] | None,
                    confirmed: dict[str, Any] | None = None) -> tuple[str, dict[str, Any] | None, bool, bool]:
        """The one check of a review of this author, before and after the click: ``(reviewer_id, chain, started, fresh)``.

        ``asked`` is ``(reviewer_id, executor_id, model, rounds)`` of a chain, or ``None`` for a plain review. ``started`` is
        whether the attempt's reviewer already started or delivered; ``fresh``, whether a new plan can be saved: not once it
        started, nor while the chain is the open one asked for."""
        task, _result, next_id, found = self.services.review_requests.next_reviewer(author_id)
        reviewer_id = next_id if asked is None or asked[0] == review_task_id(author_id, task["attempt"]) else asked[0]
        existing = self.status(author_id)
        started = found is not None and (found["state"] != "open" or found["attempt"] > 0
                                         or bool((found.get("continuity") or {}).get("hold")))
        if existing is None or not (existing["quota_warning"] or (
                existing["stop"] is None and existing["step"] in _RUNNING_STEPS)):
            return reviewer_id, existing, started, not started
        if asked is None:
            differs = not started
        else:
            _asked_id, executor_id, model, rounds = asked
            reviewer = existing["plan"]["reviewer"]
            differs = (reviewer["executor_id"] != executor_id or (reviewer["model"] or None) != (model or None)
                       or existing["rounds"] != rounds
                       or reviewer_id not in (reviewer["task_id"], existing["reviewer_task_id"])
                       or confirmed is not None and any(existing["plan"].get(key, _OLD_PLAN.get(key, value)) != value
                                                        for key, value in json.loads(json.dumps(confirmed)).items()))
        if differs:
            raise _conflict("Another review chain of this task is still open; stop it before asking for a different one",
                            "chain_plan_differs", task_id=author_id, step=existing["step"])
        return reviewer_id, existing, started, False

    def _still_confirmed(self, author_id: str, confirmed: dict[str, Any]) -> bool:
        """SEC-T14: whether the folder, its path and its permission are the ones the person's click was bound to."""
        try:
            now = self.terms(author_id)
        except ServiceError:
            return False        # the folder is no longer registered or available
        return all(now[key] == confirmed[key] for key in ("folder_id", "folder_path", "permission"))

    def _plan(self, author_id: str, reviewer_id: str, reviewer_executor_id: str, reviewer_model: str | None,
              *, actor: str, confirmed_ref: str | None, rounds: int,
              confirmed: dict[str, Any] | None = None) -> dict[str, Any] | None:
        reviewer_id, existing, started, fresh = self._reviewable(
            author_id, (reviewer_id, reviewer_executor_id, reviewer_model, rounds), confirmed)
        # Also for an open plan whose reviewer has not started: this click is about to start it.
        if confirmed is not None and not started and not self._still_confirmed(author_id, confirmed):
            raise _conflict("The folder or its permission changed after it was confirmed; nothing was started",
                            "user_click_required", cause="request_changed", task_id=author_id)
        if not fresh:
            return existing
        routes = self.services.executors.status(author_id)["task"].get("routings") or []
        author_route = routes[-1] if routes else {}
        plan = {"reviewer": {"executor_id": reviewer_executor_id, "model": reviewer_model,
                             "task_id": reviewer_id},
                "author": {"executor_id": author_route.get("executor_id"),
                           "model": author_route.get("model")},
                "analyze": True, "rounds": rounds,
                "actor": actor, "confirmed_at": datetime.now(timezone.utc).isoformat(),
                "confirmation_ref": confirmed_ref,
                **(self.terms(author_id) if confirmed is None else confirmed)}
        self._write(author_id, _PLANNED, plan)
        self._ends.pop(author_id, None)      # an end of the earlier chain is not one of this chain
        try:
            result = self.services.envelopes.get_result(author_id)
            paths = sensitive_paths(result, Path(self.services.settings.data_dir))
        except ServiceError:
            paths = []
        if paths:
            self._write(author_id, _STATE, {"sensitive": paths})
        return self.status(author_id)

    def stop_reason(self, author_id: str, reason: str, detail: str | None = None, *,
                    quota_warning: dict[str, Any] | None = None, plan_ref: int | None = None) -> None:
        """Stop the chain of now for ``reason`` while it runs; with ``plan_ref``, only if it still is that chain."""
        chain = self.status(author_id)
        if chain is None:
            return
        store = self.services.tasks.store
        with store.transaction() as conn:
            task = store.get_task(author_id, conn=conn)
            if task is None:
                return
            current = self._plan_seq(conn, author_id)
            if current != (chain["plan_ref"] if plan_ref is None else plan_ref):
                return
            kind, state = self._last_event(conn, author_id, current, (_STATE, _STOPPED))
            if kind == _STOPPED or state.get("step") in ("stopped", "waiting_person"):
                return
            store.append_event(conn, _STATE, actor=_ACTOR, group_id=task["group_id"], task_id=author_id,
                               payload={"step": "waiting_person", "stop": reason, "detail": detail,
                                        "round": chain["round"], "quota_warning": quota_warning,
                                        "quota_acceptance": None, "plan_ref": current})
        if quota_warning is None:
            self._release_reviewer(author_id, current)

    def _release_reviewer(self, author_id: str, plan_ref: int) -> None:
        """ORQ-T76: cancel the reviewer that a chain which stopped left ``paused`` without ever delivering.

        Nothing takes that review on, and while it exists every new request for the same attempt gets it back instead of
        starting one. Cancelled, the next confirmed request makes another reviewer; nothing is launched here. Left alone:
        the reviewer of a chain that waits at a quota warning, one that works or delivered, and one that waits for the
        person's answer (a permission, a session open in its app, the secrets of its text)."""
        try:
            with self._chain_lock(author_id):
                chain = self.status(author_id)
                if (chain is None or chain["plan_ref"] != plan_ref or chain["step"] != "waiting_person"
                        or chain["stop"] in (None, "quota_warning")):
                    return
                reviewer_id = chain["reviewer_task_id"]
                reviewer = self.services.tasks.get_task(reviewer_id)
                if reviewer["state"] != "paused" or self._working(reviewer_id):
                    return
                if self._awaits_person(reviewer):
                    return
                try:
                    self.services.envelopes.get_result(reviewer_id)
                except ServiceError as error:
                    if error.status != 404:
                        raise
                    # At the revision read above: a resume that takes the reviewer at this very moment wins and is not cut off.
                    self.services.tasks.transition(reviewer_id, "cancel", actor=_ACTOR,
                                                   cause=f"review chain stopped: {chain['stop']}",
                                                   expected_revision=reviewer["revision"])
        except ServiceError as error:
            if error.status in (404, 409):
                return      # the program ended before the reviewer was made, or somebody moved it first
            _LOG.exception("Could not cancel the paused reviewer of the stopped chain of %s", author_id)

    def stop(self, author_id: str) -> dict[str, Any]:
        if self.status(author_id) is None:
            raise ServiceError("chain_not_found", "This launch has no review chain.", status=404)
        with self._chain_lock(author_id):
            chain = self.status(author_id)
            if chain is None:
                raise ServiceError("chain_not_found", "This launch has no review chain.", status=404)
            # ORQ-T75: a round that waits at a quota warning is that round too: its author task goes with it.
            was_applying = "applying" in (chain["step"], (chain["quota_warning"] or {}).get("step"))
            if chain["step"] != "stopped":
                self._write(author_id, _STOPPED, {"step": "stopped", "stop": "stopped_by_person",
                                                  "quota_acceptance": None})
            running_elsewhere = False
            for task_id in (chain["reviewer_task_id"], chain.get("analysis_task_id"),
                            author_id if was_applying else None):
                if not task_id:
                    continue
                try:
                    running_elsewhere = self._cancel_step(task_id) or running_elsewhere
                except ServiceError:
                    _LOG.exception("Could not cancel review-chain step %s", task_id)
        return {**self.status(author_id), "stopped": True, "running_elsewhere": running_elsewhere}

    def _cancel_step(self, task_id: str) -> bool:
        """Cancel a step of a chain that the person stopped; ``True`` when it runs in another process.

        ORQ-T76: its program may end, by this very cancel or by itself, before the cancel of the task is written. The task is
        then read again: left ``paused`` it is cancelled, or it would block every other review of the attempt; delivered or
        waiting for the person's answer, it is left as it is."""
        ran = False
        for left in range(_CANCEL_TRIES - 1, -1, -1):
            task = self.services.tasks.get_task(task_id)
            if task["state"] == "running":
                if self.services.executors.background.get(task_id) is None:
                    if self.services.tasks.get_task(task_id)["state"] == "running":
                        # Its owner must be allowed to submit the result before this chain stops.
                        return True
                    ran = True
                    continue
                self.services.executors.background.cancel(task_id)
            elif ran and self._awaits_person(task):
                return False
            if task["state"] not in ("open", "claimed", "running", "paused", "needs_changes"):
                return False
            try:
                self.services.tasks.transition(task_id, "cancel", actor=_ACTOR,
                                               cause="review chain stopped by person",
                                               expected_revision=task["revision"])
                return False
            except ServiceError as error:
                if error.status != 409 or not left:
                    raise
                ran = ran or task["state"] == "running"
        return False

    def _cancel_started_step(self, author_id: str, task_id: str, plan_ref: int) -> None:
        """Cancel a step of the chain of ``plan_ref`` that started or was made while the person stopped that chain. The
        author's own task is left alone once another chain was confirmed: its work is the one that chain reviews."""
        with self._chain_lock(author_id):
            if self._stopped(author_id, plan_ref) and (
                    task_id != author_id or self.status(author_id)["plan_ref"] == plan_ref):
                try:
                    self._cancel_step(task_id)
                except ServiceError:
                    _LOG.exception("Could not cancel stopped review-chain step %s", task_id)

    def _launch_step(self, author_id: str, task_id: str, executor_id: str,
                     model: str | None, actor: str, step: str, *, plan_ref: int,
                     accept_quota_warning: bool | None = None, quota_pause_seq: int | None = None) -> None:
        """Launch one step of the chain of ``plan_ref``, only while it is the chain of now.

        ``accept_quota_warning`` left out follows the plan (ORQ-T73a: 5B accepts the
        warnings when the chain is confirmed, and never with a ``quota_pause_seq``); the person's acceptance in the chat
        passes ``True`` for that one launch, with the ``pause_seq`` of the step's own hold under the pause floor.

        ORQ-T73b: left out, a step of a chain whose plan froze ``whole_chain`` and whose person accepted a pause of this
        step's app (``accepted_pause``) is launched with that acceptance, that ``pause_seq`` and this chain's id, so it may
        cross that same pause and nothing else; a pause with another ``seq`` still stops the chain with «quota».
        ORQ-T79: so does a step that uses another quota of the app, unless a recent reading says it is in no warning; the
        detail of that stop says why.

        ORQ-T75: a launch that got no free place (``waiting_turn``) starts nothing, now or later: an automatic step stops
        the chain with ``no_free_place`` and an accepted one waits for the person again (``_not_started``). A refusal of an
        accepted step is always raised, so that ``_continue_step`` does the same.

        ORQ-T80: ``applying`` runs with the effort of the author's last run (``_author_effort``)."""
        chain_id, clicked = None, accept_quota_warning is True
        # Before the lock: it may read the app's quota, and «Stop» must not wait for that. ``run_task`` asks it again.
        accepted_seq, gap = (self._step_acceptance(author_id, task_id, executor_id) if accept_quota_warning is None
                             else (None, None))
        with self._chain_lock(author_id):
            chain = self.status(author_id)
            if chain["plan_ref"] != plan_ref or chain["step"] != step or chain["stop"]:
                self._cancel_started_step(author_id, task_id, plan_ref)
                return
            if clicked and self.services.tasks.get_task(task_id)["state"] in _TAKEN_STATES:
                return      # ORQ-T75: a resume of the paused step won; its own end moves the chain on
            if accept_quota_warning is None:
                quota_pause_seq = accepted_seq
                if quota_pause_seq is not None:
                    accept_quota_warning, chain_id = True, author_id
                else:
                    accept_quota_warning = chain["plan"].get("quota_warning_policy") == "accept_on_confirm"
        accepted: dict[str, Any] = {"accept_quota_warning": True} if accept_quota_warning else {}
        if accepted and quota_pause_seq is not None:
            accepted["quota_pause_seq"] = quota_pause_seq
        if accepted and chain_id is not None:
            accepted["quota_chain_id"] = chain_id
        try:
            effort = self._author_effort(author_id, executor_id, model) if step == "applying" else None
            try:
                answer = self.services.executors.run_task(task_id, executor_id, model, actor=actor, **accepted,
                                                          **({"effort": effort} if effort else {}))
            except ServiceError as error:
                if not effort or (error.details or {}).get("reason") != "effort_not_supported":
                    raise
                # The app stopped taking that level since then: nothing started, and its default is what a round had before.
                _LOG.warning("%s no longer takes the effort %r; the round of %s runs without it", executor_id, effort,
                             author_id)
                answer = self.services.executors.run_task(task_id, executor_id, model, actor=actor, **accepted)
            if isinstance(answer, dict) and answer.get("outcome") == "waiting_turn":
                self._not_started(author_id, task_id, step, chain["round"], plan_ref, clicked=clicked, no_place=True)
        except ServiceError as error:
            if not self._stopped(author_id, plan_ref):
                if clicked or (error.details or {}).get("reason") != "executor_paused":
                    raise
                # ORQ-T73a: a pause of the app in force that this step did not write: it has no hold of its own to cross.
                # ORQ-T79: the detail is of the look that decided; the second one is for a quota that fell after it.
                self.stop_reason(author_id, "quota", gap or self._step_acceptance(author_id, task_id, executor_id)[1],
                                 plan_ref=plan_ref)
        finally:
            self._cancel_started_step(author_id, task_id, plan_ref)

    def _author_effort(self, author_id: str, executor_id: str, model: str | None) -> str | None:
        """ORQ-T80: the effort of the author's last run, when that run was of this same app and model."""
        routes = self.services.executors.status(author_id)["task"].get("routings") or []
        route = routes[-1] if routes else {}
        return route.get("effort") if (route.get("executor_id"), route.get("model")) == (executor_id, model) else None

    def _not_started(self, author_id: str, task_id: str, step: str, number: int, plan_ref: int, *, clicked: bool,
                     no_place: bool = False) -> None:
        """ORQ-T75: stop the chain at a step that did not start, only if it is still at that very step.

        Nothing is written when the chain moved on, stopped, or the step's task runs or delivered (another launch of it won).
        After the person's click the chain waits again for the quota warning its task is still paused by, so the click can
        be repeated and «Stop» stays there; without one in force, and for an automatic step, it stops with
        ``no_free_place`` or ``start_refused``."""
        with self._chain_lock(author_id):
            chain = self.status(author_id)
            if (chain is None or chain["plan_ref"] != plan_ref or chain["stop"] or chain["step"] != step
                    or chain["round"] != number or self._step_task(chain, author_id) != task_id
                    or self.services.tasks.get_task(task_id)["state"] in _TAKEN_STATES):
                return
            warning = self._last_quota_stop(chain, task_id)[0] if clicked else None
            if warning is not None and warning["band"] in _WARNING_BANDS:
                self.stop_reason(author_id, "quota_warning", quota_warning=warning)
            else:
                self.stop_reason(author_id, "no_free_place" if no_place else "start_refused")

    def _author_of(self, task_id: str) -> str | None:
        """The author whose chain of now has ``task_id`` as a reviewer or as its analysis. ORQ-T76: a step of an earlier
        chain belongs to none, so its end moves nothing."""
        with self.services.tasks.store.db.connect() as conn:
            rows = conn.execute("SELECT task_id, MAX(seq) AS seq FROM team_events WHERE type=? GROUP BY task_id "
                                "ORDER BY seq DESC", (_PLANNED,)).fetchall()
        for row in rows:
            events = self._events(row["task_id"])
            related = {events[0]["payload"].get("reviewer", {}).get("task_id")}
            for event in events[1:]:
                related.update((event["payload"].get("reviewer_task_id"), event["payload"].get("analysis_task_id")))
            if task_id in related:
                return row["task_id"]
        return None

    def _working(self, task_id: str) -> bool:
        """ORQ-T74: an attempt of ``task_id`` is in progress in this server, which will tell the chain when it ends.

        The state of the task is not enough: one left ``running`` with no attempt behind it never ends by itself."""
        return self.services.executors.background.get(task_id) is not None

    def _dispatch_end(self, author_id: str, task_id: str, chain: dict[str, Any]) -> None:
        """Dispatch the end of a step's attempt once (ORQ-T74).

        An attempt in the background that ends within the caller's wait is told twice: by its thread and by ``run_task``.
        The same attempt in the same step and round is the same end. The exception is a hand-off made by a dispatch whose
        candidate was refused before its attempt: no attempt is new, but the task changed and somebody must stop the chain;
        that notice comes in the thread of the dispatch that handles this same end (a dispatch that launched the attempt
        gives its second notice in a dispatch thread too, but one of an earlier end)."""
        attempts = self.services.executors.status(task_id)["task"].get("attempts") or []
        seq = attempts[-1].get("seq") if attempts else None
        end: tuple[Any, ...] | None = None
        if seq is not None:
            end = (chain["step"], chain["round"], task_id, seq)
            revision = self.services.tasks.get_task(task_id)["revision"]
            with self._chain_lock(author_id):
                known = self._ends.get(author_id)
                if known is not None and known[0] == end and (
                        known[1] == revision or getattr(self._told, "end", None) != end):
                    return
                self._ends[author_id] = (end, revision)
        threading.Thread(target=self._run_dispatch, args=(author_id, task_id, end, chain["plan_ref"]), daemon=True,
                         name=_DISPATCH_THREAD).start()

    def _run_dispatch(self, author_id: str, task_id: str, end: tuple[Any, ...] | None, plan_ref: int) -> None:
        self._told.end, self._told.plan_ref = end, plan_ref
        self._dispatch(author_id, task_id)

    def after_attempt(self, task_id: str) -> None:
        """Never propagate dispatch failures into the completed attempt.

        ORQ-T74: ``run_task`` also calls this when it answers «running»; while the attempt is in progress the notice is
        ignored, and the one of its real end moves the chain. ORQ-T76: the end of a step that waited at a quota warning and
        that somebody resumed outside the chain takes the chain on or stops it (``_ended_outside``)."""
        author_id = plan_ref = None
        try:
            author_id = task_id if self.status(task_id) is not None else self._author_of(task_id)
            if author_id is None:
                return
            plan_ref = self.status(author_id)["plan_ref"]
            if not self.coordinator:
                if not self._ended_outside(author_id, task_id):
                    self.stop_reason(author_id, "restart", plan_ref=plan_ref)
                return
            if self._working(task_id) or self._ended_outside(author_id, task_id):
                return
            if self._stop_at_quota_warning(author_id, task_id):
                return
            chain = self.status(author_id)
            if chain is None or chain["stop"] or chain["step"] not in ("reviewing", "applying", "analyzing"):
                return      # stopped or waiting for the person: ``_advance`` would do nothing, so nothing is dispatched
            if author_id == task_id:
                if chain["step"] == "applying":
                    self._dispatch_end(author_id, task_id, chain)
                    return
                task = self.services.tasks.get_task(task_id)
                attempts = self.services.executors.status(task_id)["task"].get("attempts") or []
                if task["state"] == "paused" and attempts and attempts[-1].get("outcome") == "quota_exhausted":
                    self.stop_reason(author_id, "quota", plan_ref=plan_ref)
                return
            self._dispatch_end(author_id, task_id, chain)
        except Exception:
            _LOG.exception("Review-chain dispatch failed after %s", task_id)
            if author_id:
                self._record_failure(author_id, plan_ref)

    def _ended_outside(self, author_id: str, task_id: str, *, go_on: bool = True) -> bool:
        """ORQ-T76: the step that a quota warning stopped ended without the person's click (a resume when the pause was
        over, by the server or by the command line). ``True`` when the chain, or what it waits for, changed.

        Delivered in the attempt right after the warned one, and of the work the plan is about: the chain is back at that
        step and its end is dispatched, so it goes on by the plan already confirmed; no pause is lifted, nothing is
        accepted, and the next warning asks the person as always. A process that does not coordinate starts nothing: it
        leaves the chain waiting, and the person's click takes it on. A new quota warning replaces the one shown; any other
        end stops the chain with its cause. Still running, or no newer attempt: ``False``.

        SEC-T14: with ``go_on`` false (before the person's click) a chain that would go on is left as it is, also ``True``."""
        with self._chain_lock(author_id):
            chain = self.status(author_id)
            old = chain["quota_warning"] if chain is not None else None
            if old is None or old["task_id"] != task_id:
                return False
            task, step = self.services.tasks.get_task(task_id), old["step"]
            attempts = [item for item in self.services.executors.status(task_id)["task"].get("attempts") or []
                        if item["seq"] > old["attempt_seq"]]
            if task["state"] == "running" or not attempts and task["state"] != "cancelled":
                return False
            state: dict[str, Any] = {"step": "waiting_person", "stop": None, "detail": None, "quota_warning": None,
                                     "quota_acceptance": None, "plan_ref": chain["plan_ref"]}
            outcome = attempts[-1].get("outcome") if attempts else None
            if task["state"] == "submitted":
                state["stop"] = ("out_of_plan" if len(attempts) != 1 or outcome != "submitted" else
                                 self._plan_drift(author_id, chain["plan"], step, task_id))
                if state["stop"] is None:
                    if not self.coordinator:
                        return False
                    if not go_on:
                        return True
                    state["step"] = step
            else:
                warning = self._last_quota_stop({**chain, "step": step}, task_id)[0]
                if warning is not None and warning["band"] in _WARNING_BANDS:
                    state.update(stop="quota_warning", quota_warning=warning)
                elif warning is not None or outcome == "quota_exhausted":
                    state["stop"] = "quota"
                else:
                    state["stop"] = ("reviewer_failed" if step == "reviewing" else "failed" if step == "analyzing" else
                                     "author_blocked" if self._blocked(task, outcome) else "author_failed")
            self._write(author_id, _STATE, state)
            if state["step"] == step:
                self._dispatch_end(author_id, task_id, self.status(author_id))
            else:
                self._release_reviewer(author_id, chain["plan_ref"])
            return True

    @staticmethod
    def _blocked(task: dict[str, Any], outcome: str | None) -> bool:
        """Whether the task waits for the person's answer in its own chat."""
        return outcome in ("permission_blocked", "blocked_open_session") or bool(task.get("waiting"))

    def _awaits_person(self, task: dict[str, Any]) -> bool:
        """ORQ-T76: whether a paused step goes on with an answer of the person: ``_blocked``, or the secrets of its text."""
        attempts = self.services.executors.status(task["id"])["task"].get("attempts") or []
        outcome = attempts[-1].get("outcome") if attempts else None
        return self._blocked(task, outcome) or outcome == "secret_review_required"

    @staticmethod
    def _step_task(chain: dict[str, Any], author_id: str) -> str | None:
        return (chain["reviewer_task_id"] if chain["step"] == "reviewing" else
                author_id if chain["step"] == "applying" else chain.get("analysis_task_id"))

    def _last_quota_stop(self, chain: dict[str, Any], task_id: str) -> tuple[dict[str, Any] | None, int]:
        """ORQ-T73a: how the last attempt of a paused step ended at its app's quota, and how many attempts it has.

        ``band`` is ``launch_floor`` (the app refused to start under its launch floor; nothing is paused), ``pause_floor``
        (it did not start under its pause floor, paused the app and held this task: ``pause_seq`` is the pause of that
        hold) or ``limit`` (any other quota stop before the start, such as no quota left). ``None`` otherwise."""
        task = self.services.tasks.get_task(task_id)
        view = self.services.executors.status(task_id)["task"]
        attempts = view.get("attempts") or []
        if task["state"] != "paused" or not attempts:
            return None, len(attempts)
        last = attempts[-1]
        notes = [str(note) for note in last.get("notes") or []]
        hold = view.get("hold") or {}
        executor_id = last.get("executor_id") or hold.get("executor_id")
        if _LAUNCH_FLOOR_NOTE in notes:
            band, pause_seq = "launch_floor", None
        elif (_PAUSE_FLOOR_NOTE in notes and type(hold.get("pause_seq")) is int
              and hold.get("executor_id") == executor_id):
            band, pause_seq = "pause_floor", hold["pause_seq"]
        elif any(note.startswith("not_started:") for note in notes):
            band, pause_seq = "limit", None
        else:
            return None, len(attempts)
        return ({"step": chain["step"], "task_id": task_id, "attempt_seq": last["seq"], "band": band,
                 "pause_seq": pause_seq, "executor_id": executor_id}, len(attempts))

    def _asked_warning(self, chain: dict[str, Any], task_id: str) -> dict[str, Any] | None:
        """The quota warning of the step that the person may accept in the chat (the plan says «ask»), else None."""
        if chain["plan"].get("quota_warning_policy", "ask") != "ask":
            return None
        warning, _count = self._last_quota_stop(chain, task_id)
        return warning if warning is not None and warning["band"] in _WARNING_BANDS else None

    def _stop_at_quota_warning(self, author_id: str, task_id: str) -> bool:
        """ORQ-T73a, before any dispatch: stop the step whose attempt a quota warning ended, while it is fresh.

        The first attempt of the initial review (the one the review route launches) is always classified here, whatever
        the policy or the Continuity: under the launch floor or the pause floor the chain waits for the person
        (``quota_warning``; ORQ-T73b: the route keeps that paused reviewer, so the person's click relaunches it); at the
        limit it stops with ``quota`` and the route cancels the reviewer. Nothing is dispatched for it, so no hand-off
        relaunches it. Any other step waits for the person when the plan says «ask» and either nothing is paused or the
        frozen Continuity would not hand it over; otherwise the dispatch decides, as before."""
        with self._chain_lock(author_id):
            chain = self.status(author_id)
            if chain is None or chain["stop"] or chain["step"] not in ("reviewing", "applying", "analyzing"):
                return False
            if task_id != self._step_task(chain, author_id):
                return False
            warning, count = self._last_quota_stop(chain, task_id)
            if warning is None:
                return False
            plan = chain["plan"]
            if (chain["step"] == "reviewing" and chain["round"] == 0 and task_id == plan["reviewer"]["task_id"]
                    and count == 1):
                if warning["band"] in _WARNING_BANDS:
                    self.stop_reason(author_id, "quota_warning", quota_warning=warning)
                else:
                    self.stop_reason(author_id, "quota")
                return True
            if (warning["band"] in _WARNING_BANDS and plan.get("quota_warning_policy", "ask") == "ask"
                    and (warning["band"] == "launch_floor" or (plan.get("continuity") or {}).get("mode") != "auto")):
                self.stop_reason(author_id, "quota_warning", quota_warning=warning)
                return True
        return False

    def _paused(self, executor_id: str | None) -> bool:
        return any(row["executor_id"] == executor_id and (row["paused_until"] or row["paused_open_ended"])
                   for row in self.services.executors.status()["executors"])

    def _acceptance(self, chain: dict[str, Any], executor_id: str | None, model: str | None) -> tuple[int | None, str | None]:
        """ORQ-T73b: the ``pause_seq`` of the acceptance this running chain keeps for ``executor_id``, while that app is
        still paused; ``None`` with ``one_step`` (or a plan from before this setting), with no acceptance, with any stop.

        ORQ-T79: also ``None`` when it does not reach the quota a run of ``model`` uses; the second value then says why."""
        acceptance = chain.get("quota_acceptance")
        if (chain["plan"].get("quota_accept_scope") != "whole_chain" or not isinstance(acceptance, dict)
                or chain["stop"] or chain["step"] not in _RUNNING_STEPS or not executor_id
                or acceptance.get("executor_id") != executor_id or type(acceptance.get("pause_seq")) is not int
                or not self._paused(executor_id)):
            return None, None
        gap = self._quota_gap(acceptance.get("quota_family"), executor_id, model)
        return (acceptance["pause_seq"], None) if gap is None else (None, gap)

    def _step_acceptance(self, author_id: str, task_id: str, executor_id: str | None) -> tuple[int | None, str | None]:
        """``_acceptance`` for ``task_id``, only while it is the task of the step this chain runs, with the model of the plan."""
        chain = self.status(author_id)
        if chain is None or task_id != self._step_task(chain, author_id):
            return None, None
        role = chain["plan"]["reviewer" if chain["step"] == "reviewing" else "author"]
        return self._acceptance(chain, executor_id, role["model"] if role["executor_id"] == executor_id else None)

    def _quota_gap(self, accepted: Any, executor_id: str, model: str | None) -> str | None:
        """ORQ-T79: why accepting a warning of the ``accepted`` quota of an app does not cover a run of ``model``, or ``None``.

        An app may have several quotas (``bag_of`` says which one a model uses). The acceptance covers the runs on that same
        quota. For another one (and with no model, when the app looks at all of them) the person saw no warning, so there
        must be none: a recent reading has to say that ``LAUNCH_FLOOR_PERCENT`` or more is left. An acceptance that does not
        say its quota (saved by an earlier version) covers no later step."""
        if not isinstance(accepted, str) or not accepted or bag_of(accepted) != accepted:
            return "The accepted warning does not say which quota of the app it was about, so it covers only its own step."
        needed = bag_of(model)
        if needed == accepted:
            return None
        left = self._other_quota_left(accepted, executor_id, model)
        if left is not None and left >= LAUNCH_FLOOR_PERCENT:
            return None
        return (f"The accepted warning was about the quota «{accepted}» of the app. This step also uses "
                + (f"its quota «{needed}», " if needed else "the other one, ")
                + ("and how much is left of that one is not known now." if left is None else
                   f"which has {left:g} % left and was not accepted."))

    def _other_quota_left(self, accepted: str, executor_id: str, model: str | None) -> float | None:
        """The least that is left, in percent, of the limits that bind a run of ``model`` and are not of the ``accepted`` quota,
        as «Usage» reads them (it spends no model). ``None`` unless that reading is recent and has both windows and every
        number of those limits."""
        try:
            plans, app = self.services.usage.plans(), executor_id.removesuffix("_cli")
            entry = next(item for item in plans["apps"] if item["app"] == app)
            seen = (entry.get("source") or {}).get("observed_at")
            if not seen:
                return None
            age = (datetime.fromisoformat(plans["generated_at"].replace("Z", "+00:00"))
                   - datetime.fromisoformat(seen.replace("Z", "+00:00")))
            if not timedelta(0) <= age <= _QUOTA_READING_MAX_AGE:
                return None
            rows = [SimpleNamespace(name=item["group"], window=item["window"], used=item["used_percent"])
                    for item in entry["windows"]]
        except Exception:  # noqa: BLE001 - a quota that cannot be read is not known, so nothing starts on it
            _LOG.warning("The quota of %s could not be read for a review-chain step", executor_id, exc_info=True)
            return None
        rows = [row for row in applicable_limits(rows, model) if bag_of(row.name) != accepted]
        windows: dict[str, set[str]] = {}
        for row in rows:
            if row.used is None:
                return None
            quota = bag_of(row.name)
            if quota is not None:
                windows.setdefault(quota, set()).add(row.window)
        if not windows or any(not {"five_hour", "weekly"} <= found for found in windows.values()):
            return None
        return round(min(100.0 - row.used for row in rows), 6)

    def _warned_quota(self, task_id: str, attempt: dict[str, Any]) -> str | None:
        """ORQ-T79: which quota of its app refused ``attempt``, the last one of a step held under the pause floor: the one of
        its model or, with no model, the one that the evidence of that hold names. ``None`` when neither says it."""
        hold = (self.services.tasks.get_task(task_id).get("continuity") or {}).get("hold") or {}
        return bag_of(attempt.get("model")) or bag_of(hold.get("evidence"))

    def accepted_pause(self, author_id: str, task_id: str, executor_id: str | None) -> int | None:
        """ORQ-T73b, read only: the ``pause_seq`` the person accepted for the next steps of this chain, or ``None``.

        Only when the plan froze ``whole_chain``, the state keeps a ``quota_acceptance`` (written by
        ``continue_after_quota_warning`` for a click under the pause floor), the chain runs a step (``reviewing``,
        ``analyzing`` or ``applying``, no stop), ``task_id`` is that step's own task (the reviewer, the analysis, or the
        author while it applies) and ``executor_id`` is the app of the acceptance, still paused. Any stop, the Stop and the
        final wait end it; a new acceptance replaces it. The executors ask it before they let a step cross a pause.

        ORQ-T79: only for the quota of the app whose warning was accepted. A step that uses another one gets it only while a
        recent reading says that one is in no warning (it may ask the app for its usage: never call it with a lock)."""
        return self._step_acceptance(author_id, task_id, executor_id)[0]

    def _reads(self, task_id: str, author: dict[str, Any]) -> bool:
        """Whether ``task_id`` was made for the attempt the author is at (the ``result://`` reference in its context)."""
        context = self.services.envelopes.store.task_context(task_id) or {}
        return result_ref(author["id"], author["attempt"]) in (context.get("context_refs") or [])

    def _plan_drift(self, author_id: str, plan: dict[str, Any], step: str, task_id: str) -> str | None:
        """What changed since the person confirmed the chain (``out_of_plan`` or ``permission``), as a dispatch sees it.

        ORQ-T75: a step that reads the author's work (every one but ``applying``) also needs the author ``submitted`` at the
        attempt its task was made for (``_reads``; ``_advance`` asks it too): older work is neither reviewed nor
        analyzed, and its answer never opens a round on newer work."""
        author = self.services.tasks.get_task(author_id)
        if step != "applying" and (author["state"] != "submitted" or not self._reads(task_id, author)):
            return "out_of_plan"
        if self.services.tasks.get_group(author["group_id"])["lifecycle_state"] == "closed":
            return "out_of_plan"
        folder_id = (author.get("continuity") or {}).get("folder_id")
        if folder_id != plan["folder_id"]:
            return "out_of_plan"
        if folder_id:
            try:
                folder = self.services.project_folders.resolve_for_launch(folder_id)
            except ServiceError:
                return "out_of_plan"
            if "folder_path" in plan and folder["path"] != plan["folder_path"]:
                return "out_of_plan"
            if folder["permission"] != plan["permission"]:
                return "permission"
        return None

    def check_continue(self, author_id: str, *, expected: dict[str, Any]) -> None:
        """SEC-T14: raise what ``continue_after_quota_warning`` would refuse now, before the click is asked or spent.

        It launches nothing and accepts nothing. A chain whose plan no longer holds, or whose step ended badly outside, stops
        here with its cause, as it would after the click; one whose step was delivered outside waits for the click. A folder
        that cannot be reached now (a drive that is away) stops nothing here: a 409 ``folder_unavailable``, and it waits."""
        self.require_coordinator()
        with self._chain_lock(author_id):
            self._acceptable(author_id, expected, clicked=False)

    def _acceptable(self, author_id: str, expected: dict[str, Any], *, clicked: bool) -> tuple[
            dict[str, Any], tuple[str, str | None, int | None] | None]:
        """The one check of an acceptance, before and after the click, under the chain's lock: ``(chain, launch)``.

        ``launch`` is ``(executor_id, model, pause_seq)`` of the step to launch, or ``None`` when it was delivered outside and
        the chain goes on without launching it (``clicked``) or would (before the click)."""
        chain = self.status(author_id)
        if chain is None:
            raise ServiceError("chain_not_found", "This launch has no review chain.", status=404)
        warning = chain["quota_warning"]
        if chain["step"] != "waiting_person" or warning is None:
            raise ServiceError("chain_not_waiting", "This chain is not waiting for a quota warning.", status=409,
                               details={"stop": chain["stop"]})
        seen = {"task_id": warning["task_id"], "attempt_seq": warning["attempt_seq"],
                "pause_seq": warning["pause_seq"], "round": chain["round"]}
        current, _count = self._last_quota_stop({**chain, "step": warning["step"]}, warning["task_id"])
        if isinstance(expected, dict) and "remaining_percent" in expected:       # the percent that the click was bound to
            seen["remaining_percent"] = chain["quota_remaining_percent"]
        shown = isinstance(expected, dict) and {key: expected.get(key) for key in seen} == seen
        folder_id = chain["plan"]["folder_id"]
        if shown and not clicked and folder_id:
            try:
                self.services.project_folders.resolve_for_launch(folder_id)
            except ServiceError as error:
                raise _conflict("The folder of the chain cannot be reached now; the chain keeps waiting",
                                "folder_unavailable", task_id=author_id, folder_id=folder_id) from error
        if not shown or current != warning:
            if shown and self._ended_outside(author_id, warning["task_id"], go_on=clicked):
                before, chain = chain, self.status(author_id)
                if chain["stop"] is None or not clicked and chain == before:
                    return chain, None
            raise ServiceError("chain_step_changed", "The stop changed since it was shown; read it again.",
                               status=409, details={"stop": chain["stop"]})
        drift = self._plan_drift(author_id, chain["plan"], warning["step"], warning["task_id"])
        if drift is not None:
            self._write(author_id, _STATE, {"step": "waiting_person", "stop": drift, "detail": None,
                                            "quota_warning": None, "quota_acceptance": None,
                                            "plan_ref": chain["plan_ref"]})
            self._release_reviewer(author_id, chain["plan_ref"])
            raise ServiceError("chain_step_changed", "The plan of the chain changed while it waited; it stopped.",
                               status=409, details={"stop": drift})
        role = chain["plan"]["reviewer"] if warning["step"] == "reviewing" else chain["plan"]["author"]
        executor_id, model = role["executor_id"], role["model"]
        if warning["executor_id"] != executor_id:        # a read-only candidate had taken the step
            last = self.services.executors.status(warning["task_id"])["task"]["attempts"][-1]
            executor_id, model = warning["executor_id"], last.get("model")
        pause_seq = warning["pause_seq"] if warning["band"] == "pause_floor" else None
        try:
            self.services.executors._executor(executor_id, quota_pause_seq=pause_seq)
        except ServiceError as error:
            raise ServiceError(error.code, error.message, status=409, details=error.details) from error
        return chain, (executor_id, model, pause_seq)

    def continue_after_quota_warning(self, author_id: str, *, actor: str, expected: dict[str, Any],
                                     approval_id: str | None = None) -> dict[str, Any]:
        """ORQ-T73a: the person accepted in the chat the quota warning that stopped one step; launch that step once.

        ``expected`` (``task_id``, ``attempt_seq``, ``pause_seq``, ``round`` and, when given, ``remaining_percent``) is what
        the person's click was bound to: any difference with the stop of now, or a step task that moved on, is a 409
        ``chain_step_changed`` and nothing starts. The plan is checked again as a dispatch checks it (group, folder, path,
        permission); a change stops the chain with its cause instead (also a 409). The step is relaunched by its own
        assignee with the acceptance for that attempt only and, under the pause floor, the ``pause_seq`` of its own hold;
        the steps after it follow the plan again. A chain that does not wait for a quota warning is a 409
        ``chain_not_waiting``.

        ORQ-T75: an app that cannot start now (a newer pause, off, not activated) is a 409 with that cause, and a start that
        fails after this returned waits again (``_not_started``): either way the chain keeps its warning, for another
        click or «Stop».

        ORQ-T76: when that step was resumed outside and nobody told this chain (another process did it), the click finds
        out: delivered, the chain goes on from it without launching it again; ended badly, a 409 with the stop of now.

        SEC-T14: ``approval_id`` is the person's click, already spent. What is saved for this acceptance says who decided it
        (``decided_by``, from the approval's own event) and which one it was; the actor of the tasks does not change."""
        self.require_coordinator()
        accepted = {"accepted_by": actor}
        if approval_id is not None:
            accepted.update(decided_by=self.services.user_approvals.decided_by(approval_id), approval_id=approval_id)
        with self._chain_lock(author_id):
            chain, launch = self._acceptable(author_id, expected, clicked=True)
            if launch is None:
                return chain
            executor_id, model, pause_seq = launch
            plan, warning = chain["plan"], chain["quota_warning"]
            step, task_id = warning["step"], warning["task_id"]
            assignee = self.services.tasks.get_task(task_id)["assignee"]
            # ORQ-T73b: with «whole_chain» frozen in the plan, a click under the pause floor also covers the next steps
            # of this chain on that same app and that same pause (``accepted_pause``); otherwise it covers this one only.
            reach = ({"pause_seq": warning["pause_seq"], "executor_id": warning["executor_id"],
                      "attempt_seq": warning["attempt_seq"], **accepted}
                     if warning["band"] == "pause_floor" and plan.get("quota_accept_scope") == "whole_chain" else None)
            if reach is not None:       # ORQ-T79: and only on the quota of the app this warning was about
                reach["quota_family"] = self._warned_quota(
                    task_id, self.services.executors.status(task_id)["task"]["attempts"][-1])
            self._write(author_id, _STATE, {"step": step, "stop": None, "detail": None, "quota_warning": None,
                                            **accepted, "quota_acceptance": reach,
                                            "plan_ref": chain["plan_ref"]})
            self._ends.pop(author_id, None)       # the step starts again: a refusal before its attempt is told as an end
        threading.Thread(target=self._continue_step,
                         args=(author_id, task_id, executor_id, model, assignee, step, pause_seq, chain["round"],
                               chain["plan_ref"]),
                         daemon=True, name=_DISPATCH_THREAD).start()
        return self.status(author_id)

    def _continue_step(self, author_id: str, task_id: str, executor_id: str, model: str | None, actor: str,
                       step: str, pause_seq: int | None, number: int, plan_ref: int) -> None:
        try:
            self._launch_step(author_id, task_id, executor_id, model, actor, step, plan_ref=plan_ref,
                              accept_quota_warning=True, quota_pause_seq=pause_seq)
        except Exception:
            _LOG.exception("The accepted review-chain step %s did not start", task_id)
            try:
                self._not_started(author_id, task_id, step, number, plan_ref, clicked=True)
            except Exception:
                _LOG.exception("Could not record the refused review-chain step")

    def _record_failure(self, author_id: str, plan_ref: int | None) -> None:
        try:
            self.stop_reason(author_id, "failed", plan_ref=plan_ref)
        except Exception:
            _LOG.exception("Could not record review-chain failure")

    def _dispatch(self, author_id: str, task_id: str) -> None:
        plan_ref = None
        try:
            plan_ref = (self.status(author_id) or {}).get("plan_ref")
            self._advance(author_id, task_id)
        except Exception:
            _LOG.exception("Review-chain dispatch failed after %s", task_id)
            self._record_failure(author_id, plan_ref)

    def _advance(self, author_id: str, task_id: str) -> None:
        if self._working(task_id):       # ORQ-T74: it started again before this dispatch ran: its next end moves the chain
            with self._chain_lock(author_id):
                known = self._ends.get(author_id)
                if known is not None and known[0] == getattr(self._told, "end", None):
                    del self._ends[author_id]       # if that attempt is refused before it starts, its notice names this end
            self.after_attempt(task_id)      # ignored while it works; if it ended just now, its notice may have been dropped
            return
        chain = self.status(author_id)
        if chain is None or chain["stop"] or chain["step"] not in ("reviewing", "applying", "analyzing"):
            return
        if (task_id != self._step_task(chain, author_id)
                or chain["plan_ref"] != getattr(self._told, "plan_ref", chain["plan_ref"])):
            return      # ORQ-T76: the end of an earlier step, or of a step of an earlier chain, decides nothing
        plan, plan_ref = chain["plan"], chain["plan_ref"]
        author = self.services.tasks.get_task(author_id)
        if self.services.tasks.get_group(author["group_id"])["lifecycle_state"] == "closed":
            self.stop_reason(author_id, "out_of_plan", "The task group closed.", plan_ref=plan_ref)
            return
        if chain["step"] == "applying":
            self._finish_round(author_id, task_id, chain, author)
            return
        if author["state"] != "submitted":
            self.stop_reason(author_id, "quota" if author["state"] == "paused" else
                             "stopped_by_person" if author["state"] == "cancelled" else "out_of_plan", plan_ref=plan_ref)
            return
        routes = self.services.executors.status(author_id)["task"].get("routings") or []
        route = routes[-1] if routes else {}
        expected = plan["author"]
        if (route.get("executor_id"), route.get("model")) != (expected["executor_id"], expected["model"]):
            attempts = self.services.executors.status(author_id)["task"].get("attempts") or []
            limited = any(item.get("outcome") == "quota_exhausted" for item in attempts)
            self.stop_reason(author_id, "quota" if limited else "out_of_plan", "Author routing changed.", plan_ref=plan_ref)
            return
        folder_id = (author.get("continuity") or {}).get("folder_id")
        if folder_id != plan["folder_id"]:
            self.stop_reason(author_id, "out_of_plan", plan_ref=plan_ref)
            return
        if folder_id:
            try:
                folder = self.services.project_folders.resolve_for_launch(folder_id)
            except ServiceError:
                self.stop_reason(author_id, "out_of_plan", plan_ref=plan_ref)
                return
            if "folder_path" in plan and folder["path"] != plan["folder_path"]:
                self.stop_reason(author_id, "out_of_plan", plan_ref=plan_ref)
                return
            if folder["permission"] != plan["permission"]:
                self.stop_reason(author_id, "permission", plan_ref=plan_ref)
                return
        # ORQ-T80: the person may write to the author while this step reads its work. What the step says of older work starts
        # nothing on the newer one, and older work is not handed to another app; a step held by its quota keeps that stop.
        stale, step_task = not self._reads(task_id, author), self.services.tasks.get_task(task_id)
        if stale and not (step_task["state"] == "paused" and (step_task.get("continuity") or {}).get("hold")):
            self.stop_reason(author_id, "out_of_plan", _NEWER_WORK, plan_ref=plan_ref)
            return
        if chain["step"] == "analyzing":
            if task_id == chain["analysis_task_id"]:
                analysis = step_task
                analysis_routes = self.services.executors.status(task_id)["task"].get("routings") or []
                analysis_route = analysis_routes[-1] if analysis_routes else {}
                if (analysis_route.get("executor_id"), analysis_route.get("model")) != (
                        expected["executor_id"], expected["model"]) and not self._allowed_candidate(
                            analysis, analysis_route.get("executor_id"), plan):
                    self.stop_reason(author_id, "out_of_plan", "Analysis routing changed.", plan_ref=plan_ref)
                    return
                if analysis["state"] == "submitted":
                    self._write(author_id, _STATE, {"step": "waiting_person", "stop": None, "quota_acceptance": None,
                                                    "plan_ref": plan_ref})
                elif analysis["state"] == "paused" and (analysis.get("continuity") or {}).get("hold"):
                    if stale or not self._continue_after_quota(author_id, task_id, plan, plan_ref):
                        warning = self._asked_warning(chain, task_id)
                        self.stop_reason(author_id, "quota_warning" if warning else "quota", quota_warning=warning,
                                         plan_ref=plan_ref)
                else:
                    warning = self._asked_warning(chain, task_id)
                    self.stop_reason(author_id, "quota_warning" if warning else "failed", quota_warning=warning,
                                     plan_ref=plan_ref)
            return
        if task_id != chain["reviewer_task_id"]:
            return
        reviewer = step_task
        reviewer_routes = self.services.executors.status(task_id)["task"].get("routings") or []
        reviewer_route = reviewer_routes[-1] if reviewer_routes else {}
        if (reviewer_route.get("executor_id"), reviewer_route.get("model")) != (
                plan["reviewer"]["executor_id"], plan["reviewer"]["model"]) and not self._allowed_candidate(
                    reviewer, reviewer_route.get("executor_id"), plan):
            self.stop_reason(author_id, "out_of_plan", "Reviewer routing changed.", plan_ref=plan_ref)
            return
        if reviewer["state"] != "submitted":
            if reviewer["state"] == "paused" and (reviewer.get("continuity") or {}).get("hold"):
                if stale or not self._continue_after_quota(author_id, task_id, plan, plan_ref):
                    warning = self._asked_warning(chain, task_id)
                    self.stop_reason(author_id, "quota_warning" if warning else "quota", quota_warning=warning,
                                     plan_ref=plan_ref)
            else:
                warning = self._asked_warning(chain, task_id)
                self.stop_reason(author_id, "quota_warning" if warning else "reviewer_failed", quota_warning=warning,
                                 plan_ref=plan_ref)
            return
        try:
            reviewed = self.services.envelopes.get_result(task_id)
        except ServiceError:
            self.stop_reason(author_id, "reviewer_failed", plan_ref=plan_ref)
            return
        verdict = reviewed.get("verdict")
        if verdict not in ("ready", "needs_changes"):
            self.stop_reason(author_id, "reviewer_" + verdict if verdict in ("blocked", "failed") else
                             "reviewer_unknown", plan_ref=plan_ref)
            return
        if verdict == "needs_changes" and chain["round"] < chain["rounds"]:
            self._start_round(author_id, chain, author, reviewer, reviewed)
            return
        executor_id = plan["author"]["executor_id"]
        seq = gap = None
        read_only = self.services.review_requests.enforces_read_only(executor_id)
        if not read_only:
            seq, gap = self._acceptance(chain, executor_id, plan["author"]["model"])
        if not read_only and seq is None:
            # ORQ-T73a: a pause of the author's app in force (one an accepted step left behind) is quota, not a missing guard.
            # ORQ-T73b: unless this chain keeps the person's acceptance of that app's pause for its next steps: the launch
            # below then crosses only that same pause (the executors check it), or the chain stops with «quota».
            # ORQ-T79: ``gap`` says why that acceptance does not reach the quota the author's model uses.
            self.stop_reason(author_id, "quota" if gap or self._paused(executor_id) else "no_read_only", gap,
                             plan_ref=plan_ref)
            return
        store = self.services.tasks.store
        with self._chain_lock(author_id):
            analysis_id = self._analysis_id(author_id, author["attempt"])
            with store.transaction() as conn:
                state = self._last_event(conn, author_id, plan_ref, (_STATE, _STOPPED))[1]
                if (self._plan_seq(conn, author_id) != plan_ref or state.get("step", "reviewing") != "reviewing"
                        or state.get("stop")):
                    return
                store.append_event(conn, _STATE, actor=_ACTOR, group_id=author["group_id"], task_id=author_id,
                                   payload={"step": "analyzing", "analysis_task_id": analysis_id,
                                            "round": chain["round"], "plan_ref": plan_ref})
        if self._stopped(author_id, plan_ref):
            return
        objective = ("Do not change files. Read the review of your work. In summary, explain to the person in plain "
                     "language what the reviewer found, what you recommend applying and why, and what is unnecessary. "
                     "In decisions, give one recommendation per decision. Use verdict ready if no change is needed, "
                     "or needs_changes if you recommend changes.")
        if chain["sensitive"]:
            objective += " Sensitive paths require the person's decision: " + ", ".join(chain["sensitive"])[:700]
        try:
            self.services.tasks.create_task(author["group_id"], analysis_id, "Analyze review: " + author["title"][:180],
                                            actor=_ACTOR, objective=objective, file_scope=[],
                                            depends_on=[{"task_id": task_id, "requires": "submitted"},
                                                        {"task_id": author_id, "requires": "submitted"}],
                                            context_refs=[result_ref(author_id, author["attempt"]),
                                                          result_ref(task_id, reviewer["attempt"])],
                                            continuity={"folder_id": folder_id} if folder_id else None)
        except ServiceError as error:
            if error.status != 409:
                raise
        self._launch_step(author_id, analysis_id, executor_id, plan["author"]["model"], _ACTOR,
                          "analyzing", plan_ref=plan_ref)

    def _analysis_id(self, author_id: str, attempt: int) -> str:
        """The first free id for the analysis of this attempt: ``-2``, ``-3``… when an earlier chain has the first one."""
        number = 1
        while True:
            suffix = f"-analysis-{attempt}" + (f"-{number}" if number > 1 else "")
            analysis_id = author_id[:128 - len(suffix)] + suffix
            try:
                self.services.tasks.get_task(analysis_id)
            except ServiceError as error:
                if error.status == 404:
                    return analysis_id
                raise
            number += 1

    def _start_round(self, author_id: str, chain: dict[str, Any], author: dict[str, Any],
                     reviewer: dict[str, Any], reviewed: dict[str, Any]) -> None:
        from .tasks import review_task
        plan, plan_ref = chain["plan"], chain["plan_ref"]
        number = chain["round"] + 1
        with self._chain_lock(author_id):
            current = self.status(author_id)
            if (current["plan_ref"] != plan_ref or current["step"] != "reviewing" or current["stop"]
                    or current["round"] != chain["round"]):
                return
            self._write(author_id, _STATE, {"step": "applying", "round": number,
                                            "reviewer_task_id": reviewer["id"], "plan_ref": plan_ref})
            if self.status(author_id)["step"] != "applying":
                return
            confirmed = datetime.fromisoformat(plan["confirmed_at"].replace("Z", "+00:00"))
            cause = (f"Round {number} of {chain['rounds']}, confirmed by the person at "
                     f"{confirmed.astimezone().strftime('%H:%M')} (event {plan_ref})")
            try:
                review_task(self.services.tasks, author_id, "request_changes", actor=plan["actor"],
                            cause=cause, expected_revision=author["revision"],
                            result_refs=[result_ref(reviewer["id"], reviewed["attempt"])])
            except ServiceError as error:
                self.stop_reason(author_id, "out_of_plan", error.code, plan_ref=plan_ref)
                return
            if self._stopped(author_id, plan_ref):
                self._cancel_started_step(author_id, author_id, plan_ref)
                return
        self._launch_step(author_id, author_id, plan["author"]["executor_id"],
                          plan["author"]["model"], plan["actor"], "applying", plan_ref=plan_ref)

    def _finish_round(self, author_id: str, task_id: str, chain: dict[str, Any],
                      author: dict[str, Any]) -> None:
        if task_id != author_id:
            return
        plan, plan_ref = chain["plan"], chain["plan_ref"]
        attempts = self.services.executors.status(author_id)["task"].get("attempts") or []
        if author["state"] != "submitted":
            outcome = attempts[-1].get("outcome") if attempts else None
            warning = self._asked_warning(chain, author_id)
            reason = ("quota_warning" if warning else "quota" if outcome == "quota_exhausted" else
                      "author_blocked" if self._blocked(author, outcome) else "author_failed")
            self.stop_reason(author_id, reason, quota_warning=warning, plan_ref=plan_ref)
            return
        try:
            result = self.services.envelopes.get_result(author_id)
        except ServiceError:
            self.stop_reason(author_id, "author_failed", plan_ref=plan_ref)
            return
        asks = bool(result.get("questions")) and result.get("verdict") != "failed"
        if result.get("verdict") in ("blocked", "failed") and not asks:
            self.stop_reason(author_id, "author_" + result["verdict"], plan_ref=plan_ref)
            return
        paths = sensitive_paths(result, Path(self.services.settings.data_dir))
        if paths:
            self.stop_reason(author_id, "sensitive_path", paths[0], plan_ref=plan_ref)
            return
        if asks:
            self.stop_reason(author_id, "author_questions", plan_ref=plan_ref)
            return
        routes = self.services.executors.status(author_id)["task"].get("routings") or []
        route = routes[-1] if routes else {}
        if (route.get("executor_id"), route.get("model")) != (
                plan["author"]["executor_id"], plan["author"]["model"]):
            self.stop_reason(author_id, "quota" if any(a.get("outcome") == "quota_exhausted" for a in attempts)
                             else "out_of_plan", plan_ref=plan_ref)
            return
        folder_id = (author.get("continuity") or {}).get("folder_id")
        if folder_id != plan["folder_id"]:
            self.stop_reason(author_id, "out_of_plan", plan_ref=plan_ref)
            return
        if folder_id:
            try:
                folder = self.services.project_folders.resolve_for_launch(folder_id)
            except ServiceError:
                self.stop_reason(author_id, "out_of_plan", plan_ref=plan_ref)
                return
            if "folder_path" in plan and folder["path"] != plan["folder_path"]:
                self.stop_reason(author_id, "out_of_plan", plan_ref=plan_ref)
                return
            if folder["permission"] != plan["permission"]:
                self.stop_reason(author_id, "permission", plan_ref=plan_ref)
                return
        with self._chain_lock(author_id):
            current = self.status(author_id)
            if current["plan_ref"] != plan_ref or current["step"] != "applying":
                return
            asked = self.services.review_requests.request_review(author_id, actor=plan["actor"])
            reviewer_id = asked["review_task_id"]
            self._write(author_id, _STATE, {"step": "reviewing", "round": chain["round"],
                                            "reviewer_task_id": reviewer_id, "plan_ref": plan_ref})
            if self._stopped(author_id, plan_ref):
                self._cancel_started_step(author_id, reviewer_id, plan_ref)
                return
        self._launch_step(author_id, reviewer_id, plan["reviewer"]["executor_id"],
                          plan["reviewer"]["model"], _ACTOR, "reviewing", plan_ref=plan_ref)

    def _allowed_candidate(self, task: dict[str, Any], executor_id: str | None,
                           plan: dict[str, Any]) -> bool:
        snapshot = plan["continuity"]
        if snapshot.get("mode") != "auto" or not executor_id or snapshot.get("candidates", {}).get(
                executor_id) not in ("ask", "no_ask"):
            return False
        continuity = task.get("continuity") or {}
        if executor_id not in (continuity.get("chain") or []):
            return False
        if int(continuity.get("handoffs") or 0) > int(snapshot.get("max_handoffs") or 0):
            return False
        # ORQ-T76: it already took the step, so a pause of the app is not a missing guard; the step itself says how it ended.
        return self.services.review_requests.enforces_read_only(executor_id, paused=True)

    def _continue_after_quota(self, author_id: str, task_id: str,
                              plan: dict[str, Any], plan_ref: int) -> bool:
        snapshot = plan["continuity"]
        if snapshot.get("mode") != "auto":
            return False
        task = self.services.tasks.get_task(task_id)
        continuity = task.get("continuity") or {}
        if int(continuity.get("handoffs") or 0) >= int(snapshot.get("max_handoffs") or 0):
            return False
        hold = continuity.get("hold") or {}
        origin = hold.get("executor_id")
        for candidate, setting in snapshot.get("candidates", {}).items():
            if setting not in ("ask", "no_ask") or candidate == origin or candidate in (continuity.get("chain") or []):
                continue
            if not self.services.review_requests.enforces_read_only(candidate):
                continue
            with self._chain_lock(author_id):
                if self._stopped(author_id, plan_ref) or self.status(author_id)["plan_ref"] != plan_ref:
                    return False
            try:
                self.services.executors.handoff_task(task_id, candidate, actor=plan["actor"], run=True)
                self._cancel_started_step(author_id, task_id, plan_ref)
                return True
            except ServiceError:
                self._cancel_started_step(author_id, task_id, plan_ref)
                _LOG.info("Read-only candidate could not take review step %s", task_id, exc_info=True)
        return False

    def reconcile(self) -> None:
        if not self.coordinator:
            return
        with self.services.tasks.store.db.connect() as conn:
            ids = [row["task_id"] for row in conn.execute("SELECT DISTINCT task_id FROM team_events WHERE type=?",
                                                          (_PLANNED,))]      # ORQ-T76: each author once, at its last chain
        for author_id in ids:
            chain = self.status(author_id)
            if chain is None or chain["step"] not in ("reviewing", "applying", "analyzing") or chain["stop"]:
                if chain is not None:
                    self._release_reviewer(author_id, chain["plan_ref"])      # one that an earlier version left paused
                continue
            step_id = (chain["reviewer_task_id"] if chain["step"] == "reviewing" else
                       author_id if chain["step"] == "applying" else chain["analysis_task_id"])
            if step_id:
                try:
                    step = self.services.tasks.get_task(step_id)
                except ServiceError:
                    step = None
                if step and step["state"] == "running":
                    with self.services.tasks.store.db.connect() as conn:
                        row = conn.execute("SELECT created_at FROM team_events WHERE task_id=? AND type=? "
                                           "ORDER BY seq DESC LIMIT 1", (step_id, "executor.heartbeat")).fetchone()
                    if row:
                        seen = datetime.fromisoformat(row["created_at"].replace("Z", "+00:00"))
                        if datetime.now(timezone.utc) - seen < timedelta(seconds=
                                self.services.settings.availability_heartbeat_seconds * 3):
                            continue
                # ORQ-T75: the program ended between the person's click and the start of the step: its task is still paused by
                # the warning, so the chain waits for the click again. Nothing is launched here.
                warning = self._last_quota_stop(chain, step_id)[0] if step else None
                if warning is not None and warning["band"] in _WARNING_BANDS:
                    self.stop_reason(author_id, "quota_warning", quota_warning=warning)
                    continue
            self.stop_reason(author_id, "restart")
