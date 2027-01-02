# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Run services: create, inspect and steer runs.

Contract fixed by G4a-T01; implemented by G4a-T03 by delegating to
``RunService`` without duplicating its rules. Every method returns JSON-ready
data (the run dict of ``RunService`` plus ``"bundle"``, unless stated) and
raises only ``ServiceError`` for known failures: ``not_found`` for an unknown
run, ``invalid_state``/``invalid_operation``/``budget_exceeded`` when the
run's state does not allow the operation.

Runs of built-in workflows live in the system's store. A bundle engine only
knows its own workflows (``WorkflowEngine.from_bundle``), so each registered
bundle gets its own runtime, created on first use: a store under
``<data_dir>/bundles/<name>/``, an engine, a ``RunService`` and a worker that
starts when ``settings.worker_enabled`` is true. Run ids are unique, so the
per-id methods find the run in whichever store holds it.
"""
from __future__ import annotations

import hashlib
import logging
import threading
import json
import base64
import binascii
import os
import time
import uuid
import unicodedata
from pathlib import Path
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ..artifacts import ArtifactWriter
from ..backends.base import names_taken
from ..bundles import load_bundle
from ..contracts import ExecutionMode, HumanStepSubmission, SocialPostRequest
from ..db.database import Database
from ..db.store import Store
from ..errors import HumanSubmissionError, InvalidStateTransition, ValidationFailed
from ..external_output import EvidenceRejected, canonical_json, check_evidence, external_step, sha256
from ..observability.usage import read_usage, summarize_usage
from ..run_request import FunctionStepRequestError, RunRequest
from ..run_request import operating_mode_from_events
from ..run_service import PersonRequired, RunService, UserClickRequired, WaitSeen
from ..secret_gate import masked_sample, scan_text
from ..tasks.envelopes import envelope_sha256
from ..tools.approvals import ToolApprovalMismatch
from ..tools.contracts import PermissionRequest, ToolExecutionError
from ..tools.files import preview_file_write
from ..tools.kept_results import MAYBE_DONE
from ..tools.registry import ToolLookupError
from ..worker import LocalWorker, SharedSlots, concurrency_limit_source
from .plan_autoadvance import notify_run_finished
from ..workflow_engine import WorkflowEngine
from .errors import HUMAN_STEP_UNAVAILABLE, HUMAN_SUBMISSION_INVALID, INVALID_REQUEST, INVALID_STATE, NOT_FOUND, ServiceError, service_errors
from ..executors.acp import AcpConsent, AcpModeRejected, AcpTransport
from ..executors.contract import ExecutorLaunchRequest, Permission
from ..executors.transport import AgentEvent, PermissionAsk
from .acp_history import AcpHistory, should_keep_history, valid_id

_ACP_LOG = logging.getLogger(__name__)

if TYPE_CHECKING:
    from . import ApplicationServices


@dataclass
class _Runtime:
    bundle: str | None
    store: Store
    service: RunService
    worker: LocalWorker | None = None


_SHOWN_ACTIONS = 20


def _visible(text: Any) -> str:
    """Text for a person who decides on it: C0/C1 controls, bidi marks and other format, separator and private-use
    characters (categories Cc, Cf, Zl, Zp, Co) are removed, so a destination cannot disguise itself (CAP-T14 B2)."""
    return "".join(ch for ch in str(text) if unicodedata.category(ch) not in ("Cc", "Cf", "Zl", "Zp", "Co"))


def pending_tool_approval(run: dict[str, Any]) -> dict[str, Any] | None:
    """The permission request a run waits on (``waiting_reason`` ``tool_approval``), from its persisted events.

    Same reading as ``Store.finish_tool_approval``: the last ``tool_approval_requested`` of the waiting step and attempt
    that no later approval or rejection settled. Only summary, actions, destinations and ids come out: never raw
    arguments (the request holds none) nor model text."""
    if run.get("status") != "waiting_human" or run.get("waiting_reason") != "tool_approval":
        return None
    pending = None
    for event in run.get("events") or []:
        kind = event.get("event_type")
        if kind == "tool_approval_requested":
            try:
                candidate = PermissionRequest.model_validate(event.get("payload"))
            except Exception:
                pending = None
                continue
            pending = candidate if (candidate.context.run_id == run["id"] and candidate.context.step_id == run.get("waiting_step")
                                    and candidate.context.attempt == run.get("waiting_attempt")) else None
        elif kind in ("tool_approval_approved", "tool_approval_rejected"):
            pending = None
    if pending is None:
        return None
    omitted = max(0, len(pending.actions) - _SHOWN_ACTIONS)
    return {"permission_request_id": pending.permission_request_id, "tool_id": pending.tool_id,
            "tool_version": pending.tool_version, "step_id": pending.context.step_id,
            "attempt": pending.context.attempt, "summary": _visible(pending.summary)[:300],
            "maybe_done": pending.reason == MAYBE_DONE,
            "impacts": sorted(impact.value for impact in pending.impacts),
            "actions": [{"kind": ref.kind.value, "target": _visible(ref.target) if ref.target is not None else None}
                        for ref in pending.actions[:_SHOWN_ACTIONS]],
            "actions_total": len(pending.actions),
            "actions_omitted": f"+{omitted} more (total {len(pending.actions)})" if omitted else "",
            "arguments_sha256": pending.arguments_sha256}


class RunServices:
    def __init__(self, services: ApplicationServices):
        self._services = services
        self._lock = threading.Lock()
        self._bundle_runtimes: dict[str, _Runtime] = {}
        self._closed = False                      # CER-T01: after ``close`` no runtime of a package is built
        self.acp = AcpInteractiveSessions(services)
        self._external_now = time.time
        self._slots = SharedSlots()               # PAR-T03: the total cap of every worker of this process
        # PAR-T03: the worker of the system follows the concurrency mode saved in the GUI settings, and the end of a batch
        # lets a temporary mode that lasts "tasks" end. Both look the services up when they run.
        self._bind_worker(getattr(getattr(services, "system", None), "worker", None))

    def _bind_worker(self, worker: Any) -> None:
        if worker is None:
            return
        worker.limit_source = concurrency_limit_source(self._services)
        worker.on_batch_complete = self._complete_temporary_tasks
        worker.shared_slots = self._slots

    def _complete_temporary_tasks(self) -> bool:
        """End a temporary mode that lasts "tasks" only when no queue of this process (system or package) has work left.

        Each worker asks when its own queue is empty; the answer is False while another worker's database still has open
        runs or a run is in progress, so the batch is not consumed and the next worker to finish asks again.
        """
        stores = [self._services.system.store]
        with self._lock:
            stores += [runtime.store for runtime in self._bundle_runtimes.values() if runtime.worker is not None]
        if self._slots.count or any(store.run_counts()["open"] for store in stores):
            return False
        gui_settings = getattr(self._services, "gui_settings", None)
        if gui_settings is not None:
            gui_settings.complete_temporary_tasks()
        return True

    @property
    def _system_runtime(self) -> _Runtime:
        system = self._services.system
        return _Runtime(None, system.store, system.run_service)

    # --- runtimes -----------------------------------------------------------

    def _bundle_settings(self, name: str):
        data_dir = self._services.settings.data_dir / "bundles" / name
        return self._services.settings.model_copy(update={
            "data_dir": data_dir,
            "db_path": data_dir / "multiagent.db",
            "runs_dir": data_dir / "runs",
            "assets_dir": data_dir / "assets",
        })

    def _bundle_runtime(self, name: str, *, create: bool = True) -> _Runtime | None:
        """Runtime of a registered bundle; ``None`` if ``create`` is false and it has no store yet."""
        path = self._services.bundle_path(name)  # not_found for unknown bundles
        if not create and not self._bundle_settings(name).db_path.exists():
            return None
        with self._lock:
            if self._closed and name not in self._bundle_runtimes:   # CER-T01: before the scan and the functions load
                return self._closed_runtime(create)
        self._services.bundle_scans.require_load(name)
        self._services.installed.load_functions(name)  # PAQ-T03: the functions of a trusted package, after the scan
        with self._lock:
            runtime = self._bundle_runtimes.get(name)
            if runtime is not None:
                return runtime
            if self._closed:
                return self._closed_runtime(create)
            settings = self._bundle_settings(name)
            if not create and not settings.db_path.exists():
                return None
            system = self._services.system
            bundle = load_bundle(path, settings)
            settings.ensure_directories()
            database = Database(settings)
            database.migrate()
            store = Store(database)
            # The document policy is the system engine's (BDI-T04): one source of truth for the screening of the
            # context, the content guard of these runs and the gates of effects (``ExecutorServices`` reads the same
            # value). It is read when the runtime is built, so it is the policy in force from then on.
            engine = WorkflowEngine.from_bundle(
                bundle, store=store, artifacts=ArtifactWriter(settings), settings=settings,
                adapters=system.adapters, dry_run=system.engine.router.dry_run,
                document_policy=system.engine.document_policy,
                tool_registry=getattr(system, "tool_registry", None),
            )
            inbox = getattr(self._services, "inbox", None)
            if inbox is not None:
                engine.availability_source = inbox.policy          # one place decides whether the inbox is in use (AVA-T03)
            usage = getattr(self._services, "usage", None)
            if usage is not None:
                usage.attach(engine)                               # the same budget guard and alerts as the system engine (USO-T04)
            engine.concurrency_source = getattr(self._services, "concurrency", None)   # PAR-T05: the saved mode, as the system engine
            engine.memory_source = self._services.memory.entries_for_project_name
            worker = LocalWorker(
                store, engine, settings.worker_poll_seconds, concurrency=settings.worker_concurrency,
                max_active_total=settings.worker_max_active_total,
                max_active_per_project=settings.worker_max_active_per_project,
                lease_seconds=settings.worker_lease_seconds,
                shutdown_wait_seconds=settings.worker_shutdown_wait_seconds,
                on_finished=lambda finished_id: notify_run_finished(self._services, finished_id),
            )
            self._bind_worker(worker)
            runtime = _Runtime(name, store, RunService(settings, store, engine=engine), worker)
            if settings.worker_enabled:
                runtime.worker.start()
            self._bundle_runtimes[name] = runtime
            return runtime

    @staticmethod
    def _closed_runtime(create: bool) -> None:
        """What a closed service answers when a package has no runtime: refuse a build, ``None`` for a read."""
        if create:
            raise ServiceError(INVALID_STATE, "The services are closed.", status=409, details={"reason": "services_closed"})
        return None

    def release_bundle(self, name: str) -> None:
        """Drop the cached runtime of a bundle (PAQ-T01) and stop its worker, as ``close`` does.

        The next use builds a new runtime from the folder the bundle has by then; that one gets the same
        ``on_finished`` hook, because ``_bundle_runtime`` builds every runtime. Stored runs are not touched.
        """
        with self._lock:
            runtime = self._bundle_runtimes.pop(name, None)
        if runtime is not None and runtime.worker is not None:
            runtime.worker.stop()
        if runtime is not None:
            runtime.store.db.close()

    def has_runs_in(self, name: str, statuses: tuple[str, ...]) -> bool:
        """Whether the bundle has a stored run in one of ``statuses``. Read only: it opens no runtime and gates nothing."""
        settings = self._bundle_settings(name)
        if not settings.db_path.exists():
            return False
        with self._lock:
            runtime = self._bundle_runtimes.get(name)
        store = runtime.store if runtime is not None else Store(Database(settings))
        marks = ",".join("?" for _ in statuses)
        with store.db.connect() as conn:
            return conn.execute(f"SELECT 1 FROM runs WHERE status IN ({marks}) LIMIT 1", tuple(statuses)).fetchone() is not None

    def _runtimes(self):
        """System runtime, then every bundle that has runs (opening each store on demand)."""
        yield self._system_runtime
        for name in self._services.bundle_names():
            runtime = self._bundle_runtime(name, create=False)
            if runtime is not None:
                yield runtime

    def _find(self, run_id: str) -> _Runtime:
        for runtime in self._runtimes():
            if runtime.store.has_run(run_id):
                return runtime
        raise ServiceError(NOT_FOUND, f"Run not found: {run_id}", status=404)

    def _tag(self, runtime: _Runtime, run: dict[str, Any]) -> dict[str, Any]:
        tagged = {**run, "bundle": runtime.bundle}
        data_class = self._area_class(runtime.bundle)
        if data_class is not None:                  # SEN-T01: a run of an office area carries the class of its area
            tagged["data_class"] = data_class
        return tagged

    def _area_class(self, bundle: str | None) -> str | None:
        offices = getattr(self._services, "offices", None)
        return offices.area_class(bundle) if offices is not None and bundle is not None else None

    def _apply_area_class(self, request: Any, bundle: str | None) -> Any:
        """SEN-T01 (design 8.6, Decision 10): a run of an office area takes the class of the area, and the engine learns
        nothing new. ``sensitive`` and ``restricted`` make the request ``sensitive``, so the cloud cannot be confirmed;
        ``restricted`` also refuses ``confirm_cloud`` and the human-guided mode, which would copy the prompt out of
        the machine; an area without a level asks before the cloud (Decision 15). A package that is not an area is unchanged."""
        offices = getattr(self._services, "offices", None)
        located = offices.office_of(bundle) if offices is not None and bundle is not None else None
        if located is None or not isinstance(request, RunRequest):
            return request
        office_id, area_id = located
        data_class = offices.area_class(bundle)
        where = {"office": office_id, "area": area_id}
        if data_class is None:
            if request.confirm_cloud:
                raise ServiceError(INVALID_STATE, "This area has no privacy level yet: choose one before using the cloud",
                                   status=409, details={"reason": "office_level_required", **where})
            return request
        if data_class == "restricted":
            guided = ExecutionMode.HUMAN_GUIDED
            if request.confirm_cloud or request.execution_mode is guided or guided in request.step_modes.values():
                raise ServiceError(INVALID_REQUEST, "This area is Local only: its work never leaves this computer",
                                   status=422, details={"reason": "area_local_only", **where})
        return request if request.sensitive or data_class == "non_sensitive" else request.model_copy(update={"sensitive": True})

    def close(self) -> None:
        """Stop the workers of bundle runtimes and wait for their run threads; then refuse to build new ones.

        The system worker belongs to its owner (the API's lifespan, the CLI or the host that started it). The lock is not
        held while a worker stops: a run thread that is finishing reads the runtimes (the plan hook), and holding it
        here made the stop wait for the thread and the thread wait for the lock. ``reopen`` lifts the refusal.
        """
        self.acp.close_all()
        with self._lock:
            self._closed = True
            runtimes = list(self._bundle_runtimes.values())
        for runtime in runtimes:
            if runtime.worker is not None:
                runtime.worker.stop()
        for runtime in runtimes:
            runtime.store.db.close()
        self._services.system.store.db.close()

    def reopen(self) -> None:
        """Allow runtimes of packages again, for services that outlive one API app."""
        self._services.system.store.db.reopen()
        with self._lock:
            for runtime in self._bundle_runtimes.values():
                runtime.store.db.reopen()
            self._closed = False

    def _record_decision(self, runtime: _Runtime, before: dict[str, Any], action: str,
                         *, by: str | None = None) -> None:
        """Best effort audit after a successful run review; never undo the review."""
        try:
            from .projects import actor_kind
            from .memory import MAX_BODY_CHARS

            step = before.get("waiting_step") or "run"
            attempt = before.get("waiting_attempt")
            reason = before.get("waiting_reason") or "review"
            artifact = next((item for item in reversed(before.get("artifacts", []))
                             if item.get("step_id") == step and (attempt is None or item.get("attempt") == attempt)), None)
            proposed = json.dumps(artifact.get("data"), ensure_ascii=False, default=str) if artifact else (
                f"Run {before['id']} waits for {reason} at step {step}.")
            title = f"Review {step} attempt {attempt or 1}"[:120]
            actor = by if actor_kind(by) == "user" else "user"
            outcome = ("changes_requested" if action == "request_changes" else
                       f"{reason}:{action}" if reason not in {"review", "approval_pending", ""} else action)
            self._services.decisions.record_review(
                title=title, body=proposed[:MAX_BODY_CHARS], proposed_by="agent:workflow", decided_by=actor,
                accepted=action == "approve", outcome=outcome, run_id=before["id"],
                step_id=step if step != "run" else None, attempt=attempt or None,
                project=before.get("project_name"), task_id=before.get("request", {}).get("task_id"))
        except Exception as exc:
            try:
                runtime.store.db.log_event(before["id"], "decision_record_failed",
                                           {"action": action, "error": type(exc).__name__})
            except Exception:
                pass

    # --- operations ---------------------------------------------------------

    @service_errors
    def create(self, request: RunRequest | SocialPostRequest, *, bundle: str | None = None,
               events: tuple[tuple[str, dict[str, Any]], ...] = ()) -> dict[str, Any]:
        """Validate the workflow and queue a run; returns the new (or idempotent) run.

        ``bundle`` selects a registered bundle for ``request.workflow_id``.
        A generic request may carry ``task_id``: the task must exist in the system database (a bundle's runs live in
        another one) and the link never changes; usage and telemetry of the run are then counted for that task.
        ``events`` are saved together with a new run, or not at all; an idempotent run keeps its own.
        Errors: ``not_found`` (workflow, bundle or task), ``invalid_definition``, ``idempotency_conflict``.
        """
        task_id = getattr(request, "task_id", None)
        if task_id is not None and self._services.tasks.store.get_task(task_id) is None:
            raise ServiceError(NOT_FOUND, f"Task not found: {task_id}", status=404, details={"task": task_id})
        original_request = request
        request = self._apply_area_class(request, bundle)
        runtime = self._system_runtime if bundle is None else self._bundle_runtime(bundle)
        from .limits import apply_cloud_permission, require_cloud_confirmation, require_fixed_models_allowed
        catalog = self._services.system.catalog if bundle is None else runtime.service.engine.catalog
        require_cloud_confirmation(original_request, catalog)
        workflow_id = runtime.service.store.workflow_id_for(request)
        workflow = runtime.service.engine.workflows.load(workflow_id)
        require_fixed_models_allowed(request, workflow, catalog)      # a person's own cloud choice still asks first
        permission = None
        cloud_allowed = False
        if isinstance(request, RunRequest) and bundle is not None:
            offices = getattr(self._services, "offices", None)
            # only a "Normal" area uses the saved permission: one without a level asks first (Decision 15)
            if offices is not None and offices.area_class(bundle) == "non_sensitive":
                permission = offices.cloud_permission_details(bundle)
                cloud_allowed = bool(permission and permission["allowed"])
        before_permission = request
        request, permission_applied = apply_cloud_permission(
            request, workflow, catalog, allowed=cloud_allowed,
            mock_mode=self._services.system.engine.router.dry_run)
        if request is not before_permission:
            require_fixed_models_allowed(request, workflow, catalog)
        # The approved team travels with the run (its runs live in the bundle's database, the versions in the
        # system's): the binding is stored in the same transaction as the run, before any worker can take it.
        team_binding = None
        approved_team = self._services.teams.approved(bundle) if bundle is not None else None
        if approved_team is not None:
            team_binding = {
                "id": approved_team["id"],
                "version_id": approved_team["id"],
                "bundle": bundle,
                "team_id": approved_team["team_id"],
                "version": approved_team["version"],
                "sha256": approved_team["sha256"],
                "team": approved_team["team"],
            }
        write_permission_event = permission_applied and permission is not None
        if write_permission_event:
            write_permission_event = runtime.service.store.find_idempotent_run(request) is None
        try:
            run = runtime.service.create_run(request, team_binding=team_binding, events=events)
        except ValueError as exc:
            if isinstance(exc, FunctionStepRequestError):
                raise
            if getattr(request, "routing_preferences", None):
                raise ServiceError(INVALID_REQUEST, str(exc), status=422) from exc
            raise
        if write_permission_event and permission is not None:
            runtime.store.db.log_event(run["id"], "cloud_permission_applied", {
                "office": permission["office"], "area": permission["area"], "scope": permission["scope"],
                "set_by": permission["set_by"], "set_at": permission["set_at"],
            })
        return self._tag(runtime, run)

    @service_errors
    def get(self, run_id: str) -> dict[str, Any]:
        """Run with its events and artifacts.

        A run waiting for a tool approval also carries ``tool_approval``: the pending permission request as the persisted
        event states it, with bounded fields only (never the call's arguments, only their hash). Absent otherwise."""
        runtime = self._find(run_id)
        run = self._tag(runtime, runtime.service.get(run_id))
        run["operating_mode"] = operating_mode_from_events(run.get("events"))
        pending = pending_tool_approval(run)
        if pending is not None:
            run["tool_approval"] = pending
        return run

    @service_errors
    def list(self, *, limit: int = 20, status: str = "", project: str = "") -> list[dict[str, Any]]:
        """Most recent runs of every store, optionally filtered by status and project."""
        runs = [
            self._tag(runtime, run)
            for runtime in self._runtimes()
            for run in runtime.service.list(limit=limit, status=status, project=project)
        ]
        runs.sort(key=lambda run: run.get("created_at") or "", reverse=True)
        return runs[:max(1, min(int(limit), 500))]

    @service_errors
    def recent_runs(self, bundle: str, *, since: str, limit: int = 500) -> list[dict[str, Any]]:
        """Read scene fields without creating a runtime, loading a bundle or migrating its database."""
        settings = self._bundle_settings(bundle)
        with self._lock:
            runtime = self._bundle_runtimes.get(bundle)
        if runtime is not None:
            store = runtime.store
        elif not settings.db_path.is_file():
            return []
        else:
            store = Store(Database(settings))
        return store.scene_runs(since=since, limit=limit)

    @service_errors
    def approve(self, run_id: str, *, by: str | None = None, channel: str | None = None,
                recorded_only: bool = False, permission_request_id: str | None = None,
                person: bool = False, seen: WaitSeen = WaitSeen()) -> dict[str, Any]:
        """Approve the artifact under review and continue or complete the run.

        A run paused on a supervised escalation (``waiting_reason`` ``escalation_approval``) has no artifact
        under review: approving it queues the run so the step resumes with the escalated model. A run held by the
        content guard (``waiting_reason`` ``content_review``, policy ``pause``) has none either: approving it settles
        the open reviews (``document_review_resolved``) and queues the run, which goes on with the quarantined
        prompt it had. A run held by the budget guard (``waiting_reason`` ``budget_cut_approval``, USO-T04) has no artifact
        either: approving it records ``budget_cut_approved`` and queues the run, and the resumed step makes that one call
        (the approval is for one call and is spent by it). ``by`` and ``channel`` (``api`` by default, ``gui`` from the GUI
        router) are recorded with that resolution as the caller declared them. Known limit (BDI-T07): this method does not
        authenticate its caller, so any local process that reaches the run API can settle a content review.

        ``recorded_only`` is for a caller nobody authenticated (``/api/v1``, which has no token): it cannot approve a
        budget cut, because that spends money. The error is ``invalid_state`` with ``details.reason`` ``person_required``
        and the run stays waiting; only the person's click on the run's card in the GUI approves it (SEC-T06). Rejecting
        needs no such flag: a refusal spends nothing.

        A run waiting for a tool approval (``tool_approval``, CAP-T14) is approved only by naming the
        ``permission_request_id`` the person was shown (``get`` returns it as ``tool_approval``); a missing, old or
        other id is ``invalid_state`` with ``code`` ``permission_request_mismatch`` and nothing is approved. A caller
        nobody authenticated (``recorded_only``), or one that does not pass ``person=True``, never approves it
        (``PersonRequired``, CAP-T15 B1); only the GUI passes it, after spending the person's click (SEC-T06).

        Every approval records ``by`` and ``channel`` on its event (``human_approved``, ``tool_approval_approved``, the
        content and budget resolutions), as ``request_changes`` already did: ``by`` is what the caller declared, or the
        channel when it declared nothing, and ``channel`` is ``gui`` or ``api`` (ARR-T04). Nothing authenticates ``by``.

        ``seen`` is the wait the caller was showing (ORQ-T83): a run that no longer waits for it answers ``invalid_state``
        and stays as it is. ``request_changes``, ``regenerate`` and ``reject`` take it too.
        """
        runtime = self._find(run_id)
        before = runtime.store.get_run(run_id)
        try:
            result = self._tag(runtime, runtime.service.approve(run_id, by=by, channel=channel, recorded_only=recorded_only,
                                                                 permission_request_id=permission_request_id,
                                                                 person=person, seen=seen))
            self._record_decision(runtime, before, "approve", by=by)
            notify_run_finished(self._services, run_id)   # ARR3-T03: the last approved step ends the run outside the worker
            return result
        except ToolApprovalMismatch as exc:
            raise ServiceError(INVALID_STATE, str(exc), status=409,
                               details={"reason": exc.code, "run_id": run_id}) from exc
        except PersonRequired as exc:
            raise ServiceError(INVALID_STATE, str(exc), status=409,
                               details={"reason": "person_required", "run_id": run_id}) from exc
        except UserClickRequired as exc:
            raise ServiceError(INVALID_STATE, str(exc), status=409,
                               details={"reason": "user_click_required", "run_id": run_id,
                                        "where": "Aprueba en la GUI → Aprobaciones"}) from exc

    # CHT-T04: reconstruct only the declared file.write call; never modify the run or its target file.
    @service_errors
    def tool_approval_preview(self, run_id: str, *, permission_request_id: str | None = None) -> dict[str, Any]:
        """Return the preview only when rehydrated arguments match the pending request's canonical hash.

        If tool arguments later reference earlier step outputs (C2), extend this reconstruction before enabling the
        preview for those calls; this method intentionally resolves only the current literal and run-input contract.
        """
        runtime = self._find(run_id)
        run = runtime.store.get_run(run_id)
        pending = pending_tool_approval(run)
        if pending is None:
            return {"available": False, "reason": "no_pending_approval",
                    "message": "There is no pending tool approval for this run."}
        if permission_request_id is not None and pending.get("permission_request_id") != permission_request_id:
            return {"available": False, "reason": "permission_request_mismatch",
                    "message": "The pending approval changed; refresh the run before reviewing its preview."}
        if pending.get("tool_id") != "file.write":
            return {"available": False, "reason": "unsupported_tool",
                    "message": "A preview is available only for file.write approvals."}

        root = self._services.settings.file_tools_root
        if root is None:
            return {"available": False, "reason": "file_tools_disabled",
                    "message": "File tools are not configured for this application."}
        registry = getattr(self._services.system, "tool_registry", None)
        if registry is None:
            return {"available": False, "reason": "file_write_unavailable",
                    "message": "The file.write tool is not registered."}
        try:
            registered = registry.lookup("file.write", pending.get("tool_version"))
        except ToolLookupError:
            return {"available": False, "reason": "file_write_unavailable",
                    "message": "The approved file.write tool version is no longer registered."}

        request = run.get("request")
        if not isinstance(request, Mapping):
            return {"available": False, "reason": "run_inputs_unavailable",
                    "message": "The run inputs needed to rebuild this tool call are unavailable."}
        definition = self._services.definitions.read_workflow(run["workflow_id"], bundle=runtime.bundle)
        step = next((item for item in definition.get("steps", [])
                     if item.get("id") == pending.get("step_id")), None)
        if step is None:
            return {"available": False, "reason": "declaration_unavailable",
                    "message": "The workflow no longer contains the step that requested this approval."}

        matched_arguments = None
        has_declaration = False
        has_reconstructed_arguments = False
        for entry in step.get("tools") or []:
            if not isinstance(entry, Mapping):
                continue
            declared_tool = entry.get("capability") if "capability" in entry else entry.get("tool")
            if declared_tool != pending.get("tool_id"):
                continue
            has_declaration = True
            declared_arguments = entry.get("arguments") or {}
            if not isinstance(declared_arguments, Mapping):
                continue
            try:
                arguments = WorkflowEngine._tool_arguments(declared_arguments, request)
            except ValidationFailed:
                continue
            has_reconstructed_arguments = True
            if envelope_sha256(arguments) == pending.get("arguments_sha256"):
                matched_arguments = arguments
                break

        if matched_arguments is None:
            if not has_declaration:
                return {"available": False, "reason": "declaration_unavailable",
                        "message": "The file.write call is no longer declared by this workflow step."}
            if not has_reconstructed_arguments:
                return {"available": False, "reason": "arguments_unavailable",
                        "message": "The declared file.write arguments cannot be rebuilt from this run's inputs."}
            return {"available": False, "reason": "arguments_mismatch",
                    "message": "The rebuilt file.write arguments do not match the pending approval's fingerprint."}

        try:
            preview = preview_file_write(root, matched_arguments, max_bytes=registered.spec.max_output_bytes)
        except ToolExecutionError as exc:
            return {"available": False, "reason": exc.code, "message": str(exc)}
        return {"available": True, **preview}

    @service_errors
    def request_changes(self, run_id: str, feedback: str, *, comments=None, by: str | None = None,
                        channel: str | None = None, seen: WaitSeen = WaitSeen()) -> dict[str, Any]:
        """Send the reviewed step back with feedback."""
        runtime = self._find(run_id)
        before = runtime.store.get_run(run_id)
        try:
            result = self._tag(runtime, runtime.service.changes(run_id, feedback, comments=comments or (),
                                                                by=by, channel=channel, seen=seen))
            self._record_decision(runtime, before, "request_changes", by=by)
            return result
        except ValueError as exc:
            from ..revision_comments import RevisionFeedbackTooLong
            if isinstance(exc, RevisionFeedbackTooLong):
                raise ServiceError(INVALID_REQUEST, str(exc), status=422) from exc
            raise

    @service_errors
    def regenerate(self, run_id: str, *, seen: WaitSeen = WaitSeen()) -> dict[str, Any]:
        """Repeat the reviewed step without feedback."""
        runtime = self._find(run_id)
        return self._tag(runtime, runtime.service.changes(run_id, "", regenerate=True, seen=seen))

    @service_errors
    def reject(self, run_id: str, feedback: str = "", *, by: str | None = None,
               channel: str | None = None, seen: WaitSeen = WaitSeen()) -> dict[str, Any]:
        """Reject the run while it waits for a human.

        Rejecting a paused escalation fails the step and the run (status ``failed``) with the reason. Rejecting a
        run held for a content review rejects it (status ``rejected``) and records the resolution (``by``, ``channel``
        as in ``approve``). Rejecting a run held by the budget guard fails it (status ``failed``): the call is never made.
        With ``seen.permission_request_id`` only that tool call is rejected (ORQ-T85): a run that waits for another one,
        or for something else, answers as ``approve`` does (``permission_request_mismatch``) and stays as it is.
        """
        runtime = self._find(run_id)
        before = runtime.store.get_run(run_id)
        try:
            result = self._tag(runtime, runtime.service.reject(run_id, feedback, by=by, channel=channel, seen=seen))
        except ToolApprovalMismatch as exc:
            raise ServiceError(INVALID_STATE, str(exc), status=409,
                               details={"reason": exc.code, "run_id": run_id}) from exc
        self._record_decision(runtime, before, "reject", by=by)
        notify_run_finished(self._services, run_id)   # ARR3-T03
        return result

    @service_errors
    def cancel(self, run_id: str, *, force: bool = False) -> dict[str, Any]:
        """Cancel the run (or request cancellation if it is running and not forced)."""
        runtime = self._find(run_id)
        result = self._tag(runtime, runtime.service.cancel(run_id, force=force))
        notify_run_finished(self._services, run_id)   # ARR3-T03
        return result

    @service_errors
    def human_next(self, run_id: str) -> dict[str, Any]:
        """Pending human-guided step (prompt and expected contract).

        Error ``human_step_unavailable`` when the run has none.
        """
        runtime = self._find(run_id)
        try:
            pending = runtime.service.human_next(run_id)
        except HumanSubmissionError as exc:
            raise ServiceError(HUMAN_STEP_UNAVAILABLE, str(exc), status=409) from exc
        return {**pending, "bundle": runtime.bundle}

    @service_errors
    def human_submit(self, run_id: str, submission: HumanStepSubmission, *, step_id: str | None = None,
                     attempt: int | None = None) -> dict[str, Any]:
        """Submit the response of a human or external model for the pending step.

        ``step_id`` and ``attempt`` name the step the response was written for, when the caller knows it. Error
        ``human_submission_invalid`` when the response is rejected, and ``invalid_state`` when the run is not waiting
        for it: another response came first, or the run went on.
        """
        runtime = self._find(run_id)
        self._require_human_wait(runtime, run_id)
        return self._tag(runtime, runtime.service.human_submit(run_id, submission, step_id=step_id, attempt=attempt))

    @service_errors
    def external_output_preview(self, run_id: str, output: dict[str, Any], *,
                                evidence: list[dict[str, str]] | None = None,
                                actor: str = "", channel: str = "api") -> dict[str, Any]:
        runtime = self._find(run_id)
        engine = runtime.service.engine
        if "external_output" not in getattr(engine, "capabilities", {"external_output"}):
            raise ServiceError(INVALID_STATE, "The backend does not support external output", status=409)
        try:
            run, _, _, step, _ = external_step(engine, run_id)
        except (HumanSubmissionError, InvalidStateTransition) as exc:
            raise ServiceError(INVALID_STATE, str(exc), status=409) from exc
        try:
            normalized = engine.external_output(run_id, output)
        except HumanSubmissionError as exc:
            raise ServiceError(HUMAN_SUBMISSION_INVALID, str(exc), status=422,
                               details={"problems": [{"path": "$", "message": str(exc)}]}) from exc
        settings = runtime.service.settings
        files = []
        total = 0
        decoded_files = []
        for item in evidence or []:
            name = item.get("name", "")
            encoded = item.get("content_base64", "")
            if len(encoded) > 4 * ((settings.external_evidence_max_file_bytes + 2) // 3):
                raise ServiceError("evidence_rejected", "Evidence file exceeds the size limit", status=422,
                                   details={"reason": "file_size"})
            try:
                content = base64.b64decode(encoded, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise ServiceError("evidence_rejected", "Evidence base64 is invalid", status=422,
                                   details={"reason": "invalid_base64"}) from exc
            try:
                kind = check_evidence(name, content, file_limit=settings.external_evidence_max_file_bytes)
            except EvidenceRejected as exc:
                raise ServiceError("evidence_rejected", str(exc), status=422,
                                   details={"reason": str(exc)}) from exc
            total += len(content)
            if total > settings.external_evidence_max_total_bytes:
                raise ServiceError("evidence_rejected", "Evidence total exceeds the size limit", status=422,
                                   details={"reason": "total_size"})
            filename = f"{uuid.uuid4().hex}{os.path.splitext(name)[1].lower()}"
            files.append({"name": name, "file": filename, "kind": kind,
                          "size": len(content), "sha256": sha256(content)})
            decoded_files.append((filename, content))
        preview_id = uuid.uuid4().hex
        expires_at = self._external_now() + settings.external_preview_ttl_seconds
        waiting = [run["status"], run["waiting_reason"], run["waiting_step"], run["waiting_attempt"]]
        stage = settings.data_dir / "staging" / "external" / preview_id
        stage.mkdir(parents=True, exist_ok=False)
        for filename, content in decoded_files:
            (stage / filename).write_bytes(content)
        preview = {"id": preview_id, "run_id": run_id, "step_id": step.id,
                   "attempt": run["waiting_attempt"], "waiting": waiting,
                   "output": normalized, "files": files, "actor": actor, "channel": channel,
                   "expires_at": expires_at}
        (stage / "preview.json").write_bytes(canonical_json(preview))
        return preview

    @service_errors
    def external_output_confirm(self, run_id: str, preview_id: str, *,
                                actor: str, channel: str = "api") -> dict[str, Any]:
        if not actor.startswith("user:") or len(actor) <= 5:
            raise ServiceError(INVALID_REQUEST, "Confirmation actor must start with user:", status=422)
        runtime = self._find(run_id)
        settings = runtime.service.settings
        if len(preview_id) != 32 or any(c not in "0123456789abcdef" for c in preview_id):
            raise ServiceError(NOT_FOUND, "External output preview not found", status=404)
        stage = settings.data_dir / "staging" / "external" / preview_id
        try:
            preview = json.loads((stage / "preview.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ServiceError(NOT_FOUND, "External output preview not found", status=404) from exc
        run = runtime.store.get_run(run_id)
        waiting = [run["status"], run["waiting_reason"], run["waiting_step"], run["waiting_attempt"]]
        if (preview["run_id"] != run_id or preview["waiting"] != waiting
                or self._external_now() >= preview["expires_at"] or (stage / "confirmed").exists()):
            raise ServiceError(INVALID_STATE, "External output preview is stale", status=409)
        try:
            external_step(runtime.service.engine, run_id)
        except (HumanSubmissionError, InvalidStateTransition) as exc:
            raise ServiceError(INVALID_STATE, str(exc), status=409) from exc
        contents = []
        for item in preview["files"]:
            content = (stage / item["file"]).read_bytes()
            if sha256(content) != item["sha256"]:
                raise ServiceError(INVALID_STATE, "Staged evidence changed", status=409)
            contents.append(content)
        try:
            fd = os.open(stage / "confirmed", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
        except FileExistsError as exc:
            raise ServiceError(INVALID_STATE, "External output preview was already used", status=409) from exc
        engine = runtime.service.engine
        engine.external_output(run_id, preview["output"], commit=True, **names_taken(engine.external_output, waiting=waiting))
        attempt = run["waiting_attempt"] + (1 if run["waiting_reason"] == "review" else 0)
        writer = engine.artifacts
        run_dir = writer.run_dir(run_id)
        artifact_files = []
        for item, content in zip(preview["files"], contents):
            path = run_dir / f"external_{preview_id}_{item['file']}"
            path.write_bytes(content)
            relative = writer.shown(path)
            data = {**item, "path": relative}
            aid = runtime.store.add_artifact(run_id=run_id, step_id=f"{preview['step_id']}:external:{item['file']}",
                                             attempt=attempt, kind="external_evidence", path=relative, data=data)
            artifact_files.append({**data, "artifact_id": aid})
        output_sha = sha256(canonical_json(preview["output"]))
        manifest = {"preview_id": preview_id, "step_id": preview["step_id"], "attempt": attempt,
                    "output_sha256": output_sha, "files": artifact_files}
        manifest_bytes = canonical_json(manifest)
        manifest_sha = sha256(manifest_bytes)
        manifest_path = run_dir / f"external_{preview_id}_manifest.json"
        manifest_path.write_bytes(manifest_bytes)
        manifest_id = runtime.store.add_artifact(
            run_id=run_id, step_id=f"{preview['step_id']}:external:manifest:{preview_id}",
            attempt=attempt, kind="external_manifest",
            path=writer.shown(manifest_path), data=manifest)
        receipt = {"id": uuid.uuid4().hex, "preview_id": preview_id, "manifest_id": manifest_id,
                   "manifest_sha256": manifest_sha, "file_sha256": {f["file"]: f["sha256"] for f in artifact_files},
                   "actor": actor, "channel": channel, "confirmed_at": self._external_now()}
        receipt_path = run_dir / f"external_{preview_id}_receipt.json"
        receipt_path.write_bytes(canonical_json(receipt))
        receipt_id = runtime.store.add_artifact(
            run_id=run_id, step_id=f"{preview['step_id']}:external:receipt:{preview_id}",
            attempt=attempt, kind="external_receipt",
            path=writer.shown(receipt_path), data=receipt)
        runtime.store.db.log_event(run_id, "external_output_confirmed", {
            "preview_id": preview_id, "step_id": preview["step_id"], "attempt": attempt,
            "manifest_id": manifest_id, "receipt_id": receipt_id,
            "manifest_sha256": manifest_sha, "output_sha256": output_sha,
            "file_sha256": receipt["file_sha256"]})
        return self._tag(runtime, runtime.store.get_run(run_id))

    @staticmethod
    def _require_human_wait(runtime: _Runtime, run_id: str) -> None:
        run = runtime.store.get_run(run_id)
        pending = runtime.store.pending_human_step(run_id)
        if (run["status"] != "waiting_human" or run.get("waiting_reason") not in {"execute_step", "research"}
                or run.get("cancel_requested") or not pending
                or run.get("waiting_step") != pending["step_id"]
                or run.get("waiting_attempt") != pending["attempt"]
                or runtime.store.latest_step_attempt(run_id, pending["step_id"]) != pending["attempt"]):
            raise ServiceError(INVALID_STATE, "The run is not waiting for this human step", status=409,
                               details={"reason": "not_waiting"})

    @service_errors
    def human_check(self, run_id: str, raw_response: str) -> dict[str, Any]:
        runtime = self._find(run_id)
        self._require_human_wait(runtime, run_id)
        if not callable(getattr(runtime.service.engine, "check_human_step", None)):
            raise ServiceError(INVALID_STATE, "The backend does not support human checks", status=409,
                               details={"reason": "unsupported"})
        return runtime.service.human_check(run_id, raw_response)

    @service_errors
    def artifacts(self, run_id: str) -> list[dict[str, Any]]:
        """Artifacts of the run, oldest first."""
        return self.get(run_id)["artifacts"]

    @service_errors
    def events(self, run_id: str, *, after: int = 0) -> list[dict[str, Any]]:
        """Events of the run whose ``seq`` is greater than ``after``, oldest first.

        ``seq`` numbers a run's events 1, 2, 3... without gaps, so a client that
        sees a gap, a repeat, or a lower number than it already has knows its
        copy is stale and reloads the run.
        Errors: ``not_found``, ``invalid_request`` (``after`` is not an integer >= 0).
        """
        if isinstance(after, bool) or not isinstance(after, int) or after < 0:
            raise ServiceError(INVALID_REQUEST, "after must be an integer >= 0", status=422,
                               details={"after": repr(after)})
        return [event for event in self.get(run_id)["events"] if event["seq"] > after]

    @service_errors
    def usage(self, run_id: str) -> dict[str, Any]:
        """Token usage of the run: every record plus totals per run, agent, step and model.

        Tokens a provider did not report stay ``None`` and are counted in
        ``records_without_usage`` instead of adding 0. Costs are estimates
        (``cost_is_estimate``), never billed amounts: tokens x the catalog price
        evidence in force at the call, or ``None`` when either is missing. Totals
        keep unknown costs apart (``estimated_cost_usd`` is the known subtotal,
        ``cost_unknown_records`` how many calls are missing from it,
        ``cost_complete`` whether it is the whole cost). Error: ``not_found``.
        """
        runtime = self._find(run_id)
        records = read_usage(runtime.store, run_id)
        return {
            "run_id": run_id,
            "bundle": runtime.bundle,
            "cost_is_estimate": True,
            "records": records,
            "totals": summarize_usage(records),
        }

    @service_errors
    def step_attempts(self, run_id: str, step_id: str) -> dict[str, Any]:
        """Completed attempts of one step with producer, input, output, review and tokens."""
        from .attempts import build_step_attempts

        runtime = self._find(run_id)
        return build_step_attempts(runtime, self._services.definitions, run_id, step_id)

    @service_errors
    def compare_attempts(self, run_id: str, step_id: str, a: int, b: int) -> dict[str, Any]:
        """Compare two completed attempts ``a`` and ``b`` of one step."""
        from .attempts import build_attempt_comparison

        runtime = self._find(run_id)
        return build_attempt_comparison(runtime, self._services.definitions, run_id, step_id, a, b)

    @service_errors
    def report(self, run_id: str, *, format: str = "json", include_raw: bool = False) -> dict[str, Any] | str:
        """Export a run as JSON-ready data or Markdown. Raw payloads require explicit opt-in."""
        from .reports import build_run_report, render_run_report_markdown

        if format not in ("json", "markdown"):
            raise ServiceError(INVALID_REQUEST, "format must be json or markdown", status=422)
        report = build_run_report(self.get(run_id), self.usage(run_id), include_raw=include_raw)
        return report if format == "json" else render_run_report_markdown(report)

    @service_errors
    def document(self, run_id: str) -> dict[str, Any]:
        """The result of a completed run as a Markdown document (ARR3-T06).

        ``{schema: "maf.run-document/1", run_id, title, step_id, filename, markdown}``. The result step and the
        title come from the run's workflow and the contract of that step from the runtime that owns the run
        (a registered bundle uses its own). Errors: ``not_found`` (unknown run) and ``invalid_state`` with
        ``details.reason`` ``run_not_completed`` or ``no_result``.
        """
        from ..documents import document_filename, document_title, render_markdown, result_step_id
        from ..workflow_validation import WorkflowDefinitionError

        runtime = self._find(run_id)
        run = runtime.store.get_run(run_id)
        if run.get("status") != "completed":
            raise ServiceError(INVALID_STATE, "The run has not completed, so it has no document yet.", status=409,
                               details={"reason": "run_not_completed", "run_id": run_id})
        engine = runtime.service.engine

        def no_result() -> ServiceError:
            return ServiceError(INVALID_STATE, "The run has no step with an output to show as a document.", status=409,
                                details={"reason": "no_result", "run_id": run_id})

        if engine is None:
            raise no_result()
        try:
            definition = engine.workflows.load(run["workflow_id"])
        except (KeyError, WorkflowDefinitionError):
            raise no_result() from None
        outputs = {step.id: runtime.store.latest_step_output(run_id, step.id) for step in definition.steps}
        step_id = result_step_id(definition, [sid for sid, output in outputs.items() if output is not None])
        if step_id is None:
            raise no_result()
        step = next(item for item in definition.steps if item.id == step_id)
        contract = getattr(engine, "output_schemas", {}).get(step.contract)
        schema = contract.model_json_schema() if contract is not None else {}
        title = document_title(definition)
        return {"schema": "maf.run-document/1", "run_id": run_id, "title": title, "step_id": step_id,
                "filename": document_filename(title, run_id),
                "markdown": render_markdown(title, outputs[step_id] or {}, schema)}


class _AcpSink:
    """Trusted policy and ordered, in-memory events for one interactive session."""

    def __init__(self, consent: AcpConsent, folder: Path, *, history: AcpHistory | None = None,
                 identifier: str | None = None):
        self.acp_consent = consent
        self.folder = folder
        self.events: list[dict[str, Any]] = []
        self.lock = threading.Lock()
        self.history = history
        self.identifier = identifier
        self.turn: list[dict[str, Any]] = []
        self.history_warning: str | None = None

    def on_event(self, event: AgentEvent) -> None:
        with self.lock:
            entry = {"cursor": len(self.events) + 1, "kind": event.kind,
                     "tool_status": event.tool_status, "data": dict(event.data)}
            self.events.append(entry)
            self.turn.append(entry)
            if event.kind in ("end_turn", "error"):
                if self.history is not None and self.identifier is not None:
                    try:
                        self.history.append_turn(self.identifier, self.turn)
                    except OverflowError:
                        self.history = None
                        self.history_warning = "history_size_limit"
                        self.events.append({"cursor": len(self.events) + 1, "kind": "error",
                                            "tool_status": None, "data": {"status": "history_size_limit"}})
                    except Exception:  # noqa: BLE001 - persistence must never interrupt a live ACP turn
                        _ACP_LOG.warning("ACP history turn was not saved")
                        self.history_warning = "history_not_saved"
                        self.events.append({"cursor": len(self.events) + 1, "kind": "error",
                                            "tool_status": None, "data": {"status": "history_not_saved"}})
                    else:
                        self.history_warning = None
                self.turn = []

    def _inside(self, target: str) -> bool:
        """Only an absolute target whose resolved path stays in the folder; a path that cannot be resolved is outside."""
        try:
            path = Path(target)
            return path.is_absolute() and path.resolve().is_relative_to(self.folder)
        except (OSError, RuntimeError, ValueError):
            return False

    def on_permission(self, ask: PermissionAsk) -> str:
        if not self.acp_consent.scope_id:
            return "reject_once"
        if ask.targets and not all(self._inside(target) for target in ask.targets):
            return "reject_once"
        if ask.tool == "think":
            return "allow_once"
        if ask.tool in {"read", "search"} and ask.targets:
            return "allow_once"
        # ACP names a file change "edit"; "write" is accepted too. delete, move, execute, fetch, switch_mode,
        # other and any unknown kind are always rejected.
        if ask.tool in {"edit", "write"} and self.acp_consent.allow_write and ask.targets:
            return "allow_once"
        return "reject_once"

    def page(self, after: int) -> list[dict[str, Any]]:
        with self.lock:
            return [dict(item) for item in self.events[after:]]


class _AcpSecretGate:
    """SEC-T22: the secret gate of a live conversation, for one exact text and the agent and area that would receive it.

    An approval is for the digest of the text and its destination, and it is used once. ``passes`` only reads: it says
    whether the program may be opened. ``spend`` uses the approval when the turn starts, so a program that does not open
    or a turn that cannot start leaves it for the next try. ``refusal`` is the answer to a text that may not go out: it asks
    a person, or offers no approval when the egress policy is ``block``. The text is never changed, whatever the policy.
    Only the types, a masked sample and the digest are kept or returned.
    """

    def __init__(self, services: ApplicationServices, text: str, approval_id: str | None, *, agent_id: str | None,
                 scope: str, place: Mapping[str, str]):
        self._approvals = services.user_approvals
        self._approval_id = approval_id or ""
        matches = scan_text(text)
        self.found = bool(matches)
        self._blocked = self.found and services.settings.egress_default == "block"
        self._types = sorted({kind for _, _, kind in matches})
        self._sample = masked_sample(text, matches)
        self._sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest() if matches else ""
        self._destination = {"executor": agent_id or "codex_acp", "scope": scope}
        self._location = {"source": "acp", **({"agent": agent_id} if agent_id else {}), **place}

    def passes(self) -> bool:
        if not self.found:
            return True
        item = self._approvals.peek(self._approval_id) if self._approval_id and not self._blocked else None
        return (item is not None and item["state"] == "approved" and item["sha256"] == self._sha256
                and item["destination"] == self._destination)

    def spend(self) -> bool:
        if not self.found:
            return True
        return bool(self._approval_id) and not self._blocked and self._approvals.consume(
            self._approval_id, sha256=self._sha256, destination=self._destination)

    def refusal(self) -> ServiceError:
        shown = {"secret_types": self._types, "masked_sample": self._sample}
        if self._blocked:
            return ServiceError(INVALID_STATE, "Outbound content was blocked by the egress policy", status=409,
                                details={"reason": "egress_blocked", **shown})
        item = self._approvals.pending_like("secret_send", sha256=self._sha256, destination=self._destination)
        if item is None or item["location"] != self._location:      # the same text sent twice is one request, not two
            item = self._approvals.request(kind="secret_send", destination=self._destination, location=self._location,
                                           secret_types=self._types, masked_sample=self._sample, sha256=self._sha256)
        return ServiceError(INVALID_STATE, "Secret review required", status=409,
                            details={"reason": "secret_review_required", "approval_id": item["id"], **shown})


class AcpInteractiveSessions:
    """GUI-only ACP sessions; no workflow, batch, or CLI fallback enters here."""

    def __init__(self, services: ApplicationServices, *, transport_factory=None):
        self.services = services
        self.transport_factory = transport_factory or AcpTransport
        self._lock = threading.RLock()
        self._sessions: dict[str, dict[str, Any]] = {}
        self._opening = 0       # sessions whose process is being opened; they count against the limit
        self._history: AcpHistory | None = None
        self._history_epoch: int = 0                  # bumped by delete_all_history to retire openings with history
        self._opening_history_epochs: dict[str, int] = {}  # only identifiers whose start() is still running
        self._agent_epochs: dict[str, int] = {}     # bumped by close_agent; a start that began before it is retired
        self._scope_epochs: dict[str, int] = {}     # bumped by close_scope when consent or history changes

    @property
    def history(self) -> AcpHistory:
        """Built on first use, so building the services reads no settings; building it touches no disk either."""
        with self._lock:
            if self._history is None:
                self._history = AcpHistory(self.services.settings.data_dir)
            return self._history

    def purge_history(self) -> None:
        """Called by the API at startup: saved conversations past their retention go even if no ACP view opens."""
        try:
            self.history.purge()
        except Exception:
            _ACP_LOG.warning("Could not purge ACP history at startup", exc_info=True)

    def _get(self, identifier: str) -> dict[str, Any]:
        with self._lock:
            item = self._sessions.get(identifier)
        if item is None:
            raise ServiceError(NOT_FOUND, "ACP session not found", status=404)
        return item

    def start(self, bundle: str, text: str, agent: str | None = None, approval_id: str | None = None) -> dict[str, Any]:
        """Open a GUI conversation. ``agent`` (EXA-T06) is the id of one of the person's own ACP agents; none means Codex ACP.

        SEC-T22: a text that looks like it holds a secret opens nothing until a person approves it (``approval_id``).
        """
        if not isinstance(text, str) or not text.strip() or len(text) > 20000:
            raise ServiceError(INVALID_REQUEST, "Invalid ACP prompt", status=422)
        try:
            folder = self.services.bundle_path(bundle).resolve(strict=True)
        except OSError as exc:
            raise ServiceError(INVALID_STATE, "ACP workdir unavailable", status=409,
                               details={"reason": "acp_unavailable"}) from exc
        located = self.services.offices.office_of(bundle)
        if located is None:
            raise ServiceError(INVALID_STATE, "ACP requires a verified office area", status=409,
                               details={"reason": "acp_area_required"})
        scope = "/".join(located)
        connections = self.services.connections
        agent_id = None if agent in (None, "codex_acp") else agent
        epoch = self._agent_epoch(agent_id) if agent_id is not None else 0     # read before any check, so a removal after it is seen
        fixed_args: tuple[str, ...] = ()
        if agent_id is None:
            executable = connections._acp_resolver(Path.cwd())
        else:       # one of the person's own agents: its declaration, checked again now (acp_agent_not_found, acp_unavailable)
            executable, listed = self.services.acp_agents.launch_target(agent_id)
            fixed_args = tuple(listed)
        if executable is None:
            raise ServiceError(INVALID_STATE, "ACP unavailable", status=409,
                               details={"reason": "acp_unavailable"})
        activation_id = agent_id or "codex_acp"
        activation = self.services.executor_activations._read().get(activation_id)
        if activation is not None:     # its own reason first: acp_probe_required or the pause
            self.services.executor_activations.check_launch(activation_id)
        if agent_id is None:
            probed = executable == connections._acp_probe_path and (
                connections._acp_probe_result or {}).get("status") == "compatible"
        else:
            _path, fresh, evidence = connections.acp_agent_probe_state(agent_id)
            probed = bool(fresh and evidence.get("status") == "compatible")
        if not probed:
            raise ServiceError(INVALID_STATE, "ACP unavailable", status=409,
                               details={"reason": "acp_unavailable"})
        if activation is None:
            raise ServiceError(INVALID_STATE, "ACP activation required", status=409,
                               details={"reason": "acp_activation_required"})
        scope_epoch = self._scope_epoch(scope)     # before reading policy, so a concurrent change is seen
        setting = self.services.gui_settings.acp_consent(scope)
        keep_history = should_keep_history(self.services.offices, bundle, setting,
                                           self.services.gui_settings.acp_history_preference(scope))
        consent = AcpConsent(scope_id=scope if setting is not None else "",
                             allow_write=bool(setting and setting["allow_write"]), allow_always=False)
        gate = _AcpSecretGate(self.services, text, approval_id, agent_id=agent_id, scope=scope, place={"bundle": bundle})
        if not gate.passes():
            raise gate.refusal()
        identifier = uuid.uuid4().hex
        with self._lock:     # checked before any process exists; the reservation below re-checks under the same lock
            if len(self._sessions) + self._opening >= 16:
                raise ServiceError(INVALID_STATE, "Too many ACP sessions", status=409,
                                   details={"reason": "acp_session_limit"})
            history_epoch = self._history_epoch
            opening_history_epoch = 0
            if keep_history:
                self._opening_history_epochs[identifier] = opening_history_epoch
            self._opening += 1
        try:
            sink = _AcpSink(consent, folder, history=self.history if keep_history else None, identifier=identifier)
            request = ExecutorLaunchRequest(task_id=uuid.uuid4().hex, task_envelope={}, workdir=folder,
                                            permission=Permission.WRITE if consent.allow_write else Permission.READ)
            try:
                transport = (self.transport_factory(executable) if agent_id is None
                             else self.transport_factory(executable, fixed_args))
                session = transport.open_session(request, sink)
            except Exception as exc:
                with self._lock:
                    self._opening -= 1
                if isinstance(exc, AcpModeRejected):
                    if agent_id is None:
                        connections._acp_authenticated = True
                    raise ServiceError(INVALID_STATE, "ACP permission mode rejected", status=409,
                                       details={"reason": "acp_mode_rejected_write" if request.permission is Permission.WRITE
                                                else "acp_mode_rejected_read"}) from exc
                if agent_id is None:
                    connections._acp_authenticated = None
                raise ServiceError(INVALID_STATE, "ACP unavailable", status=409,
                                   details={"reason": "acp_unavailable"}) from exc
            with self._lock:
                retired = self._retired(scope, scope_epoch, agent_id, epoch, history_epoch,
                                        identifier, opening_history_epoch, keep_history)
                if retired:
                    self._opening -= 1
            if retired:
                with sink.lock:
                    sink.history = None
                try:
                    session.close()
                except Exception:  # noqa: BLE001
                    pass
                if keep_history:
                    self.history.delete(identifier)
                raise ServiceError(INVALID_STATE, "ACP unavailable", status=409, details={"reason": "acp_unavailable"})
            if agent_id is None:
                connections._acp_authenticated = True  # session/new succeeded; the probe alone never sets this
            if keep_history:
                try:
                    self.history.create(identifier, bundle, scope, agent_id)
                except Exception:  # noqa: BLE001 - ACP remains usable if local history cannot be initialized
                    _ACP_LOG.warning("ACP history could not be created")
                    with sink.lock:
                        sink.history = None
                        sink.history_warning = "history_not_saved"
            item = {"session": session, "sink": sink, "bundle": bundle, "scope": scope,
                    "consent_configured": setting is not None, "active": False,
                    "mode_warning": request.permission is Permission.READ and not getattr(session, "mode_guaranteed", False),
                    "cancel_early": False, "agent": agent_id}
            with self._lock:
                self._opening -= 1
                retired = self._retired(scope, scope_epoch, agent_id, epoch, history_epoch,
                                        identifier, opening_history_epoch, keep_history)
                if not retired:
                    self._sessions[identifier] = item
            if retired:
                with sink.lock:
                    sink.history = None
                try:
                    session.close()
                except Exception:  # noqa: BLE001
                    pass
                if keep_history:        # create may have failed halfway and left the file; delete tolerates a missing one
                    self.history.delete(identifier)
                raise ServiceError(INVALID_STATE, "ACP unavailable", status=409, details={"reason": "acp_unavailable"})
            try:
                if gate.found:
                    self.prompt(identifier, text, gate=gate)
                else:
                    self.prompt(identifier, text)
            except ServiceError as exc:
                if gate.found and exc.code != NOT_FOUND:    # its approval was used elsewhere while the program opened
                    with self._lock:
                        popped = self._sessions.pop(identifier, None)
                    with sink.lock:
                        sink.history = None
                    self._close_sessions([popped] if popped is not None else [])
                    if keep_history:
                        self.history.delete(identifier)
                    raise
                if exc.code == NOT_FOUND and self._retired(scope, scope_epoch, agent_id, epoch,
                                                          history_epoch, identifier, opening_history_epoch, keep_history):
                    with sink.lock:
                        sink.history = None
                    if keep_history:    # retired between registration and the first turn
                        self.history.delete(identifier)
                    raise ServiceError(INVALID_STATE, "ACP unavailable", status=409,
                                       details={"reason": "acp_unavailable"}) from exc
                raise
            with self._lock:
                retired = self._retired(scope, scope_epoch, agent_id, epoch, history_epoch,
                                        identifier, opening_history_epoch, keep_history)
                if retired:
                    popped = self._sessions.pop(identifier, None)
                    with sink.lock:
                        sink.history = None
            if retired:
                if popped is not None:
                    if popped["active"]:
                        try:
                            session.cancel()
                        except Exception:  # noqa: BLE001
                            pass
                    try:
                        session.close()
                    except Exception:  # noqa: BLE001
                        pass
                if keep_history:
                    self.history.delete(identifier)
                raise ServiceError(INVALID_STATE, "ACP unavailable", status=409,
                                   details={"reason": "acp_unavailable"})
            started = {"id": identifier, "transport": "acp", "bundle": bundle, "scope": scope,
                       "consent_configured": setting is not None, "selected": True}
            if agent_id is not None:
                started["agent"] = {"id": agent_id, "name": self.services.acp_agents.name_of(agent_id)}
            return started
        finally:
            with self._lock:
                self._opening_history_epochs.pop(identifier, None)

    def _agent_epoch(self, agent_id: str) -> int:
        with self._lock:
            return self._agent_epochs.get(agent_id, 0)

    def _scope_epoch(self, scope: str) -> int:
        with self._lock:
            return self._scope_epochs.get(scope, 0)

    def _retired(self, scope: str, scope_epoch: int, agent_id: str | None, agent_epoch: int,
                 history_epoch: int, identifier: str, opening_history_epoch: int, keep_history: bool) -> bool:
        with self._lock:
            return (self._scope_epochs.get(scope, 0) != scope_epoch or
                    (agent_id is not None and self._agent_epochs.get(agent_id, 0) != agent_epoch) or
                    (keep_history and (self._history_epoch != history_epoch or
                                       self._opening_history_epochs.get(identifier) != opening_history_epoch)))

    def close_agent(self, agent_id: str) -> None:
        """EXA-T06: close the conversations of one own ACP agent, the live ones and the ones still opening (they close on arrival)."""
        with self._lock:
            epochs = self._agent_epochs
            epochs[agent_id] = epochs.get(agent_id, 0) + 1
            sessions = [item for item in self._sessions.values() if item.get("agent") == agent_id]
            self._sessions = {key: item for key, item in self._sessions.items() if item.get("agent") != agent_id}
        self._close_sessions(sessions)

    def prompt(self, identifier: str, text: str, approval_id: str | None = None, *,
               gate: _AcpSecretGate | None = None) -> dict[str, Any]:
        """Send one turn. ``gate`` is the one ``start`` already asked, with the place of a first message."""
        if not isinstance(text, str) or not text.strip() or len(text) > 20000:
            raise ServiceError(INVALID_REQUEST, "Invalid ACP prompt", status=422)
        item = self._get(identifier)
        if gate is None:
            gate = _AcpSecretGate(self.services, text, approval_id, agent_id=item["agent"], scope=item["scope"],
                                  place={"conversation": identifier})
        with self._lock:
            if gate.found and self._sessions.get(identifier) is not item:   # closed meanwhile: its approval is not spent
                raise ServiceError(NOT_FOUND, "ACP session not found", status=404)
            if item["active"]:
                raise ServiceError(INVALID_STATE, "ACP turn is already active", status=409)
            cleared = gate.spend()      # SEC-T22: only for a turn that starts now
            if cleared:
                item["active"] = True
                item["cancel_early"] = False
                item["sink"].on_event(AgentEvent("prompt", data={"text": text}))
        if not cleared:
            raise gate.refusal()

        def run_turn() -> None:
            try:
                with self._lock:
                    early = item["cancel_early"]
                    item["cancel_early"] = False
                if early:       # a cancel arrived before the turn reached the adapter
                    item["sink"].on_event(AgentEvent("end_turn", data={"stop_reason": "cancelled"}))
                    return
                item["session"].prompt(text)
            except Exception:
                item["sink"].on_event(AgentEvent("error", data={"status": "transport_unavailable"}))
            finally:
                with self._lock:
                    item["active"] = False

        threading.Thread(target=run_turn, daemon=True, name="acp-interactive-turn").start()
        return {"id": identifier, "active": True}

    def page(self, identifier: str, after: int = 0) -> dict[str, Any]:
        if not valid_id(identifier):
            raise ServiceError(NOT_FOUND, "ACP session not found", status=404)
        with self._lock:
            item = self._sessions.get(identifier)
        if item is None:
            saved = self.history.page(identifier, after)
            if saved is None:
                raise ServiceError(NOT_FOUND, "ACP session not found", status=404)
            return saved
        entries = item["sink"].page(after)
        return {"id": identifier, "events": entries, "next_cursor": entries[-1]["cursor"] if entries else after,
                "active": item["active"], "saved": False,
                "mode_warning": item.get("mode_warning", False),
                "history_warning": item["sink"].history_warning,
                "consent_configured": item["consent_configured"]}

    def list_history(self) -> list[dict[str, Any]]:
        with self._lock:
            active = set(self._sessions)
        return self.history.list(active)

    def delete_history(self, identifier: str) -> dict[str, Any]:
        if not valid_id(identifier):
            raise ServiceError(NOT_FOUND, "ACP session not found", status=404)
        with self._lock:
            item = self._sessions.pop(identifier, None)
            opening = identifier in self._opening_history_epochs
            if opening:
                self._opening_history_epochs[identifier] += 1
        if item is not None:
            with item["sink"].lock:
                item["sink"].history = None
            self._close_sessions([item])
        deleted = self.history.delete(identifier)
        if not deleted and item is None and not opening:
            raise ServiceError(NOT_FOUND, "ACP session not found", status=404)
        return {"id": identifier, "deleted": True}

    def delete_all_history(self) -> dict[str, Any]:
        with self._lock:
            self._history_epoch += 1
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for item in sessions:
            with item["sink"].lock:
                item["sink"].history = None
        self._close_sessions(sessions)
        return {"deleted": self.history.delete_all()}

    def cancel(self, identifier: str) -> dict[str, Any]:
        item = self._get(identifier)
        cancelled = item["session"].cancel()
        if not cancelled:
            with self._lock:
                if item["active"]:      # the turn exists but has not entered the adapter yet: mark it
                    item["cancel_early"] = True
                    cancelled = True
        return {"id": identifier, "cancelled": cancelled}

    def close_all(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        self._close_sessions(sessions)

    def close_scope(self, scope: str) -> None:
        """A consent change retires sessions using the prior policy immediately."""
        with self._lock:
            self._scope_epochs[scope] = self._scope_epochs.get(scope, 0) + 1
            sessions = [item for item in self._sessions.values() if item["scope"] == scope]
            self._sessions = {key: item for key, item in self._sessions.items() if item["scope"] != scope}
        self._close_sessions(sessions)

    @staticmethod
    def _close_sessions(sessions: list[dict[str, Any]]) -> None:
        for item in sessions:
            if item["active"]:
                try:
                    item["session"].cancel()
                except Exception:
                    pass  # a dead transport cannot keep an old consent in use
            try:
                item["session"].close()
            except Exception:
                pass
