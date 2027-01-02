"""Workflow steps that declare tools invoke them through ToolInvoker in the real engine (CAP-T02/T19 wiring)."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import pytest
import yaml

from multiagent.bootstrap import build_system
from multiagent.config import Settings
from multiagent.contracts import PipelineMode, RunStatus, SocialPostRequest
from multiagent.call_guards import Pause
from multiagent.document_actions import ActionKind
from multiagent.errors import BudgetExceeded
from multiagent.run_request import OPERATING_MODE_SET
from multiagent.services.runs import pending_tool_approval
from multiagent.tools.kept_results import calls_started
from multiagent.tools.contracts import (EffectDecl, ImpactClass, InvocationKind, SchemaRef, ToolExecutionError,
                                        ToolSpec)
from multiagent.tasks.envelopes import envelope_sha256
from multiagent.workflow_validation import WorkflowDefinitionError
from multiagent.workflows import WorkflowCatalog


def _settings(tmp_path: Path) -> Settings:
    return Settings(_env_file=None, local_dir=tmp_path / "local", data_dir=tmp_path / "data",
                    db_path=tmp_path / "data" / "multiagent.db", runs_dir=tmp_path / "data" / "runs",
                    assets_dir=tmp_path / "data" / "assets", worker_enabled=False, gemini_api_key="",
                    openai_api_key="", openai_enabled=False)


def _system(tmp_path: Path, tools_by_step: dict[str, list[dict]]):
    settings = _settings(tmp_path)
    system = build_system(settings, dry_run=True)
    folder = tmp_path / "workflows"
    folder.mkdir()
    source = Path(settings.workflows_dir) / "social_post_full.yaml"
    document = yaml.safe_load(source.read_text(encoding="utf-8"))
    for step in document["steps"]:
        if step["id"] in tools_by_step:
            step["tools"] = tools_by_step[step["id"]]
    (folder / "social_post_full.yaml").write_text(yaml.safe_dump(document, allow_unicode=True), encoding="utf-8")
    system.engine.workflows = WorkflowCatalog(settings, workflows_dir=folder)
    return system


def _start(system):
    run = system.run_service.create_social_post(SocialPostRequest(
        project_name="tools-wiring", objective="Create an educational post", topic="KNX",
        pipeline_mode=PipelineMode.FULL))
    system.worker.process_once()
    return system.run_service.get(run["id"])


def _kinds(state, prefix="tool_"):
    return [event["event_type"] for event in state["events"] if event["event_type"].startswith(prefix)]


def test_a_read_tool_runs_in_the_step_and_its_result_reaches_the_prompt(tmp_path):
    system = _system(tmp_path, {"strategy": [{"tool": "mock.echo", "arguments": {"text": "${topic}"}}]})
    state = _start(system)
    assert state["status"] == RunStatus.WAITING_HUMAN.value and state["waiting_reason"] == "review"
    assert _kinds(state) == ["tool_call_requested", "tool_call_completed"]
    completed = next(e for e in state["events"] if e["event_type"] == "tool_call_completed")
    assert completed["payload"]["tool_id"] == "mock.echo" and completed["payload"]["step_id"] == "strategy"


def test_a_write_tool_pauses_for_tool_approval_and_runs_once_after_the_person_approves(tmp_path):
    system = _system(tmp_path, {"create": [{"tool": "mock.note_write",
                                            "arguments": {"target": "notes/post.txt", "text": "${topic}"}}]})
    state = _start(system)
    assert state["status"] == RunStatus.WAITING_HUMAN.value and state["waiting_reason"] == "tool_approval"
    pending = pending_tool_approval(state)
    assert pending["tool_id"] == "mock.note_write"
    assert "tool_call_completed" not in _kinds(state)
    approved = system.run_service.approve(state["id"], permission_request_id=pending["permission_request_id"],
                                          person=True)
    assert approved["status"] == RunStatus.QUEUED.value
    system.worker.process_once()
    state = system.run_service.get(state["id"])
    assert state["status"] == RunStatus.WAITING_HUMAN.value and state["waiting_reason"] == "review"
    kinds = _kinds(state)
    assert kinds.count("tool_call_completed") == 1 and "tool_approval_released" in kinds
    assert system.run_service.approve(state["id"])["status"] == RunStatus.COMPLETED.value


def test_rejecting_the_tool_call_fails_the_run_without_running_it(tmp_path):
    system = _system(tmp_path, {"create": [{"tool": "mock.note_write",
                                            "arguments": {"target": "notes/post.txt", "text": "x"}}]})
    state = _start(system)
    system.run_service.reject(state["id"], feedback="no")
    state = system.run_service.get(state["id"])
    assert state["status"] == RunStatus.FAILED.value and "tool_call_completed" not in _kinds(state)


def test_a_capability_is_resolved_by_select_tool(tmp_path):
    schema = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"],
              "additionalProperties": False}
    ref = lambda name: SchemaRef(schema_id=name, json_schema=schema, sha256=envelope_sha256(schema))
    system = _system(tmp_path, {"strategy": [{"capability": "text.upper", "arguments": {"text": "knx"}}]})
    system.tool_registry.register(
        ToolSpec(tool_id="demo.upper", version=1, title="Upper", invocation=InvocationKind.LOCAL,
                 impacts=frozenset({ImpactClass.READ}), capabilities=frozenset({"text.upper"}),
                 input_schema=ref("demo.upper.input/1"), output_schema=ref("demo.upper.output/1"),
                 declared_by="builtin"),
        lambda arguments, context, *, should_cancel: {"text": arguments["text"].upper()})
    state = _start(system)
    completed = [e for e in state["events"] if e["event_type"] == "tool_call_completed"]
    assert [e["payload"]["tool_id"] for e in completed] == ["demo.upper"]


def test_an_unknown_tool_fails_the_run(tmp_path):
    system = _system(tmp_path, {"strategy": [{"tool": "mock.missing", "arguments": {}}]})
    state = _start(system)
    assert state["status"] == RunStatus.FAILED.value and "unknown_tool" in state["error"]


@pytest.mark.parametrize("entry", [{"arguments": {}}, {"tool": "mock.echo", "capability": "x.y"},
                                   {"tool": "mock.echo", "arguments": []}, {"tool": "mock.echo", "extra": 1}])
def test_malformed_tool_declarations_are_rejected_at_preflight(tmp_path, entry):
    system = _system(tmp_path, {"strategy": [entry]})
    with pytest.raises(WorkflowDefinitionError):
        system.engine.preflight("social_post_full")


# ---------- ORQ-T82: a step that runs again in the same attempt keeps what its tools already did ----------

SECRET = "value-only-the-tool-knows"


def _recorder(system, tool_id: str, *, impact: ImpactClass = ImpactClass.READ, during=None, version: int = 1) -> list[str]:
    """Register a tool that answers something new on every call; the list it returns has one item per real call."""
    calls: list[str] = []

    def ref(name, properties):
        schema = {"type": "object", "properties": {key: {"type": "string"} for key in properties},
                  "required": list(properties), "additionalProperties": False}
        return SchemaRef(schema_id=name, json_schema=schema, sha256=envelope_sha256(schema))

    def call(arguments, context, *, should_cancel):
        calls.append(arguments["target"])
        if during is not None:
            during(len(calls), should_cancel)
        return {"text": f"{SECRET} {tool_id} call {len(calls)}"}

    kind = {ImpactClass.WRITE: ActionKind.WRITE, ImpactClass.DESTRUCTIVE: ActionKind.DESTRUCTIVE}.get(impact)
    system.tool_registry.register(
        ToolSpec(tool_id=tool_id, version=version, title=tool_id, invocation=InvocationKind.LOCAL,
                 impacts=frozenset({impact}),
                 effects=(EffectDecl(kind=kind, target_from="/target"),) if kind is not None else (),
                 input_schema=ref(f"{tool_id}.input/1", ["target"]), output_schema=ref(f"{tool_id}.output/1", ["text"]),
                 declared_by="builtin"), call)
    return calls


def _prompts(system, monkeypatch) -> list[str]:
    """Every prompt the engine hands to the router, in order."""
    seen: list[str] = []
    execute = system.engine.router.execute

    def spy(**kwargs):
        seen.append(kwargs["prompt"])
        return execute(**kwargs)

    monkeypatch.setattr(system.engine.router, "execute", spy)
    return seen


def _create(system, *, mode: str | None = None):
    run = system.run_service.create_social_post(SocialPostRequest(
        project_name="tools-wiring", objective="Create an educational post", topic="KNX",
        pipeline_mode=PipelineMode.FULL))
    if mode is not None:
        system.store.db.log_event(run["id"], OPERATING_MODE_SET, {"mode": mode, "source": "run"})
    return run["id"]


def _advance(system, run_id: str):
    assert system.worker.process_once()
    return system.run_service.get(run_id)


def _approve_call(system, state):
    assert state["waiting_reason"] == "tool_approval", state["error"]
    pending = pending_tool_approval(state)
    system.run_service.approve(state["id"], permission_request_id=pending["permission_request_id"], person=True)
    return pending


def _call(tool_id: str, target: str = "notes/a.txt") -> dict:
    return {"tool": tool_id, "arguments": {"target": target}}


def _kept(system, run_id: str) -> list[Path]:
    """What is kept of the run, wherever it is: every system of these tests has its own data folder and one run."""
    return sorted(system.settings.data_dir.rglob("tr_*.json"))


def test_approving_a_later_tool_does_not_call_the_earlier_one_again(tmp_path, monkeypatch):
    system = _system(tmp_path, {"design": [_call("demo.lookup"), _call("demo.write")]})
    lookups, writes = _recorder(system, "demo.lookup"), _recorder(system, "demo.write", impact=ImpactClass.WRITE)
    prompts = _prompts(system, monkeypatch)
    run_id = _create(system)
    _approve_call(system, _advance(system, run_id))
    state = _advance(system, run_id)
    assert state["waiting_reason"] == "review", state["error"]
    assert (len(lookups), len(writes)) == (1, 1)
    assert "demo.lookup call 1" in prompts[-1] and "demo.write call 1" in prompts[-1]


def test_two_calls_that_need_a_person_ask_once_each(tmp_path):
    system = _system(tmp_path, {"design": [_call("demo.write", "notes/a.txt"), _call("demo.write", "notes/b.txt")]})
    writes = _recorder(system, "demo.write", impact=ImpactClass.WRITE)
    run_id = _create(system)
    asked = []
    for _ in range(2):
        asked.append(_approve_call(system, _advance(system, run_id))["permission_request_id"])
    state = _advance(system, run_id)
    assert state["waiting_reason"] == "review", state["error"]
    assert writes == ["notes/a.txt", "notes/b.txt"] and len(set(asked)) == 2


def test_an_automatic_write_is_not_repeated_when_a_later_call_waits_for_a_person(tmp_path, monkeypatch):
    """Autonomous mode writes without asking, so before ORQ-T82 the approval of the next call wrote twice."""
    system = _system(tmp_path, {"design": [_call("demo.write"), _call("demo.erase")]})
    writes = _recorder(system, "demo.write", impact=ImpactClass.WRITE)
    erased = _recorder(system, "demo.erase", impact=ImpactClass.DESTRUCTIVE)
    run_id = _create(system, mode="autonomous")
    _approve_call(system, _advance(system, run_id))
    state = _advance(system, run_id)
    assert state["waiting_reason"] == "review", state["error"]
    assert (len(writes), len(erased)) == (1, 1)


def test_the_prompt_after_an_approval_is_the_one_of_a_run_that_never_paused(tmp_path, monkeypatch):
    def prompt_of(folder: Path, mode: str | None) -> str:
        folder.mkdir()
        system = _system(folder, {"design": [_call("demo.lookup"), _call("demo.write")]})
        _recorder(system, "demo.lookup"), _recorder(system, "demo.write", impact=ImpactClass.WRITE)
        prompts = _prompts(system, monkeypatch)
        run_id = _create(system, mode=mode)
        state = _advance(system, run_id)
        if mode is None:
            _approve_call(system, state)
            state = _advance(system, run_id)
        assert state["waiting_reason"] == "review", state["error"]
        return re.sub(r"tr_[0-9a-f]{24}", "<call>", prompts[-1])      # the call id names the run

    assert prompt_of(tmp_path / "paused", None) == prompt_of(tmp_path / "straight", "autonomous")


def test_the_kept_result_stays_out_of_the_run_and_goes_when_the_step_ends(tmp_path):
    system = _system(tmp_path, {"design": [_call("demo.lookup"), _call("demo.write")]})
    _recorder(system, "demo.lookup"), _recorder(system, "demo.write", impact=ImpactClass.WRITE)
    run_id = _create(system)
    state = _advance(system, run_id)
    kept = _kept(system, run_id)
    assert len(kept) == 1 and SECRET in kept[0].read_text(encoding="utf-8")
    assert SECRET not in json.dumps(state, default=str)               # events, steps and artifacts of the run
    _approve_call(system, state)
    state = _advance(system, run_id)
    assert state["waiting_reason"] == "review" and SECRET not in json.dumps(state, default=str)
    assert _kept(system, run_id) == []


@pytest.mark.parametrize("ending", ["reject", "cancel"])
def test_the_kept_result_goes_when_a_person_ends_the_run_while_it_waits(tmp_path, ending):
    system = _system(tmp_path, {"design": [_call("demo.lookup"), _call("demo.write")]})
    _recorder(system, "demo.lookup"), _recorder(system, "demo.write", impact=ImpactClass.WRITE)
    run_id = _create(system)
    _advance(system, run_id)
    assert len(_kept(system, run_id)) == 1
    getattr(system.run_service, ending)(run_id)
    assert _kept(system, run_id) == []


def _waiting_with_a_kept_result(tmp_path):
    system = _system(tmp_path, {"design": [_call("demo.lookup"), _call("demo.write")]})
    _recorder(system, "demo.lookup"), _recorder(system, "demo.write", impact=ImpactClass.WRITE)
    run_id = _create(system)
    _advance(system, run_id)
    assert len(_kept(system, run_id)) == 1
    return system, run_id


@pytest.mark.parametrize("status", ["completed", "failed", "rejected", "cancelled"])
def test_the_kept_result_of_a_run_that_ended_anywhere_else_goes_with_the_next_turn_of_the_worker(tmp_path, status):
    """Another window, an expired approval or a secret that was refused end a run without its engine."""
    system, run_id = _waiting_with_a_kept_result(tmp_path)
    assert not system.worker.process_once()
    assert len(_kept(system, run_id)) == 1                 # it still waits: it will need it
    system.store.update_run(run_id, status=status)
    assert not system.worker.process_once()
    assert _kept(system, run_id) == []
    assert [item for item in system.settings.data_dir.rglob("*") if run_id in item.name] == [
        system.settings.runs_dir / run_id]


def test_what_cannot_be_dropped_never_stops_the_worker(tmp_path, monkeypatch):
    system, run_id = _waiting_with_a_kept_result(tmp_path)

    def broken():
        raise OSError("the folder cannot be read")

    monkeypatch.setattr(system.backend, "drop_kept_tool_results", broken)
    other = _create(system)
    assert system.worker.process_once() and system.run_service.get(other)["status"] != RunStatus.QUEUED.value


def test_a_cancelled_run_that_nobody_was_running_leaves_nothing_kept(tmp_path):
    def die(number, should_cancel):
        raise _ProcessDied

    system = _system(tmp_path, {"design": [_call("demo.lookup"), _call("demo.cut")]})
    _recorder(system, "demo.lookup"), _recorder(system, "demo.cut", during=die)
    run_id = _create(system)
    with pytest.raises(_ProcessDied):
        system.worker.process_once()
    system.run_service.cancel(run_id)
    system.store.update_run(run_id, heartbeat_at="")
    assert len(_kept(system, run_id)) == 1
    assert not system.worker.process_once()
    assert system.run_service.get(run_id)["status"] == RunStatus.CANCELLED.value and _kept(system, run_id) == []


def test_a_summary_that_cannot_be_written_does_not_leave_the_kept_result_behind(tmp_path, monkeypatch):
    def cancel(number, should_cancel):
        system.run_service.cancel(run_id)
        monkeypatch.setattr(system.engine.artifacts, "write_summary", refuse)

    def refuse(run):
        raise OSError("the disk is full")

    system = _system(tmp_path, {"design": [_call("demo.lookup"), _call("demo.slow")]})
    _recorder(system, "demo.lookup"), _recorder(system, "demo.slow", during=cancel)
    run_id = _create(system)
    assert system.worker.process_once()
    assert system.store.get_run(run_id)["status"] == RunStatus.CANCELLED.value and _kept(system, run_id) == []


def _out_of_time_after_the_tools(tmp_path, monkeypatch):
    """The step read what it needed and then had no time left for its model: what waits for the person is the step before."""
    system = _system(tmp_path, {"design": [_call("demo.lookup")]})
    lookups, prompts = _recorder(system, "demo.lookup"), _prompts(system, monkeypatch)
    run_id, execute = _create(system), system.engine.router.execute

    def out_of_time(**kwargs):
        if SECRET in kwargs["prompt"]:
            raise BudgetExceeded("max_run_seconds reached")
        return execute(**kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(system.engine.router, "execute", out_of_time)
        state = _advance(system, run_id)
    assert (state["waiting_reason"], state["waiting_step"]) == ("budget_exhausted", "create")
    assert len(lookups) == len(_kept(system, run_id)) == 1
    return system, run_id, lookups, prompts


def test_approving_a_run_that_ran_out_of_time_leaves_nothing_kept(tmp_path, monkeypatch):
    system, run_id, _, _ = _out_of_time_after_the_tools(tmp_path, monkeypatch)
    assert system.run_service.approve(run_id)["status"] == RunStatus.COMPLETED.value
    assert _kept(system, run_id) == []


@pytest.mark.parametrize("deleted", [True, False])
def test_a_correction_of_the_step_before_makes_the_tools_read_again(tmp_path, monkeypatch, deleted):
    """The step that was reading keeps its attempt number, but what it read belongs to the text before the correction.
    Windows does not delete a file that another program has open, and then what was read is still there."""
    system, run_id, lookups, prompts = _out_of_time_after_the_tools(tmp_path, monkeypatch)
    if not deleted:
        monkeypatch.setattr("multiagent.tools.kept_results.shutil.rmtree", lambda *args, **kwargs: None)
    system.run_service.changes(run_id, "Shorter")
    state = _advance(system, run_id)
    assert (state["waiting_step"], state["waiting_attempt"]) == ("design", 1), state["error"]
    assert len(lookups) == 2 and "demo.lookup call 2" in prompts[-1] and "demo.lookup call 1" not in prompts[-1]


@pytest.mark.parametrize("damage", ["missing", "cut", "not_json", "other_output", "other_arguments", "a_folder"])
def test_a_kept_result_that_cannot_be_trusted_means_reading_again(tmp_path, monkeypatch, damage):
    system = _system(tmp_path, {"design": [_call("demo.lookup"), _call("demo.write")]})
    lookups = _recorder(system, "demo.lookup")
    _recorder(system, "demo.write", impact=ImpactClass.WRITE)
    prompts = _prompts(system, monkeypatch)
    run_id = _create(system)
    state = _advance(system, run_id)
    _damage(_kept(system, run_id)[0], damage)
    _approve_call(system, state)
    state = _advance(system, run_id)
    assert state["waiting_reason"] == "review", state["error"]
    assert len(lookups) == 2 and "demo.lookup call 2" in prompts[-1]


def _damage(path: Path, damage: str) -> None:
    text = path.read_text(encoding="utf-8")
    path.unlink()
    if damage == "a_folder":
        path.mkdir()
    elif damage != "missing":
        document = json.loads(text)
        if damage == "other_output":
            document["result"]["output"]["text"] = "changed by hand"
        elif damage == "other_arguments":
            document["arguments_sha256"] = "0" * 64
        path.write_text({"cut": text[:-20], "not_json": "\x00" * 40}.get(damage, json.dumps(document)), encoding="utf-8")


@pytest.mark.parametrize("damage", ["missing", "other_output"])
def test_a_write_whose_kept_result_is_lost_is_repeated_only_if_a_person_says_so(tmp_path, damage):
    """Reading again is harmless, writing again may not be: even the autonomous mode asks before that call."""
    system = _system(tmp_path, {"design": [_call("demo.write"), _call("demo.erase")]})
    writes = _recorder(system, "demo.write", impact=ImpactClass.WRITE)
    erased = _recorder(system, "demo.erase", impact=ImpactClass.DESTRUCTIVE)
    run_id = _create(system, mode="autonomous")
    state = _advance(system, run_id)
    _damage(_kept(system, run_id)[0], damage)
    _approve_call(system, state)
    state = _advance(system, run_id)
    assert len(writes) == 1
    assert _approve_call(system, state)["tool_id"] == "demo.write"
    state = _advance(system, run_id)                      # the approval of the other call was not spent meanwhile
    assert state["waiting_reason"] == "review", state["error"]
    assert (len(writes), len(erased)) == (2, 1)


def test_the_person_is_told_when_the_call_may_be_done_already(tmp_path):
    system = _system(tmp_path, {"design": [_call("demo.write"), _call("demo.erase")]})
    _recorder(system, "demo.write", impact=ImpactClass.WRITE), _recorder(system, "demo.erase", impact=ImpactClass.DESTRUCTIVE)
    run_id = _create(system, mode="autonomous")
    state = _advance(system, run_id)
    assert (pending_tool_approval(state)["tool_id"], pending_tool_approval(state)["maybe_done"]) == ("demo.erase", False)
    _damage(_kept(system, run_id)[0], "missing")
    _approve_call(system, state)
    state = _advance(system, run_id)
    assert (pending_tool_approval(state)["tool_id"], pending_tool_approval(state)["maybe_done"]) == ("demo.write", True)


def _reorder(system, tools: list[dict]) -> None:
    path = system.engine.workflows.workflows_dir / "social_post_full.yaml"
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    next(step for step in document["steps"] if step["id"] == "design")["tools"] = tools
    path.write_text(yaml.safe_dump(document, allow_unicode=True), encoding="utf-8")


@pytest.mark.parametrize("change", ["another_version", "another_position"])
def test_a_write_already_done_is_known_even_if_the_tool_or_the_step_changed_meanwhile(tmp_path, change):
    """Its kept result no longer fits the call, but the effect is the same one: a person decides."""
    system = _system(tmp_path, {"design": [_call("demo.write"), _call("demo.erase")]})
    writes = _recorder(system, "demo.write", impact=ImpactClass.WRITE)
    _recorder(system, "demo.erase", impact=ImpactClass.DESTRUCTIVE), _recorder(system, "demo.lookup")
    run_id = _create(system, mode="autonomous")
    state = _advance(system, run_id)
    if change == "another_version":
        again = _recorder(system, "demo.write", impact=ImpactClass.WRITE, version=2)
    else:
        again = writes
        _reorder(system, [_call("demo.lookup"), _call("demo.write"), _call("demo.erase")])
    _approve_call(system, state)
    state = _advance(system, run_id)
    assert (state["waiting_reason"], pending_tool_approval(state)["tool_id"]) == ("tool_approval", "demo.write")
    assert len(writes) == 1 and (again is writes or again == [])


def test_the_same_write_declared_twice_is_not_taken_for_a_repetition(tmp_path):
    system = _system(tmp_path, {"design": [_call("demo.write"), _call("demo.erase"), _call("demo.write")]})
    writes = _recorder(system, "demo.write", impact=ImpactClass.WRITE)
    _recorder(system, "demo.erase", impact=ImpactClass.DESTRUCTIVE)
    run_id = _create(system, mode="autonomous")
    _approve_call(system, _advance(system, run_id))
    state = _advance(system, run_id)
    assert state["waiting_reason"] == "review", (state["waiting_reason"], state["error"])
    assert len(writes) == 2


def _told(kind: str, place: str, sha: str = "one", *, step: str = "design", attempt: int = 1) -> dict:
    return {"event_type": kind, "payload": {"request_id": place, "tool_id": "demo.write", "arguments_sha256": sha,
                                            "step_id": step, "attempt": attempt}}


@pytest.mark.parametrize("told,started", [
    ([_told("tool_call_requested", "a"), _told("tool_call_completed", "a")], {"one": 1}),
    ([_told("tool_call_requested", "a"), _told("tool_call_failed", "a")], {"one": 1}),
    ([_told("tool_call_requested", "a")], {"one": 1}),                                           # cut in the middle
    ([_told("tool_call_requested", "a"), _told("tool_call_denied", "a")], {}),                   # it never got to run
    ([_told("tool_call_requested", "a")] * 2 + [_told("tool_call_completed", "a")], {"one": 1}),  # one place, tried twice
    ([_told("tool_call_requested", "a"), _told("tool_call_requested", "a", "two"), _told("tool_call_completed", "a", "two")],
     {"one": 1, "two": 1}),                                                                      # the workflow changed after the cut
    ([_told("tool_call_requested", "a"), _told("tool_call_requested", "a", "two"), _told("tool_call_denied", "a", "two")],
     {"one": 1}),
    ([_told("tool_call_requested", "a"), _told("tool_call_requested", "b")], {"one": 2}),        # the same call in two places
    ([_told("tool_call_requested", "a", step="create"), _told("tool_call_completed", "a", step="create")], {}),
    ([_told("tool_call_requested", "a", attempt=2), _told("tool_call_completed", "a", attempt=2)], {}),
], ids=["completed", "failed", "cut", "denied", "tried-twice", "another-call-there", "another-call-denied", "two-places", "another-step",
        "another-attempt"])
def test_only_the_calls_that_got_to_run_in_this_attempt_count_as_started(told, started):
    assert calls_started(told, step_id="design", attempt=1) == {("demo.write", sha): count for sha, count in started.items()}


def test_a_correction_runs_every_tool_again(tmp_path, monkeypatch):
    system = _system(tmp_path, {"design": [_call("demo.lookup"), _call("demo.write")]})
    lookups, writes = _recorder(system, "demo.lookup"), _recorder(system, "demo.write", impact=ImpactClass.WRITE)
    prompts = _prompts(system, monkeypatch)
    run_id = _create(system)
    _approve_call(system, _advance(system, run_id))
    assert _advance(system, run_id)["waiting_reason"] == "review"
    system.run_service.changes(run_id, "Make it shorter")
    _approve_call(system, _advance(system, run_id))
    state = _advance(system, run_id)
    assert (state["waiting_reason"], state["waiting_attempt"]) == ("review", 2)
    assert (len(lookups), len(writes)) == (2, 2)
    assert "demo.lookup call 2" in prompts[-1] and "demo.lookup call 1" not in prompts[-1]


class _ProcessDied(BaseException):
    """What a killed process looks like from inside: no handler of the engine may turn it into a failed run."""


def _restart(system, run_id: str) -> None:
    """The process died (``_ProcessDied`` came out of the worker) and another one takes the run."""
    system.store.update_run(run_id, heartbeat_at="")
    assert system.store.recover_running_runs("replacement-worker") == [run_id]


def test_a_restart_during_the_model_call_does_not_repeat_the_tools(tmp_path, monkeypatch):
    system = _system(tmp_path, {"design": [_call("demo.write")]})
    writes = _recorder(system, "demo.write", impact=ImpactClass.WRITE)
    run_id = _create(system, mode="autonomous")
    execute = system.engine.router.execute

    def die(**kwargs):
        if SECRET in kwargs["prompt"]:
            raise _ProcessDied
        return execute(**kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(system.engine.router, "execute", die)
        with pytest.raises(_ProcessDied):
            system.worker.process_once()
    assert len(writes) == 1
    _restart(system, run_id)
    state = _advance(system, run_id)
    assert state["waiting_reason"] == "review", state["error"]
    assert len(writes) == 1


@pytest.mark.parametrize("impact,again", [(ImpactClass.READ, 2), (ImpactClass.WRITE, 1)])
def test_a_call_cut_in_the_middle_is_repeated_by_itself_only_if_it_just_reads(tmp_path, impact, again):
    def die_once(number, should_cancel):
        if number == 1:
            raise _ProcessDied

    system = _system(tmp_path, {"design": [_call("demo.cut")]})
    calls = _recorder(system, "demo.cut", impact=impact, during=die_once)
    run_id = _create(system, mode="autonomous")
    with pytest.raises(_ProcessDied):
        system.worker.process_once()
    _restart(system, run_id)
    state = _advance(system, run_id)
    assert len(calls) == again
    if impact is ImpactClass.WRITE:                       # nobody knows whether it wrote: a person decides
        _approve_call(system, state)
        state = _advance(system, run_id)
    assert state["waiting_reason"] == "review", state["error"]
    assert len(calls) == 2


def test_a_write_that_failed_after_it_began_is_not_repeated_by_itself(tmp_path, monkeypatch):
    """It may have written before it failed, and the program ended before the run could end as failed."""
    def break_once(number, should_cancel):
        if number == 1:
            raise ToolExecutionError("demo_broke")

    system = _system(tmp_path, {"design": [_call("demo.half")]})
    calls = _recorder(system, "demo.half", impact=ImpactClass.WRITE, during=break_once)
    run_id = _create(system, mode="autonomous")

    def die(*args, **kwargs):
        raise _ProcessDied

    with monkeypatch.context() as patch:
        patch.setattr(system.store, "fail_active_run", die)
        with pytest.raises(_ProcessDied):
            system.worker.process_once()
    _restart(system, run_id)
    state = _advance(system, run_id)
    assert len(calls) == 1
    _approve_call(system, state)
    state = _advance(system, run_id)
    assert state["waiting_reason"] == "review", state["error"]
    assert len(calls) == 2


# ---------- ORQ-T82: a cancel reaches the tool that is running ----------

@pytest.mark.parametrize("ending", ["answers", "gives_up"])
def test_a_cancel_reaches_the_tool_that_is_running_and_ends_the_run_cancelled(tmp_path, ending):
    noticed: list[bool] = []

    def work_until_cancelled(number, should_cancel):
        system.run_service.cancel(run_id)                 # the person presses Cancel while the tool works
        deadline = time.monotonic() + 10
        while not should_cancel() and time.monotonic() < deadline:
            time.sleep(0.01)
        noticed.append(should_cancel())
        if ending == "gives_up":
            raise ToolExecutionError("demo_stopped")

    system = _system(tmp_path, {"design": [_call("demo.slow"), _call("demo.lookup")]})
    _recorder(system, "demo.slow", during=work_until_cancelled)
    lookups = _recorder(system, "demo.lookup")
    run_id = _create(system)
    state = _advance(system, run_id)
    assert noticed == [True]
    assert (state["status"], state["error"]) == (RunStatus.CANCELLED.value, "")
    kinds = [event["event_type"] for event in state["events"]]
    assert kinds.count("workflow_cancelled") == 1 and "workflow_failed" not in kinds
    assert lookups == [] and _kept(system, run_id) == []


def test_a_tool_that_asks_all_the_time_does_not_read_the_database_every_time(tmp_path, monkeypatch):
    opened: list[int] = []

    def ask_a_lot(number, should_cancel):
        connect, reads = system.store.db.connect, []
        with monkeypatch.context() as patch:
            patch.setattr(system.store.db, "connect", lambda: (reads.append(1), connect())[1])
            assert not any(should_cancel() for _ in range(5000))
        opened.append(len(reads))

    system = _system(tmp_path, {"design": [_call("demo.lines")]})
    _recorder(system, "demo.lines", during=ask_a_lot)
    assert _advance(system, _create(system))["waiting_reason"] == "review"
    assert opened[0] < 50


def test_a_cancel_just_before_a_call_has_to_wait_for_a_person_ends_the_run_cancelled(tmp_path, monkeypatch):
    system = _system(tmp_path, {"design": [_call("demo.write")]})
    writes = _recorder(system, "demo.write", impact=ImpactClass.WRITE)
    run_id = _create(system)
    hold = system.store.hold_tool_approval

    def cancelled_meanwhile(permission):
        system.run_service.cancel(run_id)
        return hold(permission)

    monkeypatch.setattr(system.store, "hold_tool_approval", cancelled_meanwhile)
    state = _advance(system, run_id)
    assert (state["status"], state["error"]) == (RunStatus.CANCELLED.value, "")
    assert writes == []


def test_a_cancel_just_before_a_guard_holds_the_call_ends_the_run_cancelled(tmp_path, monkeypatch):
    system = _system(tmp_path, {})
    run_id, enforce = _create(system), system.engine._enforce_call_verdict

    def cancelled_meanwhile(verdict, **call):
        system.run_service.cancel(run_id)
        return enforce(Pause(waiting_reason="content_review", message="Look at this first", guard="demo"), **call)

    monkeypatch.setattr(system.engine, "_enforce_call_verdict", cancelled_meanwhile)
    state = _advance(system, run_id)
    assert (state["status"], state["waiting_reason"]) == (RunStatus.CANCELLED.value, "")
    assert not [event for event in state["events"] if event["event_type"] == "call_paused"]
