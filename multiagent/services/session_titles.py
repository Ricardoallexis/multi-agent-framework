# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Short human titles for sessions (GUI5-T31a). Pure: no state, no network, no model.

The apps keep the first line they received as the title of a session. For a task the framework launched, that line is the
prompt the framework wrote, not something a person typed. These rules tell the two apart, and cut a person's text down to
a short title. ``multiagent/gui/static/js/session-text.js`` holds the same rules in JavaScript; both are tested against
``tests/fixtures/internal_prompts.json``.
"""
from __future__ import annotations

from typing import Any

SESSION_EVENT = "executor.session_recorded"  # same name as ``services.executors.SESSION_EVENT``; ``ref`` is the session id
TITLE_LIMIT = 60
ELLIPSIS = "\u2026"
GENERIC_TASK_TITLES = ("single session with executor",)

# The fixed beginning of each prompt the framework writes (executors/copilot.py, antigravity.py, codex.py, claude.py).
INTERNAL_PROMPT_STARTS = (
    "Read maf-prompt-",
    "You are executing one task for the multi-agent framework",
    "You are running one task of a multi-agent framework",
    "<environment_context>",  # GUI5-T48: the block Codex adds as its first user message
)


def is_internal_prompt(text: Any) -> bool:
    """True when ``text`` starts like a prompt the framework wrote for an app."""
    return isinstance(text, str) and text.lstrip().startswith(INTERNAL_PROMPT_STARTS)


def short_title(text: Any, limit: int = TITLE_LIMIT) -> str:
    """First non-empty line, spaces joined, cut on a word boundary at ``limit`` characters plus an ellipsis."""
    if not isinstance(text, str):
        return ""
    line = next((" ".join(part.split()) for part in text.splitlines() if part.strip()), "")
    if len(line) <= limit:
        return line
    head = line[:limit]
    if not line[limit].isspace() and " " in head:
        head = head.rsplit(" ", 1)[0]
    return head.rstrip(" ,;:.-") + ELLIPSIS


def task_title(task: dict[str, Any]) -> str:
    """The title of a task, or a short title of its objective when the title is empty or generic."""
    title = " ".join(str(task.get("title") or "").split())
    if title and title.casefold() not in GENERIC_TASK_TITLES:
        return short_title(title)
    return short_title(task.get("objective"))
