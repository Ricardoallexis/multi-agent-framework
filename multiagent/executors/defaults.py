# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""The executor-application adapters that ship with the framework (ORQ-T48 Codex, T49 Claude, T50 Copilot, GEM-T03 agy).

``default_adapters`` builds them with their default program names (``codex``, ``claude``, ``copilot``, ``agy``, looked
up only in absolute PATH entries when a task is launched), or with the program file the person chose (EXA-T17).
Nothing is started here: building an adapter never probes or launches, and the catalog declares every executor
``enabled: false`` until the operator enables them one by one.

``session_guard`` is the check the executor service (ORQ-T51) hands to the adapters that need one (Copilot): it says
whether a session was created by the framework and is not open in an app (ORQ-6 section 6).

``settings`` gives the Antigravity adapter what the operator configured: the accepted third-party notice, the kill
switch file, the run lock file and the ``--add-dir`` folders. Without it (or with no notice accepted) agy stays off.

``executables`` (EXA-T17) maps an executor id to the program file the person chose in the GUI (absolute, checked with
``--version`` before it was saved in ``<LOCAL_DIR>/cli-rutas.json``). An executor without one keeps its default name.

``recipe_adapters`` (EXA-T21a) builds one generic CLI adapter per validated recipe (``recipe.validate_recipe``); it is
separate from ``default_adapters``, which does not change. Who passes the person's recipes is decided by EXA-T21c.
"""
from __future__ import annotations

import sys
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from .antigravity import DEFAULT_PROGRAM as AGY_PROGRAM, AntigravityAdapter
from .claude import PROGRAM as CLAUDE_PROGRAM, ClaudeAdapter
from .codex import CodexExecutorAdapter
from .copilot import DEFAULT_PROGRAM as COPILOT_PROGRAM, CopilotAdapter
from .generic_cli import GenericCliAdapter
from .recipe import RECIPE_ID_PREFIX, SHAPE_INVALID, CliRecipe, RecipeError

CODEX_PROGRAM = "codex"


def antigravity_adapter(settings: Any = None, *, notice_accepted: str | None = None,
                        executable: str | None = None) -> AntigravityAdapter:
    """The agy adapter configured from ``settings`` (the ``antigravity_*`` fields); off when there are none.

    ``notice_accepted`` is the notice the person accepted in "Activate" (EJE-T01); it counts like
    ``ANTIGRAVITY_NOTICE_ACCEPTED`` in ``.env``, which keeps working. ``executable`` is the program file the person chose.
    """
    program = executable or AGY_PROGRAM
    if settings is None:
        return AntigravityAdapter(program, notice_accepted=notice_accepted or "")
    add_dirs = list(dict.fromkeys((sys.prefix, sys.base_prefix,
                                   *(getattr(settings, "antigravity_add_dirs", ()) or ()))))
    return AntigravityAdapter(
        program,
        notice_accepted=(getattr(settings, "antigravity_notice_accepted", "") or "") or notice_accepted or "",
        kill_switch=getattr(settings, "antigravity_kill_switch", None),
        lock_path=getattr(settings, "antigravity_lock_file", None),
        add_dirs=add_dirs)


def default_adapters(*, session_guard: Callable[[str], bool] | None = None, settings: Any = None,
                     antigravity_notice: str | None = None, executables: Mapping[str, str] | None = None) -> list:
    """Fresh instances of the Codex, Claude, Copilot and Antigravity adapters (``adapter_id`` ``codex_cli``,
    ``claude_cli``, ``copilot_cli``, ``antigravity_cli``), each with the program file the person chose, if any."""
    chosen = {key: value for key, value in (executables or {}).items() if isinstance(value, str) and value.strip()}
    return [CodexExecutorAdapter(command=chosen.get("codex_cli", CODEX_PROGRAM)),
            ClaudeAdapter(command=(chosen.get("claude_cli", CLAUDE_PROGRAM),)),
            CopilotAdapter(chosen.get("copilot_cli", COPILOT_PROGRAM), session_guard=session_guard),
            antigravity_adapter(settings, notice_accepted=antigravity_notice, executable=chosen.get("antigravity_cli"))]


def recipe_adapters(recipes: Iterable[CliRecipe]) -> list[GenericCliAdapter]:
    """One ``GenericCliAdapter`` per validated recipe (EXA-T21a), in the order given; nothing is probed or started.

    Only recipes that passed ``validate_recipe`` are taken. An id without the ``recipe_`` prefix (``recipe_id_invalid``)
    or given twice (``recipe_id_repeated``) is refused, so a recipe never takes the place of a known app.
    """
    adapters: list[GenericCliAdapter] = []
    seen: set[str] = set()
    for recipe in recipes:
        if not isinstance(recipe, CliRecipe):
            raise RecipeError(SHAPE_INVALID, "recipe_adapters takes recipes that passed validate_recipe")
        if not recipe.id.startswith(RECIPE_ID_PREFIX):
            raise RecipeError("recipe_id_invalid", f"a recipe id starts with {RECIPE_ID_PREFIX}", where="id")
        if recipe.id in seen:
            raise RecipeError("recipe_id_repeated", f"recipe {recipe.id} is given twice", where="id")
        seen.add(recipe.id)
        adapters.append(GenericCliAdapter(recipe))
    return adapters
