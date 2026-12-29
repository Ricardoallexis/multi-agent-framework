# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Read-only connection and executor choices for the composer and Apps & agents."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from fastapi import APIRouter, Query

from ..services.connections import ConnectionServices

_PICKER_EXECUTOR_IDS = {"claude_cli", "codex_cli", "copilot_cli", "antigravity_cli"}
_MODEL_REQUIRED_EXECUTOR_IDS = frozenset({"copilot_cli"})


def _executor_status_by_id(executors) -> dict[str, Mapping[str, Any]] | None:
    status_fn = getattr(executors, "status", None)
    if not callable(status_fn):
        return None
    rows = status_fn().get("executors", [])
    return {row["executor_id"]: row for row in rows if isinstance(row, Mapping) and row.get("executor_id")}


def _executor_available(
    row: Mapping[str, Any],
    *,
    status_row: Mapping[str, Any] | None = None,
    connection_row: Mapping[str, Any] | None = None,
) -> bool:
    executor_id = row.get("executor_id")
    models = row.get("models") or ()
    if executor_id in _MODEL_REQUIRED_EXECUTOR_IDS and not models:
        return False
    if row.get("available") is True:
        return True
    if models or row.get("surface") == "recipe_cli" or row.get("effort_refused"):
        return False
    if status_row is None or status_row.get("available") is not True:
        return False
    return connection_row is None or (connection_row.get("enabled") is True and connection_row.get("available") is True)


def _suggested_models(executors, executor_id: Any) -> list[str]:
    """EXA-T26: the short model names the adapter of an app offers when its catalog declares no list; ``[]`` for the others."""
    resolve = getattr(getattr(executors, "registry", None), "resolve", None)
    names = getattr(resolve(executor_id), "suggested_models", ()) if callable(resolve) and executor_id else ()
    return [name for name in names if isinstance(name, str)] if isinstance(names, (tuple, list)) else []


def composer_executor_options(
    executors,
    *,
    connection_rows: Iterable[Mapping[str, Any]] | None = None,
    status_by_id: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return composer executor choices; an empty model list does not block an app that is on and not paused.

    With ``connection_rows`` the app must also be connected in them; a row nobody measured yet is not a connection.
    Without them the choice says nothing about the connection: the page that asks reads ``/gui/api/connections`` too.
    ``own_model`` says that the app also works with the model set in the app itself, and a new chat starts with that one.
    """
    if executors is None:
        return {"executors": []}
    raw = executors._composer_options()
    raw_rows = list((raw or {}).get("executors", []))
    statuses = _executor_status_by_id(executors) if status_by_id is None else status_by_id
    connected = None if connection_rows is None else {
        row["id"]: row for row in connection_rows if isinstance(row, Mapping) and row.get("id")}
    options = []
    for row in raw_rows:
        item = dict(row)
        executor_id = item.get("executor_id")
        item["available"] = _executor_available(
            item,
            status_row=statuses.get(executor_id) if statuses is not None and executor_id else None,
            connection_row=None if connected is None else connected.get(executor_id, {}),
        )
        if item["available"] and not item.get("models"):
            item["models"] = _suggested_models(executors, executor_id)
            item["own_model"] = bool(item["models"])
        options.append(item)
    return {"executors": options}


def _app_unavailable_reason(
    row: Mapping[str, Any],
    status_row: Mapping[str, Any] | None,
) -> tuple[str, str | None, Any]:
    """Return ``(reason, missing_step, paused_until)`` matching Apps when an app option is unavailable."""
    reason = row.get("reason")
    missing_step = row.get("missing_step")
    paused_until = row.get("paused_until")
    if reason:
        return reason, missing_step, paused_until
    if status_row is not None:
        if status_row.get("enabled") is False:
            return "disabled", missing_step or "enable", paused_until
        if status_row.get("pause_reason") or status_row.get("paused_open_ended") or status_row.get("paused_until"):
            return "quota_paused", missing_step, paused_until or status_row.get("paused_until")
    return "executor_unavailable", missing_step, paused_until


def composer_options(services, *, local_only: bool = False, connections=None) -> dict:
    """Join existing snapshots without probing a provider or launching an app."""
    connection_service = connections or getattr(services, "connections", None) or ConnectionServices(services)
    # GUI5-T35: a complete and recent snapshot is enough; only a missing or old row makes it measure again.
    fresh = getattr(connection_service, "fresh_snapshot", None)
    snapshot = fresh() if callable(fresh) else None
    known = snapshot if snapshot is not None else connection_service.list()
    rows = known.get("connections", [])
    executors = getattr(services, "executors", None)
    statuses = _executor_status_by_id(executors) if executors is not None else None
    by_id = {
        row["executor_id"]: row
        for row in composer_executor_options(
            executors, connection_rows=rows, status_by_id=statuses
        )["executors"]
    }
    options = []
    for row in rows:
        identifier = row.get("id")
        if not identifier:
            continue
        is_app = row.get("kind") == "executor"
        if is_app and identifier not in _PICKER_EXECUTOR_IDS:
            continue
        kind = "app" if is_app else "local" if identifier == "ollama" else "cloud"
        evidence = by_id.get(identifier, {})
        blocked = local_only and kind == "cloud"
        selectable = row.get("enabled") is True and row.get("available") is True and not blocked
        if kind == "app" and (not evidence or evidence.get("available") is not True):
            selectable = False
        if blocked:
            reason, missing_step, paused_until = "local_only", row.get("missing_step"), row.get("paused_until")
        elif kind == "app" and not selectable:
            reason, missing_step, paused_until = _app_unavailable_reason(
                row, statuses.get(identifier) if statuses is not None else None
            )
        else:
            reason, missing_step, paused_until = row.get("reason"), row.get("missing_step"), row.get("paused_until")
        option = {
            "id": identifier, "kind": kind, "status": "available" if selectable else "blocked",
            "selectable": selectable, "enabled": row.get("enabled"), "available": row.get("available"),
            "checked_at": row.get("checked_at"), "verification": row.get("verification"),
            "limit": row.get("limit"), "resets_at": row.get("resets_at"), "paused_until": paused_until,
            "reason": reason,
            "missing_step": missing_step, "quota": row.get("quota"),
            "warning": row.get("warning"), "models": evidence.get("models", []),
            "efforts": evidence.get("efforts", []),
            # EXA-T20b: ``{level: checked|unverified}`` and ``{model: [levels the app refused with it]}``.
            "effort_states": evidence.get("effort_states", {}),
            "effort_refused": evidence.get("effort_refused", {}),
            # EXA-T20d: ``{model: checked|unverified}`` and ``[models the app refused in its current version]``.
            "model_states": evidence.get("model_states", {}),
            "model_refused": evidence.get("model_refused", []),
        }
        context_window = evidence.get("context_window", row.get("context_window"))
        if context_window is not None:
            option["context_window"] = context_window
        options.append(option)
    return {"options": options, "quota_renewing": bool(known.get("quota_renewing"))}      # USO-T18: ask again in a moment


def add_composer_options_routes(api: APIRouter, services) -> None:
    connections = getattr(services, "connections", None) or ConnectionServices(services)

    @api.get("/composer/options")
    def list_composer_options(local_only: bool = Query(False)):
        return composer_options(services, local_only=local_only, connections=connections)
