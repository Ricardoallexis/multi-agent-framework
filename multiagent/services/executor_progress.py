# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""The live step of an executor attempt (UX-T17a, contract ``UX-T17a-contrato.md``): ``executor.progress``.

The process watch of ``executors.py`` already reads a bounded piece of an app's standard output (the last 8 KiB) on each
tick. For Copilot, agy and Codex this module turns that piece into one code of a closed list (``STEP_CODES``) and, for agy,
the tokens counted so far. A fixed table per app looks only at the event type or the tool name; never at the arguments,
the result or the text. A name the table does not know gives ``unknown``, never the name itself. Event types that carry
no step (output deltas, turn markers, session notes) leave the step as it was. ``waiting_approval`` never comes from the
output: it is the attention the watch already computes (``approval_pending``).

``ProgressTracker`` decides when an event is due: at most one every ``MIN_INTERVAL_SECONDS``, only when the step changed
or the tokens moved more than ``TOKEN_CHANGE``, and at most ``MAX_EVENTS_PER_ATTEMPT`` per attempt. Its payload has
exactly ``PAYLOAD_KEYS``: the attempt, the code, two integers (0 to ``MAX_TOKENS``) or null, and the seconds since the
attempt started. The piece of output is read in memory and dropped; only a hash of it is kept, to skip a piece already
read.

This module is pure: no database, no file, no process, no network. The service writes the event.
"""
from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterator, Mapping
from typing import Any

__all__ = [
    "MAX_EVENTS_PER_ATTEMPT", "MAX_TOKENS", "MIN_INTERVAL_SECONDS", "PAYLOAD_KEYS", "PROGRESS_ADAPTERS", "PROGRESS_EVENT",
    "STEP_CODES", "TOKEN_CHANGE", "ProgressTracker", "step_of", "supported",
]

PROGRESS_EVENT = "executor.progress"
READING, EDITING, RUNNING_COMMAND, SEARCHING = "reading", "editing", "running_command", "searching"
THINKING, WRITING_ANSWER, WAITING_APPROVAL, UNKNOWN = "thinking", "writing_answer", "waiting_approval", "unknown"
STEP_CODES = (READING, EDITING, RUNNING_COMMAND, SEARCHING, THINKING, WRITING_ANSWER, WAITING_APPROVAL, UNKNOWN)
PAYLOAD_KEYS = ("attempt", "step", "tokens_in", "tokens_out", "elapsed_seconds")
MIN_INTERVAL_SECONDS = 5.0           # at most one event every 5 s
MAX_EVENTS_PER_ATTEMPT = 300         # then the chat keeps the last one
TOKEN_CHANGE = 0.10                  # tokens that moved more than 10 % are worth an event
MAX_TOKENS = 1_000_000_000           # any other value is null
MAX_USAGE_STEPS = 4096               # agy steps whose usage is kept (numbers only)

COPILOT, ANTIGRAVITY, CODEX = "copilot_cli", "antigravity_cli", "codex_cli"     # the adapters' ``ADAPTER_ID``
PROGRESS_ADAPTERS = (COPILOT, ANTIGRAVITY, CODEX)

# The tables of the contract (section 2): an app's name in, a code out.
# Each added name says on its row whether it was seen in a real capture; `bash` was not.
_COPILOT_TOOLS = {
    "view": READING, "grep": SEARCHING, "glob": SEARCHING,
    "create": EDITING, "apply_patch": EDITING, "powershell": RUNNING_COMMAND,
    "edit": EDITING,                 # real capture
    "rg": SEARCHING,                 # real capture
    "grep_search": SEARCHING,        # real capture
    "file_search": SEARCHING,        # real capture
    "search_code_subagent": SEARCHING,  # real capture
    "task": UNKNOWN,                 # real capture; a subagent can do different kinds of work
    "bash": RUNNING_COMMAND,         # no capture; shell counterpart of powershell
}
_COPILOT_EVENTS = {"assistant.reasoning_delta": THINKING, "assistant.message_delta": WRITING_ANSWER}
_AGY_TOOLS = {"read_file": READING, "edit_file": EDITING, "write_file": EDITING, "run_command": RUNNING_COMMAND,
              "search_web": SEARCHING}
_CODEX_ITEMS = {"reasoning": THINKING, "command_execution": RUNNING_COMMAND, "agent_message": WRITING_ANSWER}

_Usage = dict[int, tuple[int | None, int | None]]


def supported(adapter_id: object) -> bool:
    """Whether the app gives a live step (Copilot, agy and Codex; never Claude nor ACP)."""
    return isinstance(adapter_id, str) and adapter_id in PROGRESS_ADAPTERS


def _tokens(value: object) -> int | None:
    return value if type(value) is int and 0 <= value <= MAX_TOKENS else None


def _name(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _events(text: str) -> Iterator[Mapping[str, Any]]:
    """The JSON objects of the piece, one per line; a line cut at the head or the tail of the piece is skipped."""
    for raw in text.splitlines():
        raw = raw.strip()
        if not raw.startswith("{"):
            continue
        try:
            event = json.loads(raw)
        except ValueError:
            continue
        if isinstance(event, dict):
            yield event


def _copilot(event: Mapping[str, Any]) -> str | None:
    kind = event.get("type")
    if kind == "tool.execution_start":
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        return _COPILOT_TOOLS.get(_name(data.get("toolName")) or "", UNKNOWN)
    return _COPILOT_EVENTS.get(kind) if isinstance(kind, str) else None


def _codex(event: Mapping[str, Any]) -> str | None:
    if event.get("type") not in ("item.started", "item.completed"):
        return None
    item = event.get("item") if isinstance(event.get("item"), dict) else {}
    return _CODEX_ITEMS.get(_name(item.get("type")) or "", UNKNOWN)


def _agy(event: Mapping[str, Any], usage: _Usage) -> str | None:
    step = event.get("step_update")
    if event.get("event") != "step_update" or not isinstance(step, dict):
        return None
    index = step.get("step_index")
    raw = step.get("usage")
    if type(index) is int and index >= 0 and isinstance(raw, dict) and (index in usage or len(usage) < MAX_USAGE_STEPS):
        pair = (_tokens(raw.get("input_tokens")), _tokens(raw.get("output_tokens")))
        if pair != (None, None):
            usage[index] = pair                              # an update of the same step replaces it: never counted twice
    kind = step.get("step_type")
    if kind == "tool":
        return _AGY_TOOLS.get(_name(step.get("tool_name")) or "", UNKNOWN)
    return WRITING_ANSWER if kind == "agent_response" else UNKNOWN


def _scan(adapter_id: str, text: str) -> tuple[str | None, _Usage]:
    """The last step code of the piece (None without a step event) and, for agy, the usage of each step it shows."""
    code: str | None = None
    usage: _Usage = {}
    for event in _events(text):
        if adapter_id == COPILOT:
            found = _copilot(event)
        elif adapter_id == CODEX:
            found = _codex(event)
        else:
            found = _agy(event, usage)
        code = found if found is not None else code
    return code, usage


def _total(usage: _Usage, side: int) -> int | None:
    values = [pair[side] for pair in usage.values() if pair[side] is not None]
    return _tokens(sum(values)) if values else None


def step_of(adapter_id: object, chunk: object) -> tuple[str | None, int | None, int | None]:
    """``(code, tokens_in, tokens_out)`` of a piece of an app's output; ``(None, None, None)`` for another app or no step.

    The code is one of ``STEP_CODES`` (never ``waiting_approval``: that one comes from the attention). Tokens are only
    given by agy (the sum of the steps in the piece); Copilot and Codex count them only at the end of the attempt.
    """
    if not supported(adapter_id) or not isinstance(chunk, str) or not chunk:
        return None, None, None
    code, usage = _scan(str(adapter_id), chunk)
    return code, _total(usage, 0), _total(usage, 1)


def _moved(before: int | None, now: int | None) -> bool:
    if before == now:
        return False
    if before is None or now is None or before == 0:
        return True
    return abs(now - before) > TOKEN_CHANGE * before


class ProgressTracker:
    """When the next ``executor.progress`` of one attempt is due, and its payload (the process watch asks on each tick).

    ``started`` is the attempt's start on ``clock`` (monotonic). The limits are read once, when the attempt starts.
    """

    def __init__(self, adapter_id: str, attempt: int, *, started: float,
                 clock: Callable[[], float] = time.monotonic):
        self.adapter_id = adapter_id
        self.attempt = int(attempt)
        self.started = float(started)
        self.min_interval = float(MIN_INTERVAL_SECONDS)
        self.max_events = int(MAX_EVENTS_PER_ATTEMPT)
        self._clock = clock
        self._seen: int | None = None             # hash of the last piece read; the piece itself is not kept
        self._code: str | None = None
        self._usage: _Usage = {}
        self._last: dict[str, Any] | None = None
        self._last_at: float | None = None
        self.sent = 0

    def observe(self, chunk: object, attention: str | None = None) -> dict[str, Any] | None:
        """Read the piece if it changed and return the payload to write now, or None."""
        if supported(self.adapter_id) and isinstance(chunk, str) and chunk:
            key = hash(chunk)
            if key != self._seen:
                self._seen = key
                code, usage = _scan(self.adapter_id, chunk)
                self._code = code if code is not None else self._code
                for index, pair in usage.items():
                    if index in self._usage or len(self._usage) < MAX_USAGE_STEPS:
                        self._usage[index] = pair
        step = WAITING_APPROVAL if attention == "approval_pending" else self._code
        if step is None or self.sent >= self.max_events:
            return None
        now = self._clock()
        if self._last_at is not None and now - self._last_at < self.min_interval:
            return None
        tokens_in, tokens_out = _total(self._usage, 0), _total(self._usage, 1)
        last = self._last
        if last is not None and last["step"] == step and not _moved(last["tokens_in"], tokens_in) \
                and not _moved(last["tokens_out"], tokens_out):
            return None
        payload = {"attempt": self.attempt, "step": step, "tokens_in": tokens_in, "tokens_out": tokens_out,
                   "elapsed_seconds": round(max(0.0, now - self.started), 1)}
        self._last, self._last_at, self.sent = payload, now, self.sent + 1
        return dict(payload)
