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
from .review_requests import _changed_files

_LOG = logging.getLogger(__name__)
_ACTOR = "system:review_chain"
_PLANNED = "review_chain.planned"
_STATE = "review_chain.state"
_STOPPED = "review_chain.stopped"
_CONFIG_NAMES = {"pyproject.toml", "package.json", ".gitignore"}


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
                "analysis_task_id": analysis_id, "analysis_result": result}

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
        self.require_coordinator()
        existing = self.status(author_id)
        if existing is not None:
            return existing
        task = self.services.tasks.get_task(author_id)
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
                "continuity": self.services.gui_settings.resolve("continuity")}
        self._write(author_id, _PLANNED, plan)
        try:
            result = self.services.envelopes.get_result(author_id)
            paths = sensitive_paths(result, Path(self.services.settings.data_dir))
        except ServiceError:
            paths = []
        if paths:
            self._write(author_id, _STATE, {"sensitive": paths})
        return self.status(author_id)

    def stop_reason(self, author_id: str, reason: str, detail: str | None = None) -> None:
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
                                        "round": chain["round"],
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
            was_applying = chain["step"] == "applying"
            if chain["step"] != "stopped":
                self._write(author_id, _STOPPED, {"step": "stopped", "stop": "stopped_by_person"})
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
                     model: str | None, actor: str, step: str) -> None:
        with self._chain_lock(author_id):
            chain = self.status(author_id)
            if chain["step"] != step or chain["stop"]:
                if chain["step"] == "stopped":
                    self._cancel_started_step(author_id, task_id)
                return
        try:
            self.services.executors.run_task(task_id, executor_id, model, actor=actor)
        except ServiceError:
            if self.status(author_id)["step"] != "stopped":
                raise
        finally:
            self._cancel_started_step(author_id, task_id)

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

    def after_attempt(self, task_id: str) -> None:
        """Never propagate dispatch failures into the completed attempt."""
        author_id = None
        try:
            author_id = task_id if self.status(task_id) is not None else self._author_of(task_id)
            if author_id is None:
                return
            if not self.coordinator:
                self.stop_reason(author_id, "restart")
                return
            if author_id == task_id:
                chain = self.status(author_id)
                if chain and chain["step"] == "applying":
                    threading.Thread(target=self._dispatch, args=(author_id, task_id), daemon=True,
                                     name="review-chain-dispatch").start()
                    return
                task = self.services.tasks.get_task(task_id)
                attempts = self.services.executors.status(task_id)["task"].get("attempts") or []
                if task["state"] == "paused" and attempts and attempts[-1].get("outcome") == "quota_exhausted":
                    self.stop_reason(author_id, "quota")
                return
            threading.Thread(target=self._dispatch, args=(author_id, task_id), daemon=True,
                             name="review-chain-dispatch").start()
        except Exception:
            _LOG.exception("Review-chain dispatch failed after %s", task_id)
            if author_id:
                self._record_failure(author_id)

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
                    self._write(author_id, _STATE, {"step": "waiting_person", "stop": None})
                elif analysis["state"] == "paused" and (analysis.get("continuity") or {}).get("hold"):
                    if not self._continue_after_quota(author_id, task_id, plan):
                        self.stop_reason(author_id, "quota")
                else:
                    self.stop_reason(author_id, "failed")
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
                    self.stop_reason(author_id, "quota")
            else:
                self.stop_reason(author_id, "reviewer_failed")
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
        if not self.services.review_requests.enforces_read_only(executor_id):
            self.stop_reason(author_id, "no_read_only")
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
            reason = ("quota" if outcome == "quota_exhausted" else
                      "author_blocked" if outcome in ("permission_blocked", "blocked_open_session") or
                      author.get("waiting") else "author_failed")
            self.stop_reason(author_id, reason)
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
            self.stop_reason(author_id, "restart")
