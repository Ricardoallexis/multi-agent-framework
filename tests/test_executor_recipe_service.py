"""EXA-T21a, through the executor service: a recipe adapter in an injected registry (the pattern of the battery).

Two recipes run two fake CLIs (``tests/fixtures/recipe/fake_cli.py`` behind a launcher in ``tmp_path``): one reads its
prompt from a file and prints JSON, the other reads it on stdin and prints text. The service launches them like any
adapter; what is checked is that the task text reaches the CLI only through stdin or the prompt file, never an event
payload or the log, and that a profile never picks a recipe (its mode is ``manual``).
"""
from __future__ import annotations

import json
import logging
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from multiagent.config import Settings
from multiagent.executors import process
from multiagent.executors.defaults import recipe_adapters
from multiagent.executors.recipe import help_sha256, validate_recipe
from multiagent.executors.registry import ExecutorRegistry
from multiagent.routing.executor_capabilities import VerifiedOperatorContext
from multiagent.services import ApplicationServices, AssignmentServices, ServiceError
from multiagent.tasks.envelopes import TASK_RESULT_SCHEMA

FIXTURES = Path(__file__).parent / "fixtures" / "recipe"
FAKE_CLI = FIXTURES / "fake_cli.py"
HELP_JSON = (FIXTURES / "help_json_cli.txt").read_text(encoding="utf-8")
HELP_STDIN = (FIXTURES / "help_stdin_cli.txt").read_text(encoding="utf-8")
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
MARKER = "quokka-zebra-7781"
OBJECTIVE_LINES = (f"Summarize the invented module {MARKER} for the person.",
                   "Then name the three files the change would touch, one per line.")
OBJECTIVE = "\n".join(OBJECTIVE_LINES)
TASK_RESULT = {"schema": TASK_RESULT_SCHEMA, "base_commit": "", "patch": None, "summary": "Completed by a fake CLI.",
               "decisions": [], "contract_changes": "", "tests_not_run": [], "requests": []}
REAL_CLIS = {"copilot", "codex", "claude", "agy", "antigravity", "gemini"}


def make_launcher(folder: Path, name: str, spec: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        path = folder / f"{name}.cmd"
        path.write_bytes(f'@"{sys.executable}" "{FAKE_CLI}" "{spec}" %*\r\n'.encode())
    else:
        path = folder / name
        path.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE_CLI}" "{spec}" "$@"\n')
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


class Fake:
    def __init__(self, folder: Path, name: str):
        folder.mkdir(parents=True, exist_ok=True)
        self.spec = folder / f"{name}-spec.json"
        self.log = folder / f"{name}-calls.jsonl"
        self.program = make_launcher(folder / "bin", name, self.spec)
        self.respond()

    def respond(self, **spec) -> None:
        self.spec.write_text(json.dumps({"log": str(self.log), **spec}), encoding="utf-8")

    def calls(self) -> list[dict]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]


def evidence(scope: str, values: list[str], provenance: str) -> dict:
    return {"values": values, "source": "test", "provenance": provenance, "scope": scope, "observed_at": "2026-12-10"}


def file_recipe(program: Path) -> dict:
    return {"id": "recipe_fakeagent", "name": "Fake agent", "program": str(program),
            "argv": ["run", "--format", "json", {"if": "model", "args": ["--model", "{model}"]},
                     {"if": "effort", "args": ["--effort", "{effort}"]}, "--cwd", "{cwd}", "--prompt-file", "{task_file}"],
            "prompt": "file", "permission_args": {"read": ["--read-only"], "write": ["--allow-writes"]},
            "models": evidence("recipe_fakeagent", ["fake-model-1"], "person_declared"),
            "efforts": evidence("recipe_fakeagent", ["low", "high"], "cli_help"),
            "success": {"exit_codes": [0], "json_field": {"path": "status", "equals": "ok"}},
            "output": {"format": "json", "text_path": "result.text"},
            "usage": {"format": "json", "fields": {"input_tokens": "stats.in", "output_tokens": "stats.out"}},
            "help_sha256": help_sha256(HELP_JSON)}


def stdin_recipe(program: Path) -> dict:
    return {"id": "recipe_pipeagent", "name": "Pipe agent", "program": str(program),
            "argv": ["-q", {"if": "model", "args": ["--model", "{model}"]}], "prompt": "stdin",
            "permission_args": {"read": ["--sandbox", "read"], "write": ["--sandbox", "write"]},
            "models": evidence("recipe_pipeagent", ["pipe-small"], "person_declared"),
            "help_sha256": help_sha256(HELP_STDIN)}


def json_stdout() -> str:
    text = "Done.\n```json\n" + json.dumps(TASK_RESULT, indent=2) + "\n```\n"
    return json.dumps({"status": "ok", "result": {"text": text}, "stats": {"in": 7, "out": 3}}) + "\n"


def make_world(root: Path) -> SimpleNamespace:
    fake, pipe = Fake(root / "fake", "fakeagent"), Fake(root / "pipe", "pipeagent")
    recipes = [validate_recipe(file_recipe(fake.program), help_text=HELP_JSON),
               validate_recipe(stdin_recipe(pipe.program), help_text=HELP_STDIN)]
    settings = Settings(_env_file=None, local_dir=root / "local", worker_enabled=False, mock_mode=True,
                        gemini_api_key="", openai_api_key="", openai_enabled=False)
    services = ApplicationServices.create(settings)
    config = {"version": 1, "requirement_map": {}, "data_classifications": {}, "profiles": {},
              "executors": {recipe.id: {"surface": "recipe_cli", "adapter_id": recipe.id, "enabled": True}
                            for recipe in recipes},
              "operator_boundary": {"operator_id": "ops", "authorized_aliases": [], "claim_actor_alias": "ops",
                                    "operator_grants": [], "alias_grants": {}}}
    services.system.catalog.executor_routing = config
    services.system.catalog.executor_routing_valid = True
    services.assignment = AssignmentServices(services, registry=ExecutorRegistry(config, recipe_adapters(recipes)))
    services.executors.clock = lambda: NOW
    services.tasks.create_group("EXA", "Recipes", actor="user", authorized=True)
    services.tasks.create_task("EXA", "T1", "Read module", actor="user", objective=OBJECTIVE)
    return SimpleNamespace(services=services, fake=fake, pipe=pipe, recipes=recipes, config=config)


@pytest.fixture(autouse=True)
def never_a_real_cli(monkeypatch):
    real = process.resolve_executable

    def guard(name, cwd):
        if Path(name).stem.lower() in REAL_CLIS:
            pytest.fail(f"a test tried to run a real AI CLI ({name!r})")
        return real(name, cwd)

    monkeypatch.setattr(process, "resolve_executable", guard)


@pytest.fixture
def world(tmp_path) -> SimpleNamespace:
    return make_world(tmp_path)


def leaked(text: str) -> list[str]:
    """The pieces of the task text found in ``text`` (plain lines, the escaped objective, the marker)."""
    pieces = [*OBJECTIVE_LINES, json.dumps(OBJECTIVE)[1:-1], MARKER]
    return [piece for piece in pieces if piece in text]


def all_events(world) -> list[dict]:
    return list(world.services.tasks.events(task_id="T1"))


# --------------------------------------------------------------------------- criterion 6

def test_run_task_launches_a_recipe_and_the_task_text_reaches_only_the_prompt_file(world, caplog):
    world.fake.respond(stdout=json_stdout())
    with caplog.at_level(logging.DEBUG):
        out = world.services.executors.run_task("T1", "recipe_fakeagent", model="fake-model-1", effort="low")

    assert out["outcome"] == "submitted", out["evidence"]
    assert out["usage"] == {"input_tokens": 7, "output_tokens": 3}
    assert out["model"] == "fake-model-1" and out["effort"] == "low" and out["session_id"] is None
    argv = out["command"]["argv"]
    assert argv[1:] == ["run", "--format", "json", "--model", "fake-model-1", "--effort", "low", "--cwd", "<path>",
                        "--prompt-file", "<path>", argv[-1]]
    assert argv[-1] in ("--read-only", "--allow-writes")
    (call,) = world.fake.calls()
    (prompt,) = call["prompt_files"].values()
    assert json.dumps(OBJECTIVE)[1:-1] in prompt and call["stdin"] == ""
    assert all(not leaked(arg) for arg in call["argv"])

    events = all_events(world)
    attempt = next(event for event in events if event["type"] == "executor.attempt_finished")
    assert attempt["payload"]["adapter_id"] == "recipe_fakeagent" and attempt["payload"]["outcome"] == "submitted"
    for event in events:
        assert leaked(json.dumps(event["payload"], ensure_ascii=False)) == [], event["type"]
    for record in caplog.records:
        assert leaked(record.getMessage()) == [], record.name
    assert world.services.tasks.get_task("T1")["state"] == "submitted"


def test_the_service_refuses_a_model_or_effort_the_recipe_does_not_list(world):
    for kwargs, reason in (({"model": "other-model"}, "model_not_supported"),
                           ({"model": "fake-model-1", "effort": "medium"}, "effort_not_supported")):
        with pytest.raises(ServiceError) as caught:
            world.services.executors.run_task("T1", "recipe_fakeagent", **kwargs)
        assert caught.value.details["reason"] == reason
    assert world.fake.calls() == []


def test_a_profile_never_selects_a_recipe_because_its_mode_is_manual(world):
    config = world.config
    declaration = config["executors"]["recipe_fakeagent"]
    declaration["mode"] = "automatic"                             # the declaration cannot make it automatic
    declaration["noninteractive_launch"] = {"status": "supported", "source": "test", "provenance": "synthetic",
                                            "scope": "recipe_fakeagent", "observed_at": "2026-12-10",
                                            "values": ["fake"]}
    config["profiles"] = {"auto": {"version": 1, "enabled": True, "executor_ids": ["recipe_fakeagent"],
                                   "permission_ceiling": []}}
    config["operator_boundary"] = {"operator_id": "ops", "authorized_aliases": ["agent:verified"],
                                   "claim_actor_alias": "agent:verified", "operator_grants": [],
                                   "alias_grants": {"agent:verified": []}}
    world.services.assignment = AssignmentServices(
        world.services, registry=ExecutorRegistry(config, recipe_adapters(world.recipes)))
    context = VerifiedOperatorContext("ops", "agent:verified", grants=frozenset(), provenance="synthetic", verified=True)

    decision = world.services.assignment.preview("T1", {"profile_id": "auto"}, context)["decision"]
    assert decision["selected_executor"] is None and decision["status"] != "selected"
    assert "executor_not_automatic" in decision["reason_codes"]
    with pytest.raises(ServiceError) as caught:
        world.services.executors.run_task("T1", profile_id="auto", operator_context=context)
    assert caught.value.details["reason"] == "assignment_not_selected"
    assert world.fake.calls() == []


def test_a_recipe_declared_disabled_does_not_run(world):
    world.config["executors"]["recipe_fakeagent"]["enabled"] = False
    world.services.assignment = AssignmentServices(
        world.services, registry=ExecutorRegistry(world.config, recipe_adapters(world.recipes)))
    with pytest.raises(ServiceError) as caught:
        world.services.executors.run_task("T1", "recipe_fakeagent", model="fake-model-1")
    assert caught.value.details["reason"] == "executor_disabled"
    assert world.fake.calls() == []


# --------------------------------------------------------------------------- criterion 7

def test_a_cli_that_echoes_its_stdin_and_fails_leaves_no_task_line_in_the_attempt(world, caplog):
    world.pipe.respond(echo_stdin=True, exit_code=1)
    with caplog.at_level(logging.DEBUG):
        out = world.services.executors.run_task("T1", "recipe_pipeagent", model="pipe-small")

    assert out["outcome"] == "failed"
    (call,) = world.pipe.calls()
    assert json.dumps(OBJECTIVE)[1:-1] in call["stdin"]          # the CLI did get the task, and echoed it
    assert leaked(out["evidence"]) == []
    attempt = next(event for event in all_events(world) if event["type"] == "executor.attempt_finished")
    payload = attempt["payload"]
    assert payload["run_status"] == "failed" and "prompt_echo_removed" in payload["notes"]
    assert payload["failure_kind"] == "other"
    for event in all_events(world):
        assert leaked(json.dumps(event["payload"], ensure_ascii=False)) == [], event["type"]
    for record in caplog.records:
        assert leaked(record.getMessage()) == [], record.name
    assert world.services.tasks.get_task("T1")["state"] == "paused"


# --------------------------------------------------------------------------- failure_kind (review round)

def test_the_attempt_event_carries_the_failure_kind_the_adapter_found(world):
    world.fake.respond(stderr="You are not logged in. Run 'fakeagent login'.", exit_code=1)
    out = world.services.executors.run_task("T1", "recipe_fakeagent", model="fake-model-1")
    assert out["outcome"] == "failed"
    attempt = next(event for event in all_events(world) if event["type"] == "executor.attempt_finished")
    assert attempt["payload"]["failure_kind"] == "authentication"
    assert "failure:authentication" in attempt["payload"]["notes"]
