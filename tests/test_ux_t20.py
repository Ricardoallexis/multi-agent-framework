# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T20: common Copilot tool names yield only closed live-step codes.

The tool events and their arguments are synthetic. No app is started.
"""
from __future__ import annotations

import json

import pytest

from multiagent.services import executor_progress as progress
from test_ux_t17a import Clock, assert_clean, chunk, copilot_tool, tracker


@pytest.mark.parametrize(("name", "code"), [
    ("edit", "editing"),
    ("rg", "searching"),
    ("grep_search", "searching"),
    ("file_search", "searching"),
    ("search_code_subagent", "searching"),
    ("bash", "running_command"),
    ("task", "unknown"),
    ("qx7tool_secret", "unknown"),
])
def test_copilot_tool_name_maps_to_a_closed_code_without_tokens(name: str, code: str):
    event = chunk(copilot_tool(name, {"path": "invented-qx7/path.txt", "pattern": "qx7pattern"}))
    assert progress.step_of("copilot_cli", event) == (code, None, None)
    assert code in progress.STEP_CODES


def test_the_eight_step_codes_are_unchanged():
    assert progress.STEP_CODES == (
        "reading", "editing", "running_command", "searching", "thinking", "writing_answer",
        "waiting_approval", "unknown",
    )


def test_search_arguments_do_not_reach_the_written_event():
    path_mark = "invented-qx7/path.txt"
    pattern_mark = "qx7pattern"
    clock = Clock()
    live = tracker("copilot_cli", clock)
    payload = live.observe(chunk(copilot_tool("rg", {"path": path_mark, "pattern": pattern_mark})))
    assert payload is not None
    assert payload["step"] == "searching"
    assert_clean(payload)
    written = json.dumps(payload)
    assert path_mark not in written
    assert pattern_mark not in written
