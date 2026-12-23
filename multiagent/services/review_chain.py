# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Durable, single-coordinator review and author-analysis chain.

The event log is the authority. A claimed step is recorded before its task is
launched, so a crash leaves work for a person to resume, never an automatic
launch on the next start.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ..executors.antigravity import lock_file, unlock_file
from ..tasks.envelopes import result_ref
from .errors import ServiceError
from .review_requests import _changed_files, _conflict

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
_RUNNING_STEPS = ("reviewing", "analyzing", "applying")
_DISPATCH_THREAD = "review-chain-dispatch"
_TAKEN_STATES = ("running", "submitted", "accepted")      # ORQ-T75: another launch of the step's task runs or delivered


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
        self._told = threading.local()        # ORQ-T74: ``end``, the one the dispatch of this thread handles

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

    def _events(self, author_id: str) -> list[dict[str, Any]]:
        with self.services.tasks.store.db.connect() as conn:
            rows = conn.execute("SELECT type, payload_json FROM team_events WHERE task_id=? AND type IN (?,?,?) "
                                "ORDER BY seq", (author_id, _PLANNED, _STATE, _STOPPED)).fetchall()
        return [{"type": row["type"], "payload": json.loads(row["payload_json"] or "{}")}
                for row in rows]

    def status(self, author_id: str) -> dict[str, Any] | None:
        events = self._events(author_id)
        planned = next((event["payload"] for event in events if event["type"] == _PLANNED), None)
        if planned is None:
            return None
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
        return {"plan": planned, "step": state["step"], "stop": state.get("stop"),
                "round": state.get("round", 0), "rounds": planned.get("rounds", 0),
                "reviewer_task_id": state.get("reviewer_task_id", planned["reviewer"]["task_id"]),
                "detail": state.get("detail"), "sensitive": state.get("sensitive") or [],
                "analysis_task_id": analysis_id, "analysis_result": result,
                # ORQ-T73a: the step a quota warning stopped, only while the chain waits for the person's acceptance
                "quota_warning": state.get("quota_warning") if state.get("stop") == "quota_warning" else None,
                # ORQ-T73b: the acceptance under the pause floor that also covers the next steps, only while a step runs
                "quota_acceptance": (state.get("quota_acceptance") if state.get("stop") is None
                                     and state["step"] in _RUNNING_STEPS else None)}

    def _write(self, author_id: str, kind: str, payload: dict[str, Any]) -> None:
        store = self.services.tasks.store
        with store.transaction() as conn:
            task = store.get_task(author_id, conn=conn)
            if task is None:
                return
            if kind == _STATE:
                terminal = conn.execute("SELECT type FROM team_events WHERE task_id=? AND type IN (?,?) "
                                        "ORDER BY seq DESC LIMIT 1", (author_id, _STATE, _STOPPED)).fetchone()
                if terminal and terminal["type"] == _STOPPED:
                    return
                planned = conn.execute("SELECT seq FROM team_events WHERE task_id=? AND type=? ORDER BY seq LIMIT 1",
                                       (author_id, _PLANNED)).fetchone()
                last = conn.execute("SELECT payload_json FROM team_events WHERE task_id=? AND type=? "
                                    "ORDER BY seq DESC LIMIT 1", (author_id, _STATE)).fetchone()
                previous = json.loads(last["payload_json"] or "{}") if last else {}
                payload = {"round": previous.get("round", 0), "plan_ref": planned["seq"] if planned else None,
                           **payload}
            store.append_event(conn, kind, actor=_ACTOR, group_id=task["group_id"], task_id=author_id,
                               payload=payload)

    def plan(self, author_id: str, reviewer_id: str, reviewer_executor_id: str, reviewer_model: str | None,
             *, actor: str, confirmed_ref: str | None = None, rounds: int = 0) -> dict[str, Any]:
        """Save what the person confirmed, once, and return the chain's status.

        ORQ-T75: only for an author ``request_review`` would take (``submitted``, with a result of its current attempt), with
        the same 409 otherwise and nothing saved: a plan left alive by a refused request would run under a later click. A
        chain that still runs is returned only for the same reviewer task, app, model and rounds; anything else is a 409
        ``chain_plan_differs``. A chain that stopped or ended launches nothing more and is returned as before."""
        self.require_coordinator()
        with self._chain_lock(author_id):
            return self._plan(author_id, reviewer_id, reviewer_executor_id, reviewer_model, actor=actor,
                              confirmed_ref=confirmed_ref, rounds=rounds)

    def _plan(self, author_id: str, reviewer_id: str, reviewer_executor_id: str, reviewer_model: str | None,
              *, actor: str, confirmed_ref: str | None, rounds: int) -> dict[str, Any]:
        task = self.services.tasks.get_task(author_id)
        if task["state"] != "submitted":
            raise _conflict(f"Task {author_id} is {task['state']}; a review is asked for a submitted task",
                            "author_not_submitted", task_id=author_id, status=task["state"])
        if self.services.review_requests._result(author_id, task["attempt"]) is None:
            raise _conflict(f"Task {author_id} has no result of attempt {task['attempt']} to review", "no_result",
                            task_id=author_id, attempt=task["attempt"])
        existing = self.status(author_id)
        if existing is not None:
            reviewer = existing["plan"]["reviewer"]
            live = existing["stop"] is None and existing["step"] in _RUNNING_STEPS
            if live and (reviewer["executor_id"] != reviewer_executor_id
                         or (reviewer["model"] or None) != (reviewer_model or None) or existing["rounds"] != rounds
                         or reviewer_id not in (reviewer["task_id"], existing["reviewer_task_id"])):
                raise _conflict("Another review chain of this task is still open; stop it before asking for a different one",
                                "chain_plan_differs", task_id=author_id, step=existing["step"])
            return existing
        routes = self.services.executors.status(author_id)["task"].get("routings") or []
        author_route = routes[-1] if routes else {}
        folder_id = (task.get("continuity") or {}).get("folder_id")
        permission = "write" if task["file_scope"] else "read"
        folder_path = None
        if folder_id:
            folder = self.services.project_folders.resolve_for_launch(folder_id)
            permission, folder_path = folder["permission"], folder["path"]
        plan = {"reviewer": {"executor_id": reviewer_executor_id, "model": reviewer_model,
                             "task_id": reviewer_id},
                "author": {"executor_id": author_route.get("executor_id"),
                           "model": author_route.get("model")},
                "folder_id": folder_id, "folder_path": folder_path, "permission": permission,
                "analyze": True, "rounds": rounds,
                "actor": actor, "confirmed_at": datetime.now(timezone.utc).isoformat(),
                "confirmation_ref": confirmed_ref,
                "continuity": self.services.gui_settings.resolve("continuity"),
                # ORQ-T73a: «ask» (stop the step and ask in the chat) or «accept_on_confirm», frozen at confirmation
                "quota_warning_policy": self.services.gui_settings.chain_quota_warning()["mode"],
                # ORQ-T73b: «one_step» or «whole_chain»: how far one acceptance under the pause floor reaches, frozen too
                "quota_accept_scope": self.services.gui_settings.chain_quota_accept_scope()["mode"]}
        self._write(author_id, _PLANNED, plan)
        try:
            result = self.services.envelopes.get_result(author_id)
            paths = sensitive_paths(result, Path(self.services.settings.data_dir))
        except ServiceError:
            paths = []
        if paths:
            self._write(author_id, _STATE, {"sensitive": paths})
        return self.status(author_id)

    def stop_reason(self, author_id: str, reason: str, detail: str | None = None, *,
                    quota_warning: dict[str, Any] | None = None) -> None:
        chain = self.status(author_id)
        if chain is None:
            return
        store = self.services.tasks.store
        with store.transaction() as conn:
            task = store.get_task(author_id, conn=conn)
            if task is None:
                return
            row = conn.execute("SELECT type, payload_json FROM team_events WHERE task_id=? AND type IN (?,?) "
                               "ORDER BY seq DESC LIMIT 1", (author_id, _STATE, _STOPPED)).fetchone()
            if row:
                state = json.loads(row["payload_json"] or "{}")
                if row["type"] == _STOPPED or state.get("step") in ("stopped", "waiting_person"):
                    return
            store.append_event(conn, _STATE, actor=_ACTOR, group_id=task["group_id"], task_id=author_id,
                               payload={"step": "waiting_person", "stop": reason, "detail": detail,
                                        "round": chain["round"], "quota_warning": quota_warning,
                                        "quota_acceptance": None,
                                        "plan_ref": conn.execute("SELECT seq FROM team_events WHERE task_id=? AND "
                                                                 "type=? ORDER BY seq LIMIT 1",
                                                                 (author_id, _PLANNED)).fetchone()["seq"]})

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
        task = self.services.tasks.get_task(task_id)
        if task["state"] == "running":
            local = self.services.executors.background.get(task_id)
            if local is None:
                # Its owner must be allowed to submit the result before this chain stops.
                return True
            self.services.executors.background.cancel(task_id)
        if task["state"] in ("open", "claimed", "running", "paused", "needs_changes"):
            self.services.tasks.transition(task_id, "cancel", actor=_ACTOR,
                                           cause="review chain stopped by person",
                                           expected_revision=task["revision"])
        return False

    def _cancel_started_step(self, author_id: str, task_id: str) -> None:
        with self._chain_lock(author_id):
            if self.status(author_id)["step"] == "stopped":
                try:
                    self._cancel_step(task_id)
                except ServiceError:
                    _LOG.exception("Could not cancel stopped review-chain step %s", task_id)

    def _launch_step(self, author_id: str, task_id: str, executor_id: str,
                     model: str | None, actor: str, step: str, *, accept_quota_warning: bool | None = None,
                     quota_pause_seq: int | None = None) -> None:
        """Launch one step of the chain. ``accept_quota_warning`` left out follows the plan (ORQ-T73a: 5B accepts the
        warnings when the chain is confirmed, and never with a ``quota_pause_seq``); the person's acceptance in the chat
        passes ``True`` for that one launch, with the ``pause_seq`` of the step's own hold under the pause floor.

        ORQ-T73b: left out, a step of a chain whose plan froze ``whole_chain`` and whose person accepted a pause of this
        step's app (``accepted_pause``) is launched with that acceptance, that ``pause_seq`` and this chain's id, so it may
        cross that same pause and nothing else; a pause with another ``seq`` still stops the chain with «quota».

        ORQ-T75: a launch that got no free place (``waiting_turn``) starts nothing, now or later: an automatic step stops
        the chain with ``no_free_place`` and an accepted one waits for the person again (``_not_started``). A refusal of an
        accepted step is always raised, so that ``_continue_step`` does the same."""
        chain_id, clicked = None, accept_quota_warning is True
        with self._chain_lock(author_id):
            chain = self.status(author_id)
            if chain["step"] != step or chain["stop"]:
                if chain["step"] == "stopped":
                    self._cancel_started_step(author_id, task_id)
                return
            if clicked and self.services.tasks.get_task(task_id)["state"] in _TAKEN_STATES:
                return      # ORQ-T75: a resume of the paused step won; its own end moves the chain on
            if accept_quota_warning is None:
                quota_pause_seq = self.accepted_pause(author_id, task_id, executor_id)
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
            answer = self.services.executors.run_task(task_id, executor_id, model, actor=actor, **accepted)
            if isinstance(answer, dict) and answer.get("outcome") == "waiting_turn":
                self._not_started(author_id, task_id, step, chain["round"], clicked=clicked, no_place=True)
        except ServiceError as error:
            if self.status(author_id)["step"] != "stopped":
                if clicked or (error.details or {}).get("reason") != "executor_paused":
                    raise
                # ORQ-T73a: a pause of the app in force that this step did not write: it has no hold of its own to cross.
                self.stop_reason(author_id, "quota")
        finally:
            self._cancel_started_step(author_id, task_id)

    def _not_started(self, author_id: str, task_id: str, step: str, number: int, *, clicked: bool,
                     no_place: bool = False) -> None:
        """ORQ-T75: stop the chain at a step that did not start, only if it is still at that very step.

        Nothing is written when the chain moved on, stopped, or the step's task runs or delivered (another launch of it won).
        After the person's click the chain waits again for the quota warning its task is still paused by, so the click can
        be repeated and «Stop» stays there; without one in force, and for an automatic step, it stops with
        ``no_free_place`` or ``start_refused``."""
        with self._chain_lock(author_id):
            chain = self.status(author_id)
            if (chain is None or chain["stop"] or chain["step"] != step or chain["round"] != number
                    or self._step_task(chain, author_id) != task_id
                    or self.services.tasks.get_task(task_id)["state"] in _TAKEN_STATES):
                return
            warning = self._last_quota_stop(chain, task_id)[0] if clicked else None
            if warning is not None and warning["band"] in _WARNING_BANDS:
                self.stop_reason(author_id, "quota_warning", quota_warning=warning)
            else:
                self.stop_reason(author_id, "no_free_place" if no_place else "start_refused")

    def _author_of(self, task_id: str) -> str | None:
        with self.services.tasks.store.db.connect() as conn:
            rows = conn.execute("SELECT task_id, payload_json FROM team_events WHERE type=? ORDER BY seq DESC",
                                (_PLANNED,)).fetchall()
        for row in rows:
            plan = json.loads(row["payload_json"] or "{}")
            author_id = row["task_id"]
            analysis = self.status(author_id)
            related = {plan.get("reviewer", {}).get("task_id"),
                       analysis.get("analysis_task_id") if analysis else None}
            if analysis:
                related.add(analysis.get("reviewer_task_id"))
                related.update(event["payload"].get("reviewer_task_id") for event in self._events(author_id))
            if task_id in related:
                return author_id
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
        threading.Thread(target=self._run_dispatch, args=(author_id, task_id, end), daemon=True,
                         name=_DISPATCH_THREAD).start()

    def _run_dispatch(self, author_id: str, task_id: str, end: tuple[Any, ...] | None) -> None:
        self._told.end = end
        self._dispatch(author_id, task_id)

    def after_attempt(self, task_id: str) -> None:
        """Never propagate dispatch failures into the completed attempt.

        ORQ-T74: ``run_task`` also calls this when it answers «running»; while the attempt is in progress the notice is
        ignored, and the one of its real end moves the chain."""
        author_id = None
        try:
            author_id = task_id if self.status(task_id) is not None else self._author_of(task_id)
            if author_id is None:
                return
            if not self.coordinator:
                self.stop_reason(author_id, "restart")
                return
            if self._working(task_id):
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
                    self.stop_reason(author_id, "quota")
                return
            self._dispatch_end(author_id, task_id, chain)
        except Exception:
            _LOG.exception("Review-chain dispatch failed after %s", task_id)
            if author_id:
                self._record_failure(author_id)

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

    def _accepted_seq(self, chain: dict[str, Any], executor_id: str | None) -> int | None:
        """ORQ-T73b: the ``pause_seq`` of the acceptance this running chain keeps for ``executor_id``, while that app is
        still paused; ``None`` with ``one_step`` (or a plan from before this setting), with no acceptance, with any stop."""
        acceptance = chain.get("quota_acceptance")
        if (chain["plan"].get("quota_accept_scope") != "whole_chain" or not isinstance(acceptance, dict)
                or chain["stop"] or chain["step"] not in _RUNNING_STEPS or not executor_id
                or acceptance.get("executor_id") != executor_id or type(acceptance.get("pause_seq")) is not int):
            return None
        return acceptance["pause_seq"] if self._paused(executor_id) else None

    def accepted_pause(self, author_id: str, task_id: str, executor_id: str | None) -> int | None:
        """ORQ-T73b, read only: the ``pause_seq`` the person accepted for the next steps of this chain, or ``None``.

        Only when the plan froze ``whole_chain``, the state keeps a ``quota_acceptance`` (written by
        ``continue_after_quota_warning`` for a click under the pause floor), the chain runs a step (``reviewing``,
        ``analyzing`` or ``applying``, no stop), ``task_id`` is that step's own task (the reviewer, the analysis, or the
        author while it applies) and ``executor_id`` is the app of the acceptance, still paused. Any stop, the Stop and the
        final wait end it; a new acceptance replaces it. The executors ask it before they let a step cross a pause."""
        chain = self.status(author_id)
        if chain is None or task_id != self._step_task(chain, author_id):
            return None
        return self._accepted_seq(chain, executor_id)

    def _plan_drift(self, author_id: str, plan: dict[str, Any], step: str, task_id: str) -> str | None:
        """What changed since the person confirmed the chain (``out_of_plan`` or ``permission``), as a dispatch sees it.

        ORQ-T75: a step that reads the author's work (every one but ``applying``) also needs the author ``submitted`` at the
        attempt its task was made for (the ``result://`` reference in its context): older work is neither reviewed nor
        analyzed, and its answer never opens a round on newer work."""
        author = self.services.tasks.get_task(author_id)
        if step != "applying" and (
                author["state"] != "submitted" or result_ref(author_id, author["attempt"])
                not in ((self.services.envelopes.store.task_context(task_id) or {}).get("context_refs") or [])):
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

    def continue_after_quota_warning(self, author_id: str, *, actor: str,
                                     expected: dict[str, Any]) -> dict[str, Any]:
        """ORQ-T73a: the person accepted in the chat the quota warning that stopped one step; launch that step once.

        ``expected`` (``task_id``, ``attempt_seq``, ``pause_seq``, ``round``) is what the person's click was bound to:
        any difference with the stop of now, or a step task that moved on, is a 409 ``chain_step_changed`` and nothing
        starts. The plan is checked again as a dispatch checks it (group, folder, path, permission); a change stops the
        chain with its cause instead (also a 409). The step is relaunched by its own assignee with the acceptance for
        that attempt only and, under the pause floor, the ``pause_seq`` of its own hold; the steps after it follow the
        plan again. A chain that does not wait for a quota warning is a 409 ``chain_not_waiting``.

        ORQ-T75: an app that cannot start now (a newer pause, off, not activated) is a 409 with that cause, and a start that
        fails after this returned waits again (``_not_started``): either way the chain keeps its warning, for another
        click or «Stop»."""
        self.require_coordinator()
        with self._chain_lock(author_id):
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
            if not isinstance(expected, dict) or {key: expected.get(key) for key in seen} != seen or current != warning:
                raise ServiceError("chain_step_changed", "The stop changed since it was shown; read it again.",
                                   status=409, details={"stop": chain["stop"]})
            drift = self._plan_drift(author_id, chain["plan"], warning["step"], warning["task_id"])
            if drift is not None:
                self._write(author_id, _STATE, {"step": "waiting_person", "stop": drift, "detail": None,
                                                "quota_warning": None, "quota_acceptance": None})
                raise ServiceError("chain_step_changed", "The plan of the chain changed while it waited; it stopped.",
                                   status=409, details={"stop": drift})
            plan, step, task_id = chain["plan"], warning["step"], warning["task_id"]
            role = plan["reviewer"] if step == "reviewing" else plan["author"]
            executor_id, model = role["executor_id"], role["model"]
            if warning["executor_id"] != executor_id:        # a read-only candidate had taken the step
                last = self.services.executors.status(task_id)["task"]["attempts"][-1]
                executor_id, model = warning["executor_id"], last.get("model")
            pause_seq = warning["pause_seq"] if warning["band"] == "pause_floor" else None
            try:
                self.services.executors._executor(executor_id, quota_pause_seq=pause_seq)
            except ServiceError as error:
                raise ServiceError(error.code, error.message, status=409, details=error.details) from error
            assignee = self.services.tasks.get_task(task_id)["assignee"]
            # ORQ-T73b: with «whole_chain» frozen in the plan, a click under the pause floor also covers the next steps
            # of this chain on that same app and that same pause (``accepted_pause``); otherwise it covers this one only.
            reach = ({"pause_seq": warning["pause_seq"], "executor_id": warning["executor_id"],
                      "attempt_seq": warning["attempt_seq"], "accepted_by": actor}
                     if warning["band"] == "pause_floor" and plan.get("quota_accept_scope") == "whole_chain" else None)
            self._write(author_id, _STATE, {"step": step, "stop": None, "detail": None, "quota_warning": None,
                                            "accepted_by": actor, "quota_acceptance": reach})
            self._ends.pop(author_id, None)       # the step starts again: a refusal before its attempt is told as an end
        threading.Thread(target=self._continue_step,
                         args=(author_id, task_id, executor_id, model, assignee, step, pause_seq, chain["round"]),
                         daemon=True, name=_DISPATCH_THREAD).start()
        return self.status(author_id)

    def _continue_step(self, author_id: str, task_id: str, executor_id: str, model: str | None, actor: str,
                       step: str, pause_seq: int | None, number: int) -> None:
        try:
            self._launch_step(author_id, task_id, executor_id, model, actor, step, accept_quota_warning=True,
                              quota_pause_seq=pause_seq)
        except Exception:
            _LOG.exception("The accepted review-chain step %s did not start", task_id)
            try:
                self._not_started(author_id, task_id, step, number, clicked=True)
            except Exception:
                _LOG.exception("Could not record the refused review-chain step")

    def _record_failure(self, author_id: str) -> None:
        try:
            self.stop_reason(author_id, "failed")
        except Exception:
            _LOG.exception("Could not record review-chain failure")

    def _dispatch(self, author_id: str, task_id: str) -> None:
        try:
            self._advance(author_id, task_id)
        except Exception:
            _LOG.exception("Review-chain dispatch failed after %s", task_id)
            self._record_failure(author_id)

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
        plan = chain["plan"]
        author = self.services.tasks.get_task(author_id)
        if self.services.tasks.get_group(author["group_id"])["lifecycle_state"] == "closed":
            self.stop_reason(author_id, "out_of_plan", "The task group closed.")
            return
        if chain["step"] == "applying":
            self._finish_round(author_id, task_id, chain, author)
            return
        if author["state"] != "submitted":
            self.stop_reason(author_id, "quota" if author["state"] == "paused" else
                             "stopped_by_person" if author["state"] == "cancelled" else "out_of_plan")
            return
        routes = self.services.executors.status(author_id)["task"].get("routings") or []
        route = routes[-1] if routes else {}
        expected = plan["author"]
        if (route.get("executor_id"), route.get("model")) != (expected["executor_id"], expected["model"]):
            attempts = self.services.executors.status(author_id)["task"].get("attempts") or []
            limited = any(item.get("outcome") == "quota_exhausted" for item in attempts)
            self.stop_reason(author_id, "quota" if limited else "out_of_plan", "Author routing changed.")
            return
        folder_id = (author.get("continuity") or {}).get("folder_id")
        if folder_id != plan["folder_id"]:
            self.stop_reason(author_id, "out_of_plan")
            return
        if folder_id:
            try:
                folder = self.services.project_folders.resolve_for_launch(folder_id)
            except ServiceError:
                self.stop_reason(author_id, "out_of_plan")
                return
            if "folder_path" in plan and folder["path"] != plan["folder_path"]:
                self.stop_reason(author_id, "out_of_plan")
                return
            if folder["permission"] != plan["permission"]:
                self.stop_reason(author_id, "permission")
                return
        if chain["step"] == "analyzing":
            if task_id == chain["analysis_task_id"]:
                analysis = self.services.tasks.get_task(task_id)
                analysis_routes = self.services.executors.status(task_id)["task"].get("routings") or []
                analysis_route = analysis_routes[-1] if analysis_routes else {}
                if (analysis_route.get("executor_id"), analysis_route.get("model")) != (
                        expected["executor_id"], expected["model"]) and not self._allowed_candidate(
                            analysis, analysis_route.get("executor_id"), plan):
                    self.stop_reason(author_id, "out_of_plan", "Analysis routing changed.")
                    return
                if analysis["state"] == "submitted":
                    self._write(author_id, _STATE, {"step": "waiting_person", "stop": None, "quota_acceptance": None})
                elif analysis["state"] == "paused" and (analysis.get("continuity") or {}).get("hold"):
                    if not self._continue_after_quota(author_id, task_id, plan):
                        warning = self._asked_warning(chain, task_id)
                        self.stop_reason(author_id, "quota_warning" if warning else "quota", quota_warning=warning)
                else:
                    warning = self._asked_warning(chain, task_id)
                    self.stop_reason(author_id, "quota_warning" if warning else "failed", quota_warning=warning)
            return
        if task_id != chain["reviewer_task_id"]:
            return
        reviewer = self.services.tasks.get_task(task_id)
        reviewer_routes = self.services.executors.status(task_id)["task"].get("routings") or []
        reviewer_route = reviewer_routes[-1] if reviewer_routes else {}
        if (reviewer_route.get("executor_id"), reviewer_route.get("model")) != (
                plan["reviewer"]["executor_id"], plan["reviewer"]["model"]) and not self._allowed_candidate(
                    reviewer, reviewer_route.get("executor_id"), plan):
            self.stop_reason(author_id, "out_of_plan", "Reviewer routing changed.")
            return
        if reviewer["state"] != "submitted":
            if reviewer["state"] == "paused" and (reviewer.get("continuity") or {}).get("hold"):
                if not self._continue_after_quota(author_id, task_id, plan):
                    warning = self._asked_warning(chain, task_id)
                    self.stop_reason(author_id, "quota_warning" if warning else "quota", quota_warning=warning)
            else:
                warning = self._asked_warning(chain, task_id)
                self.stop_reason(author_id, "quota_warning" if warning else "reviewer_failed", quota_warning=warning)
            return
        try:
            reviewed = self.services.envelopes.get_result(task_id)
        except ServiceError:
            self.stop_reason(author_id, "reviewer_failed")
            return
        verdict = reviewed.get("verdict")
        if verdict not in ("ready", "needs_changes"):
            self.stop_reason(author_id, "reviewer_" + verdict if verdict in ("blocked", "failed") else
                             "reviewer_unknown")
            return
        if verdict == "needs_changes" and chain["round"] < chain["rounds"]:
            self._start_round(author_id, chain, author, reviewer, reviewed)
            return
        executor_id = plan["author"]["executor_id"]
        if (not self.services.review_requests.enforces_read_only(executor_id)
                and self._accepted_seq(chain, executor_id) is None):
            # ORQ-T73a: a pause of the author's app in force (one an accepted step left behind) is quota, not a missing guard.
            # ORQ-T73b: unless this chain keeps the person's acceptance of that app's pause for its next steps: the launch
            # below then crosses only that same pause (the executors check it), or the chain stops with «quota».
            self.stop_reason(author_id, "quota" if self._paused(executor_id) else "no_read_only")
            return
        analysis_id = (author_id + "-analysis-" + str(author["attempt"]))[:128]
        store = self.services.tasks.store
        with self._chain_lock(author_id):
            with store.transaction() as conn:
                last = conn.execute("SELECT payload_json FROM team_events WHERE task_id=? AND type IN (?,?) "
                                    "ORDER BY seq DESC LIMIT 1", (author_id, _STATE, _STOPPED)).fetchone()
                state = {"step": "reviewing", **json.loads(last["payload_json"] or "{}") } if last else {"step": "reviewing"}
                if state.get("step") != "reviewing" or state.get("stop"):
                    return
                store.append_event(conn, _STATE, actor=_ACTOR, group_id=author["group_id"], task_id=author_id,
                                   payload={"step": "analyzing", "analysis_task_id": analysis_id,
                                            "round": chain["round"],
                                            "plan_ref": conn.execute("SELECT seq FROM team_events WHERE task_id=? AND "
                                                                     "type=? ORDER BY seq LIMIT 1",
                                                                     (author_id, _PLANNED)).fetchone()["seq"]})
        if self.status(author_id)["step"] != "analyzing":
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
                          "analyzing")

    def _start_round(self, author_id: str, chain: dict[str, Any], author: dict[str, Any],
                     reviewer: dict[str, Any], reviewed: dict[str, Any]) -> None:
        from .tasks import review_task
        plan = chain["plan"]
        number = chain["round"] + 1
        with self._chain_lock(author_id):
            current = self.status(author_id)
            if current["step"] != "reviewing" or current["stop"] or current["round"] != chain["round"]:
                return
            self._write(author_id, _STATE, {"step": "applying", "round": number,
                                            "reviewer_task_id": reviewer["id"]})
            if self.status(author_id)["step"] != "applying":
                return
            with self.services.tasks.store.db.connect() as conn:
                event = conn.execute("SELECT seq FROM team_events WHERE task_id=? AND type=? ORDER BY seq LIMIT 1",
                                     (author_id, _PLANNED)).fetchone()
            confirmed = datetime.fromisoformat(plan["confirmed_at"].replace("Z", "+00:00"))
            cause = (f"Round {number} of {chain['rounds']}, confirmed by the person at "
                     f"{confirmed.astimezone().strftime('%H:%M')} (event {event['seq']})")
            try:
                review_task(self.services.tasks, author_id, "request_changes", actor=plan["actor"],
                            cause=cause, expected_revision=author["revision"],
                            result_refs=[result_ref(reviewer["id"], reviewed["attempt"])])
            except ServiceError as error:
                self.stop_reason(author_id, "out_of_plan", error.code)
                return
            if self.status(author_id)["step"] == "stopped":
                self._cancel_started_step(author_id, author_id)
                return
        self._launch_step(author_id, author_id, plan["author"]["executor_id"],
                          plan["author"]["model"], plan["actor"], "applying")

    def _finish_round(self, author_id: str, task_id: str, chain: dict[str, Any],
                      author: dict[str, Any]) -> None:
        if task_id != author_id:
            return
        plan = chain["plan"]
        attempts = self.services.executors.status(author_id)["task"].get("attempts") or []
        if author["state"] != "submitted":
            outcome = attempts[-1].get("outcome") if attempts else None
            warning = self._asked_warning(chain, author_id)
            reason = ("quota_warning" if warning else "quota" if outcome == "quota_exhausted" else
                      "author_blocked" if outcome in ("permission_blocked", "blocked_open_session") or
                      author.get("waiting") else "author_failed")
            self.stop_reason(author_id, reason, quota_warning=warning)
            return
        try:
            result = self.services.envelopes.get_result(author_id)
        except ServiceError:
            self.stop_reason(author_id, "author_failed")
            return
        if result.get("verdict") in ("blocked", "failed"):
            self.stop_reason(author_id, "author_" + result["verdict"])
            return
        paths = sensitive_paths(result, Path(self.services.settings.data_dir))
        if paths:
            self.stop_reason(author_id, "sensitive_path", paths[0])
            return
        routes = self.services.executors.status(author_id)["task"].get("routings") or []
        route = routes[-1] if routes else {}
        if (route.get("executor_id"), route.get("model")) != (
                plan["author"]["executor_id"], plan["author"]["model"]):
            self.stop_reason(author_id, "quota" if any(a.get("outcome") == "quota_exhausted" for a in attempts)
                             else "out_of_plan")
            return
        folder_id = (author.get("continuity") or {}).get("folder_id")
        if folder_id != plan["folder_id"]:
            self.stop_reason(author_id, "out_of_plan")
            return
        if folder_id:
            try:
                folder = self.services.project_folders.resolve_for_launch(folder_id)
            except ServiceError:
                self.stop_reason(author_id, "out_of_plan")
                return
            if "folder_path" in plan and folder["path"] != plan["folder_path"]:
                self.stop_reason(author_id, "out_of_plan")
                return
            if folder["permission"] != plan["permission"]:
                self.stop_reason(author_id, "permission")
                return
        with self._chain_lock(author_id):
            if self.status(author_id)["step"] != "applying":
                return
            asked = self.services.review_requests.request_review(author_id, actor=plan["actor"])
            reviewer_id = asked["review_task_id"]
            self._write(author_id, _STATE, {"step": "reviewing", "round": chain["round"],
                                            "reviewer_task_id": reviewer_id})
            if self.status(author_id)["step"] == "stopped":
                self._cancel_started_step(author_id, reviewer_id)
                return
        self._launch_step(author_id, reviewer_id, plan["reviewer"]["executor_id"],
                          plan["reviewer"]["model"], _ACTOR, "reviewing")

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
        return self.services.review_requests.enforces_read_only(executor_id)

    def _continue_after_quota(self, author_id: str, task_id: str,
                              plan: dict[str, Any]) -> bool:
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
                if self.status(author_id)["step"] == "stopped":
                    return False
            try:
                self.services.executors.handoff_task(task_id, candidate, actor=plan["actor"], run=True)
                self._cancel_started_step(author_id, task_id)
                return True
            except ServiceError:
                self._cancel_started_step(author_id, task_id)
                _LOG.info("Read-only candidate could not take review step %s", task_id, exc_info=True)
        return False

    def reconcile(self) -> None:
        if not self.coordinator:
            return
        with self.services.tasks.store.db.connect() as conn:
            ids = [row["task_id"] for row in conn.execute("SELECT task_id FROM team_events WHERE type=?",
                                                          (_PLANNED,))]
        for author_id in ids:
            chain = self.status(author_id)
            if chain is None or chain["step"] not in ("reviewing", "applying", "analyzing") or chain["stop"]:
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
