# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""What the tools of a step attempt answered, kept so a pause or a restart does not call them again (ORQ-T82).

A step runs its tools one after another and may stop in between: a later call waits for a person, the process dies. The
same attempt then starts from its first tool. The whole answer is not in the run events on purpose (they carry only its
hash), so it is kept in ``<data folder>/tool_results/<run>``, apart from the folder of the run, which a person opens and
shares, and only while the attempt lasts. It is never an event, an artifact or a blob: no API, page or export reads it.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from multiagent.tasks.envelopes import canonical_json, envelope_sha256
from .contracts import ToolRequest, ToolResult
from .invoker import EVENT_COMPLETED, EVENT_DENIED, EVENT_FAILED, EVENT_REQUESTED
from .registry import RegisteredTool

_logger = logging.getLogger(__name__)
_SCHEMA = "multiagent.kept_tool_result/1"
_FOLDER = "tool_results"
# Why a person is asked about a call that no rule of its own stops: the reason of its permission request.
MAYBE_DONE = "an earlier try of this call started and its result is not known"


class KeptToolResults:
    """The kept results of one run. ``request_id`` names the run, step, attempt and position of the call.

    ``corrections`` is how many times a person has corrected the run: a correction redoes an earlier step, and the same
    attempt of a later one reads again. Its results are dropped then, but a file that another program has open stays."""

    def __init__(self, data_dir: Path, run_id: str, *, corrections: int = 0) -> None:
        self._folder = Path(data_dir) / _FOLDER / run_id
        self._corrections = corrections

    def _path(self, request: ToolRequest) -> Path:
        return self._folder / f"{request.request_id}.json"

    def save(self, request: ToolRequest, result: ToolResult) -> None:
        """Write the result whole or not at all. Not being able to keep it never fails a call that went well."""
        temporary = None
        try:
            content = canonical_json({"schema": _SCHEMA, "arguments_sha256": envelope_sha256(request.arguments),
                                      "corrections": self._corrections, "result": result.model_dump(mode="json")})
            self._folder.mkdir(parents=True, exist_ok=True)
            handle, temporary = tempfile.mkstemp(dir=self._folder, prefix=".kept-")
            with os.fdopen(handle, "wb") as out:
                out.write(content)
            os.replace(temporary, self._path(request))
        except (OSError, ValueError) as exc:
            _logger.warning("The result of tool %s could not be kept (%s)", request.tool_id, type(exc).__name__)
            if temporary is not None:
                Path(temporary).unlink(missing_ok=True)

    def load(self, request: ToolRequest, registered: RegisteredTool) -> ToolResult | None:
        """The result of exactly this call (same tool, version, declaration and arguments), or None for any doubt."""
        try:
            document = json.loads(self._path(request).read_bytes())
            if (document["schema"], document["arguments_sha256"], document["corrections"]) != (
                    _SCHEMA, envelope_sha256(request.arguments), self._corrections):
                return None
            result = ToolResult.model_validate(document["result"])
            same_call = (result.request_id, result.tool_id, result.tool_version, result.spec_sha256) == (
                request.request_id, registered.spec.tool_id, registered.spec.version, registered.spec_sha256)
            return result if result.ok and same_call and result.output_sha256 == envelope_sha256(result.output) else None
        except Exception:  # noqa: BLE001 - missing, cut or changed: the caller decides what not having it means
            return None

    def clear(self) -> None:
        shutil.rmtree(self._folder, ignore_errors=True)


def drop_ended(data_dir: Path, ended: Callable[[list[str]], Iterable[str]]) -> None:
    """Drop what is left of the runs that ``ended`` says are over. A run may end where nobody drops it: a secret that is
    refused in the approvals, a deadline that passes, a process that dies. What belongs to no known run is left alone."""
    try:
        runs = [entry.name for entry in os.scandir(Path(data_dir) / _FOLDER)]
    except FileNotFoundError:
        return
    for run_id in ended(runs) if runs else ():
        KeptToolResults(data_dir, run_id).clear()


def same_call(tool_id: str, arguments: Mapping[str, Any]) -> tuple[str, str]:
    """What makes two calls the same effect: the tool and its arguments, whatever its version or its place in the step."""
    return tool_id, envelope_sha256(arguments)


def calls_started(events: Iterable[Mapping[str, Any]] | None, *, step_id: str, attempt: int) -> Counter[tuple[str, str]]:
    """How many times this attempt already got to run each call (``same_call``): it ended, failed or was cut in the
    middle. Refused calls do not count, nor does a second try of the same place of the step.

    Without its result nobody can tell if the effect of a call is done, which matters for one that changes things: one
    that failed may have failed after it. The workflow or the tool may have been updated between two tries, so neither
    the place nor the version says that it is another call.
    """
    running: dict[Any, tuple[str, str]] = {}
    started: set[tuple[Any, tuple[str, str]]] = set()
    for event in events or ():
        kind, payload = event.get("event_type"), event.get("payload") or {}
        place = payload.get("request_id")
        if kind == EVENT_REQUESTED and (payload.get("step_id"), payload.get("attempt")) == (step_id, attempt):
            if place in running:                            # cut in the middle, and tried again
                started.add((place, running[place]))
            running[place] = (payload.get("tool_id"), payload.get("arguments_sha256"))
        elif kind in (EVENT_COMPLETED, EVENT_FAILED) and place in running:
            started.add((place, running.pop(place)))
        elif kind == EVENT_DENIED:
            running.pop(place, None)
    return Counter(call for _, call in started | set(running.items()))
