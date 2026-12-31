# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""Bounded questions carried by a completed executor result."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from typing import Any


_GUI_TASK = re.compile(r"gui-executor-[0-9a-f]{32}\Z")
_OFFICE_TASK = re.compile(r"office-app-[0-9a-f]{32}\Z")
_QUESTION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
_MAX_QUESTIONS = 4
_MAX_OPTIONS = 4
_ID_LIMIT = 64
_HEADER_LIMIT = 30
_QUESTION_LIMIT = 200
_LABEL_LIMIT = 60
_DETAIL_LIMIT = 160

QUESTION_INSTRUCTION = (
    "For this task only, you may add optional result field questions: up to 4 objects with "
    "id, header (at most 30 characters), question (at most 200 characters), options (2 to 4 objects "
    "with label at most 60 and description at most 160 characters), optional recommended (zero-based "
    "option position), why (at most 160 characters), and optional required (defaults to false). "
    "Omit the questions field if you have no questions. Write the questions and options in the language of "
    "the request. Do not include an \"Other\" option: the card already lets the user write another answer. "
    "Ask only if the answer changes the result. Give a recommended option and explain why. "
    "Do not put in an option a price, discount, gift, or promise that the user did not mention. "
    "Never ask for passwords or keys. Never use questions to ask permission to send, pay, delete, or publish. "
    "If you cannot continue for any other reason, say why in the summary."
)

# An office text has a place for what is missing, so an app left it there and asked nothing (seen with two real apps).
OFFICE_QUESTION_INSTRUCTION = (
    "In this task the questions are how the person gives you what is missing. If the text needs a fact that only the person "
    "knows (a day, an hour, a price, a name), leave its [placeholder] in the text and also ask for it in questions, not in risks. "
    "Ask for one fact in each question. Every option must be a possible answer that can go into the text as it is, never "
    "\"I will write it\" or \"leave it out\": the card already has a box to write and a button to skip."
)


def question_instruction(task_id: str) -> str | None:
    """What an app is told about questions in this task, or ``None`` when the task may not ask."""
    if not is_gui_chat_task(task_id):
        return None
    return f"{QUESTION_INSTRUCTION} {OFFICE_QUESTION_INSTRUCTION}" if _OFFICE_TASK.fullmatch(task_id) else QUESTION_INSTRUCTION


def is_gui_chat_task(task_id: str) -> bool:
    """Only a chat launch or an explicitly enabled office step may return questions."""
    return bool(_GUI_TASK.fullmatch(task_id) or _OFFICE_TASK.fullmatch(task_id))


def _clean(value: Any) -> str:
    """Collapse whitespace and newlines into single spaces and drop control or surrogate characters."""
    if not isinstance(value, str):
        return ""
    filtered = "".join(
        " " if char.isspace() else char
        for char in value
        if (ord(char) >= 32 or char.isspace()) and ord(char) != 127 and not 0xD800 <= ord(char) <= 0xDFFF
    )
    return " ".join(filtered.split())


def _bounded(value: Any, limit: int) -> str:
    """Clean ``value`` and shorten it with an ellipsis when it passes ``limit``."""
    text = _clean(value)
    if len(text) <= limit:
        return text
    return text[:limit - 1].rstrip() + "…"


def _question_id(value: Any, position: int, used: set[str]) -> str:
    """Keep a valid id, repair one with invalid characters, or invent one; ensure uniqueness within 64 chars."""
    cleaned = _clean(value)
    if _QUESTION_ID.fullmatch(cleaned):
        base = cleaned
    else:
        ascii_text = unicodedata.normalize("NFKD", cleaned).encode("ascii", "ignore").decode("ascii")
        repaired = re.sub(r"[^A-Za-z0-9_-]+", "-", ascii_text).strip("-_")[:_ID_LIMIT].rstrip("-_")
        base = repaired if _QUESTION_ID.fullmatch(repaired) else f"q-{position}"
    identifier = base
    number = 2
    while identifier in used:
        suffix = f"-{number}"
        identifier = base[:_ID_LIMIT - len(suffix)] + suffix
        number += 1
    used.add(identifier)
    return identifier


def _normalize_options(choices: Any) -> tuple[list[dict[str, str]], list[int]]:
    """Keep up to four non-empty options (plain strings or mappings) and track their original indices."""
    if not isinstance(choices, list):
        return [], []
    options: list[dict[str, str]] = []
    kept_indices: list[int] = []
    for index, choice in enumerate(choices):
        if len(options) == _MAX_OPTIONS:
            break
        if isinstance(choice, str):
            label, description = _bounded(choice, _LABEL_LIMIT), ""
        elif isinstance(choice, Mapping):
            label = _bounded(choice.get("label"), _LABEL_LIMIT)
            description = _bounded(choice.get("description"), _DETAIL_LIMIT)
        else:
            continue
        if not label:
            continue
        options.append({"label": label, "description": description})
        kept_indices.append(index)
    return options, kept_indices


def normalize_questions(value: Any) -> list[dict[str, Any]]:
    """Keep at most four repairable questions; malformed items never reject a result."""
    if not isinstance(value, list):
        return []
    questions: list[dict[str, Any]] = []
    used: set[str] = set()
    for raw in value:
        if len(questions) == _MAX_QUESTIONS:
            break
        if not isinstance(raw, Mapping):
            continue
        question = _bounded(raw.get("question"), _QUESTION_LIMIT)
        if not question:
            continue
        options, kept_indices = _normalize_options(raw.get("options"))
        if len(options) < 2:
            continue
        header = _bounded(raw.get("header"), _HEADER_LIMIT) or _bounded(question, _HEADER_LIMIT)
        why = _bounded(raw.get("why"), _DETAIL_LIMIT)
        raw_recommended = raw.get("recommended")
        recommended = None
        if not isinstance(raw_recommended, bool) and isinstance(raw_recommended, int) and raw_recommended in kept_indices:
            recommended = kept_indices.index(raw_recommended)
        required = raw.get("required") is True and recommended is None
        identifier = _question_id(raw.get("id"), len(questions) + 1, used)
        normalized: dict[str, Any] = {
            "id": identifier, "header": header, "question": question, "options": options,
            "why": why, "required": required,
        }
        if recommended is not None:
            normalized["recommended"] = recommended
        questions.append(normalized)
    return questions
