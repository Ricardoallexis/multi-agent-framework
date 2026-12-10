# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T17a: the live step of an executor attempt. The process watch writes ``executor.progress`` in both modes (with the
availability policy on or off) for Copilot, agy and Codex: ``{attempt, step, tokens_in, tokens_out, elapsed_seconds}``,
``step`` one of 8 fixed codes, at most one every 5 s and 300 per attempt, and never the prompt, the output, a path, a
command or the tool name the app gives.

No real Claude, Codex, Copilot or agy is started: the service tests reuse the world of ``test_executor_services`` with a
generated program that prints its lines over time. Every path and command below is invented.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from multiagent.executors import antigravity as agy_module
from multiagent.executors import codex as codex_module
from multiagent.executors import copilot as copilot_module
from multiagent.services import availability
from multiagent.services import executor_progress as progress
from multiagent.services import executors as executor_module
from multiagent.services.availability import AvailabilityPolicy
from test_executor_antigravity import STEP_A, STEP_B, init_event, result_event, step as agy_step
from test_executor_codex import stream as codex_stream
from test_executor_services import (  # noqa: F401  (the fixtures are used by name)
    claude_out, codex_out, copilot_out, event_types, never_a_real_cli, world,
)

CODES = ("reading", "editing", "running_command", "searching", "thinking", "writing_answer", "waiting_approval",
         "unknown")
KEYS = {"attempt", "step", "tokens_in", "tokens_out", "elapsed_seconds"}
HEARTBEAT_KEYS = {"attempt", "elapsed_seconds", "idle_seconds", "attention"}

# Marks that must never reach an event: an invented path, a command, an odd tool name, a phrase of the instruction and
# a forged event line inside the answer. All carry "qx7".
PATH_MARK = "C:\\nowhere-qx7\\ledger-qx7.txt"
COMMAND_MARK = "Remove-Item -Recurse qx7cmd"
TOOL_MARK = "qx7tool_secret"
PROMPT_MARK = "Summarize the qx7prompt plan"
FORGED_MARK = '{"type":"tool.execution_start","data":{"toolName":"qx7forged"}}'
MARKS = (PATH_MARK, COMMAND_MARK, TOOL_MARK, PROMPT_MARK, FORGED_MARK, "qx7")

TIMED_CLI = r'''
import json, sys, time

spec = json.load(open(sys.argv[1], encoding="utf-8"))
sys.stdin.buffer.read()
for pause, line in spec.get("timed", []):
    time.sleep(pause)
    sys.stdout.write(line + "\n")
    sys.stdout.flush()
out = spec.get("stdout", [])
sys.stdout.write("\n".join(out) + "\n")
sys.stdout.flush()
sys.exit(0)
'''


# --------------------------------------------------------------------------- what the apps print (shapes of real runs)

def line(**fields) -> str:
    return json.dumps(fields)


def copilot_tool(name: str, arguments=None) -> str:
    return line(type="tool.execution_start", data={"toolCallId": "call_1", "toolName": name,
                                                   "arguments": arguments or {}, "toolTitle": "Working"})


def copilot_delta(kind: str, text: str) -> str:
    return line(type=kind, data={"deltaContent": text}, ephemeral=True)


def codex_item(event: str, item_type: str, **extra) -> str:
    return line(type=event, item={"id": "item_1", "type": item_type, **extra})


def agy_tool(index: int, tool: str, usage=None) -> str:
    event = agy_step(index, kind="tool", state="RUNNING", usage=usage)
    event["step_update"]["tool_name"] = tool
    event["step_update"]["tool_info"] = {"path": PATH_MARK}
    return json.dumps(event)


def chunk(*lines: str) -> str:
    return "\n".join(lines) + "\n"


class Clock:
    """A monotonic clock the test moves by hand."""

    def __init__(self, now: float = 100.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


def tracker(adapter_id: str, clock: Clock, attempt: int = 1) -> progress.ProgressTracker:
    return progress.ProgressTracker(adapter_id, attempt, started=clock.now, clock=clock)


def assert_clean(payload: dict) -> None:
    """Exactly the 5 fields, a code of the list, numbers or null, small, and nothing of the output."""
    assert set(payload) == KEYS, payload
    assert payload["step"] in CODES
    for key in ("tokens_in", "tokens_out"):
        value = payload[key]
        assert value is None or (type(value) is int and 0 <= value <= 1_000_000_000), payload
    assert type(payload["attempt"]) is int and isinstance(payload["elapsed_seconds"], float)
    text = json.dumps(payload)
    assert len(text.encode("utf-8")) < 200
    for mark in MARKS:
        assert mark not in text, (mark, text)


# --------------------------------------------------------------------------- the contract: codes, apps, limits

def test_the_step_list_is_closed_with_eight_codes_and_the_event_has_its_own_name():
    assert progress.STEP_CODES == CODES
    assert progress.PROGRESS_EVENT == "executor.progress"
    assert len(progress.PAYLOAD_KEYS) == 5 and set(progress.PAYLOAD_KEYS) == KEYS
    assert progress.MIN_INTERVAL_SECONDS == 5 and progress.MAX_EVENTS_PER_ATTEMPT == 300
    assert progress.TOKEN_CHANGE == 0.10 and progress.MAX_TOKENS == 1_000_000_000
    assert "executor.progress" in executor_module.EVENT_TYPES


def test_only_copilot_agy_and_codex_give_a_step_and_the_ids_are_the_adapters_own():
    assert progress.PROGRESS_ADAPTERS == (copilot_module.ADAPTER_ID, agy_module.ADAPTER_ID, codex_module.ADAPTER_ID)
    assert all(progress.supported(name) for name in ("copilot_cli", "antigravity_cli", "codex_cli"))
    some_step = chunk(codex_item("item.started", "reasoning"), copilot_tool("view"))
    for other in ("claude_cli", "acp", "", None, 3):
        assert progress.supported(other) is False
        assert progress.step_of(other, some_step) == (None, None, None)


# --------------------------------------------------------------------------- criterion 2: the code of each app

def test_copilot_steps_come_from_the_tool_start_and_the_deltas_and_carry_no_tokens():
    cases = [
        (chunk(copilot_tool("view", {"path": PATH_MARK})), "reading"),
        (chunk(copilot_tool("grep", {"pattern": "qx7"})), "searching"),
        (chunk(copilot_tool("glob", {"pattern": "**/*.py"})), "searching"),
        (chunk(copilot_tool("create", {"path": PATH_MARK})), "editing"),
        (chunk(copilot_tool("apply_patch", "*** Begin Patch\n*** End Patch\n")), "editing"),
        (chunk(copilot_tool("powershell", {"command": COMMAND_MARK})), "running_command"),
        (chunk(copilot_delta("assistant.reasoning_delta", "**Figuring out the setup**")), "thinking"),
        (chunk(copilot_delta("assistant.message_delta", "All")), "writing_answer"),
    ]
    for text, code in cases:
        assert progress.step_of("copilot_cli", text) == (code, None, None), text
    # The last step event in the piece wins; output deltas and turn markers do not change it.
    mixed = chunk(copilot_tool("view"), copilot_tool("powershell"), line(type="tool.shell_output", data={"output": "x"}),
                  line(type="assistant.turn_end", data={}))
    assert progress.step_of("copilot_cli", mixed) == ("running_command", None, None)
    # Today's fixture of the service tests has no step event: no code, and the chat keeps «Trabajando · tiempo».
    assert progress.step_of("copilot_cli", chunk(*copilot_out())) == (None, None, None)


def test_agy_steps_come_from_the_step_update_and_its_tokens_are_summed_per_step():
    assert progress.step_of("antigravity_cli", chunk(agy_tool(2, "read_file"))) == ("reading", None, None)
    assert progress.step_of("antigravity_cli", chunk(agy_tool(2, "edit_file")))[0] == "editing"
    assert progress.step_of("antigravity_cli", chunk(agy_tool(2, "write_file")))[0] == "editing"
    assert progress.step_of("antigravity_cli", chunk(agy_tool(2, "run_command")))[0] == "running_command"
    assert progress.step_of("antigravity_cli", chunk(agy_tool(2, "search_web")))[0] == "searching"
    # The fixture of the adapter tests: an agent response with its usage; a step seen twice is counted once.
    fixture = chunk(*(json.dumps(event) for event in (
        init_event(), agy_step(1, usage=STEP_A), agy_step(1, usage=STEP_A), agy_step(3, usage=STEP_B))))
    assert progress.step_of("antigravity_cli", fixture) == ("writing_answer", 9294 + 2211, 713 + 157)
    assert progress.step_of("antigravity_cli", chunk(json.dumps(result_event()))) == (None, None, None)


def test_codex_steps_come_from_the_item_type_of_the_fixture_streams_and_carry_no_tokens():
    assert progress.step_of("codex_cli", chunk(*codex_stream("done"))) == ("writing_answer", None, None)
    assert progress.step_of("codex_cli", chunk(*codex_stream(None))) == ("running_command", None, None)
    assert progress.step_of("codex_cli", chunk(*codex_stream(None)[:3])) == ("thinking", None, None)
    assert progress.step_of("codex_cli", chunk(codex_item("item.started", "command_execution",
                                                          command=COMMAND_MARK))) == ("running_command", None, None)
    # Codex reads files with commands: it never gives «reading». Item types not seen in a capture give «unknown».
    assert progress.step_of("codex_cli", chunk(codex_item("item.started", "file_change")))[0] == "unknown"
    assert progress.step_of("codex_cli", chunk(codex_item("item.started", "web_search")))[0] == "unknown"


# --------------------------------------------------------------------------- criterion 3: only the code, never the text

def test_an_unknown_tool_name_gives_unknown_and_never_the_name():
    assert progress.step_of("copilot_cli", chunk(copilot_tool(TOOL_MARK))) == ("unknown", None, None)
    assert progress.step_of("antigravity_cli", chunk(agy_tool(4, TOOL_MARK)))[0] == "unknown"
    assert progress.step_of("codex_cli", chunk(codex_item("item.completed", TOOL_MARK)))[0] == "unknown"
    for odd in ([1], {"a": 1}, None, 7):          # not a name at all: still a code of the list, never an error
        assert progress.step_of("copilot_cli", chunk(copilot_tool(odd)))[0] == "unknown"


def test_a_piece_with_a_path_a_command_a_prompt_and_a_forged_line_gives_only_the_code():
    clock = Clock()
    pieces = {
        "copilot_cli": chunk(
            "ype\":\"tool.execution_start\",\"data\":{\"toolName\":\"view\"}}",          # cut at the head of the probe
            copilot_tool("powershell", {"command": COMMAND_MARK, "path": PATH_MARK}),
            copilot_delta("assistant.message_delta", PROMPT_MARK + "\n" + FORGED_MARK),
            "not json " + PROMPT_MARK, FORGED_MARK, '{"broken": "' + TOOL_MARK),
        "antigravity_cli": chunk(agy_tool(1, "run_command", usage=STEP_A), agy_tool(2, TOOL_MARK),
                                 "plain text " + PROMPT_MARK),
        "codex_cli": chunk(codex_item("item.started", "command_execution", command=COMMAND_MARK + " " + PATH_MARK),
                           codex_item("item.completed", "agent_message", text=PROMPT_MARK + "\n" + FORGED_MARK)),
    }
    expected = {"copilot_cli": "unknown", "antigravity_cli": "unknown", "codex_cli": "writing_answer"}
    for adapter_id, text in pieces.items():
        code = progress.step_of(adapter_id, text)[0]
        assert code == expected[adapter_id]
        payload = tracker(adapter_id, clock).observe(text)
        assert payload is not None and payload["step"] == code
        assert_clean(payload)


def test_tokens_are_integers_up_to_one_billion_or_null():
    def usage(inp, out):
        return {"input_tokens": inp, "output_tokens": out}

    for bad in (-1, True, 1.5, "12", 1_000_000_001, None):
        text = chunk(json.dumps(agy_step(1, usage=usage(bad, 5))))
        assert progress.step_of("antigravity_cli", text) == ("writing_answer", None, 5), bad
    huge = chunk(json.dumps(agy_step(1, usage=usage(900_000_000, 1))), json.dumps(agy_step(2, usage=usage(900_000_000, 1))))
    assert progress.step_of("antigravity_cli", huge) == ("writing_answer", None, 2)      # the sum is out of range: null
    biggest = tracker("antigravity_cli", Clock())
    payload = biggest.observe(chunk(json.dumps(agy_step(1, usage=usage(1_000_000_000, 1_000_000_000)))))
    assert payload["tokens_in"] == payload["tokens_out"] == 1_000_000_000
    assert_clean(payload)
    for nothing in ("", None, 12, b"{}"):
        assert progress.step_of("copilot_cli", nothing) == (None, None, None)


# --------------------------------------------------------------------------- criterion 4: how often

def test_ten_steps_in_three_seconds_give_at_most_two_progress_events():
    clock = Clock()
    watch = tracker("codex_cli", clock)
    kinds = ("reasoning", "command_execution", "agent_message")
    lines, written = [], []
    for index in range(10):
        clock.now += 0.3
        lines.append(codex_item("item.started", kinds[index % 3]))
        payload = watch.observe(chunk(*lines))
        if payload is not None:
            written.append(payload)
    assert 1 <= len(written) <= 2 and written[0]["step"] == "thinking"


def test_after_five_seconds_only_a_new_step_or_tokens_that_moved_over_ten_percent_are_written():
    clock = Clock()
    watch = tracker("antigravity_cli", clock, attempt=2)
    first = chunk(agy_tool(1, "read_file", usage={"input_tokens": 1000, "output_tokens": 100}))
    assert watch.observe(first) == {"attempt": 2, "step": "reading", "tokens_in": 1000, "tokens_out": 100,
                                    "elapsed_seconds": 0.0}
    clock.now += 6
    assert watch.observe(first) is None                                          # nothing changed
    small = first + chunk(agy_tool(2, "read_file", usage={"input_tokens": 50, "output_tokens": 5}))
    assert watch.observe(small) is None                                          # 5 % more: not worth an event
    clock.now += 6
    more = small + chunk(agy_tool(3, "read_file", usage={"input_tokens": 100, "output_tokens": 10}))
    moved = watch.observe(more)
    assert moved is not None and (moved["step"], moved["tokens_in"], moved["tokens_out"]) == ("reading", 1150, 115)
    clock.now += 1
    edit = more + chunk(agy_tool(4, "edit_file"))
    assert watch.observe(edit) is None                                           # a new step, but within 5 s
    clock.now += 4
    later = watch.observe(edit)
    assert later is not None and later["step"] == "editing" and later["elapsed_seconds"] == 17.0


def test_an_attempt_writes_at_most_three_hundred_progress_events():
    clock = Clock()
    watch = tracker("copilot_cli", clock)
    tools = ("view", "powershell")
    written = 0
    for index in range(400):
        clock.now += 5
        if watch.observe(chunk(copilot_tool(tools[index % 2]), line(type="noise", n=index))) is not None:
            written += 1
    assert written == 300


def test_waiting_approval_comes_from_the_attention_and_the_step_comes_back_after():
    clock = Clock()
    watch = tracker("copilot_cli", clock)
    view = chunk(copilot_tool("view"))
    assert watch.observe(view, None)["step"] == "reading"
    clock.now += 5
    assert watch.observe(view, "approval_pending")["step"] == "waiting_approval"
    clock.now += 5
    assert watch.observe(view, "stalled")["step"] == "reading"                 # a stall is not a step
    # Before any step of the output, the approval alone is a step too.
    other = tracker("codex_cli", clock)
    assert other.observe("", "approval_pending")["step"] == "waiting_approval"
    assert tracker("codex_cli", clock).observe("", None) is None


def test_the_same_piece_is_not_read_twice(monkeypatch):
    calls = []
    real = progress._scan

    def counting(adapter_id, text):
        calls.append(adapter_id)
        return real(adapter_id, text)

    monkeypatch.setattr(progress, "_scan", counting)
    clock = Clock()
    watch = tracker("codex_cli", clock)
    text = chunk(codex_item("item.started", "reasoning"))
    watch.observe(text)
    clock.now += 6
    watch.observe(text)
    watch.observe(text + chunk(codex_item("item.started", "agent_message")))
    assert len(calls) == 2


def test_the_module_is_pure():
    """No database, no file, no network, no process: only the standard library pieces it needs."""
    source = Path(progress.__file__).read_text(encoding="utf-8")
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add("." * node.level + (node.module or ""))
    assert imported <= {"__future__", "json", "time", "collections.abc", "typing"}, imported
    assert "open(" not in source and "sqlite" not in source


# --------------------------------------------------------------------------- criteria 5 and 6: through the service

@pytest.fixture
def timed(world):
    """The world of the executor tests with a program that prints its lines over time (``timed``: pause, line)."""
    world.fake.script.write_text(TIMED_CLI, encoding="utf-8")
    world.services.executors._session_activity = lambda adapter, session_id: None    # no local session files are read
    return world


def progress_events(services, task_id: str) -> list[dict]:
    return [event for event in services.tasks.events(task_id=task_id) if event["type"] == "executor.progress"]


def ten_codex_steps() -> list[list]:
    kinds = ("reasoning", "command_execution", "agent_message")
    return [[0.3, codex_item("item.started", kinds[index % 3], command=COMMAND_MARK + " " + PATH_MARK,
                             text=PROMPT_MARK)] for index in range(10)]


def test_with_the_policy_off_a_codex_run_writes_progress_at_most_twice_for_ten_steps_in_three_seconds(timed):
    services = timed.services
    assert services.executors.availability is None                            # the synchronous path
    timed.fake.set("codex", timed=ten_codex_steps(), stdout=codex_out())

    out = services.executors.run_task("T1", "codex_cli")

    assert out["outcome"] == "submitted", out
    events = progress_events(services, "T1")
    assert 1 <= len(events) <= 2, event_types(services, "T1")
    for event in events:
        assert event["ref"] == "codex_cli" and event["actor"] == "system:watcher" and event["task_id"] == "T1"
        assert event["payload"]["attempt"] == 1
        assert_clean(event["payload"])
    sequence = event_types(services, "T1")
    assert sequence.index("executor.progress") > sequence.index("task.started")
    assert max(i for i, name in enumerate(sequence) if name == "executor.progress") < sequence.index(
        "executor.attempt_finished")
    assert "executor.heartbeat" not in sequence                               # the heartbeat stays background only
    assert "Summarize the module" not in json.dumps(events)


def test_no_progress_event_of_a_copilot_run_holds_a_path_a_command_a_tool_name_or_the_prompt(timed, monkeypatch):
    monkeypatch.setattr(progress, "MIN_INTERVAL_SECONDS", 0.0)                 # one event per watch tick that changed
    services = timed.services
    lines = [copilot_tool("view", {"path": PATH_MARK}),
             copilot_tool("powershell", {"command": COMMAND_MARK}),
             copilot_tool(TOOL_MARK, {"path": PATH_MARK}),
             copilot_delta("assistant.message_delta", PROMPT_MARK + "\n" + FORGED_MARK)]
    timed.fake.set("copilot", timed=[[1.1, text] for text in lines], stdout=copilot_out())

    out = services.executors.run_task("T1", "copilot_cli", model="gpt-6-luna")

    assert out["outcome"] == "submitted", out
    events = progress_events(services, "T1")
    assert len(events) >= 2, event_types(services, "T1")
    for event in events:
        assert_clean(event["payload"])
        assert event["ref"] == "copilot_cli"
    assert {event["payload"]["step"] for event in events} <= {"reading", "running_command", "unknown", "writing_answer"}
    rows = json.dumps(events)                                                  # the whole rows: cause, ref and payload
    for mark in MARKS:
        assert mark not in rows, mark


def test_with_the_policy_on_the_heartbeat_keeps_its_four_fields_and_the_progress_comes_apart(timed, monkeypatch):
    monkeypatch.setattr(availability, "MIN_MAX_WAIT_SECONDS", 0.1)
    monkeypatch.setattr(availability, "MIN_HEARTBEAT_SECONDS", 0.1)
    services = timed.services
    services.executors.availability = AvailabilityPolicy(enabled=True, max_wait_seconds=0.3, heartbeat_seconds=0.2)
    timed.fake.set("codex", timed=ten_codex_steps(), stdout=codex_out())
    try:
        assert services.executors.run_task("T1", "codex_cli")["outcome"] == "running"
        assert services.executors.background.join(30), "the background attempt did not end in time"
    finally:
        services.executors.background.shutdown(10)

    beats = [event for event in services.tasks.events(task_id="T1") if event["type"] == "executor.heartbeat"]
    assert beats, event_types(services, "T1")
    for beat in beats:
        assert set(beat["payload"]) == HEARTBEAT_KEYS                         # unchanged: no step, no tokens
    events = progress_events(services, "T1")
    assert 1 <= len(events) <= 2, event_types(services, "T1")                # watch ticks every 0.1 s, events every 5 s
    for event in events:
        assert_clean(event["payload"])
    assert services.tasks.get_task("T1")["state"] == "submitted"


def test_a_claude_run_has_no_live_step(world, monkeypatch):
    built = []
    real = progress.ProgressTracker

    def spy(*args, **kwargs):
        built.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(progress, "ProgressTracker", spy)
    world.services.executors._session_activity = lambda adapter, session_id: None
    world.fake.set("claude", sleep=1.3, stdout=claude_out())

    out = world.services.executors.run_task("T1", "claude_cli")

    assert out["outcome"] == "submitted", out
    assert built == [] and progress_events(world.services, "T1") == []


def test_progress_is_written_only_while_the_task_runs_in_that_attempt(world):
    services = world.services
    payload = {"attempt": 1, "step": "reading", "tokens_in": None, "tokens_out": None, "elapsed_seconds": 1.0}
    assert services.executors._write_progress("T1", 1, "codex_cli", payload) is False       # ready, not running
    services.tasks.transition("T1", "claim", actor="executor:codex_cli")
    running = services.tasks.transition("T1", "start", actor="executor:codex_cli")
    assert services.executors._write_progress("T1", running["attempt"] + 1, "codex_cli", payload) is False
    assert services.executors._write_progress("T1", running["attempt"], "codex_cli", payload) is True
    (event,) = progress_events(services, "T1")
    assert event["payload"] == payload and event["ref"] == "codex_cli" and event["actor"] == "system:watcher"


def test_the_contract_docstring_names_the_event_and_what_it_never_carries():
    doc = executor_module.__doc__
    assert "executor.progress" in doc and "UX-T17a" in doc
    start = doc.index("Live step")
    paragraph = doc[start:doc.index("\n\n", start)]
    for word in ("prompt", "output", "path", "command", "tool name", "5 s", "300"):
        assert word in paragraph, word
