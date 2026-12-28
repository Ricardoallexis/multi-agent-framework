# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""Bounded questions carried by a completed executor result."""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any


_GUI_TASK = re.compile(r"gui-executor-[0-9a-f]{32}\Z")
_QUESTION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")

QUESTION_INSTRUCTION = (
    "For this GUI chat task only, you may add optional result field questions: up to 4 objects with "
    "id, header (at most 30 characters), question (at most 200 characters), options (2 to 4 objects "
    "with label at most 60 and description at most 160 characters), optional recommended (zero-based "
    "option position), why (at most 160 characters), and optional required (defaults to false). "
    "Ask only if the answer changes the result. Give a recommended option and explain why. "
    "Never ask for passwords or keys. Never use questions to ask permission to send, pay, delete, or publish."
)


def is_gui_chat_task(task_id: str) -> bool:
    """Only a launch from the chat may return question cards."""
    return bool(_GUI_TASK.fullmatch(task_id))


def _text(value: Any, limit: int, *, required: bool = True) -> str | None:
    """The clean text, or None when it is not valid. An optional text may be missing or null: apps write both."""
    if value is None and not required:
        return ""
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if (len(cleaned) > limit or (required and not cleaned)
            or any(ord(char) < 32 or ord(char) == 127 or 0xD800 <= ord(char) <= 0xDFFF for char in cleaned)):
        return None
    return cleaned


def normalize_questions(value: Any) -> list[dict[str, Any]]:
    """Keep at most four valid questions; malformed items never reject a result."""
    if not isinstance(value, list):
        return []
    questions: list[dict[str, Any]] = []
    used: set[str] = set()
    for raw in value:
        if len(questions) == 4:
            break
        if not isinstance(raw, Mapping):
            continue
        identifier = _text(raw.get("id"), 64)
        header = _text(raw.get("header"), 30)
        question = _text(raw.get("question"), 200)
        why = _text(raw.get("why"), 160, required=False)
        choices = raw.get("options")
        if (identifier is None or not _QUESTION_ID.fullmatch(identifier) or header is None
                or question is None or why is None or not isinstance(choices, list)
                or not 2 <= len(choices) <= 4):
            continue
        options: list[dict[str, str]] = []
        for choice in choices:
            if not isinstance(choice, Mapping):
                break
            label = _text(choice.get("label"), 60)
            description = _text(choice.get("description"), 160, required=False)
            if label is None or description is None:
                break
            options.append({"label": label, "description": description})
        if len(options) != len(choices):
            continue
        recommended = raw.get("recommended")
        if recommended is not None and (isinstance(recommended, bool) or not isinstance(recommended, int)
                                     or not 0 <= recommended < len(options)):
            continue
        if raw.get("required") is not None and not isinstance(raw["required"], bool):
            continue
        base = identifier
        number = 2
        while identifier in used:
            suffix = f"-{number}"
            identifier = base[:64 - len(suffix)] + suffix
            number += 1
        used.add(identifier)
        required = raw.get("required", False) is True and recommended is None
        normalized: dict[str, Any] = {
            "id": identifier, "header": header, "question": question, "options": options,
            "why": why, "required": required,
        }
        if recommended is not None:
            normalized["recommended"] = recommended
        questions.append(normalized)
    return questions
