# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI settings that live on the server: ``<local_dir>/gui-settings.json`` (SIM-T01).

The simple or advanced mode belongs to the installation, not to a browser, so it is kept here.
The file holds a closed list of keys (``ALLOWED_VALUES``); a key or a value outside it is a 422.
A missing or broken file reads as the defaults and is not rewritten until the first change.
The server enforces only ``require_advanced_mode``; every other route is the same in both modes.
"""
from __future__ import annotations

import functools
import json
import os
import re
import tempfile
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from math import isfinite
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Literal

from ..config import DEFAULT_CONTINUITY_CANDIDATES
from ..contracts import ModelTier
from .errors import INVALID_REQUEST, INVALID_STATE, ServiceError
from .concurrency import DEFAULT_MARGINS, MARGINS, MODES as CONCURRENCY_MODES, _instant, active_mode

if TYPE_CHECKING:
    from . import ApplicationServices

GUI_SETTINGS_FILE = "gui-settings.json"
GUI_SETTINGS_SCHEMA = "maf.gui-settings/1"
MODES = ("simple", "advanced")
DEFAULT_MODE = "simple"
# The closed list: a new setting is one more entry here (ARR3-T07 adds provider_tls_trust, INI-T01 adds models).
ALLOWED_VALUES: dict[str, tuple[str, ...]] = {"mode": MODES, "provider_tls_trust": ("certifi", "system"),
                                            "models": ("mock", "real")}
_DEFAULTS = {"mode": DEFAULT_MODE}
_META_KEYS = ("schema", "updated_at", "updated_by")
_PROVIDER = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_CONTINUITY_APPS = frozenset(("claude_cli", "codex_cli", "copilot_cli"))
# EXA-T05: the person's answer to "Search for apps on this computer". It is a key of its own, not one of ``ALLOWED_VALUES``,
# so the generic ``set_value`` can never write it; only ``set_app_discovery`` does, and only for the GUI person.
DISCOVERY_ANSWERS = ("accepted", "declined")
# EXA-T20a: the person's separate answer to "Read the effort levels in the help". The same shape and the same rule as
# ``app_discovery``: a key of its own, written only by ``set_app_help_read`` and only for the GUI person. The search
# answer never stands for it.
HELP_READ_KEY = "app_help_read"
# ARR3-T09: the «no» to installing the window of its own. Also a key of its own: only ``set_desktop_window_answer``
# writes it, and only the console launcher calls that, so no route of the GUI or the API can set it.
DESKTOP_WINDOW_KEY = "desktop_window"
DESKTOP_WINDOW_ANSWER = "browser"
# ORQ-T73a: what a confirmed review chain does when one of its steps meets the quota warning of agy, the only app with
# ``accept_quota_warning``. ``ask`` (the default) stops the step and asks in the chat; ``accept_on_confirm`` accepts those
# warnings when the person confirms the chain. A key of its own: only ``set_chain_quota_warning`` writes it, for the GUI person.
CHAIN_QUOTA_WARNING_KEY = "chain_quota_warning"
CHAIN_QUOTA_WARNING_MODES = ("ask", "accept_on_confirm")
# ORQ-T73b: how far the person's acceptance of agy's warning under its pause floor (less than 10 %) reaches in a confirmed
# review chain. ``one_step`` (the default) covers that one attempt; ``whole_chain`` also covers the next agy steps of that
# same chain while it runs, never another task. The same rule: a key of its own, written only by
# ``set_chain_quota_accept_scope`` and only for the GUI person.
CHAIN_QUOTA_ACCEPT_SCOPE_KEY = "chain_quota_accept_scope"
CHAIN_QUOTA_ACCEPT_SCOPES = ("one_step", "whole_chain")
# UX-T28: the catalog model the person chose to prepare drafts. The same rule: a key of its own, written only by
# ``set_draft_choice`` and only for the GUI person. Without it ``gui_new_session_model`` decides.
DRAFT_MODEL_KEY = "draft_model"
DRAFT_MODEL_PROVIDERS = ("ollama", "gemini", "openai")
# What the last check of a provider says that makes its models unusable (a limit is not here: it ends by itself).
DRAFT_MODEL_BLOCKS = frozenset(("unreachable", "tls_certificate", "key_invalid", "no_access"))
# UX-T37: the app the person left marked for the drafts of offices and projects. It has a key of its own so the model above stays
# saved and keeps preparing the rest. It is what the screens propose and nothing else: no service reads it to run or to permit an app.
DRAFT_APP_KEY = "draft_app"
DRAFT_APPS = ("claude_cli", "codex_cli", "copilot_cli", "antigravity_cli")


def load_file(local_dir: Path) -> dict[str, Any]:
    """The content of the file, or ``{}`` when it is missing or broken. For callers without the services."""
    try:
        data = json.loads((Path(local_dir) / GUI_SETTINGS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _written(local_dir: Path) -> dict[str, Any]:
    """The valid keys of the file: anything outside the closed list or with a bad value reads as not written."""
    raw = load_file(local_dir)
    kept: dict[str, Any] = {key: raw[key] for key, allowed in ALLOWED_VALUES.items()
                            if isinstance(raw.get(key), str) and raw[key] in allowed}
    for key in ("updated_at", "updated_by"):
        if isinstance(raw.get(key), str):
            kept[key] = raw[key]
    if isinstance(raw.get("concurrency"), dict):
        try:
            kept["concurrency"] = _validate_concurrency(raw["concurrency"])
        except ServiceError:
            pass
    for key, validator in (("budget", _validate_budget), ("continuity", _validate_continuity)):
        if isinstance(raw.get(key), dict):
            try:
                kept[key] = validator(raw[key])
            except ServiceError:
                pass
    if isinstance(raw.get("model_levels"), dict):
        kept["model_levels"] = {model: value for model, value in raw["model_levels"].items()
                                if isinstance(model, str) and isinstance(value, dict)
                                and value.get("level") in ("T1", "T2", "T3", "T4")
                                and all(isinstance(value.get(key), str) for key in ("source", "confirmed_at", "confirmed_by"))}
    if raw.get(DESKTOP_WINDOW_KEY) == DESKTOP_WINDOW_ANSWER:
        kept[DESKTOP_WINDOW_KEY] = DESKTOP_WINDOW_ANSWER
    for question in ("app_discovery", HELP_READ_KEY):
        answer = raw.get(question)
        if (isinstance(answer, dict) and answer.get("answer") in DISCOVERY_ANSWERS
                and all(isinstance(answer.get(key), str) for key in ("at", "by"))):
            kept[question] = {key: answer[key] for key in ("answer", "at", "by")}
    for key, modes in ((CHAIN_QUOTA_WARNING_KEY, CHAIN_QUOTA_WARNING_MODES),
                       (CHAIN_QUOTA_ACCEPT_SCOPE_KEY, CHAIN_QUOTA_ACCEPT_SCOPES)):
        chosen = raw.get(key)
        if (isinstance(chosen, dict) and chosen.get("mode") in modes
                and all(isinstance(chosen.get(field), str) for field in ("at", "by"))):
            kept[key] = {field: chosen[field] for field in ("mode", "at", "by")}
    chosen_model = raw.get(DRAFT_MODEL_KEY)
    if (isinstance(chosen_model, dict) and chosen_model.get("model")
            and all(isinstance(chosen_model.get(field), str) for field in ("model", "at", "by"))):
        kept[DRAFT_MODEL_KEY] = {field: chosen_model[field] for field in ("model", "at", "by")}
    marked_app = raw.get(DRAFT_APP_KEY)
    if (isinstance(marked_app, dict) and marked_app.get("app") in DRAFT_APPS
            and all(isinstance(marked_app.get(field), str) for field in ("at", "by"))):
        kept[DRAFT_APP_KEY] = {field: marked_app[field] for field in ("app", "at", "by")}
    if isinstance(raw.get("acp_consents"), dict):
        kept["acp_consents"] = {scope: {"allow_write": entry["allow_write"],
                                        **({"keep_history": entry["keep_history"]}
                                           if type(entry.get("keep_history")) is bool else {})}
                                for scope, entry in raw["acp_consents"].items()
                                if isinstance(scope, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}/[a-z0-9][a-z0-9-]{0,39}", scope)
                                and isinstance(entry, dict) and type(entry.get("allow_write")) is bool}
    if isinstance(raw.get("acp_history"), dict):    # ACP-T07: the history choice of an area, apart from its consent
        kept["acp_history"] = {scope: value for scope, value in raw["acp_history"].items()
                               if isinstance(scope, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}/[a-z0-9][a-z0-9-]{0,39}", scope)
                               and type(value) is bool}
    return kept


def _invalid(field_name: str, message: str) -> ServiceError:
    return ServiceError(INVALID_REQUEST, message, status=422, details={"field": field_name})


def _positive(value: Any) -> bool:
    return type(value) is int and 1 <= value <= 256


def desktop_window_answer(local_dir: Path) -> str | None:
    """``"browser"`` after the person said no to the window of its own, else ``None``."""
    return _written(Path(local_dir)).get(DESKTOP_WINDOW_KEY)


def set_desktop_window_answer(local_dir: Path) -> None:
    """Remember the «no» (``desktop_window: "browser"``) next to the other settings, which stay as they are."""
    content = {"schema": GUI_SETTINGS_SCHEMA, **_written(Path(local_dir)), DESKTOP_WINDOW_KEY: DESKTOP_WINDOW_ANSWER}
    _write_file(Path(local_dir), content)


def clear_desktop_window_answer(local_dir: Path) -> None:
    """Forget the «no» after the person chose to install the window: the new answer replaces the old one."""
    if desktop_window_answer(local_dir) is None:
        return
    content = {"schema": GUI_SETTINGS_SCHEMA, **_written(Path(local_dir))}
    content.pop(DESKTOP_WINDOW_KEY, None)
    _write_file(Path(local_dir), content)


# -------- UX-T28: the model that prepares drafts --------
_DRAFT_MODEL: ContextVar[tuple[Any, str] | None] = ContextVar("maf_draft_model", default=None)


def _draft_models(services: Any) -> dict[str, Any]:
    """The catalog's models a person may choose to prepare drafts: they answer with a structure, from a known provider."""
    models = getattr(getattr(getattr(services, "system", None), "catalog", None), "models", None) or {}
    return {model_id: spec for model_id, spec in models.items()
            if spec.provider in DRAFT_MODEL_PROVIDERS and spec.structured_output}


def _chosen_draft_model(services: Any) -> str | None:
    local_dir = getattr(services.settings, "local_dir", None)
    return None if local_dir is None else _written(Path(local_dir)).get(DRAFT_MODEL_KEY, {}).get("model")


def draft_model_in_use(services: Any) -> str:
    """The one place that says which model prepares drafts: the person's choice while the catalog has it, otherwise
    ``gui_new_session_model``. Inside a request (:func:`one_draft_model`) it is the model that request started with."""
    held = _DRAFT_MODEL.get()
    if held is not None and held[0] is services:
        return held[1]
    chosen = _chosen_draft_model(services)
    return chosen if chosen in _draft_models(services) else services.settings.gui_new_session_model


def cloud_yes(services: Any, confirm_cloud: bool, cloud_model: str | None) -> bool:
    """The person's yes to send a text to a remote model. It is for the model the question named: with ``cloud_model`` it
    counts only while that one is still in use, so another model chosen meanwhile asks again. Without it the caller named
    no model and ``confirm_cloud`` counts as it always did."""
    return bool(confirm_cloud) and (cloud_model is None or cloud_model == draft_model_in_use(services))


@contextmanager
def _hold_draft_model(services: Any) -> Iterator[None]:
    held = _DRAFT_MODEL.get()
    if held is not None and held[0] is services:
        yield                       # a request inside another one (the plan of "New session") keeps the model of the first
        return
    token = _DRAFT_MODEL.set((services, draft_model_in_use(services)))
    try:
        yield
    finally:
        _DRAFT_MODEL.reset(token)


def one_draft_model(method: Callable[..., Any]) -> Callable[..., Any]:
    """Read the model once for the whole request of a service: its level (local or remote), the question that names it and
    the call all use that one, so a change made meanwhile can never send out a text that was accepted as local."""
    @functools.wraps(method)
    def held(self: Any, *args: Any, **kwargs: Any) -> Any:
        with _hold_draft_model(self._services):
            return method(self, *args, **kwargs)
    return held


def _write_file(folder: Path, content: dict[str, Any]) -> None:
    """Atomic: a temporary file in the same folder, then ``os.replace``. No ``.tmp`` is left behind."""
    folder.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix=GUI_SETTINGS_FILE + ".", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(content, stream, indent=2, sort_keys=True)
            stream.write("\n")
        os.replace(name, folder / GUI_SETTINGS_FILE)
    except BaseException:
        try:
            os.unlink(name)
        except OSError:
            pass
        raise


def _validate_budget(value: Any, known: frozenset[str] | None = None) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != {"providers"} or not isinstance(value["providers"], dict):
        raise _invalid("budget", "Invalid budget settings")
    providers = value["providers"]
    if len(providers) > 32:
        raise _invalid("providers", "Too many providers")
    for name, entry in providers.items():
        if not isinstance(name, str) or not _PROVIDER.fullmatch(name) or not isinstance(entry, dict) or set(entry) != {"amount", "mode"}:
            raise _invalid("providers", "Invalid provider budget")
        if known is not None and name not in known:
            raise _invalid("providers", f"Unknown provider: {name}")
        amount = entry["amount"]
        invalid_amount = amount is not None and (type(amount) not in (int, float) or amount < 0
                                                  or amount > 1_000_000_000
                                                  or (type(amount) is float and not isfinite(amount)))
        if invalid_amount or entry["mode"] not in ("warn", "cut"):
            raise _invalid("providers", "Invalid amount or budget mode")
    # -0.0 is stored as 0.0; ``0`` stays "spend nothing" and ``None`` stays "no budget".
    return {"providers": {name: {"amount": 0.0 if entry["amount"] == 0 and type(entry["amount"]) is float else entry["amount"],
                                 "mode": entry["mode"]} for name, entry in providers.items()}}


def _validate_continuity(value: Any) -> dict[str, Any]:
    base = {"mode", "wait_threshold_hours", "candidates"}
    if not isinstance(value, dict) or not base <= set(value) or set(value) - base - {"automatic", "automatic_since"}:
        raise _invalid("continuity", "Invalid continuity settings")
    if value["mode"] not in ("manual", "semi_auto"):
        raise _invalid("mode", "Unknown continuity mode")
    if type(value["wait_threshold_hours"]) is not int or value["wait_threshold_hours"] not in (1, 3, 5, 24):
        raise _invalid("wait_threshold_hours", "Invalid wait threshold")
    candidates = value["candidates"]
    if not isinstance(candidates, dict) or set(candidates) != _CONTINUITY_APPS or any(
            policy not in ("no_ask", "ask", "never") for policy in candidates.values()):
        raise _invalid("candidates", "Invalid continuity candidates")
    checked = {"mode": value["mode"], "wait_threshold_hours": value["wait_threshold_hours"],
               "candidates": dict(candidates)}
    # USO-T08: the switch «continue by itself». It is stored only while on, with the instant the server turned it on.
    automatic, since = value.get("automatic", False), value.get("automatic_since")
    if type(automatic) is not bool:
        raise _invalid("automatic", "Invalid automatic switch")
    if automatic:
        parsed = _instant(since) if isinstance(since, str) else None
        if parsed is None:
            raise _invalid("automatic_since", "The automatic switch needs the instant it was turned on")
        checked.update({"automatic": True, "automatic_since": parsed.strftime("%Y-%m-%dT%H:%M:%SZ")})
    elif since is not None:
        raise _invalid("automatic_since", "automatic_since belongs to the switch while it is on")
    return checked


def _validate_concurrency(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) - {"mode", "margin", "margins", "manual", "per_app", "per_model", "allow_t4", "duration", "expires_at", "selection"}:
        raise _invalid("concurrency", "Invalid concurrency settings")
    mode = value.get("mode", "normal")
    if mode not in CONCURRENCY_MODES:
        raise _invalid("mode", "Unknown concurrency mode")
    margins = value.get("margins", DEFAULT_MARGINS)
    if not isinstance(margins, dict) or set(margins) != set(CONCURRENCY_MODES) or any(type(margins[key]) is not int or margins[key] not in MARGINS for key in CONCURRENCY_MODES):
        raise _invalid("margins", "Invalid margins")
    margin = value.get("margin", margins[mode])
    if type(margin) is not int or margin not in MARGINS:
        raise _invalid("margin", "Invalid margin")
    manual = value.get("manual", 256)
    if not _positive(manual):
        raise _invalid("manual", "Manual limit must be from 1 to 256")
    for key in ("per_app", "per_model"):
        limits = value.get(key, {})
        if not isinstance(limits, dict) or any(not isinstance(name, str) or not name or not _positive(limit)
                                               for name, limit in limits.items()):
            raise _invalid(key, "Invalid per-target limit")
    if type(value.get("allow_t4", False)) is not bool:
        raise _invalid("allow_t4", "allow_t4 must be boolean")
    if value.get("selection", "auto") not in ("auto", "manual"):
        raise _invalid("selection", "Invalid selection")
    duration = value.get("duration")
    if duration not in (None, "next_five_hour", "two_hours", "tasks"):
        raise _invalid("duration", "Invalid duration")
    if value.get("expires_at") is not None and _instant(value["expires_at"]) is None:
        raise _invalid("expires_at", "Invalid expiration")
    return {"mode": mode, "margin": margin, "margins": dict(margins), "manual": manual,
            "per_app": dict(value.get("per_app", {})), "per_model": dict(value.get("per_model", {})),
            "allow_t4": value.get("allow_t4", False), "duration": duration,
            "expires_at": value.get("expires_at"), "selection": value.get("selection", "auto")}


class GuiSettingsServices:
    """``services.gui_settings``: read and change the server-side GUI settings."""

    def __init__(self, services: ApplicationServices):
        self.services = services
        self._lock = threading.Lock()

    @property
    def _dir(self) -> Path:
        return Path(self.services.settings.local_dir)

    def read(self) -> dict[str, Any]:
        written = _written(self._dir)
        result: dict[str, Any] = {"schema": GUI_SETTINGS_SCHEMA, "mode": written.get("mode", DEFAULT_MODE)}
        result.update({key: value for key, value in written.items() if key not in result and key not in _META_KEYS})
        for key in ("updated_at", "updated_by"):
            if key in written:
                result[key] = written[key]
        return result

    def app_discovery(self) -> dict[str, Any] | None:
        """``{answer, at, by}`` of the search consent, or ``None`` while the person has not answered."""
        return self.read().get("app_discovery")

    def set_app_discovery(self, answer: str, *, actor: str = "user:gui", channel: str = "gui") -> dict[str, Any]:
        """Write the search consent (``accepted`` or ``declined``) with its own hour and actor. Only the GUI person."""
        return self._set_answer("app_discovery", "the app search question", answer, actor, channel)

    def app_help_read(self) -> dict[str, Any] | None:
        """EXA-T20a: ``{answer, at, by}`` of the yes to read the apps' ``--help``, or ``None`` while it is unanswered."""
        return self.read().get(HELP_READ_KEY)

    def set_app_help_read(self, answer: str, *, actor: str = "user:gui", channel: str = "gui") -> dict[str, Any]:
        """EXA-T20a: write the answer to reading the apps' ``--help`` (``accepted`` or ``declined``). Only the GUI person."""
        return self._set_answer(HELP_READ_KEY, "the help reading question", answer, actor, channel)

    def chain_quota_warning(self) -> dict[str, Any]:
        """ORQ-T73a: ``{mode, source}`` (``source`` ``default`` or ``gui``, then with ``at`` and ``by``). Never writes."""
        chosen = self.read().get(CHAIN_QUOTA_WARNING_KEY)
        if chosen is None:
            return {"mode": CHAIN_QUOTA_WARNING_MODES[0], "source": "default"}
        return {"mode": chosen["mode"], "source": "gui", "at": chosen["at"], "by": chosen["by"]}

    def set_chain_quota_warning(self, mode: str, *, actor: str = "user:gui", channel: str = "gui") -> dict[str, Any]:
        """ORQ-T73a: ``ask`` or ``accept_on_confirm``, with its own hour and actor. Only the GUI person."""
        if actor != "user:gui" or channel != "gui":
            raise _invalid("actor", "Only a GUI user may change what a review chain does with a quota warning")
        if not isinstance(mode, str) or mode not in CHAIN_QUOTA_WARNING_MODES:
            raise _invalid("mode", f"mode must be one of: {', '.join(CHAIN_QUOTA_WARNING_MODES)}")
        with self._lock:
            content = {"schema": GUI_SETTINGS_SCHEMA, **_written(self._dir)}
            content[CHAIN_QUOTA_WARNING_KEY] = {"mode": mode, "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                                "by": f"{actor}@{channel}"}
            self._write(content)
        return self.chain_quota_warning()

    def chain_quota_accept_scope(self) -> dict[str, Any]:
        """ORQ-T73b: ``{mode, source}`` (``source`` ``default`` or ``gui``, then with ``at`` and ``by``). Never writes."""
        chosen = self.read().get(CHAIN_QUOTA_ACCEPT_SCOPE_KEY)
        if chosen is None:
            return {"mode": CHAIN_QUOTA_ACCEPT_SCOPES[0], "source": "default"}
        return {"mode": chosen["mode"], "source": "gui", "at": chosen["at"], "by": chosen["by"]}

    def set_chain_quota_accept_scope(self, mode: str, *, actor: str = "user:gui",
                                     channel: str = "gui") -> dict[str, Any]:
        """ORQ-T73b: ``one_step`` or ``whole_chain``, with its own hour and actor. Only the GUI person."""
        if actor != "user:gui" or channel != "gui":
            raise _invalid("actor", "Only a GUI user may change how far an accepted quota warning reaches in a review chain")
        if not isinstance(mode, str) or mode not in CHAIN_QUOTA_ACCEPT_SCOPES:
            raise _invalid("mode", f"mode must be one of: {', '.join(CHAIN_QUOTA_ACCEPT_SCOPES)}")
        with self._lock:
            content = {"schema": GUI_SETTINGS_SCHEMA, **_written(self._dir)}
            content[CHAIN_QUOTA_ACCEPT_SCOPE_KEY] = {"mode": mode,
                                                     "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                                     "by": f"{actor}@{channel}"}
            self._write(content)
        return self.chain_quota_accept_scope()

    def _draft_model_rows(self) -> list[dict[str, Any]]:
        settings = self.services.settings
        try:        # what is known already: this measures nothing, and the result of an earlier run says nothing about now
            known = {item["id"]: item.get("reason") for item in self.services.connections.snapshot()["connections"]
                     if item.get("measured") and not item.get("saved")}
        except Exception:  # noqa: BLE001 - without the connections the list is still useful
            known = {}
        rows = []
        for model_id, spec in _draft_models(self.services).items():
            reason = None
            if spec.provider != "ollama" and not getattr(settings, f"{spec.provider}_api_key", None):
                reason = "key_missing"
            elif spec.provider == "openai" and not settings.openai_enabled:
                reason = "disabled"
            elif not spec.model or spec.model == "configure-me":
                reason = "model_not_set"
            elif known.get(spec.provider) in DRAFT_MODEL_BLOCKS:
                reason = known[spec.provider]
            local = str(spec.tier).casefold() == ModelTier.LOCAL.value
            rows.append({"id": model_id, "name": spec.model, "provider": spec.provider,
                         "tier": ModelTier.LOCAL.value if local else ModelTier.CLOUD.value,
                         "may_cost": not local, "available": reason is None, "reason": reason})
        return rows

    def draft_model_view(self) -> dict[str, Any]:
        """UX-T28: ``{model, source, configured, ignored, models, app}``. ``source`` is ``gui`` or ``config``; ``ignored`` is a
        saved model the catalog no longer has; ``app`` is the app left marked (UX-T37) or ``None``, and whether it can be used now
        is what the connections say. Never writes, and never asks a provider."""
        chosen = _chosen_draft_model(self.services)
        kept = chosen in _draft_models(self.services)
        configured = self.services.settings.gui_new_session_model
        return {"model": chosen if kept else configured, "source": "gui" if kept else "config", "configured": configured,
                "ignored": chosen if chosen and not kept else None, "models": self._draft_model_rows(),
                "app": _written(self._dir).get(DRAFT_APP_KEY, {}).get("app")}

    def set_draft_model(self, model: str | None, *, actor: str = "user:gui", channel: str = "gui") -> dict[str, Any]:
        """UX-T28: choose the model that prepares drafts; ``None`` goes back to the configured one."""
        return self.set_draft_choice({"model": model}, actor=actor, channel=channel)

    def set_draft_choice(self, choice: dict[str, str | None], *, actor: str = "user:gui", channel: str = "gui") -> dict[str, Any]:
        """Who prepares the drafts: ``model`` (UX-T28), ``app`` (UX-T37) or both, in one write. A part that is not given stays as
        it was, and ``None`` clears it. Only the GUI person. It is never a yes to send a text: a remote model still asks in each
        chat, and an app still needs its own click each time."""
        if actor != "user:gui" or channel != "gui":
            raise _invalid("actor", "Only a GUI user may choose who prepares the drafts")
        model, app = choice.get("model"), choice.get("app")
        if app is not None and app not in DRAFT_APPS:
            raise _invalid("app", "Unknown app")
        if model is not None:
            row = next((item for item in self._draft_model_rows() if item["id"] == model), None)
            if not isinstance(model, str) or row is None:
                raise _invalid("model", "Unknown model")
            if row["reason"] is not None:
                raise ServiceError(INVALID_STATE, "This model cannot be used now", status=409,
                                   details={"reason": row["reason"], "model": model})
        with self._lock:
            content = {"schema": GUI_SETTINGS_SCHEMA, **_written(self._dir)}
            for key, part in ((DRAFT_MODEL_KEY, "model"), (DRAFT_APP_KEY, "app")):
                if part not in choice:
                    continue
                content.pop(key, None)
                if choice[part] is not None:
                    content[key] = {part: choice[part], "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                    "by": f"{actor}@{channel}"}
            self._write(content)
        return self.draft_model_view()

    def _set_answer(self, key: str, question: str, answer: str, actor: str, channel: str) -> dict[str, Any]:
        if actor != "user:gui" or channel != "gui":
            raise _invalid("actor", f"Only a GUI user may answer {question}")
        if not isinstance(answer, str) or answer not in DISCOVERY_ANSWERS:
            raise _invalid("answer", f"answer must be one of: {', '.join(DISCOVERY_ANSWERS)}")
        with self._lock:
            content = {"schema": GUI_SETTINGS_SCHEMA, **_written(self._dir)}
            content[key] = {"answer": answer, "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                            "by": f"{actor}@{channel}"}
            self._write(content)
        return dict(content[key])

    def acp_consent(self, scope: str) -> dict[str, Any] | None:
        """Return only an explicitly configured office/area policy."""
        return self.read().get("acp_consents", {}).get(scope)

    def set_acp_consent(self, scope: str, *, allow_write: bool,
                        keep_history: bool | None = None, actor: str = "user:gui") -> dict[str, Any]:
        if (actor != "user:gui" or not isinstance(scope, str) or not re.fullmatch(
                r"[a-z0-9][a-z0-9-]{0,39}/[a-z0-9][a-z0-9-]{0,39}", scope) or type(allow_write) is not bool
                or (keep_history is not None and type(keep_history) is not bool)):
            raise _invalid("acp_consent", "Invalid ACP consent")
        with self._lock:
            content = {"schema": GUI_SETTINGS_SCHEMA, **_written(self._dir)}
            previous = content.setdefault("acp_consents", {}).get(scope, {})
            entry = {"allow_write": allow_write}
            if keep_history is not None:
                entry["keep_history"] = keep_history
            elif "keep_history" in previous:
                entry["keep_history"] = previous["keep_history"]
            content["acp_consents"][scope] = entry
            if keep_history is not None and isinstance(content.get("acp_history"), dict):
                content["acp_history"].pop(scope, None)     # the consent states the choice now; an older separate one must not outvote it
                if not content["acp_history"]:
                    content.pop("acp_history")
            content["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            content["updated_by"] = "user:gui@gui"
            self._write(content)
        return {"scope": scope, **entry}

    def acp_history_preference(self, scope: str) -> bool | None:
        """The area's history choice saved apart from its consent, or ``None``. It is never a consent and opens no permission."""
        value = self.read().get("acp_history", {}).get(scope)
        return value if type(value) is bool else None

    def set_acp_history_preference(self, scope: str, keep_history: bool, *, actor: str = "user:gui") -> dict[str, Any]:
        """Save only the history choice of an area. It never creates or changes an entry of ``acp_consents``."""
        if (actor != "user:gui" or not isinstance(scope, str) or not re.fullmatch(
                r"[a-z0-9][a-z0-9-]{0,39}/[a-z0-9][a-z0-9-]{0,39}", scope) or type(keep_history) is not bool):
            raise _invalid("acp_history", "Invalid ACP history choice")
        with self._lock:
            content = {"schema": GUI_SETTINGS_SCHEMA, **_written(self._dir)}
            content.setdefault("acp_history", {})[scope] = keep_history
            content["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            content["updated_by"] = "user:gui@gui"
            self._write(content)
        return {"scope": scope, "keep_history": keep_history}

    def concurrency(self, *, now: datetime | None = None) -> dict[str, Any]:
        now = now or datetime.now(timezone.utc)
        saved = self.read().get("concurrency", {})
        config = _validate_concurrency(saved)
        mode = active_mode(config, now=now)
        return {**config, "mode": mode, "margin": config["margins"][mode],
                "reason": "temporary_mode_expired" if mode != config["mode"] else "saved_setting"}

    def resolve(self, kind: Literal["budget", "continuity"]) -> dict[str, Any]:
        """The saved GUI value wins; otherwise the environment-backed settings remain in force."""
        saved = _written(self._dir).get(kind)
        settings = self.services.settings
        if kind == "budget":
            if saved is not None:
                budgets = [SimpleNamespace(id=f"gui.{provider}", scope="month", project=None, currency="USD",
                                           amount=entry["amount"], mode=entry["mode"], alerts=None, provider=provider)
                           for provider, entry in saved["providers"].items() if entry["amount"] is not None]
                return {"source": "gui", "providers": saved["providers"], "budgets": budgets,
                        "mode": settings.usage_budget_mode, "alerts": settings.usage_budget_alerts}
            return {"source": "environment" if "usage_budgets" in settings.model_fields_set else "default",
                    "providers": {}, "budgets": list(settings.usage_budgets),
                    "mode": settings.usage_budget_mode, "alerts": settings.usage_budget_alerts}
        if saved is not None:
            automatic = saved.get("automatic") is True
            return {"source": "gui", **saved, "max_handoffs": settings.continuity_max_handoffs,
                    "candidates": {**DEFAULT_CONTINUITY_CANDIDATES, **saved["candidates"]},
                    # USO-T08: with the switch on the mode in force is ``auto``; ``saved_mode`` comes back when it is off
                    "mode": "auto" if automatic else saved["mode"], "saved_mode": saved["mode"],
                    "automatic": automatic, "automatic_since": saved.get("automatic_since") if automatic else None}
        return {"source": "environment" if any(key in settings.model_fields_set for key in
                ("continuity_mode", "continuity_wait_threshold_hours", "continuity_max_handoffs",
                 "continuity_candidates")) else "default",
                "mode": settings.continuity_mode, "wait_threshold_hours": settings.continuity_wait_threshold_hours,
                "candidates": dict(settings.continuity_candidates), "max_handoffs": settings.continuity_max_handoffs,
                "saved_mode": settings.continuity_mode, "automatic": False, "automatic_since": None}

    def known_providers(self) -> frozenset[str] | None:
        """The providers of the catalog's models: the names ``BudgetGuard`` compares. ``None`` without a catalog."""
        models = getattr(getattr(self.services.system, "catalog", None), "models", None)
        if not models:
            return None
        return frozenset(spec.provider for spec in models.values() if getattr(spec, "provider", None))

    def set_usage(self, kind: Literal["budget", "continuity"], value: dict[str, Any], *,
                  actor: str = "user:gui") -> dict[str, Any]:
        if actor != "user:gui":
            raise _invalid("actor", "Only a GUI user may change usage settings")
        validator = _validate_budget if kind == "budget" else _validate_continuity
        checked = validator(value, self.known_providers()) if kind == "budget" else validator(value)
        with self._lock:
            content = {"schema": GUI_SETTINGS_SCHEMA, **_written(self._dir)}
            content[kind] = checked
            content["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            content["updated_by"] = "user:gui@gui"
            self._write(content)
        return self.resolve(kind)

    def set_concurrency(self, value: dict[str, Any], *, actor: str = "user:gui") -> dict[str, Any]:
        with self._lock:
            content = {"schema": GUI_SETTINGS_SCHEMA, **_written(self._dir)}
            previous = _validate_concurrency(content.get("concurrency", {}))
            now = datetime.now(timezone.utc)
            if active_mode(previous, now=now) != previous["mode"]:
                # A temporary mode that already ran out is Normal again before any change (partial or not) is merged.
                previous = {**previous, "mode": "normal", "margin": previous["margins"]["normal"],
                            "duration": None, "expires_at": None}
            if value.get("mode", "normal") not in CONCURRENCY_MODES:
                raise _invalid("mode", "Unknown concurrency mode")
            merged = {**previous, **value}
            if "margin" in value:
                merged["margins"] = {**previous["margins"], merged["mode"]: value["margin"]}
            elif "mode" in value:
                merged["margin"] = merged["margins"][merged["mode"]]
            if merged["mode"] in {"performance", "maximum"} and ("mode" in value or "duration" in value):
                from datetime import timedelta
                duration = merged.get("duration") or "next_five_hour"
                merged["duration"] = duration
                if duration == "two_hours":
                    merged["expires_at"] = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat(timespec="seconds")
                elif duration == "next_five_hour":
                    windows = [window for app in self.services.usage.plans().get("apps", [])
                               for window in app.get("windows", []) if window.get("window") == "five_hour"]
                    resets = [_instant(window.get("resets_at")) for window in windows]
                    future = [reset for reset in resets if reset is not None and reset > datetime.now(timezone.utc)]
                    merged["expires_at"] = min(future).isoformat(timespec="seconds") if future else (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat(timespec="seconds")
                else:
                    merged["expires_at"] = None
            elif merged["mode"] in {"eco", "normal"}:
                merged["duration"] = None
                merged["expires_at"] = None
            config = _validate_concurrency(merged)
            content["concurrency"] = config
            content["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            content["updated_by"] = f"{actor}@gui"
            self._write(content)
        return self.concurrency()

    def confirm_model_level(self, model_id: str, level: str, source: str, *, actor: str = "user:gui") -> dict[str, Any]:
        if not isinstance(model_id, str) or not model_id or len(model_id) > 200 or not isinstance(source, str) or not source.strip() or len(source) > 500 or level not in ("T1", "T2", "T3", "T4"):
            raise _invalid("model_level", "Invalid model classification")
        catalog = getattr(self.services.system, "catalog", None)
        if catalog is not None:
            try:
                catalog.model(model_id)
            except KeyError:
                raise _invalid("model_id", "Unknown model") from None
        record = {"level": level, "source": source, "confirmed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "confirmed_by": actor}
        with self._lock:
            content = {"schema": GUI_SETTINGS_SCHEMA, **_written(self._dir)}
            content.setdefault("model_levels", {})[model_id] = record
            self._write(content)
        tasks = getattr(self.services, "tasks", None)
        if tasks is not None:
            store = tasks.store
            with store.transaction() as conn:
                store.append_event(conn, "model.level_confirmed", actor=actor, ref=model_id,
                                   payload={"model_id": model_id, **record})
        return {"model_id": model_id, **record}

    def complete_temporary_tasks(self) -> dict[str, Any]:
        """Let the task runner end a temporary mode selected for this batch."""
        current = self.concurrency()
        if current["mode"] in {"performance", "maximum"} and current["duration"] == "tasks":
            return self.set_concurrency({"mode": "normal"})
        return current

    def mode(self) -> Literal["simple", "advanced"]:
        return self.read()["mode"]

    def value(self, key: str, default: str | None = None) -> str | None:
        return self.read().get(key, default) if key in ALLOWED_VALUES else default

    def set_mode(self, mode: str, *, actor: str = "user:gui", channel: str = "gui") -> dict[str, Any]:
        return self.set_value("mode", mode, actor=actor, channel=channel)

    def set_value(self, key: str, value: str, *, actor: str = "user:gui", channel: str = "gui") -> dict[str, Any]:
        if key not in ALLOWED_VALUES:
            raise _invalid("key", f"Unknown setting: {key}")
        if not isinstance(value, str) or value not in ALLOWED_VALUES[key]:
            raise _invalid(key, f"{key} must be one of: {', '.join(ALLOWED_VALUES[key])}")
        with self._lock:
            content = {"schema": GUI_SETTINGS_SCHEMA, **_written(self._dir)}
            content[key] = value
            content["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            content["updated_by"] = f"{actor}@{channel}"
            self._write(content)
        return self.read()

    def require_advanced_mode(self, action: str) -> None:
        """409 ``invalid_state`` with ``details.reason == "advanced_mode_required"`` while the mode is simple (L3)."""
        if self.mode() != "advanced":
            raise ServiceError(INVALID_STATE, "This action needs the advanced mode", status=409,
                               details={"reason": "advanced_mode_required", "action": action})

    def _write(self, content: dict[str, Any]) -> None:
        """Atomic: a temporary file in the same folder, then ``os.replace``. No ``.tmp`` is left behind."""
        folder = self._dir
        folder.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(prefix=GUI_SETTINGS_FILE + ".", suffix=".tmp", dir=folder)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(content, stream, indent=2, sort_keys=True)
                stream.write("\n")
            os.replace(name, folder / GUI_SETTINGS_FILE)
        except BaseException:
            try:
                os.unlink(name)
            except OSError:
                pass
            raise
