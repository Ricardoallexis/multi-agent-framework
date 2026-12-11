# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""Human controlled CLI recipes. Help is process-local and never persisted."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from pydantic import ValidationError

from ..contracts import CliRecipeProposal, ModelTier
from ..executors import defaults, effort_levels, generic_cli, process, recipe
from ..document_trust import FIXED_CLAUSE, Provenance, wrap_untrusted
from .errors import INVALID_REQUEST, INVALID_STATE, NOT_FOUND, ServiceError

FILE = "cli-recetas.json"
SCHEMA = "maf.cli-recipes/1"
MAX_RECIPES = 16
HELP_LIFETIME = 1800
HELP_ARGS = frozenset(("--help", "-h", "help"))
SUBCOMMAND = re.compile(r"[a-z][a-z0-9-]{0,31}\Z")
FLAG = re.compile(r"(?<![A-Za-z0-9-])-{1,2}[A-Za-z0-9][A-Za-z0-9-]{0,47}(?![A-Za-z0-9-])")
EDIT_KEYS = frozenset(("name", "argv", "prompt", "permission_args", "success", "output", "usage", "models", "efforts"))
STORED_KEYS = frozenset(("schema", "id", "name", "program", "argv", "prompt", "permission_args",
                         "success", "output", "usage", "models", "efforts", "help_sha256"))
USER = "user:gui"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _error(reason: str, message: str, *, status: int = 409) -> ServiceError:
    return ServiceError(INVALID_STATE if status == 409 else INVALID_REQUEST, message, status=status,
                        details={"reason": reason})


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.casefold()).strip("_")[:31].strip("_")


def _digest_raw(raw: Mapping[str, Any]) -> str:
    body = {key: value for key, value in raw.items() if key in STORED_KEYS}
    serialized = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


class CliRecipeServices:
    """The only write entry point for CLI recipes; GUI routes supply the actor."""

    def __init__(self, services):
        self._services = services
        self._lock = threading.RLock()
        self._help: dict[str, tuple[float, str, str, str]] = {}
        self._main_help: dict[str, tuple[float, str, str]] = {}
        self._help_request: dict[str, tuple[str, str | None]] = {}

    @staticmethod
    def _person(actor: str) -> None:
        if actor != USER:
            raise _error("person_required", "A person must use the GUI")

    @property
    def _dir(self) -> Path:
        return Path(self._services.settings.local_dir)

    @property
    def _file(self) -> Path:
        return self._dir / FILE

    def _entries(self) -> dict[str, dict[str, Any]]:
        try:
            raw = json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        entries = raw.get("recipes") if isinstance(raw, dict) else None
        if not isinstance(raw, dict) or raw.get("schema") != SCHEMA:
            return {}
        return {key: dict(value) for key, value in entries.items()
                if isinstance(key, str) and isinstance(value, dict)} if isinstance(entries, dict) else {}

    def _write(self, entries: Mapping[str, Mapping[str, Any]]) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        body = {"schema": SCHEMA, "recipes": dict(entries)}
        fd, path = tempfile.mkstemp(prefix=FILE + ".", suffix=".tmp", dir=self._dir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(body, stream, indent=2, sort_keys=True, ensure_ascii=False)
                stream.write("\n")
            os.replace(path, self._file)
        except BaseException:
            try:
                os.unlink(path)
            except OSError:
                pass
            raise

    def _event(self, event: str, identifier: str) -> None:
        store = self._services.tasks.store
        with store.transaction() as conn:
            store.append_event(conn, event, actor=USER, ref=identifier,
                               payload={"recipe_id": identifier, "channel": "gui"})

    @staticmethod
    def _offline_reason(raw: Mapping[str, Any]) -> str | None:
        """Recheck all gates that do not need the original help."""
        if not raw.get("program") or not raw.get("argv"):
            return "recipe_incomplete"
        if set(raw) - STORED_KEYS - {"recipe_sha256", "created_at", "created_by", "updated_at", "updated_by",
                                      "help_args", "help_subcommand"}:
            return "recipe_shape_invalid"
        if raw.get("prompt") not in recipe.PROMPT_MODES:
            return "recipe_shape_invalid"
        try:
            recipe._check_id(raw.get("id"))
            recipe._check_name(raw.get("name"))
            recipe._check_program(raw.get("program"))
            argv, used = recipe._check_argv(raw.get("argv"))
            read, write = recipe._check_permission_args(raw.get("permission_args"))
            recipe._check_prompt_placeholders(raw.get("prompt"), used)
            models = recipe._check_evidence(raw.get("models"), "models", recipe.MODEL_PROVENANCE, recipe.MAX_MODELS)
            efforts = recipe._check_evidence(raw.get("efforts"), "efforts", recipe.EFFORT_PROVENANCE, recipe.MAX_EFFORTS)
            if ("model" in used) != (models is not None) or ("effort" in used) != (efforts is not None):
                return "recipe_shape_invalid"
            output = recipe._check_output(raw.get("output"))
            recipe._check_success(raw.get("success"), output)
            recipe._check_usage(raw.get("usage"))
            recipe._check_permissions(argv, read, write, "")
            if not re.fullmatch(r"[0-9a-f]{64}", str(raw.get("help_sha256", ""))):
                return "recipe_shape_invalid"
            if raw.get("recipe_sha256") != _digest_raw(raw):
                return "recipe_changed"
        except (recipe.RecipeError, TypeError, ValueError) as exc:
            return getattr(exc, "reason", "recipe_shape_invalid")
        return None

    def _read(self) -> dict[str, dict[str, Any]]:
        rows = {}
        for position, (identifier, entry) in enumerate(self._entries().items()):
            raw = {**entry, "id": identifier}
            reason = "too_many_recipes" if position >= MAX_RECIPES else self._offline_reason(raw)
            try:
                digest = _digest_raw(raw)
            except (ValueError, TypeError):
                digest = None
                reason = "recipe_shape_invalid"
            if digest is not None and raw.get("recipe_sha256") not in (None, digest):
                digest = hashlib.sha256(json.dumps([raw["recipe_sha256"], digest]).encode("utf-8")).hexdigest()
            rows[identifier] = {**raw, "recipe_sha256": digest,
                                "valid": reason is None, "reason": reason}
        return rows

    def ids(self) -> list[str]:
        return sorted(self._read())

    @staticmethod
    def _recipe_of(row: Mapping[str, Any]) -> recipe.CliRecipe:
        """The ``CliRecipe`` of a stored row that passed every offline gate (``_offline_reason``); never reads any help.

        The help the recipe was checked against is not kept (it is process-local, see the module text); the digest of
        the row (``recipe_sha256``) already proved that nothing changed since the person saved it, and the activation
        pauses when it does.
        """
        argv, _used = recipe._check_argv(row["argv"])
        read, write = recipe._check_permission_args(row.get("permission_args"))
        models = recipe._check_evidence(row.get("models"), "models", recipe.MODEL_PROVENANCE, recipe.MAX_MODELS)
        efforts = recipe._check_evidence(row.get("efforts"), "efforts", recipe.EFFORT_PROVENANCE, recipe.MAX_EFFORTS)
        output = recipe._check_output(row.get("output"))
        success = recipe._check_success(row.get("success"), output)
        return recipe.CliRecipe(
            id=recipe._check_id(row["id"]), name=recipe._check_name(row["name"]), program=recipe._check_program(row["program"]),
            argv=argv, prompt=row["prompt"], help_sha256=row["help_sha256"], read_args=read, write_args=write,
            models=models, efforts=efforts, success=success, output=output, usage=recipe._check_usage(row.get("usage")))

    def _valid_recipes(self) -> list[recipe.CliRecipe]:
        """The recipes that are valid now. One that cannot be built is left out; this never raises (the registry loads it)."""
        found: list[recipe.CliRecipe] = []
        try:
            rows = self._read()
        except Exception:  # noqa: BLE001 - an unreadable file reads as no recipes
            return found
        for row in rows.values():
            if not row.get("valid"):
                continue
            try:
                found.append(self._recipe_of(row))
            except (recipe.RecipeError, KeyError, TypeError, ValueError):
                continue
        return found

    def adapters(self) -> list[Any]:
        """EXA-T21c: one generic CLI adapter per valid recipe, for the assignment registry. Nothing is probed or started.

        An invalid recipe has no adapter. A recipe whose adapter cannot be built is left out alone: it never takes the
        others, or the apps of the house, with it.
        """
        found: list[Any] = []
        for item in self._valid_recipes():
            try:
                found.extend(defaults.recipe_adapters([item]))
            except (recipe.RecipeError, TypeError, ValueError):
                continue
        return found

    def declarations(self, active: Iterable[str] = ()) -> dict[str, dict[str, Any]]:
        """EXA-T21c: the routing declaration of each valid recipe. ``enabled`` is true only for an id in ``active``.

        ``active`` comes from the person's activation (``active_recipe_ids``: activated, not paused, valid). The profile
        selector never picks a recipe: its adapter describes it as ``manual``.
        """
        on = set(active)
        return {item.id: {"surface": generic_cli.SURFACE, "adapter_id": item.id, "enabled": item.id in on,
                          "transports": ["cli"]}
                for item in self._valid_recipes()}

    def _reload(self) -> None:
        """A recipe changed: the registry loads the adapters again on its next use (the adapter holds the recipe)."""
        assignment = getattr(self._services, "assignment", None)
        if assignment is not None:
            assignment.reset_registry()

    def get(self, identifier: str) -> dict[str, Any]:
        row = self._read().get(identifier)
        if row is None:
            raise ServiceError(NOT_FOUND, "CLI recipe not found", status=404, details={"reason": "recipe_not_found"})
        return row

    def require_valid(self, identifier: str) -> dict[str, Any]:
        row = self.get(identifier)
        if not row["valid"]:
            raise _error(row["reason"], "This CLI recipe is not valid")
        return row

    def is_valid(self, identifier: str) -> bool:
        return bool(self._read().get(identifier, {}).get("valid"))

    def name_of(self, identifier: str) -> str:
        return self.get(identifier)["name"]

    def _row(self, identifier: str) -> dict[str, Any]:
        row = self.get(identifier)
        activation = getattr(self._services, "executor_activations", None)
        entry = activation._read().get(identifier) if activation is not None else None
        paused = entry["paused"] if entry else None
        return {**row, "state": ("paused" if paused else "active") if entry else "disabled",
                "paused": paused, "changes": list(paused.get("changes", [])) if paused else []}

    def list(self) -> dict[str, Any]:
        return {"recipes": [self._row(identifier) for identifier in self.ids()]}

    def add(self, name: str, *, actor: str = USER) -> dict[str, Any]:
        self._person(actor)
        try:
            clean = recipe._check_name(name)
        except recipe.RecipeError as exc:
            raise _error(exc.reason, str(exc), status=422) from None
        identifier = "recipe_" + _slug(clean)
        try:
            recipe._check_id(identifier)
        except recipe.RecipeError as exc:
            raise _error(exc.reason, str(exc), status=422) from None
        with self._lock:
            entries = self._entries()
            if identifier in entries:
                raise _error("recipe_exists", "A recipe with that name already exists")
            if len(entries) >= MAX_RECIPES:
                raise _error("too_many_recipes", "At most 16 CLI recipes")
            now = _now()
            entries[identifier] = {"name": clean, "created_at": now, "created_by": USER,
                                   "updated_at": now, "updated_by": USER}
            self._write(entries)
        self._event("cli_recipe.added", identifier)
        return self._row(identifier)

    def _cached_help(self, identifier: str) -> str:
        item = self._help.get(identifier)
        if item is None or time.monotonic() - item[0] > HELP_LIFETIME:
            self._help.pop(identifier, None)
            raise _error("help_required", "Read the help again")
        row = self.get(identifier)
        if row.get("program") != item[2]:
            raise _error("help_required", "Read the help again")
        return item[1]

    def _validate_program(self, path: str) -> str:
        try:
            checked = recipe._check_program(path)
        except recipe.RecipeError as exc:
            raise _error("program_invalid", str(exc), status=422) from None
        for folder in self._services.acp_agents.forbidden_folders():
            if process.is_within(checked, folder):
                raise _error("executable_in_writable_folder", "Choose a program outside writable folders", status=422)
        if not os.path.isfile(checked):
            raise _error("program_invalid", "Choose a program file", status=422)
        return checked

    def pick(self, identifier: str, *, picker=None, actor: str = USER) -> dict[str, Any]:
        self._person(actor)
        self.get(identifier)
        from ..gui.desktop_picker import pick_file
        selected = pick_file(picker, title="Select the program")
        if selected is None:
            return {"cancelled": True, "recipe": self._row(identifier)}
        path = self._validate_program(selected)
        with self._lock:
            entries = self._entries()
            previous = entries[identifier].get("program")
            if path != previous:
                entries[identifier].pop("help_sha256", None)
                entries[identifier].pop("recipe_sha256", None)
            entries[identifier].update(program=path, updated_at=_now(), updated_by=USER)
            self._write(entries)
            self._help.pop(identifier, None)
            self._main_help.pop(identifier, None)
            self._help_request.pop(identifier, None)
        self._reload()
        if path != previous:
            self._services.executor_activations.pause_for_new_path(identifier, path)
        self._event("cli_recipe.program_chosen", identifier)
        return {"cancelled": False, "recipe": self._row(identifier)}

    def _run_help(self, identifier: str, args: str, subcommand: str | None) -> tuple[str, int]:
        if args not in HELP_ARGS:
            raise _error("help_unreadable", "Choose a supported help argument", status=422)
        row = self.get(identifier)
        path = self._validate_program(row.get("program"))
        if subcommand is not None:
            if not SUBCOMMAND.fullmatch(subcommand):
                raise _error("help_unreadable", "Invalid subcommand", status=422)
            main = self._main_help.get(identifier)
            if main is None or time.monotonic() - main[0] > HELP_LIFETIME or main[2] != path:
                raise _error("help_required", "Read the main help again")
            prior = main[1]
            if not re.search(r"(?<![A-Za-z0-9-])" + re.escape(subcommand) + r"(?![A-Za-z0-9-])", prior):
                raise _error("help_unreadable", "Subcommand is not in the main help", status=422)
        self._dir.mkdir(parents=True, exist_ok=True)
        try:
            with tempfile.TemporaryDirectory(prefix="cli-recipe-help-", dir=self._dir) as folder:
                outcome = process.run([path, *([subcommand] if subcommand else []), args], cwd=folder,
                                      stdin_text=None, timeout_seconds=8, output_cap_bytes=65536)
        except Exception:
            raise _error("help_unreadable", "Could not read the program help") from None
        if outcome.timed_out or outcome.stdout_truncated or outcome.stderr_truncated or outcome.exit_code not in (0, 1):
            raise _error("help_unreadable", "Could not read the complete program help")
        text = outcome.stdout_tail + ("\n" + outcome.stderr_tail if outcome.stderr_tail else "")
        if not text or len(text.encode("utf-8")) > 65536:
            raise _error("help_unreadable", "Could not read the complete program help")
        return text, len(text.encode("utf-8"))

    def read_help(self, identifier: str, *, args: str = "--help", subcommand: str | None = None,
                  actor: str = USER) -> dict[str, Any]:
        self._person(actor)
        text, size = self._run_help(identifier, args, subcommand)
        if subcommand is None:
            self._main_help[identifier] = (time.monotonic(), text, self.get(identifier)["program"])
        else:
            text = self._main_help[identifier][1] + "\n" + text
            size = len(text.encode("utf-8"))
            if size > 65536:
                raise _error("help_unreadable", "The combined help is too long")
        digest = recipe.help_sha256(text)
        self._help[identifier] = (time.monotonic(), text, self.get(identifier)["program"], digest)
        self._help_request[identifier] = (args, subcommand)
        flags = list(dict.fromkeys(FLAG.findall(text)))[:200]
        levels = {flag: list(found) for flag in flags
                  if (found := effort_levels.levels_from_help(text, flags=(flag,)))}
        return {"help_sha256": digest, "bytes": size, "flags": flags, "levels_by_flag": levels}

    def edit(self, identifier: str, fields: Mapping[str, Any], *, actor: str = USER) -> dict[str, Any]:
        self._person(actor)
        if not isinstance(fields, Mapping) or set(fields) - EDIT_KEYS:
            raise _error("recipe_shape_invalid", "Unexpected recipe field", status=422)
        old = self.get(identifier)
        help_text = self._cached_help(identifier)
        raw = {key: value for key, value in old.items() if key not in
               {"valid", "reason", "state", "paused", "changes", "created_at", "created_by", "updated_at",
                "updated_by", "recipe_sha256", "help_args", "help_subcommand"}}
        raw.update(fields)
        raw["help_sha256"] = recipe.help_sha256(help_text)
        model_values = raw.get("models", {}).get("values") if isinstance(raw.get("models"), Mapping) else None
        if not isinstance(model_values, list) or not 1 <= len(model_values) <= 16:
            raise _error("recipe_shape_invalid", "Declare at least one model", status=422)
        for key, values, provenance, source in (("models", model_values, "person_declared", "person"),
                                                ("efforts", raw.get("efforts", {}).get("values")
                                                 if isinstance(raw.get("efforts"), Mapping) else None,
                                                 "cli_help", "help")):
            if values is None:
                continue
            previous = old.get(key)
            if isinstance(previous, Mapping) and previous.get("values") == values:
                raw[key] = previous
            else:
                raw[key] = {"values": values, "source": source, "provenance": provenance,
                            "scope": "cli", "observed_at": _now()}
        try:
            checked = recipe.validate_recipe(raw, help_text=help_text)
            flags = recipe.effort_flags(checked)
            if flags:
                allowed = set(effort_levels.levels_from_help(help_text, flags=flags))
                if not set(checked.efforts.values) <= allowed:
                    raise _error("effort_not_in_help", "Effort level is outside its flag's help block", status=422)
            reviews = recipe.flag_reviews(checked, help_text)
        except recipe.RecipeError as exc:
            raise _error(exc.reason, str(exc), status=422) from None
        digest = recipe.recipe_sha256(checked)
        with self._lock:
            entries = self._entries()
            before = entries[identifier].get("recipe_sha256")
            entries[identifier] = {**checked.to_dict(), "recipe_sha256": digest,
                                   "help_args": self._help_request.get(identifier, ("--help", None))[0],
                                   "help_subcommand": self._help_request.get(identifier, ("--help", None))[1],
                                   "created_at": old["created_at"], "created_by": old["created_by"],
                                   "updated_at": _now(), "updated_by": USER}
            self._write(entries)
        self._reload()
        if before != digest:
            self._services.executor_activations.pause_agent(identifier,
                [{"field": "recipe", "from": before, "to": digest}])
        self._event("cli_recipe.edited", identifier)
        return {**self._row(identifier), "flag_reviews": [
            {"flag": item.flag, "help_line": item.help_line[:160],
             "may_skip_confirmations": item.may_skip_confirmations} for item in reviews]}

    def remove(self, identifier: str, *, actor: str = USER) -> dict[str, Any]:
        self._person(actor)
        self.get(identifier)
        with self._lock:
            entries = self._entries()
            entries.pop(identifier)
            self._write(entries)
            self._help.pop(identifier, None)
            self._main_help.pop(identifier, None)
            self._help_request.pop(identifier, None)
        self._reload()
        self._services.executor_activations.forget_agent(identifier)
        self._event("cli_recipe.removed", identifier)
        return {"id": identifier, "removed": True}

    def check(self, identifier: str, *, actor: str = USER) -> dict[str, Any]:
        self._person(actor)
        stored = self.get(identifier)
        old = stored.get("help_sha256")
        args = stored.get("help_args") if stored.get("help_args") in HELP_ARGS else "--help"
        subcommand = stored.get("help_subcommand")
        result = self.read_help(identifier, args=args, actor=actor)
        if subcommand:
            try:
                result = self.read_help(identifier, args=args, subcommand=subcommand, actor=actor)
            except ServiceError:
                if old and old != result["help_sha256"]:
                    self._services.executor_activations.pause_agent(identifier,
                        [{"field": "help", "from": old, "to": result["help_sha256"]}])
                raise
        if old and old != result["help_sha256"]:
            self._services.executor_activations.pause_agent(identifier,
                [{"field": "help", "from": old, "to": result["help_sha256"]}])
        return result

    def draft(self, identifier: str, *, previous: Any = None, correction: str = "",
              confirm_cloud: bool = False, cloud_model: str | None = None,
              approval_id: str | None = None, actor: str = USER) -> dict[str, Any]:
        self._person(actor)
        help_text = self._cached_help(identifier)
        owner = self._services.new_session
        settings = self._services.settings
        base = {"model": settings.gui_new_session_model}
        if not owner.enabled:
            return {"reason": "disabled", "draft": None, **base}
        tier = owner._model_tier()
        base["tier"] = tier.value
        if cloud_model is not None and cloud_model != settings.gui_new_session_model:
            confirm_cloud = False
        if tier != ModelTier.LOCAL and not confirm_cloud:
            try:
                local_models = sorted(model_id for model_id, spec in self._services.system.catalog.models.items()
                                      if model_id != settings.gui_new_session_model
                                      and str(spec.tier).casefold() == ModelTier.LOCAL.value)[:5]
            except (AttributeError, TypeError):
                local_models = []
            return {"reason": "cloud_confirmation_required", "draft": None, "local_models": local_models, **base}
        home = str(Path.home())
        program_dir = str(Path(self.get(identifier)["program"]).parent)
        clean = help_text
        for path, marker in ((program_dir, "<PROGRAM_DIR>"), (home, "<HOME>")):
            for spelling in {path, path.replace("\\", "/"), path.replace("/", "\\")}:
                clean = re.sub(re.escape(spelling), lambda _: marker, clean, flags=re.IGNORECASE)
        instructions = ("Draft only argv, prompt, permission_args, success, output and usage for a CLI recipe. "
                        "The five placeholders are {model}, {effort}, {cwd}, {task_file}, {task_instruction}. "
                        "Never bypass approvals, permissions or sandbox rules. Keep permission flags in permission_args. "
                        "Forbidden bypass markers: " + ", ".join(recipe.BYPASS_MARKERS) + ". "
                        "Forbidden flags: " + ", ".join(sorted(recipe.BYPASS_FLAGS)) + ". "
                        "The person reviews and saves the proposal.")
        prompt = "\n\n".join((instructions, FIXED_CLAUSE, "CLI_HELP:",
                              wrap_untrusted(clean, Provenance(kind="cli_help", label="program help"))))
        if previous is not None and correction:
            prompt += "\n\nPREVIOUS:\n" + wrap_untrusted(
                json.dumps(previous), Provenance(kind="model_output", label="previous draft"))
            prompt += "\n\nCORRECTION:\n" + wrap_untrusted(
                correction, Provenance(kind="gui_free_text", label="person correction"))
        try:
            asked = owner._ask(prompt, approval_id=approval_id, output_schema=CliRecipeProposal)
        except Exception as exc:
            from ..errors import QuotaExceeded, RateLimitExceeded, StructuredOutputError
            from .new_session import _BudgetCut, _Refused, _SecretReview
            if isinstance(exc, _SecretReview):
                return {"reason": "secret_review_required", "draft": None, "approval_id": exc.approval_id, **base}
            if isinstance(exc, _BudgetCut):
                return {"reason": "budget_cut", "draft": None, **base}
            if isinstance(exc, _Refused):
                return {"reason": "refused", "draft": None, **base}
            if isinstance(exc, (QuotaExceeded, RateLimitExceeded)):
                from .limits import limit_notice
                return {"reason": "limit_reached", "draft": None,
                        "limit": limit_notice(self._services, settings.gui_new_session_model, retry_at=exc.retry_at),
                        **base}
            return {"reason": "invalid_output" if isinstance(exc, (ValidationError, StructuredOutputError))
                    else "model_error", "draft": None, **base}
        try:
            proposed = CliRecipeProposal.model_validate(asked).model_dump(exclude_none=True)
            raw = {**proposed, "id": identifier, "name": self.get(identifier)["name"],
                   "program": self.get(identifier)["program"], "help_sha256": recipe.help_sha256(help_text)}
            if "{model}" in json.dumps(proposed["argv"]):
                raw["models"] = {"values": ["example-model"], "source": "person",
                                 "provenance": "person_declared", "scope": "cli", "observed_at": _now()}
            if "{effort}" in json.dumps(proposed["argv"]):
                groups = [item for item in proposed["argv"] if isinstance(item, dict) and item.get("if") == "effort"]
                flags = [arg for group in groups for arg in group.get("args", [])
                         if isinstance(arg, str) and arg.startswith("-")]
                levels = effort_levels.levels_from_help(help_text, flags=flags)
                if levels:
                    raw["efforts"] = {"values": [levels[0]], "source": "help",
                                      "provenance": "cli_help", "scope": "cli", "observed_at": _now()}
            # Proposal validation uses the same deterministic gates; model evidence is supplied by the person at save.
            recipe.validate_recipe(raw, help_text=help_text)
        except (ValidationError, recipe.RecipeError) as exc:
            return {"reason": "invalid_output", "draft": None,
                    "reasons": [getattr(exc, "reason", "recipe_shape_invalid")], **base}
        return {"reason": "", "draft": proposed, **base}
