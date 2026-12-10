"""EXA-T21a, part B: the generic CLI adapter driven by a recipe, run against a fake CLI.

The fake CLI is ``tests/fixtures/recipe/fake_cli.py``. A launcher written in ``tmp_path`` (a ``.cmd`` on Windows, a
``#!/bin/sh`` file elsewhere) runs it with the signed Python of the test run and the path of a spec; the launcher is the
recipe's program. No real AI CLI is ever resolved: an autouse fixture fails the test if one is.
"""
from __future__ import annotations

import json
import logging
import os
import re
import stat
import sys
from pathlib import Path

import pytest

from multiagent.executors import generic_cli as generic_module
from multiagent.executors import process
from multiagent.executors.contract import (
    CommandRecord, ExecutorApplicationAdapter, ExecutorLaunchRequest, FailureKind, Permission, RunStatus,
)
from multiagent.executors.defaults import default_adapters, recipe_adapters
from multiagent.executors.generic_cli import GenericCliAdapter, GenericCliError, fixed_instruction, prompt_file_name
from multiagent.executors.privacy import ModelPrivacy
from multiagent.executors.process import ProcessLaunchError, ProcessOutcome
from multiagent.executors.recipe import RecipeError, help_sha256, validate_recipe
from multiagent.routing import SupportState
from multiagent.tasks.envelopes import TASK_RESULT_SCHEMA, build_task_envelope

FIXTURES = Path(__file__).parent / "fixtures" / "recipe"
FAKE_CLI = FIXTURES / "fake_cli.py"
HELP_JSON = (FIXTURES / "help_json_cli.txt").read_text(encoding="utf-8")
HELP_STDIN = (FIXTURES / "help_stdin_cli.txt").read_text(encoding="utf-8")
HOSTILE = 'Fix it --yolo; rm -rf / $(whoami) {model} "quoted" \'single\'\nsecond line --dangerously-skip-permissions'
REAL_CLIS = {"copilot", "codex", "claude", "agy", "antigravity", "gemini"}
# The prompt file a launch creates: a new name each time (``tempfile.mkstemp``), never the stable one of build_command.
PROMPT_NAME = re.compile(r"maf-prompt-EXA-T99-1-[a-z0-9_]{8}\.md")


def make_launcher(folder: Path, name: str, spec: Path) -> Path:
    """A program that runs the fake CLI with ``spec``: a ``.cmd`` shim on Windows, a ``#!/bin/sh`` file elsewhere."""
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
    """The fake CLI of one test: a spec it answers with, a log of what it received and a launcher that is the program."""

    def __init__(self, folder: Path, name: str = "fakeagent"):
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


def json_recipe(program: Path, **over) -> dict:
    data = {
        "id": "recipe_fakeagent", "name": "Fake agent", "program": str(program),
        "argv": ["run", "--format", "json",
                 {"if": "model", "args": ["--model", "{model}"]},
                 {"if": "effort", "args": ["--effort", "{effort}"]},
                 "--cwd", "{cwd}", "--prompt-file", "{task_file}"],
        "prompt": "file",
        "permission_args": {"read": ["--read-only"], "write": ["--allow-writes"]},
        "models": {"values": ["fake-model-1", "fake-model-2"], "source": "typed by the person",
                   "provenance": "person_declared", "scope": "recipe_fakeagent", "observed_at": "2026-12-10"},
        "efforts": {"values": ["low", "medium", "high"], "source": "fakeagent --help", "provenance": "cli_help",
                    "scope": "recipe_fakeagent", "observed_at": "2026-12-10"},
        "success": {"exit_codes": [0], "json_field": {"path": "status", "equals": "ok"}},
        "output": {"format": "json", "text_path": "result.text"},
        "usage": {"format": "json", "fields": {"input_tokens": "stats.tokens.input",
                                               "output_tokens": "stats.tokens.output"}},
        "help_sha256": help_sha256(HELP_JSON),
    }
    data.update(over)
    return data


def stdin_recipe(program: Path, **over) -> dict:
    data = {
        "id": "recipe_pipeagent", "name": "Pipe agent", "program": str(program),
        "argv": ["-q", {"if": "model", "args": ["--model", "{model}"]},
                 {"if": "effort", "args": ["--think", "{effort}"]}, "--stats"],
        "prompt": "stdin",
        "permission_args": {"read": ["--sandbox", "read"], "write": ["--sandbox", "write"]},
        "models": {"values": ["pipe-small"], "source": "typed by the person", "provenance": "person_declared",
                   "scope": "recipe_pipeagent", "observed_at": "2026-12-10"},
        "efforts": {"values": ["none", "light", "deep"], "source": "pipeagent --help", "provenance": "cli_help",
                    "scope": "recipe_pipeagent", "observed_at": "2026-12-10"},
        "usage": {"format": "jsonl", "fields": {"input_tokens": "tokens.in", "output_tokens": "tokens.out"}},
        "help_sha256": help_sha256(HELP_STDIN),
    }
    data.update(over)
    return data


def make_envelope(**over):
    fields = dict(task_id="EXA-T99", group_id="EXA", revision=2, attempt=1, assignee="recipe", status="running",
                  objective="Review the invented module and list its defects.", constraints=["Do not touch the tests."],
                  file_scope=["module.py"], gate=["review"], base_commit="e44964a", events_after=3)
    fields.update(over)
    return build_task_envelope(**fields)


def make_request(workdir: Path, envelope=None, **kwargs) -> ExecutorLaunchRequest:
    envelope = envelope or make_envelope()
    kwargs.setdefault("model", "fake-model-1")
    kwargs.setdefault("effort", "low")
    return ExecutorLaunchRequest(task_id=envelope["task_id"], task_envelope=envelope, workdir=Path(workdir), **kwargs)


def result_envelope(**over) -> dict:
    data = {"schema": TASK_RESULT_SCHEMA, "task_id": "EXA-T99", "attempt": 1, "base_commit": "e44964a",
            "patch": None, "summary": "Reviewed: one defect found.", "decisions": [], "contract_changes": "",
            "tests_not_run": [], "requests": []}
    data.update(over)
    return data


def json_stdout(envelope=None, *, status="ok", tokens=(12, 5)) -> str:
    text = "Done.\n```json\n" + json.dumps(envelope or result_envelope(), indent=2) + "\n```\n"
    body = {"status": status, "result": {"text": text}}
    if tokens is not None:
        body["stats"] = {"tokens": {"input": tokens[0], "output": tokens[1]}}
    return json.dumps(body) + "\n"


def text_stdout(envelope=None) -> str:
    return ("Done.\n```json\n" + json.dumps(envelope or result_envelope(), indent=2) + "\n```\n"
            + json.dumps({"tokens": {"in": 3, "out": 4}}) + "\n")


@pytest.fixture(autouse=True)
def never_a_real_cli(monkeypatch):
    real = process.resolve_executable

    def guard(name, cwd):
        if Path(name).stem.lower() in REAL_CLIS:
            pytest.fail(f"a test tried to run a real AI CLI ({name!r})")
        return real(name, cwd)

    monkeypatch.setattr(process, "resolve_executable", guard)


@pytest.fixture()
def workdir(tmp_path) -> Path:
    folder = tmp_path / "work"
    folder.mkdir()
    return folder


@pytest.fixture()
def fake(tmp_path) -> Fake:
    return Fake(tmp_path / "fake")


@pytest.fixture()
def adapter(fake) -> GenericCliAdapter:
    return GenericCliAdapter(validate_recipe(json_recipe(fake.program), help_text=HELP_JSON))


@pytest.fixture()
def pipe(tmp_path) -> Fake:
    return Fake(tmp_path / "pipe", "pipeagent")


@pytest.fixture()
def pipe_adapter(pipe) -> GenericCliAdapter:
    return GenericCliAdapter(validate_recipe(stdin_recipe(pipe.program), help_text=HELP_STDIN))


def expected_json_args(workdir: Path, *, model="fake-model-1", effort="low", write=False,
                       name="maf-prompt-EXA-T99-1.md") -> list[str]:
    args = ["run", "--format", "json"]
    if model:
        args += ["--model", model]
    if effort:
        args += ["--effort", effort]
    args += ["--cwd", str(workdir), "--prompt-file", str(workdir / name)]
    return args + (["--allow-writes"] if write else ["--read-only"])


def prompt_files(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.glob("maf-prompt-*"))


def created_name(call: dict) -> str:
    """The name of the one prompt file the fake CLI found: the unique name the launch created."""
    (name,) = call["prompt_files"]
    assert PROMPT_NAME.fullmatch(name), name
    return name


# --------------------------------------------------------------------------- criterion 1: a recipe runs the fake CLI

def test_a_recipe_launches_the_fake_cli_and_reads_the_envelope_and_the_usage(fake, adapter, workdir):
    fake.respond(stdout=json_stdout())
    request = make_request(workdir)
    result = adapter.launch(request)

    assert result.status is RunStatus.COMPLETED and result.failure_kind is None and result.limit is None
    assert result.result_envelope == result_envelope()
    assert result.usage == {"input_tokens": 12, "output_tokens": 5}
    assert result.session_id is None and result.notes == ()
    (call,) = fake.calls()
    name = created_name(call)
    assert result.command.argv[0] == os.path.abspath(fake.program)
    assert list(result.command.argv[1:]) == expected_json_args(workdir, name=name)
    assert result.command.exit_code == 0
    assert call["argv"] == expected_json_args(workdir, name=name)
    assert Path(call["cwd"]) == workdir and call["stdin"] == ""
    assert call["prompt_files"] == {name: adapter.render_prompt(request)}
    assert prompt_files(workdir) == []                                    # removed when the run ended


def test_a_stdin_recipe_sends_the_prompt_on_stdin_and_reads_text_output(pipe, pipe_adapter, workdir):
    pipe.respond(stdout=text_stdout())
    request = make_request(workdir, model="pipe-small", effort="deep", permission=Permission.WRITE)
    result = pipe_adapter.launch(request)

    assert result.status is RunStatus.COMPLETED and result.result_envelope == result_envelope()
    assert result.usage == {"input_tokens": 3, "output_tokens": 4}
    expected = ["-q", "--model", "pipe-small", "--think", "deep", "--stats", "--sandbox", "write"]
    assert list(result.command.argv[1:]) == expected
    (call,) = pipe.calls()
    assert call["argv"] == expected and call["prompt_files"] == {}
    assert call["stdin"] == pipe_adapter.render_prompt(request)


def test_optional_groups_disappear_without_their_value(fake, adapter, workdir):
    fake.respond(stdout=json_stdout())
    result = adapter.launch(make_request(workdir, model=None, effort=None))
    assert result.status is RunStatus.COMPLETED
    name = created_name(fake.calls()[0])
    assert list(result.command.argv[1:]) == expected_json_args(workdir, model=None, effort=None, name=name)


def test_the_write_permission_takes_the_write_flags(adapter, workdir):
    argv = adapter.build_command(make_request(workdir, permission=Permission.WRITE))
    assert argv[1:] == expected_json_args(workdir, write=True)


def test_build_command_is_pure_and_launch_only_puts_in_the_name_of_the_file_it_created(fake, adapter, workdir):
    request = make_request(workdir)
    assert adapter.build_command(request) == adapter.build_command(request)
    assert adapter.build_command(request)[1:] == expected_json_args(workdir)        # the stable name, for the preview
    assert prompt_files(workdir) == [] and fake.calls() == []
    fake.respond(stdout=json_stdout())
    result = adapter.launch(request)
    name = created_name(fake.calls()[0])
    assert list(result.command.argv[1:]) == expected_json_args(workdir, name=name)


def test_task_instruction_is_the_fixed_sentence_that_names_the_prompt_file(fake, workdir):
    recipe = validate_recipe(json_recipe(fake.program, argv=["run", "-p", "{task_instruction}"], models=None,
                                         efforts=None), help_text=HELP_JSON)
    adapter = GenericCliAdapter(recipe)
    fake.respond(stdout=json_stdout())
    request = make_request(workdir, model=None, effort=None)
    result = adapter.launch(request)
    name = prompt_file_name(request)
    assert name == "maf-prompt-EXA-T99-1.md"
    assert fixed_instruction(name) == "Read maf-prompt-EXA-T99-1.md in the current folder and do exactly what it says."
    (call,) = fake.calls()
    created = created_name(call)
    assert list(result.command.argv[1:]) == ["run", "-p", fixed_instruction(created), "--read-only"]
    assert call["prompt_files"] == {created: adapter.render_prompt(request)}


def test_the_adapter_is_an_executor_application_adapter(adapter):
    assert isinstance(adapter, ExecutorApplicationAdapter)
    assert adapter.adapter_id == adapter.executor_id == "recipe_fakeagent" and adapter.version == "1"


def test_parse_output_gives_no_session_the_envelope_and_the_usage(adapter):
    assert adapter.parse_output(json_stdout()) == (None, result_envelope(), {"input_tokens": 12, "output_tokens": 5})
    assert adapter.parse_output(json_stdout(tokens=None)) == (None, result_envelope(), None)
    assert adapter.parse_output("not json at all") == (None, None, None)


def test_usage_keeps_only_finite_non_negative_numbers(adapter):
    body = {"status": "ok", "result": {"text": "no envelope"},
            "stats": {"tokens": {"input": True, "output": -3}}}
    assert adapter.parse_output(json.dumps(body))[2] is None
    body["stats"]["tokens"] = {"input": 1.5, "output": "7"}
    assert adapter.parse_output(json.dumps(body))[2] == {"input_tokens": 1.5}


def test_without_usage_the_run_says_usage_unavailable(fake, adapter, workdir):
    fake.respond(stdout=json_stdout(tokens=None))
    result = adapter.launch(make_request(workdir))
    assert result.status is RunStatus.COMPLETED and result.usage is None and "usage_unavailable" in result.notes


def test_a_completed_run_without_an_envelope_says_so(fake, adapter, workdir):
    fake.respond(stdout=json.dumps({"status": "ok", "result": {"text": "I did it, no block."}}))
    result = adapter.launch(make_request(workdir))
    assert result.status is RunStatus.COMPLETED and result.result_envelope is None
    assert "no_result_envelope" in result.notes


# --------------------------------------------------------------------------- criterion 2: injection

def test_hostile_task_text_never_reaches_argv_only_the_prompt_file(fake, adapter, workdir):
    fake.respond(stdout=json_stdout())
    request = make_request(workdir, make_envelope(objective=HOSTILE, constraints=[HOSTILE[:150]]))
    assert adapter.build_command(request)[1:] == expected_json_args(workdir)
    result = adapter.launch(request)
    (call,) = fake.calls()
    expected = expected_json_args(workdir, name=created_name(call))
    assert list(result.command.argv[1:]) == expected
    assert call["argv"] == expected and call["stdin"] == ""
    for piece in ("--yolo", "rm -rf", "whoami", "quoted", "single", "second line", "--dangerously"):
        assert all(piece not in arg for arg in call["argv"])
        assert all(piece not in arg for arg in result.command.argv)
    (text,) = call["prompt_files"].values()
    assert json.dumps(HOSTILE, ensure_ascii=False)[1:-1] in text      # inside the canonical envelope of the file


def test_hostile_task_text_goes_only_on_stdin_for_a_stdin_recipe(pipe, pipe_adapter, workdir):
    pipe.respond(stdout=text_stdout())
    request = make_request(workdir, make_envelope(objective=HOSTILE), model="pipe-small", effort=None)
    expected = ["-q", "--model", "pipe-small", "--stats", "--sandbox", "read"]
    result = pipe_adapter.launch(request)
    assert list(result.command.argv[1:]) == expected
    (call,) = pipe.calls()
    assert call["argv"] == expected and call["prompt_files"] == {}
    assert json.dumps(HOSTILE, ensure_ascii=False)[1:-1] in call["stdin"]
    assert prompt_files(workdir) == []


# --------------------------------------------------------------------------- criterion 4: values are refused before launch

@pytest.mark.parametrize("model,effort,code", [
    ("-rf", "low", "invalid_model"),
    ("--yolo", None, "invalid_model"),
    ("fake model", None, "invalid_model"),
    ("other-model", None, "model_not_in_recipe"),
    ("fake-model-1", "max", "invalid_effort"),
    ("fake-model-1", "-high", "invalid_effort"),
    ("fake-model-1", "HIGH", "invalid_effort"),
])
def test_a_bad_model_or_effort_is_refused_before_anything_starts(fake, adapter, workdir, model, effort, code):
    request = make_request(workdir, model=model, effort=effort)
    with pytest.raises(GenericCliError) as built:
        adapter.build_command(request)
    with pytest.raises(GenericCliError) as launched:
        adapter.launch(request)
    assert built.value.code == launched.value.code == code
    assert fake.calls() == [] and prompt_files(workdir) == []


def test_a_value_for_a_placeholder_the_recipe_lacks_is_refused(fake, workdir):
    recipe = validate_recipe(json_recipe(fake.program, argv=["run", "--prompt-file", "{task_file}"], models=None,
                                         efforts=None), help_text=HELP_JSON)
    adapter = GenericCliAdapter(recipe)
    for kwargs, code in (({"model": "fake-model-1", "effort": None}, "model_not_supported"),
                         ({"model": None, "effort": "low"}, "effort_not_supported")):
        with pytest.raises(GenericCliError) as caught:
            adapter.build_command(make_request(workdir, **kwargs))
        assert caught.value.code == code
    assert fake.calls() == []


def test_a_placeholder_outside_a_group_is_required(fake, workdir):
    recipe = validate_recipe(json_recipe(fake.program, argv=["run", "--model", "{model}", "--prompt-file", "{task_file}"],
                                         efforts=None), help_text=HELP_JSON)
    with pytest.raises(GenericCliError) as caught:
        GenericCliAdapter(recipe).build_command(make_request(workdir, model=None, effort=None))
    assert caught.value.code == "model_required"


def test_a_relative_workdir_or_a_bad_task_id_is_refused(adapter, workdir):
    with pytest.raises(GenericCliError) as caught:
        adapter.build_command(make_request(Path("relative")))
    assert caught.value.code == "invalid_workdir"
    bad = ExecutorLaunchRequest(task_id="bad id", task_envelope=make_envelope(), workdir=workdir)
    with pytest.raises(GenericCliError) as caught:
        adapter.build_command(bad)
    assert caught.value.code == "invalid_task_id"


# --------------------------------------------------------------------------- criterion 5: what a recipe does not do

def test_resume_and_open_in_app_are_not_offered(adapter, workdir):
    request = make_request(workdir)
    for call in (lambda: adapter.build_resume_command(request, "s-1"), lambda: adapter.resume(request, "s-1")):
        with pytest.raises(GenericCliError) as caught:
            call()
        assert caught.value.code == "resume_unsupported"
    assert adapter.open_target("s-1") is None


def test_effort_help_flags_exist_only_with_an_effort_placeholder(fake, pipe_adapter):
    with_effort = GenericCliAdapter(validate_recipe(json_recipe(fake.program), help_text=HELP_JSON))
    assert with_effort.EFFORT_HELP_FLAGS == ("--effort",)
    assert pipe_adapter.EFFORT_HELP_FLAGS == ("--think",)
    without = GenericCliAdapter(validate_recipe(json_recipe(
        fake.program, argv=["run", {"if": "model", "args": ["--model", "{model}"]}, "--prompt-file", "{task_file}"],
        efforts=None), help_text=HELP_JSON))
    assert not hasattr(without, "EFFORT_HELP_FLAGS")
    assert not hasattr(GenericCliAdapter, "EFFORT_HELP_FLAGS")


# --------------------------------------------------------------------------- the descriptor

def test_describe_is_manual_off_by_default_and_takes_its_evidence_from_the_recipe(adapter):
    descriptor = adapter.describe({"surface": "recipe_cli", "adapter_id": "recipe_fakeagent"})
    assert descriptor.executor_id == "recipe_fakeagent" and descriptor.surface == "recipe_cli"
    assert descriptor.transports == ("cli",) and descriptor.mode == "manual" and descriptor.enabled is False
    assert descriptor.adapter_id == "recipe_fakeagent" and descriptor.adapter_version == "1"
    assert descriptor.model_support.status is SupportState.SUPPORTED
    assert descriptor.model_support.values == frozenset({"fake-model-1", "fake-model-2"})
    assert descriptor.model_support.provenance == "person_declared"
    assert descriptor.effort_support.values == frozenset({"low", "medium", "high"})
    assert descriptor.effort_support.provenance == "cli_help"
    for name in ("resume", "open_in_app", "quota_signal"):
        assert getattr(descriptor, name).status is SupportState.UNKNOWN


def test_a_declaration_cannot_make_a_recipe_automatic_or_claim_resume(adapter):
    evidence = {"status": "supported", "source": "x", "provenance": "operator", "scope": "x", "observed_at": "2026-12-10",
                "values": ["yes"]}
    descriptor = adapter.describe({"surface": "other", "enabled": True, "mode": "automatic",
                                   "noninteractive_launch": evidence, "resume": evidence, "open_in_app": evidence,
                                   "quota_signal": evidence,
                                   "model_support": {**evidence, "values": ["claimed-model"]}})
    assert descriptor.mode == "manual" and descriptor.enabled is True and descriptor.surface == "recipe_cli"
    assert descriptor.model_support.values == frozenset({"fake-model-1", "fake-model-2"})
    for name in ("resume", "open_in_app", "quota_signal"):
        assert getattr(descriptor, name).status is SupportState.UNKNOWN


def test_model_and_effort_are_unsupported_without_their_placeholder(pipe):
    recipe = validate_recipe(stdin_recipe(pipe.program, argv=["-q"], models=None, efforts=None), help_text=HELP_STDIN)
    descriptor = GenericCliAdapter(recipe).describe({})
    assert descriptor.model_support.status is SupportState.UNSUPPORTED
    assert descriptor.effort_support.status is SupportState.UNSUPPORTED


# --------------------------------------------------------------------------- success and failure

def test_a_json_field_that_does_not_match_fails_the_run(fake, adapter, workdir):
    fake.respond(stdout=json_stdout(status="error"))
    result = adapter.launch(make_request(workdir))
    assert result.status is RunStatus.FAILED and result.notes == ("success_check_failed:json_field",)
    assert result.failure_kind is FailureKind.OTHER and result.limit is None


def test_line_contains_is_a_literal_text_of_the_output(pipe, workdir):
    recipe = validate_recipe(stdin_recipe(pipe.program, success={"exit_codes": [0], "line_contains": "Task (done)."}),
                             help_text=HELP_STDIN)
    adapter = GenericCliAdapter(recipe)
    pipe.respond(stdout=text_stdout())
    result = adapter.launch(make_request(workdir, model=None, effort=None))
    assert result.status is RunStatus.FAILED and "success_check_failed:line_contains" in result.notes
    pipe.respond(stdout="Task (done).\n" + text_stdout())
    assert adapter.launch(make_request(workdir, model=None, effort=None)).status is RunStatus.COMPLETED
    pipe.respond(stdout="Task Xdone).\n" + text_stdout())            # never read as a regular expression
    assert adapter.launch(make_request(workdir, model=None, effort=None)).status is RunStatus.FAILED


def test_an_exit_code_outside_the_list_fails_and_a_listed_one_passes(fake, workdir):
    adapter = GenericCliAdapter(validate_recipe(json_recipe(fake.program, success={"exit_codes": [0, 3]}),
                                                help_text=HELP_JSON))
    fake.respond(stdout=json_stdout(), exit_code=3)
    completed = adapter.launch(make_request(workdir))
    assert completed.status is RunStatus.COMPLETED and completed.failure_kind is None
    fake.respond(stdout=json_stdout(), stderr="something broke", exit_code=4)
    result = adapter.launch(make_request(workdir))
    assert result.status is RunStatus.FAILED and result.failure_kind is FailureKind.OTHER
    assert result.notes == ("success_check_failed:exit_code", "failure:other")
    assert "something broke" in result.stderr_tail


@pytest.mark.parametrize("stderr,status,limit_kind,failure_kind,note", [
    ("Error: 429 Too Many Requests", RunStatus.QUOTA_EXHAUSTED, FailureKind.RATE_LIMITED, None, "failure:quota"),
    ("rate limit exceeded, slow down", RunStatus.QUOTA_EXHAUSTED, FailureKind.RATE_LIMITED, None, "failure:quota"),
    ("Your quota is used up", RunStatus.QUOTA_EXHAUSTED, FailureKind.LIMIT_UNKNOWN, None, "failure:quota"),
    ("usage limit reached for today", RunStatus.QUOTA_EXHAUSTED, FailureKind.LIMIT_UNKNOWN, None, "failure:quota"),
    ("You are not logged in", RunStatus.FAILED, None, FailureKind.AUTHENTICATION, "failure:authentication"),
    ("HTTP 401 Unauthorized", RunStatus.FAILED, None, FailureKind.AUTHENTICATION, "failure:authentication"),
    ("Run 'fakeagent login' first", RunStatus.FAILED, None, FailureKind.AUTHENTICATION, "failure:authentication"),
    ("segmentation fault", RunStatus.FAILED, None, FailureKind.OTHER, "failure:other"),
])
def test_failures_are_classified_with_the_adapter_s_own_patterns(fake, adapter, workdir, stderr, status, limit_kind,
                                                                 failure_kind, note):
    fake.respond(stderr=stderr, exit_code=1)
    result = adapter.launch(make_request(workdir))
    assert result.status is status and note in result.notes
    # A limit travels in ``limit`` (its class is the limit's kind); any other failure in ``failure_kind``.
    assert result.failure_kind is failure_kind
    if limit_kind is None:
        assert result.limit is None
    else:
        assert result.limit is not None and result.limit.kind is limit_kind


def test_classify_failure_is_pure_and_exit_zero_is_never_a_failure(adapter):
    assert adapter.classify_failure(0, "429 rate limit") is FailureKind.OTHER
    assert adapter.classify_failure(1, "429") is FailureKind.RATE_LIMITED
    assert adapter.classify_failure(1, "quota exceeded") is FailureKind.LIMIT_UNKNOWN
    assert adapter.classify_failure(1, "please login") is FailureKind.AUTHENTICATION
    assert adapter.classify_failure(1, "disk full") is FailureKind.OTHER


def test_timeout_and_cancel_remove_the_prompt_file(adapter, workdir, monkeypatch):
    for flag, status in (("timed_out", RunStatus.TIMEOUT), ("cancelled", RunStatus.CANCELLED)):
        def stopped(argv, *, cwd, **kwargs):
            (name,) = prompt_files(Path(cwd))
            assert PROMPT_NAME.fullmatch(name)
            record = CommandRecord(tuple(argv), str(cwd), "t0", "t1", 1)
            return ProcessOutcome(exit_code=1, stdout_tail="", stderr_tail="", stdout_truncated=False,
                                  stderr_truncated=False, timed_out=flag == "timed_out", cancelled=flag == "cancelled",
                                  command=record)

        monkeypatch.setattr(process, "run", stopped)
        result = adapter.launch(make_request(workdir))
        assert result.status is status and prompt_files(workdir) == [] and result.failure_kind is None


# --------------------------------------------------------------------------- the prompt file (review round)

def test_a_launch_never_opens_replaces_or_removes_a_file_it_did_not_create(fake, adapter, workdir):
    planted = {"maf-prompt-EXA-T99-1.md": "the person's own notes\n",          # the stable name build_command shows
               "maf-prompt-EXA-T99-1-aaaaaaaa.md": "a file from an earlier run\n"}
    for name, text in planted.items():
        (workdir / name).write_text(text, encoding="utf-8")
    fake.respond(stdout=json_stdout())
    request = make_request(workdir)
    first, second = adapter.launch(request), adapter.launch(request)
    assert first.status is second.status is RunStatus.COMPLETED
    created = []
    for call in fake.calls():
        (name,) = set(call["prompt_files"]) - set(planted)
        assert PROMPT_NAME.fullmatch(name) and call["prompt_files"][name] == adapter.render_prompt(request)
        assert {key: call["prompt_files"][key] for key in planted} == planted   # untouched while the CLI ran
        assert call["argv"] == expected_json_args(workdir, name=name)
        created.append(name)
    assert created[0] != created[1]                                            # a new name for every run
    assert {path.name: path.read_text(encoding="utf-8") for path in workdir.iterdir()} == planted


def test_a_prompt_file_write_that_fails_half_way_leaves_no_file(fake, adapter, workdir, monkeypatch):
    real_open, seen = open, []

    class HalfWriter:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.stream.close()
            return False

        def write(self, text):
            self.stream.write(text[: len(text) // 2])
            self.stream.flush()
            seen.extend(prompt_files(workdir))
            raise OSError(28, "No space left on device")

    monkeypatch.setattr(generic_module, "open", lambda file, *args, **kwargs: HalfWriter(real_open(file, *args, **kwargs)),
                        raising=False)
    with pytest.raises(GenericCliError) as caught:
        adapter.launch(make_request(workdir))
    assert caught.value.code == "prompt_file_error"
    assert len(seen) == 1 and PROMPT_NAME.fullmatch(seen[0])                   # the partial file did exist
    assert prompt_files(workdir) == [] and fake.calls() == []


def test_a_half_written_prompt_file_that_cannot_be_removed_is_named_in_the_error(fake, adapter, workdir, monkeypatch):
    real_open = open

    class FailingWriter:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.stream.close()
            return False

        def write(self, text):
            raise OSError(28, "No space left on device")

    def locked(self, *args, **kwargs):
        raise PermissionError(13, "held by another process")

    monkeypatch.setattr(generic_module, "open", lambda file, *args, **kwargs: FailingWriter(real_open(file, *args, **kwargs)),
                        raising=False)
    monkeypatch.setattr(Path, "unlink", locked)
    with pytest.raises(GenericCliError) as caught:
        adapter.launch(make_request(workdir))
    assert caught.value.code == "prompt_file_error"
    (left,) = prompt_files(workdir)
    assert "could not be removed" in str(caught.value) and left in str(caught.value) and fake.calls() == []


# --------------------------------------------------------------------------- criterion 7: no echo of the prompt

OBJECTIVE_LINES = ("Review the invented module named alpha-omega carefully.",
                   "Then list every defect of the parser with its line number.")


def test_a_cli_that_echoes_its_stdin_leaves_no_line_of_the_task_in_the_tails(pipe, pipe_adapter, workdir):
    envelope = make_envelope(objective="\n".join(OBJECTIVE_LINES))
    # It echoes the prompt it read, and prints the objective as plain lines too, then fails.
    pipe.respond(echo_stdin=True, stderr="\n".join(OBJECTIVE_LINES) + "\nfatal: could not finish\n", exit_code=1)
    request = make_request(workdir, envelope, model=None, effort=None)
    result = pipe_adapter.launch(request)
    assert result.status is RunStatus.FAILED
    assert (pipe.calls()[0]["stdin"]) == pipe_adapter.render_prompt(request)
    escaped = json.dumps("\n".join(OBJECTIVE_LINES))[1:-1]
    for tail in (result.stdout_tail, result.stderr_tail):
        assert escaped not in tail
        for line in OBJECTIVE_LINES:
            assert line not in tail
        for line in pipe_adapter.render_prompt(request).splitlines():
            if len(line.strip()) >= 20:
                assert line.strip() not in tail
    assert "fatal: could not finish" in result.stderr_tail
    assert "prompt_echo_removed" in result.notes


def test_a_cli_that_echoes_its_prompt_file_leaves_no_line_of_it(fake, adapter, workdir):
    envelope = make_envelope(objective="\n".join(OBJECTIVE_LINES))
    fake.respond(echo_prompt_file=True, exit_code=2)
    request = make_request(workdir, envelope)
    result = adapter.launch(request)
    assert result.status is RunStatus.FAILED
    for tail in (result.stdout_tail, result.stderr_tail):
        for line in adapter.render_prompt(request).splitlines():
            if len(line.strip()) >= 20:
                assert line.strip() not in tail


def test_the_adapter_logs_only_the_status_and_the_exit_code(pipe, pipe_adapter, workdir, caplog):
    envelope = make_envelope(objective="\n".join(OBJECTIVE_LINES))
    pipe.respond(echo_stdin=True, exit_code=1)
    with caplog.at_level(logging.DEBUG):
        pipe_adapter.launch(make_request(workdir, envelope, model=None, effort=None))
    ours = [record for record in caplog.records if record.name == generic_module.__name__]
    assert ours and all("status=" in record.getMessage() and "exit_code=" in record.getMessage() for record in ours)
    for record in caplog.records:
        for line in OBJECTIVE_LINES:
            assert line not in record.getMessage()


# --------------------------------------------------------------------------- privacy check 2

def test_the_privacy_check_refuses_before_anything_starts(fake, adapter, workdir):
    request = make_request(workdir, data_class="restricted",
                           privacy=ModelPrivacy(cataloged=True, provider="local", host="provider_hosted",
                                                retention_status="unknown", allowed_data_classes={"non_sensitive"}))
    with pytest.raises(GenericCliError) as caught:
        adapter.launch(request)
    assert caught.value.code == "data_class_not_allowed"
    assert fake.calls() == [] and prompt_files(workdir) == []


# --------------------------------------------------------------------------- a .cmd launcher (Windows)

@pytest.mark.skipif(sys.platform != "win32", reason="cmd.exe rules apply to .cmd launchers on Windows only")
def test_a_cmd_launcher_refuses_a_workdir_cmd_exe_would_read(fake, adapter, tmp_path):
    assert str(fake.program).lower().endswith(".cmd")
    folder = tmp_path / "work&calc"
    folder.mkdir()
    with pytest.raises(ProcessLaunchError) as caught:
        adapter.launch(make_request(folder))
    assert caught.value.code == "unsafe_shim_argument"
    assert fake.calls() == [] and prompt_files(folder) == []


# --------------------------------------------------------------------------- recipe_adapters

def test_recipe_adapters_builds_one_adapter_per_recipe(fake, pipe):
    recipes = [validate_recipe(json_recipe(fake.program), help_text=HELP_JSON),
               validate_recipe(stdin_recipe(pipe.program), help_text=HELP_STDIN)]
    adapters = recipe_adapters(recipes)
    assert [item.adapter_id for item in adapters] == ["recipe_fakeagent", "recipe_pipeagent"]
    assert all(isinstance(item, GenericCliAdapter) for item in adapters)
    assert adapters[0].recipe is recipes[0]


def test_recipe_adapters_refuses_a_repeated_id_a_bad_prefix_or_raw_data(fake):
    recipe = validate_recipe(json_recipe(fake.program), help_text=HELP_JSON)
    with pytest.raises(RecipeError) as caught:
        recipe_adapters([recipe, recipe])
    assert caught.value.reason == "recipe_id_repeated"
    from dataclasses import replace
    with pytest.raises(RecipeError) as caught:
        recipe_adapters([replace(recipe, id="codex_cli")])
    assert caught.value.reason == "recipe_id_invalid"
    with pytest.raises(RecipeError):
        recipe_adapters([json_recipe(fake.program)])
    assert recipe_adapters([]) == []


def test_default_adapters_do_not_change():
    assert [item.adapter_id for item in default_adapters()] == ["codex_cli", "claude_cli", "copilot_cli",
                                                                "antigravity_cli"]


def test_the_adapter_never_starts_a_process_itself():
    source = Path(generic_module.__file__).read_text(encoding="utf-8")
    for word in ("subprocess", "os.system", "Popen", "shell=True"):
        assert word not in source
