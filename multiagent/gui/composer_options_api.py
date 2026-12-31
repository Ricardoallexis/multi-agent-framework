# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Read-only connection and executor choices for the composer and Apps & agents."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from fastapi import APIRouter, Query

from ..executors import effort_levels
from ..services.app_models import ModelList, order_models
from ..services.connections import ConnectionServices
from ..services.quota_groups import models_quota

_PICKER_EXECUTOR_IDS = {"claude_cli", "codex_cli", "copilot_cli", "antigravity_cli"}
_MODEL_REQUIRED_EXECUTOR_IDS = frozenset({"copilot_cli"})
LISTED = "listed"                     # EXA-T27: the app itself says that it has this model, or that the model takes this level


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
    if models or row.get("surface") == "recipe_cli" or (row.get("effort_refused") and not row.get("efforts")):
        return False
    if status_row is None or status_row.get("available") is not True:
        return False
    return connection_row is None or (connection_row.get("enabled") is True and connection_row.get("available") is True)


def _suggested_models(executors, executor_id: Any) -> list[str]:
    """EXA-T26: the short model names the adapter of an app offers when its catalog declares no list; ``[]`` for the others."""
    resolve = getattr(getattr(executors, "registry", None), "resolve", None)
    names = getattr(resolve(executor_id), "suggested_models", ()) if callable(resolve) and executor_id else ()
    return [name for name in names if isinstance(name, str)] if isinstance(names, (tuple, list)) else []


def saved_pause(status_row: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """USO-T20: ``{"until": ...}`` while the app has a saved pause (``until`` is ``None`` when it has no time), else ``None``."""
    row = status_row or {}
    if row.get("pause_reason") or row.get("paused_open_ended") or row.get("paused_until"):
        return {"until": row.get("paused_until")}
    return None


def known_connection_rows(services) -> list[Mapping[str, Any]]:
    """The connections as they were last measured. Nothing is measured here."""
    snapshot = getattr(getattr(services, "connections", None), "snapshot", None)
    return list(snapshot().get("connections", [])) if callable(snapshot) else []


def live_app_models(services) -> dict[str, ModelList]:
    """EXA-T27, MOD-T10: ``{executor: {model: levels}}`` the installed apps gave the last time they were asked, each list with the
    models that left it (``retired``). Nothing is asked here."""
    store = getattr(getattr(services, "usage", None), "app_models", None)
    return store.listed() if store is not None else {}


def _declared(executors, executor_id: Any, field: str) -> frozenset[str]:
    """The closed list the catalog declares for ``field`` of an app (empty when it declares none)."""
    get = getattr(getattr(executors, "registry", None), "get", None)
    values = getattr(getattr(get(executor_id), field, None), "values", None) if callable(get) and executor_id else None
    return frozenset(values or ())


def _with_live_models(executors, item: dict[str, Any], listed: Mapping[str, tuple[str, ...]]) -> None:
    """Show the models and levels the app itself lists, in its order, instead of the ones the catalog remembers.

    * A model the app refused in this version is not offered; a model of the catalog that the app does not list, or one that left
      its list, neither (``model_retired``), also when a person already used it.
    * A name a person typed stays after them, with the state it had.
    * ``model_efforts`` is ``{model: [levels]}``: only levels the catalog lets through, or that were offered already, and the model
      did not refuse."""
    executor_id = item.get("executor_id")
    refused_models, refused = set(item.get("model_refused") or ()), item.get("effort_refused") or {}
    names = [name for name in listed if name not in refused_models]
    if not listed:
        return
    catalog = _declared(executors, executor_id, "model_support")
    accepted = _declared(executors, executor_id, "effort_support") | set(item.get("efforts") or ())
    retired = (catalog | set(getattr(listed, "retired", ()))) - set(listed)
    states = dict(item.get("model_states") or {})
    typed = [name for name in item.get("models") or () if name not in listed and name not in retired]
    efforts = {name: [level for level in listed[name] if level in accepted and level not in refused.get(name, ())]
               for name in names}
    offered = {level for levels in efforts.values() for level in levels}
    level_states = item.get("effort_states") or {}
    item["models"] = [*names, *typed]
    item["model_retired"] = sorted(retired)
    item["model_states"] = {**{name: LISTED for name in names}, **{name: states[name] for name in typed if name in states}}
    item["model_efforts"] = efforts
    item["efforts"] = sorted(offered | set(item.get("efforts") or ()))
    item["effort_states"] = {
        level: LISTED if level in offered and level_states.get(level) != effort_levels.CHECKED
        else level_states.get(level, effort_levels.UNVERIFIED) for level in item["efforts"]}


def composer_executor_options(
    executors,
    *,
    connection_rows: Iterable[Mapping[str, Any]] | None = None,
    status_by_id: Mapping[str, Mapping[str, Any]] | None = None,
    live_models: Mapping[str, Mapping[str, tuple[str, ...]]] | None = None,
    quota_rows: Iterable[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return composer executor choices; an empty model list does not block an app that is on and not paused.

    With ``connection_rows`` the app must also be connected in them; a row nobody measured yet is not a connection.
    Without them the choice says nothing about the connection: the page that asks reads ``/gui/api/connections`` too.
    ``own_model`` says that the app also works with the model set in the app itself, and a new chat starts with that one.
    ``live_models`` are the ones the apps gave (``live_app_models``); an app without an entry shows what the catalog declares.
    ``models`` begins with the one a new chat starts with (``app_models.order_models``); ``model_retired`` are the ones the app no
    longer has.
    ``quota_rows`` (by default ``connection_rows``) only give the quota of each app: ``model_quota`` is what it leaves to each model
    (``quota_groups.models_quota``) and is there when the app tells its models apart; it never changes whether the app is available.
    ``pause`` is there while one is saved.
    """
    if executors is None:
        return {"executors": []}
    raw = executors._composer_options()
    raw_rows = list((raw or {}).get("executors", []))
    statuses = _executor_status_by_id(executors) if status_by_id is None else status_by_id
    connected = None if connection_rows is None else {
        row["id"]: row for row in connection_rows if isinstance(row, Mapping) and row.get("id")}
    measured = connected if quota_rows is None else {
        row["id"]: row for row in quota_rows if isinstance(row, Mapping) and row.get("id")}
    options = []
    for row in raw_rows:
        item = dict(row)
        executor_id = item.get("executor_id")
        item["available"] = _executor_available(
            item,
            status_row=statuses.get(executor_id) if statuses is not None and executor_id else None,
            connection_row=None if connected is None else connected.get(executor_id, {}),
        )
        listed = (live_models or {}).get(executor_id)
        if item["available"] and not item.get("models"):
            suggested = _suggested_models(executors, executor_id)
            item["models"] = [] if listed else suggested      # (the short names stand in for a list that the app does not give)
            item["own_model"] = bool(suggested)
        item["model_retired"] = []
        tried = [name for name, state in (item.get("model_states") or {}).items() if state == effort_levels.CHECKED]
        if listed:
            _with_live_models(executors, item, listed)
        item["models"] = order_models(executor_id, item.get("models") or (), tried)
        if executor_id in _MODEL_REQUIRED_EXECUTOR_IDS and not item["models"]:
            item["available"] = False            # nothing to start with
        quota = models_quota((measured or {}).get(executor_id), item.get("models") or ())
        pause = saved_pause((statuses or {}).get(executor_id))
        item.update({**({"model_quota": quota} if quota else {}), **({"pause": pause} if pause else {})})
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
            executors, connection_rows=rows, status_by_id=statuses, live_models=live_app_models(services)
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
            # EXA-T27: ``{model: [levels]}`` when the app itself says which levels each model has; else ``efforts`` is for all.
            "model_efforts": evidence.get("model_efforts", {}),
            # EXA-T20b: ``{level: checked|unverified|listed}`` and ``{model: [levels the app refused with it]}``.
            "effort_states": evidence.get("effort_states", {}),
            "effort_refused": evidence.get("effort_refused", {}),
            # EXA-T20d: ``{model: checked|unverified|listed}`` and ``[models the app refused in its current version]``.
            "model_states": evidence.get("model_states", {}),
            "model_refused": evidence.get("model_refused", []),
            # MOD-T10: ``[models that the app no longer has]``: they are not in ``models``.
            "model_retired": evidence.get("model_retired", []),
            # USO-T20: ``{model: {state, remaining_percent, resets_at, windows}}`` and ``{until}`` while the app has a saved pause.
            "model_quota": evidence.get("model_quota", {}),
            "pause": evidence.get("pause") or (row.get("pause") if reason == "quota_paused" else None),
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
