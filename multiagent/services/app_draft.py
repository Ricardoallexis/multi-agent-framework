# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""Run one approved, read-only drafting task through a built-in app.

This module knows nothing about offices: the caller owns the prompt and reads the answer, and the GUI route brings the
person's click (``Click``), which is required, so nothing here can start an app without it."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Any
from uuid import uuid4

import anyio

from ..executors.contract import APP_OUTDATED_NOTE, OUTSIDE_FOLDER_NOTE
from ..executors.effort_levels import fit_level, valid_model_shape
from .errors import ServiceError
from .limits import LIMIT_REASONS, limit_notice

ACTOR = "user:gui"
# Checks and spends the one-use click for these exact fields; it raises when there is no valid click.
Click = Callable[[dict[str, Any]], AbstractAsyncContextManager[Any]]
TIMEOUT_SECONDS = 180
# What Antigravity says when it does not start because little of its quota is left: some is left, so it is no limit yet.
LOW_QUOTA_NOTES = {"launch_refused: quota_below_launch_floor": "quota_below_launch_floor",
                   "not_started: quota under the pause floor": "quota_below_pause_floor"}
GROUP_SPENT = "quota_group_spent"          # the group of the chosen model has nothing left, and another group of the app has
# SEC-T19: the causes that an adapter names with a fixed note. The service returns the notes, not the kind of the failure.
FAILURE_NOTES = {note: note.removeprefix("failure: ") for note in (APP_OUTDATED_NOTE, OUTSIDE_FOLDER_NOTE)}


def timeout_for(effort: str | None, seconds: int) -> int:
    """Allow the heavier reasoning levels enough time to finish."""
    return seconds * (2 if effort == "xhigh" else 3 if effort in {"max", "ultra"} else 1)


def folder_reason(services: Any, executor_id: str, declaration: Any) -> str | None:
    """Why the folder of the program keeps this app out, or None. It measures nothing, so a page can ask it any time."""
    if isinstance(declaration, Mapping) and declaration.get("workdir"):
        return "app_folder_configured"
    if executor_id == "codex_cli":
        root = Path(services.settings.executor_workdir_root)
        if not any((parent / ".git").exists() for parent in (root, *root.parents)):
            return "app_needs_git"
    return None


class AppDraftServices:
    """Generic drafting runner; the caller owns the prompt and response format."""

    def __init__(self, services: Any) -> None:
        self._services = services

    def preflight(self, executor_id: str, model: str | None) -> tuple[str | None, str | None, dict[str, Any]]:
        """Check every app and folder condition before asking for a click: ``(reason, model, more answer fields)``."""
        selected = model.strip() if isinstance(model, str) else None
        if model is not None and (not selected or not valid_model_shape(selected)):
            return "app_unavailable", selected, {}
        if executor_id == "copilot_cli" and not selected:
            return "app_unavailable", selected, {}
        try:
            descriptor, _adapter, declaration = self._services.executors._executor(executor_id)
            if not self._services.review_requests.enforces_read_only(executor_id):
                return "app_unavailable", selected, {}
            self._services.executors._check_model(executor_id, descriptor, selected, ACTOR)
        except ServiceError as exc:
            limit = self._limit(executor_id, exc)
            return ("limit_reached", selected, {"limit": limit}) if limit else ("app_unavailable", selected, {})
        return folder_reason(self._services, executor_id, declaration), selected, {}

    def fit_effort(self, executor_id: str, model: str | None, effort: str | None) -> str | None:
        """The level a launch carries: the person's or the nearest one of the model (UX-T33). None: the app is not told one."""
        if not effort:
            return None
        try:
            descriptor, _adapter, _declaration = self._services.executors._executor(executor_id)
            view = self._services.executors._effort_view(executor_id, descriptor, model)
        except ServiceError:
            return None
        if view is None:
            return None
        from ..gui.composer_options_api import live_app_models      # here: the GUI package imports this module
        listed = live_app_models(self._services).get(executor_id) or {}      # EXA-T27: what the app said last
        lists = [listed[model]] if model in listed else []
        if listed and not lists:
            # The app's own model, or a name a person typed, is not in that list: then only the levels that every model has. A
            # model that the app refused does not count, as in the menu.
            models = self._services.executors._model_view(executor_id, descriptor)
            refused = models.refused if models else ()
            lists = [levels for name, levels in listed.items() if name not in refused]
        return fit_level([level for level in view.levels if all(level in levels for levels in lists)], effort)

    def _limit(self, executor_id: str, error: ServiceError) -> dict[str, Any] | None:
        """The notice of a refusal that is a usage limit. A pause that ends by itself is one; an open one is not."""
        details = error.details or {}
        reason = str(details.get("reason") or error.code)
        until = details.get("until") if reason == "executor_paused" else details.get("reset_at")
        if reason in LIMIT_REASONS or "quota" in reason or (reason == "executor_paused" and until):
            return limit_notice(self._services, executor_id, retry_at=until)
        return None

    async def run(self, *, click: Click, executor_id: str, model: str | None, fingerprint: str, payload: str,
                  objective: str, title: str, group_prefix: str,
                  timeout_seconds: int = TIMEOUT_SECONDS,
                  on_task_created: Callable[[str], None] | None = None,
                  is_cancelled: Callable[[], bool] | None = None,
                  accept_quota_warning: bool = False, effort: str | None = None,
                  allow_questions: bool = False) -> dict[str, Any]:
        """Spend the click, then store context, create one task, and retire it in all outcomes.

        ``accept_quota_warning``: the person chose to start this once with little quota. It is part of what the click covers."""
        fields = {"executor_id": executor_id, "model": model, "sha256": fingerprint,
                  **({"accept_quota_warning": True} if accept_quota_warning else {}),
                  **({"effort": effort} if effort else {})}
        async with click(fields):
            return await anyio.to_thread.run_sync(lambda: self._one(
                executor_id, model, payload, objective, title, group_prefix, timeout_for(effort, timeout_seconds),
                on_task_created, is_cancelled, accept_quota_warning, effort, allow_questions))

    def _one(self, executor_id: str, model: str | None, payload: str,
             objective: str, title: str, group_prefix: str, timeout_seconds: int,
             on_task_created: Callable[[str], None] | None,
             is_cancelled: Callable[[], bool] | None,
             accept_quota_warning: bool = False, effort: str | None = None,
             allow_questions: bool = False) -> dict[str, Any]:
        services = self._services
        ref = uuid4().hex
        group_id, task_id = group_prefix + ref, ("office-app-" if allow_questions else "app-draft-") + ref
        encoded = payload.encode("utf-8")
        blob = services.envelopes.put_blob(encoded, actor=ACTOR, media_type="text/plain")
        services.tasks.create_group(group_id, title, actor=ACTOR, authorized=True)
        try:
            services.tasks.create_task(group_id, task_id, title, actor=ACTOR, objective=objective,
                                       continuity={"mode": "manual", "previous_chat": {
                                           "mode": "full", "blob_sha256": blob["sha256"], "chars": len(payload)}},
                                       file_scope=[])
            if on_task_created is not None:
                on_task_created(task_id)
            try:
                if is_cancelled is not None and is_cancelled():
                    return {"reason": "run_changed"}
                outcome = services.executors.run_task(task_id, executor_id, model, actor=ACTOR,
                                                      timeout_seconds=timeout_seconds, wait=True,
                                                      accept_quota_warning=accept_quota_warning,
                                                      **({"effort": effort} if effort else {}))
                kind = outcome.get("outcome") if isinstance(outcome, dict) else None
                reason = str((outcome or {}).get("reason") or "") if isinstance(outcome, dict) else ""
                notes = [str(note) for note in outcome.get("notes") or []] if isinstance(outcome, dict) else []
                if is_cancelled is not None and is_cancelled():
                    return {"reason": "run_changed"}
                if kind == "submitted":
                    return {"reason": "", "result": services.envelopes.get_result(task_id),
                            "model": outcome.get("model") or model}
                if kind == "waiting_turn":
                    return {"reason": "waiting_turn"}
                if kind == "timeout":
                    return {"reason": "timeout"}
                low = next((LOW_QUOTA_NOTES[note] for note in notes if note in LOW_QUOTA_NOTES), None)
                if low:
                    return {"reason": "low_quota", "limit": {"code": "low_quota", "reason": low}}
                if f"launch_refused: {GROUP_SPENT}" in notes:
                    return {"reason": "limit_reached", "limit": {**limit_notice(services, executor_id), "reason": GROUP_SPENT}}
                if kind == "quota_exhausted" or reason in LIMIT_REASONS:
                    retry_at = ((outcome or {}).get("hold") or {}).get("reset_at")
                    return {"reason": "limit_reached", "limit": limit_notice(services, executor_id,
                                                                                retry_at=retry_at)}
                if kind == "secret_review_required":
                    return {"reason": "secret_in_text"}
                noted = next((FAILURE_NOTES[note] for note in notes if note in FAILURE_NOTES), None)
                if noted:
                    return {"reason": noted}
                # The app ran to its end but its answer was refused; anything else is an app that could not do the run.
                ended = isinstance(outcome, dict) and outcome.get("run_status") == "completed"
                evidence = str((outcome or {}).get("evidence") or "") if isinstance(outcome, dict) else ""
                diagnostic = " ".join([reason, evidence, *notes]).casefold().replace("_", " ")
                missing_envelope = ("invalid result envelope" in diagnostic or
                                    "no result envelope" in diagnostic or
                                    "result envelope was rejected" in diagnostic or
                                    # Codex says it this way; with error events it is a login or network failure.
                                    "no final message" in diagnostic and "error event" not in diagnostic)
                return {"reason": "invalid_output" if ended or missing_envelope else "app_unavailable"}
            except ServiceError as exc:
                if is_cancelled is not None and is_cancelled():
                    return {"reason": "run_changed"}
                limit = self._limit(executor_id, exc)
                return {"reason": "limit_reached", "limit": limit} if limit else {"reason": "app_unavailable"}
            except Exception:
                return {"reason": "run_changed" if is_cancelled is not None and is_cancelled()
                        else "app_unavailable"}
            finally:
                try:
                    services.tasks.transition(task_id, "cancel", actor=ACTOR,
                                              cause="app draft finished")
                except ServiceError:
                    pass
                try:
                    services.tasks.retire_group(group_id, actor=ACTOR, cause="app draft finished")
                except ServiceError:
                    pass
        except Exception:
            # A task creation failure cannot leave an open task in this group.
            try:
                services.tasks.transition(task_id, "cancel", actor=ACTOR,
                                          cause="app draft setup failed")
            except ServiceError:
                pass
            try:
                services.tasks.retire_group(group_id, actor=ACTOR, cause="app draft setup failed")
            except ServiceError:
                pass
            raise
