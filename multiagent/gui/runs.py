# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI routes for runs (``/gui/api``): create, preview, inspect and decide.

Every route calls the same application services as ``/api/v1`` and adds only
what the screen needs: workflow inputs for the form, a text preview of the
prompt, a run view model (steps with skipped ones and their reason, clear
counters, history of human actions) and the human decisions. Nothing here runs
a step: previews only render templates.

Event payloads are cleaned before leaving the server: keys that hold local
file paths are dropped and long strings are cut.
"""
from __future__ import annotations

from itertools import zip_longest
from typing import Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..call_guards import cut_by_run_limits
from ..contracts import ExecutionMode, HumanStepSubmission, RevisionComment
from ..secret_gate import scan_text
from ..run_request import FunctionStepRequestError, RunRequest, RoutingPreference
from ..run_service import WaitSeen
from ..routing_preferences import preference_request, validate_run_preferences
from ..routing_policy import EFFORT_LEVELS, RoutingRequest
from ..services.errors import HUMAN_STEP_UNAVAILABLE, INVALID_REQUEST, ServiceError, translate
from ..services.job_state import REVIEW_REASONS, job_state
from ..services.limits import LIMIT_ERRORS, limit_notice, require_cloud_confirmation
from ..services.runs import pending_tool_approval
from ..services.workflow_inputs import missing_required
from ..workflows import condition_is_true
from .composer_options_api import composer_executor_options, known_connection_rows, live_app_models
from .run_click import approve_run

EVENTS_SHOWN = 200
TEXT_LIMIT = 2000
TERMINAL = frozenset({"completed", "failed", "cancelled", "rejected"})
EXTERNAL_ACTOR = "user:operator"   # who the token holder is for external output (same as project_api.REVIEWER)
HUMAN_STEP_REASONS = frozenset({"execute_step", "research"})
LIST_FIELDS = ("id", "workflow_id", "project_name", "status", "bundle", "waiting_reason", "waiting_step",
               "llm_calls", "max_llm_calls", "created_at", "updated_at", "error")


def office_run_names(services: Any, runs: list[dict[str, Any]]) -> dict[str, str]:
    """``{bundle: «Office · Area»}`` for these runs, as in a run conversation. The offices are read once, not per run."""
    offices = getattr(services, "offices", None)
    bundles = {run["bundle"] for run in runs if "__" in str(run.get("bundle") or "")}   # only the package of an area has it
    if offices is None or not bundles:
        return {}
    try:
        return {area["bundle"]: office["name"] + " · " + area["name"]
                for office in offices.list() for area in office.get("areas") or []
                if area.get("bundle") in bundles and office.get("name") and area.get("name")}
    except Exception:  # a missing office catalog must not hide a persisted run
        return {}


def app_step_state(services: Any, run: dict[str, Any]) -> str:
    """What the app of a waiting office step is doing: ``working``, ``delivered``, ``failed``… It reads no run again."""
    office_step = getattr(services, "office_app_step", None)
    return office_step.status_of(run)["state"] if office_step is not None else "idle"


def run_job_state(services: Any, run: dict[str, Any]) -> str:
    """UX-T39: ``job_state`` of this run, with what its app is doing when that can change the answer."""
    return job_state(run, app_step_state(services, run) if run.get("waiting_reason") == "execute_step" else "idle")


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PreviewBody(_Body):
    workflow_id: str = Field(min_length=1, max_length=120)
    bundle: str | None = None
    inputs: dict[str, str] = Field(default_factory=dict)
    execution_mode: ExecutionMode = ExecutionMode.AUTO
    sensitive: bool = False
    routing_preferences: dict[str, RoutingPreference] = Field(default_factory=dict)


class InterpretBody(_Body):
    text: str = Field(min_length=1, max_length=2000)
    confirm_cloud: bool = False
    cloud_model: str | None = Field(default=None, max_length=120)    # UX-T28: the model the yes was for
    approval_id: str | None = None
    office: str | None = None


class PlanDraftBody(_Body):
    text: str = Field(min_length=1, max_length=2000)
    confirm_cloud: bool = False
    cloud_model: str | None = Field(default=None, max_length=120)    # UX-T28: the model the yes was for
    approval_id: str | None = None
    office: str | None = None


class PlanSaveBody(_Body):
    draft: dict[str, Any]
    confirmed: bool = False


class OfficeText(_Body):
    name: str = Field(max_length=1000)
    text: str


class CreateBody(PreviewBody):
    project_name: str = Field(min_length=2, max_length=120)
    idempotency_key: str = Field(default="", max_length=120)
    operating_mode: Literal["supervised", "autonomous"] | None = None
    step_modes: dict[str, ExecutionMode] = Field(default_factory=dict)
    confirm_cloud: bool = False
    # GUI5-T26: the project folder chosen in «New session»; only a link for listing sessions by folder (CAR-T01).
    folder_id: str | None = Field(default=None, min_length=1, max_length=64)
    # OFA-T26: the texts the person added, whole. The service checks them again: how many, how long, which area, no keys.
    texts: list[OfficeText] = Field(default_factory=list, max_length=100)


class WaitBody(_Body):
    """The wait the page was showing when the person decided (ORQ-T83): a run that no longer waits for it refuses."""
    waiting_reason: str | None = Field(default=None, max_length=100)
    step_id: str | None = Field(default=None, max_length=200)
    attempt: int | None = None

    def seen(self) -> WaitSeen:
        return WaitSeen(self.waiting_reason, self.step_id, self.attempt)


class ChangesBody(WaitBody):
    feedback: str = Field(default="", max_length=4000)
    comments: list[RevisionComment] = Field(default_factory=list, max_length=20)


class RejectBody(WaitBody):
    """ORQ-T85: the rejection of a tool call names the call, as its approval does."""
    feedback: str = Field(default="", max_length=4000)
    permission_request_id: str | None = Field(default=None, max_length=100)

    def seen(self) -> WaitSeen:
        return super().seen()._replace(permission_request_id=self.permission_request_id)


class ApproveBody(WaitBody):
    """Optional body of the approve route: a run waiting for a tool approval needs the id of the request shown.

    SEC-T06: a tool call, the review before a function step, a budget cut and an egress review also need the person's
    click; ``approval_id`` names the approved click the route spends (see ``run_click``)."""
    permission_request_id: str | None = Field(default=None, max_length=100)
    approval_id: str | None = Field(default=None, max_length=256)


class CancelBody(_Body):
    force: bool = False


class SubmitBody(_Body):
    raw_response: str = Field(min_length=1)
    provider: str = Field(default="human", max_length=120)
    model: str = Field(default="", max_length=200)
    prompt_used: str = Field(default="", max_length=50000)
    notes: str = Field(default="", max_length=4000)
    # The step the page was showing when the person wrote it: a run that moved on since then refuses the answer.
    step_id: str | None = Field(default=None, max_length=200)
    attempt: int | None = Field(default=None, ge=1)


class CheckBody(_Body):
    raw_response: str = Field(min_length=1)


class EvidenceBody(_Body):
    name: str = Field(min_length=1, max_length=255)
    content_base64: str


class ExternalPreviewBody(_Body):
    output: dict[str, Any]
    evidence: list[EvidenceBody] = Field(default_factory=list, max_length=20)


class ExternalConfirmBody(_Body):
    preview_id: str = Field(min_length=1, max_length=64)


# --- view model ----------------------------------------------------------------

def _clean(value: Any, depth: int = 0) -> Any:
    """Drop local-path keys and cut long text; payloads are shown, never trusted."""
    if isinstance(value, dict):
        return {key: _clean(item, depth + 1) for key, item in value.items()
                if not (isinstance(key, str) and (key == "path" or key.endswith("_path")))} if depth < 6 else "..."
    if isinstance(value, list):
        return [_clean(item, depth + 1) for item in value[:50]] if depth < 6 else "..."
    if isinstance(value, str) and len(value) > TEXT_LIMIT:
        return value[:TEXT_LIMIT] + "..."
    return value


def _event_actor(payload: dict[str, Any]) -> str:
    """Who the event says decided (``by``), or ``unknown`` for an event written before it was recorded."""
    by = payload.get("by")
    return by.strip()[:100] if isinstance(by, str) and by.strip() else "unknown"


def _event_channel(payload: dict[str, Any]) -> str:
    channel = payload.get("channel")
    return channel if isinstance(channel, str) else ""


def _history(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Human actions of the run, oldest first, built only from its events.

    ``actor`` is ``operator`` (a decision made in a client; the framework has no
    user identities), ``system`` or ``declared`` (provider and model the person
    typed when pasting a response: reported by the human, not verified). An approval
    or a change request shows the ``by`` its event recorded (nothing authenticates it
    beyond the token of the GUI); an old event without one shows ``unknown``.
    """
    history = []
    for event in events:
        kind, payload = event["event_type"], event["payload"]
        entry: dict[str, Any] = {"seq": event["seq"], "ts": event["ts"], "step_id": payload.get("step_id"),
                                 "attempt": payload.get("attempt"), "actor": "operator"}
        if kind == "human_step_requested":
            entry.update(kind="prompt_delivered", actor="system", contract=payload.get("expected_contract"))
        elif kind == "human_step_submitted":
            entry.update(kind="response_submitted", actor="declared", provider=payload.get("provider") or "",
                         model=payload.get("model") or "")
        elif kind == "human_submission_invalid":
            entry.update(kind="response_rejected", error=_clean(payload.get("error") or ""))
        elif kind == "human_approved":
            entry.update(kind="approved", actor=_event_actor(payload), channel=_event_channel(payload))
        elif kind == "human_revision":
            regenerated = payload.get("mode") == "regenerate"
            entry.update(kind="regenerated" if regenerated else "changes_requested",
                         # Whole: in a run of an office it is the person's own message (the request body limits it to 4000).
                         feedback="" if regenerated else str(payload.get("feedback") or ""))
            if "comments" in payload:
                entry["comments"] = _clean(payload["comments"])
            entry.update(actor=_event_actor(payload))
            if "channel" in payload:
                entry["channel"] = payload["channel"]
        elif kind == "human_rejected":
            entry.update(kind="rejected", feedback=_clean(payload.get("feedback") or ""))
        elif kind == "cancel_requested":
            entry.update(kind="cancel_requested")
        elif kind == "workflow_cancelled":
            entry.update(kind="cancelled", actor="operator" if "force" in payload else "system",
                         forced=bool(payload.get("force")))
        else:
            continue
        history.append(entry)
    return history


def _steps(run: dict[str, Any], definition: dict[str, Any] | None, events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One entry per workflow step with its state; skipped steps carry the condition."""
    skipped: dict[str, dict[str, Any]] = {}
    attempts: dict[str, int] = {}
    completed: dict[str, int] = {}
    executor: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for event in events:
        payload, step_id = event["payload"], event["payload"].get("step_id")
        if not step_id:
            continue
        kind = event["event_type"]
        if kind in {"step_started", "step_skipped", "human_step_requested"} and step_id not in order:
            order.append(step_id)
        if kind == "step_skipped":
            skipped[step_id] = {"condition": payload.get("condition")}
        elif kind == "step_started":
            attempts[step_id] = attempts.get(step_id, 0) + 1
            if payload.get("function"):
                executor[step_id] = {"kind": "function", "function": payload["function"]}
        elif kind == "step_completed":
            completed[step_id] = completed.get(step_id, 0) + 1
            if payload.get("execution_mode") == "external_output":  # pasted during a review: not by who wrote the text before
                executor[step_id] = {"kind": "human", "provider": "external_output", "model": "external"}
            executor.setdefault(step_id, {})["completed"] = True
        elif kind == "model_selected":
            executor[step_id] = {"kind": "model", "provider": payload.get("provider"), "model": payload.get("model")}
        elif kind == "human_step_submitted":
            executor[step_id] = {"kind": "human", "provider": payload.get("provider") or "",
                                 "model": payload.get("model") or ""}
    status, waiting_step = run["status"], run.get("waiting_step") or ""
    reason, current = run.get("waiting_reason") or "", int(run.get("current_step") or 0)
    request = run.get("request") or {}
    if definition is not None:
        listing = [(index, step["id"], step.get("agent"), step.get("function"), step.get("when"), step.get("contract"))
                   for index, step in enumerate(definition["steps"])]
    else:
        listing = [(index, step_id, None, None, None, None) for index, step_id in enumerate(order)]
    steps = []
    for index, step_id, agent, function, when, contract in listing:
        try:
            enabled = condition_is_true(when, request)
        except ValueError:
            enabled = True
        skip = skipped.get(step_id) or (None if enabled else {"condition": when})
        done = completed.get(step_id, 0) > 0
        if status == "waiting_human" and waiting_step == step_id:
            state = "waiting_review" if reason in REVIEW_REASONS else "waiting_human"
        elif step_id in skipped:
            state = "skipped"
        elif done or index < current:
            state = "done"
        elif skip is not None and status not in TERMINAL:
            state = "will_skip"
        elif status in {"running", "queued"} and index == current:
            state = "running" if status == "running" else "queued"
        elif status == "failed" and index == current:
            state = "failed"
        elif status in TERMINAL:
            state = "not_run"
        else:
            state = "pending"
        info = executor.get(step_id) or {}
        steps.append({
            "id": step_id, "index": index, **({"function": function} if function else {"agent": agent}),
            "contract": contract, "state": state,
            "skip": skip if state in {"skipped", "will_skip"} or (skip and state == "not_run") else None,
            "attempts": max(attempts.get(step_id, 0), completed.get(step_id, 0)),
            "executor": {key: info[key] for key in ("kind", "provider", "model", "function") if key in info} or None,
        })
    return steps


def _inputs_of(request: dict[str, Any]) -> dict[str, str]:
    if isinstance(request.get("inputs"), dict):
        return {str(key): str(value) for key, value in request["inputs"].items()}
    skip = {"project_name", "idempotency_key", "execution_mode", "research_mode", "pipeline_mode"}
    return {key: value for key, value in request.items() if isinstance(value, str) and value and key not in skip}


def _awaits_human_step(run: dict[str, Any], pending: dict[str, Any] | None) -> bool:
    """A stored request stays 'pending' after a cancel; only a waiting run really awaits it."""
    return bool(pending) and run["status"] == "waiting_human" and (run.get("waiting_reason") or "") in HUMAN_STEP_REASONS


def _project_of_run(services, run: dict[str, Any]) -> tuple[str | None, str | None]:
    """``(project_id, project_title)`` of a run, or ``(None, None)`` (PRY-T11).

    The project of the run's task if that task belongs to one; otherwise the run's own project, only when the run
    lives in the system store (a bundle's projects live in its own database, and the Projects view reads the system
    one, so its id would be a link to "not found"). Both are read from the system database.
    """
    task_id = run.get("task_id") or (run.get("request") or {}).get("task_id")
    own = None if run.get("bundle") else run.get("project_id")
    if not task_id and not own:
        return None, None
    try:
        with services.projects.store.db.connect() as conn:
            row = conn.execute(
                "SELECT p.id,p.title FROM tasks t JOIN task_groups g ON g.id=t.group_id "
                "JOIN projects p ON p.id=g.project_id WHERE t.id=?", (str(task_id),)).fetchone() if task_id else None
            if row is None and own:
                row = conn.execute("SELECT id,title FROM projects WHERE id=?", (own,)).fetchone()
    except Exception:  # a view must not fail because the project lookup could not run
        return None, None
    return (row["id"], row["title"]) if row else (None, None)


def run_view(services, run: dict[str, Any]) -> dict[str, Any]:
    """The run as the screen needs it (see module docstring)."""
    events = run["events"]
    request = run.get("request") or {}
    try:
        definition = services.definitions.read_workflow(run["workflow_id"], bundle=run.get("bundle"))
    except ServiceError:
        definition = None  # the file changed or vanished: show what the events say
    steps = _steps(run, definition, events)
    total = len(steps)
    cursor = int(run.get("current_step") or 0)
    pending = run.get("human_step_request")
    history = _history(events)
    # The final quota/rate error describes this failed run; prior recovered attempts do not.
    last_attempt = next((event["payload"] for event in reversed(events)
                         if event["event_type"] == "model_attempt"), None) if run["status"] == "failed" else None
    limit_attempt = last_attempt if last_attempt and last_attempt.get("error_type") in LIMIT_ERRORS else None
    limit = (limit_notice(services, str(limit_attempt.get("model") or limit_attempt.get("provider") or ""),
                          retry_at=limit_attempt.get("retry_at"), provider=limit_attempt.get("provider"))
             if limit_attempt else None)
    project_id, project_title = _project_of_run(services, run)
    # OFA-T25: which fields of a result are its title and its text, for the page to draw, copy and give back.
    office_step = getattr(services, "office_app_step", None)
    texts = office_step.result_fields(run) if office_step is not None else []
    added = getattr(services, "office_texts", None)
    added = added.names(run) if added is not None else []             # OFA-T26: their names, never what they say
    return {
        "id": run["id"],
        "workflow_id": run["workflow_id"],
        "bundle": run.get("bundle"),
        "display_name": office_run_names(services, [run]).get(run.get("bundle"), ""),
        "job_state": run_job_state(services, run),
        "project_name": request.get("project_name") or "",
        "project_id": project_id,
        "project_title": project_title,
        "status": run["status"],
        "terminal": run["status"] in TERMINAL,
        "execution_mode": run.get("execution_mode") or "auto",
        "created_at": run.get("created_at"),
        "updated_at": run.get("updated_at"),
        "error": run.get("error") or "",
        "limit": limit,
        "cancel_requested": bool(run.get("cancel_requested")),
        "waiting": ({"reason": run.get("waiting_reason") or "", "step_id": run.get("waiting_step") or "",
                     "attempt": run.get("waiting_attempt")} if run["status"] == "waiting_human" else None),
        "tool_approval": pending_tool_approval(run),
        "revision_feedback": run.get("revision_feedback") or "",
        "inputs": _inputs_of(request),
        **({"office_texts": added} if added else {}),
        "definition_available": definition is not None,
        "cursor": {"index": cursor, "total": total, "finished": total > 0 and cursor >= total},
        "steps": steps,
        "counters": {
            "model_calls": int(run.get("llm_calls") or 0),
            "max_model_calls": int(run.get("max_llm_calls") or 0),
            "human_steps": sum(1 for entry in history if entry["kind"] == "response_submitted"
                               and not str(entry.get("provider") or "").startswith("app:")),   # an app wrote it, not a person
            "steps_total": total,
            "steps_done": sum(1 for step in steps if step["state"] == "done"),
            "steps_skipped": sum(1 for step in steps if step["state"] == "skipped"),
            "active_seconds": round(float(run.get("active_seconds") or 0.0), 1),
            "max_seconds": int(run.get("max_run_seconds") or 0),
            "budget_exhausted": bool(run.get("budget_exhausted")),
        },
        # LIM-T01: false only when an exhausted run was cut by the provider's quota or another guard; a cut by the run's own
        # call or time limits still takes a correction (the same criterion as ``RunService.changes``).
        "corrections_allowed": not (run.get("budget_exhausted") or run.get("waiting_reason") == "budget_exhausted")
        or cut_by_run_limits(run),
        "pending_human": ({"step_id": pending["step_id"], "attempt": pending["attempt"],
                           "expected_contract": pending["expected_contract"]} if _awaits_human_step(run, pending) else None),
        "history": history,
        "artifacts": [{"step_id": a["step_id"], "attempt": a["attempt"], "kind": a["kind"],
                       "approved": bool(a["approved"]), "created_at": a["created_at"], "data": a["data"],
                       **({"text_fields": fields} if fields else {})}
                      for a, fields in zip_longest(run.get("artifacts", []), texts)],
        "events": [{"seq": e["seq"], "ts": e["ts"], "type": e["event_type"], "payload": _clean(e["payload"])}
                   for e in events[-EVENTS_SHOWN:]],
        "events_total": len(events),
    }


# --- routes --------------------------------------------------------------------

def _missing_error(missing: list[str]) -> ServiceError:
    return ServiceError(INVALID_REQUEST, "Required workflow inputs are empty", status=422,
                        details={"missing_inputs": missing})


def _area_sensitive(services, bundle: str | None, sensitive: bool) -> bool:
    """SEN-T01: an area of an office that is ``sensitive`` or ``restricted`` previews as a ``sensitive`` run, so the
    preview never offers a cloud model; the run itself is made ``sensitive`` the same way (``RunServices.create``)."""
    offices = getattr(services, "offices", None)
    if sensitive or bundle is None or offices is None:
        return sensitive
    return offices.area_class(bundle) in ("sensitive", "restricted")


def _routing_preview(services, workflow_id: str, bundle: str | None, inputs: dict[str, str],
                     execution_mode: ExecutionMode, sensitive: bool, preferences=None) -> dict[str, list[dict[str, Any]]]:
    """Read the configured model route for confirmation; no profile setting is changed or executed."""
    preferences = preferences or {}
    sensitive = _area_sensitive(services, bundle, sensitive)
    definition = services.definitions.get_workflow(workflow_id, bundle=bundle)
    for step in definition.get("steps", []):
        if step.get("function") and step["id"] in preferences:
            raise translate(FunctionStepRequestError(step["id"]))
    engine = services.system.engine if bundle is None else None
    # SES-T03: validate bundle preferences with the same read-only selector used by run creation.
    # Build no bundle runtime here: that would create a database and possibly start its worker.
    if bundle is not None and preferences:
        from ..model_router import ModelRouter
        from ..workflow_engine import WorkflowEngine

        loaded = services.definitions._bundle(bundle)
        engine = WorkflowEngine(
            store=services.system.store, catalog=loaded.catalog, prompts=loaded.prompts,
            workflows=loaded.workflows,
            router=ModelRouter(loaded.catalog, services.system.adapters,
                               dry_run=services.system.engine.router.dry_run),
            artifacts=services.system.engine.artifacts, settings=loaded.settings,
            output_schemas=loaded.output_schemas,
        )
    if preferences:
        draft = RunRequest(workflow_id=workflow_id, project_name="Preview", inputs=inputs,
                           execution_mode=execution_mode, sensitive=sensitive, routing_preferences=preferences)
        try:
            validate_run_preferences(engine, draft, engine.preflight(workflow_id))
        except ValueError as exc:
            raise ServiceError(INVALID_REQUEST, str(exc), status=422) from exc
    if bundle is None:
        catalog, router = services.system.catalog, services.system.engine.router
    else:
        catalog = engine.catalog if engine is not None else services.definitions._bundle(bundle).catalog
        router = engine.router if engine is not None else None
    steps = []
    for step in definition.get("steps", []):
        try:
            enabled = condition_is_true(step.get("when"), inputs)
        except (TypeError, ValueError):
            enabled = True
        if step.get("function"):
            steps.append({"step_id": step["id"], "function": step["function"],
                          "step_kind": step.get("kind") or "work", "skipped": not enabled,
                          "profile_id": None, "mode": None, "level": None, "model": None, "effort": None,
                          "status": "function" if enabled else "will_skip", "model_options": [],
                          "effort_options": [], "profile_options": [], "mode_options": [],
                          "level_options": [], "budget_scope": None})
            continue
        if not enabled:
            steps.append({"step_id": step["id"], "step_kind": step.get("kind") or "work", "skipped": True,
                          "profile_id": None, "mode": None, "level": None, "model": None, "effort": None,
                          "status": "will_skip", "model_options": [], "effort_options": [], "budget_scope": None})
            continue
        preference = preferences.get(step["id"])
        preference = preference.model_dump(exclude_unset=True) if hasattr(preference, "model_dump") else (preference or {})
        if preference:
            actual_step = next(item for item in engine.preflight(workflow_id).steps if item.id == step["id"])
            selected_request, selected_profile = preference_request(engine, workflow_id, actual_step, inputs,
                                                                  execution_mode, sensitive, preference)
            profile_id, profile = selected_request.profile_id, selected_profile
        else:
            profile_id, profile = catalog.routing_profile_for(workflow_id, step["id"])
        profile = profile if isinstance(profile, dict) else None
        web_setting = step.get("requires_web")
        requires_web = (str(inputs.get("requires_web", "")).strip().casefold() in {"true", "1", "yes", "sí", "si"}
                        if web_setting == "from_request" else web_setting is True)
        if sensitive or execution_mode is ExecutionMode.LOCAL:
            preferred = "local_reasoning" if step["id"] == "strategy" else "local_default"
        elif execution_mode is ExecutionMode.CLOUD:
            preferred = "gemini_grounded" if requires_web else ("cloud_advanced" if step["id"] in {"strategy", "design"} else "cloud_fast")
        else:
            preferred = step.get("preferred_model") or None
        mode = profile.get("mode", "supervised") if profile else None
        model, effort, level, status, reasons = preferred, step.get("effort"), None, "catalog_default", []
        model_options = [model] if model in getattr(catalog, "models", {}) else []
        budget_scope = None
        # Who takes over when the chosen model fails: the page must say it when that one is on the internet.
        fallback = step.get("fallback_model") if execution_mode is ExecutionMode.AUTO and not sensitive and not profile_id else None
        if execution_mode is ExecutionMode.HUMAN_GUIDED:
            model, effort, status = None, None, "human_guided"
        elif router is not None and profile_id and profile is not None:
            request = RoutingRequest(
                profile_id=profile_id, workflow_id=workflow_id, step_id=step["id"],
                requested_model=profile.get("requested_model") or preferred,
                required_capabilities=frozenset({"structured_output"} | ({"web"} if requires_web else set())),
                required_role=step.get("agent"),
                required_permissions=frozenset(profile.get("required_permissions") or ()),
                data_class="sensitive" if sensitive else "non_sensitive",
                execution_mode=execution_mode.value, requires_web=requires_web, output_schema=step.get("contract"),
                step_kind=step.get("kind") or "work", effort=step.get("effort"),
            )
            try:
                if preference:
                    request = selected_request
                decision = router.select(request, **({"profile_override": profile} if preference else {})).to_dict()
                model = decision.get("selected_model")
                effort = decision.get("effort") or step.get("effort")
                level = decision.get("selected_level")
                status = decision.get("status", "unknown")
                reasons = decision.get("reason_codes", [])
                model_options = list(dict.fromkeys(
                    candidate["model_id"] for candidate in decision.get("candidates", [])
                    if candidate.get("eligible") is True and candidate.get("model_id")
                ))
                budget_scope = decision.get("budget_scope")
                fallback = next(iter(decision.get("fallback_models") or ()), None)
            except (TypeError, ValueError):
                model, status = None, "selection_unavailable"
                model_options = []
        elif profile_id and bundle is not None:
            model, status = None, "bundle_selection_unavailable"
            model_options = [key for key in (profile.get("candidate_model_ids") or []) if key in catalog.models]
        steps.append({"step_id": step["id"], "step_kind": step.get("kind") or "work", "skipped": False,
                      "profile_id": profile_id, "mode": mode, "level": level, "model": model,
                      "effort": effort, "status": status, "reason_codes": reasons,
                      "model_options": model_options, "effort_options": list(EFFORT_LEVELS),
                      "budget_scope": budget_scope, "fallback_model": fallback,
                      "profile_options": [key for key, item in catalog.routing_profiles.items() if isinstance(item, dict) and item.get("enabled") is True],
                      "mode_options": ["supervised", "automatic", "single"],
                      "level_options": list(dict.fromkeys(catalog.model(key).level for key in model_options if catalog.model(key).level)),
                      "preferences": preference})
    # SES-T03: the client needs catalog IDs and providers to intersect with connected providers.
    return {"steps": steps, "catalog_models": [
        {"id": key, "provider": spec.provider} for key, spec in catalog.models.items()
    ]}


def _link_project_folder(services, run_id: str, folder_id: str) -> None:
    """GUI5-T26: record once that the run belongs to a project folder, so ``/gui/api/sessions?folder_id=`` lists it.

    Only a link: the run's files stay where runs keep them. A retry with the same idempotency key is the same run and
    adds no second link."""
    if any(event.get("event_type") == "project_folder_linked" for event in services.runs.events(run_id)):
        return
    services.runs._find(run_id).store.db.log_event(run_id, "project_folder_linked", {"folder_id": folder_id})


def build_router(services) -> APIRouter:
    """Routes for the runs screen; ``services`` is read at call time."""
    router = APIRouter()

    @router.get("/bundles")
    def bundles():
        return services.definitions.list_bundles()

    @router.get("/workflows")
    def workflows(bundle: str | None = None):
        return services.definitions.list_workflows(bundle=bundle)

    @router.get("/workflows/{workflow_id}/inputs")
    def workflow_inputs(workflow_id: str, bundle: str | None = None):
        """What the create-run form needs: the workflow description, its steps, and its inputs.

        Declared inputs carry label, description, example, type and choices; placeholders nobody
        declared are derived and carry the prompt line where they appear (item ``source``). A workflow
        with function steps offers every declaration because function code can read any input."""
        return services.definitions.workflow_inputs(workflow_id, bundle=bundle)

    @router.post("/new-session/interpret")
    def interpret_new_session(body: InterpretBody):
        """GUI2-T17: a model reads the free text of «Nueva sesión» and proposes a workflow and its inputs.

        ``{"source": "model", "proposal": {...}}`` or ``{"source": "keywords", "reason": ..., "proposal": null}``
        (the client then matches words itself). Nothing is created: the operator confirms in the chat."""
        return services.new_session.interpret(body.text, confirm_cloud=body.confirm_cloud,
                                              approval_id=body.approval_id, office=body.office,
                                              cloud_model=body.cloud_model)

    @router.post("/new-session/plan")
    def draft_new_session_plan(body: PlanDraftBody):
        """ARR3-T01: draft a plan of several workflows for the free text of «Nueva sesión». Saves nothing.

        The draft (``{schema, goal, group_id, planner, tasks, teams, proposal}``) or, with no ``proposal``, a
        ``reason`` such as ``cloud_confirmation_required`` or ``secret_review_required`` (same as ``interpret``)."""
        return services.new_session.draft_plan(body.text, confirm_cloud=body.confirm_cloud,
                                               approval_id=body.approval_id, office=body.office,
                                               cloud_model=body.cloud_model)

    @router.post("/new-session/plan/save")
    def save_new_session_plan(body: PlanSaveBody):
        """ARR3-T01: save a drafted plan as a proposal that nobody approved, and propose the teams it lacks.

        Needs ``confirmed: true``. Approves nothing and creates no run or task; the answer's ``href`` opens it."""
        if body.confirmed is not True:
            raise ServiceError("invalid_state", "Confirm saving this plan before it is stored.", status=409,
                               details={"reason": "confirmation_required"})
        return services.new_session.save_plan(body.draft)

    @router.post("/runs/preview")
    def preview(body: PreviewBody):
        """Render the prompts for these inputs as text. Nothing is executed or stored."""
        sensitive = _area_sensitive(services, body.bundle, body.sensitive)
        result = services.definitions.preview_prompts(
            body.workflow_id, body.inputs, bundle=body.bundle,
            execution_mode=body.execution_mode.value, sensitive=sensitive)
        result["routing"] = _routing_preview(services, body.workflow_id, body.bundle, body.inputs,
                                             body.execution_mode, sensitive, body.routing_preferences)
        return result

    @router.get("/composer/executors")
    def composer_executors():
        """Enabled executor choices and only the model/effort values supported by evidence."""
        executors = getattr(services, "executors", None)
        options = composer_executor_options(executors, live_models=live_app_models(services),
                                            quota_rows=known_connection_rows(services))
        recipes = getattr(services, "cli_recipes", None)
        for row in options.get("executors", []):
            if recipes is not None and row.get("surface") == "recipe_cli":
                # EXA-T21c: the person's own name for the CLI recipe (its id when the file cannot be read)
                try:
                    row["label"] = recipes.name_of(row["executor_id"])
                except Exception:  # noqa: BLE001
                    row["label"] = row["executor_id"]
        return options


    @router.post("/runs", status_code=202)
    def create(body: CreateBody):
        """Create a run; empty required inputs are rejected here, whatever the client did."""
        spec = services.definitions.workflow_inputs(body.workflow_id, bundle=body.bundle)
        missing = missing_required(spec, body.inputs)
        if missing:
            raise _missing_error(missing)
        try:
            request = RunRequest(
                workflow_id=body.workflow_id, project_name=body.project_name.strip(), inputs=body.inputs,
                execution_mode=body.execution_mode, operating_mode=body.operating_mode,
                idempotency_key=body.idempotency_key, sensitive=body.sensitive,
                routing_preferences=body.routing_preferences, step_modes=body.step_modes,
                confirm_cloud=body.confirm_cloud)
        except ValidationError as exc:
            raise translate(exc) from exc
        catalog = (services.system.catalog if body.bundle is None else services.definitions._bundle(body.bundle).catalog)
        require_cloud_confirmation(request, catalog)
        if body.folder_id is not None:
            services.project_folders.get(body.folder_id)        # an unknown folder is not_found before any run is made
        kept = services.office_texts.take(
            body.bundle, [(item.name, item.text) for item in body.texts], inputs=body.inputs, sensitive=body.sensitive,
            by_hand=ExecutionMode.HUMAN_GUIDED in (body.execution_mode, *body.step_modes.values())) if body.texts else []
        run = services.runs.create(request, bundle=body.bundle, events=services.office_texts.events(kept))
        services.office_texts.same(run, kept)
        if body.folder_id is not None:
            _link_project_folder(services, run["id"], body.folder_id)
        return run_view(services, run)

    @router.get("/runs")
    def list_runs(limit: int = Query(50, ge=1, le=200), status: str = ""):
        runs = services.runs.list(limit=limit, status=status)
        names, rows = office_run_names(services, runs), []
        for run in runs:
            row = {**{key: run.get(key) for key in LIST_FIELDS}, "job_state": run_job_state(services, run)}
            if run.get("bundle") in names:
                row["display_name"] = names[run["bundle"]]
            rows.append(row)
        return rows

    @router.get("/runs/{run_id}")
    def get_run(run_id: str):
        return run_view(services, services.runs.get(run_id))

    @router.get("/runs/{run_id}/document")
    def run_document(run_id: str):
        """ARR3-T06: the same document as ``/api/v1/runs/{run_id}/document.md``, as JSON for the thread card."""
        return services.runs.document(run_id)

    @router.get("/runs/{run_id}/usage")
    def get_run_usage(run_id: str):
        """Provider usage of the run for the Tokens panel (GUI2-T05): the same read-only answer as
        ``/api/v1/runs/{id}/usage`` (records, totals per run/agent/step/model, estimated cost with its price
        evidence). Unreported tokens and unknown costs are ``null``, never 0. ``not_found`` for an unknown run."""
        return services.runs.usage(run_id)

    @router.get("/runs/{run_id}/steps/{step_id}/attempts")
    def step_attempts(run_id: str, step_id: str):
        """Completed attempts of one step with producer, input, output, review and tokens."""
        return services.runs.step_attempts(run_id, step_id)

    @router.get("/runs/{run_id}/steps/{step_id}/attempts/compare")
    def compare_step_attempts(run_id: str, step_id: str, a: int = Query(..., ge=1), b: int = Query(..., ge=1)):
        """Compare two completed attempts of one step field by field."""
        return services.runs.compare_attempts(run_id, step_id, a, b)

    @router.get("/runs/{run_id}/human-next")
    def human_next(run_id: str):
        """The pending human-guided step with the exact prompt to copy."""
        run = services.runs.get(run_id)
        if not _awaits_human_step(run, run.get("human_step_request")):
            raise ServiceError(HUMAN_STEP_UNAVAILABLE, "The run is not waiting for a human-guided step", status=409)
        return services.runs.human_next(run_id)

    @router.post("/runs/{run_id}/approve")
    def approve(run_id: str, body: ApproveBody | None = None):
        # SEC-T06: the token alone approves a review; a tool call, a function review and a held spend need the click.
        approve_run(services, run_id, by=EXTERNAL_ACTOR,
                    permission_request_id=body.permission_request_id if body else None,
                    approval_id=body.approval_id if body else None, seen=body.seen() if body else WaitSeen())
        return run_view(services, services.runs.get(run_id))

    # CHT-T04: a read-only, hash-verified preview of the pending file.write call.
    @router.get("/runs/{run_id}/tool-approval/preview")
    def tool_approval_preview(run_id: str, permission_request_id: str = Query("")):
        return services.runs.tool_approval_preview(run_id, permission_request_id=permission_request_id)

    @router.post("/runs/{run_id}/changes")
    def changes(run_id: str, body: ChangesBody):
        if not body.feedback.strip() and not body.comments:
            raise ServiceError(INVALID_REQUEST, "Feedback or comments are required to request changes", status=422,
                               details={"field": "feedback"})
        run = services.runs.get(run_id)
        writer = next((event.get("payload", {}).get("provider") or ""
                       for event in reversed(run.get("events") or [])
                       if event.get("event_type") == "human_step_submitted"), "")
        if writer.startswith("app:") and any(scan_text(value) for value in (
                body.feedback, *(comment.model_dump_json() for comment in body.comments))):
            raise ServiceError(INVALID_REQUEST, "The change looks like it holds a secret", status=422,
                               details={"reason": "secret_in_change"})
        services.runs.request_changes(run_id, body.feedback, comments=body.comments,
                                      by=EXTERNAL_ACTOR, channel="gui", seen=body.seen())
        return run_view(services, services.runs.get(run_id))

    @router.post("/runs/{run_id}/reject")
    def reject(run_id: str, body: RejectBody):
        services.runs.reject(run_id, body.feedback, channel="gui", seen=body.seen())
        return run_view(services, services.runs.get(run_id))

    @router.post("/runs/{run_id}/regenerate")
    def regenerate(run_id: str, body: WaitBody | None = None):
        services.runs.regenerate(run_id, seen=body.seen() if body else WaitSeen())
        return run_view(services, services.runs.get(run_id))

    @router.post("/runs/{run_id}/cancel")
    def cancel(run_id: str, body: CancelBody):
        services.runs.cancel(run_id, force=body.force)
        services.office_app_step.cancel(run_id)
        return run_view(services, services.runs.get(run_id))

    @router.post("/runs/{run_id}/human-submit")
    def human_submit(run_id: str, body: SubmitBody):
        services.runs.human_submit(run_id, HumanStepSubmission(**body.model_dump(exclude={"step_id", "attempt"})),
                                   step_id=body.step_id, attempt=body.attempt)
        return run_view(services, services.runs.get(run_id))

    @router.post("/runs/{run_id}/human-check")
    def human_check(run_id: str, body: CheckBody):
        return services.runs.human_check(run_id, body.raw_response)

    # HIL2-T02: external output. The actor and the channel are fixed here, never read from the page.
    @router.post("/runs/{run_id}/external-output/preview")
    def external_output_preview(run_id: str, body: ExternalPreviewBody):
        """Validate the output and the evidence; the run does not change."""
        return services.runs.external_output_preview(
            run_id, body.output, evidence=[item.model_dump() for item in body.evidence],
            actor=EXTERNAL_ACTOR, channel="gui")

    @router.post("/runs/{run_id}/external-output/confirm")
    def external_output_confirm(run_id: str, body: ExternalConfirmBody):
        """Confirm a preview: the run view, plus the receipt read from the run's artifacts."""
        services.runs.external_output_confirm(run_id, body.preview_id, actor=EXTERNAL_ACTOR, channel="gui")
        run = services.runs.get(run_id)
        view = run_view(services, run)
        view["receipt"] = next((a["data"] for a in reversed(run.get("artifacts", []))
                                if a["kind"] == "external_receipt"
                                and (a["data"] or {}).get("preview_id") == body.preview_id), None)
        return view

    return router
