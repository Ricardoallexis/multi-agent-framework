"""EXA-T21a, part A: the CLI recipe format ``maf.cli-recipe/1`` and its deterministic gates.

A recipe is data, not code: it says how to launch an agent CLI without ACP. These tests are pure: they read the two
invented help texts of ``tests/fixtures/recipe/`` and never start a program. The program path of a recipe is only text
here (its file need not exist); ``process`` checks it when a task is launched.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

import pytest

from multiagent.executors import recipe as recipe_module
from multiagent.executors.recipe import (
    PLACEHOLDERS, RECIPE_SCHEMA, CliRecipe, OptionalArgs, RecipeError, effort_flags, help_sha256, recipe_sha256,
    validate_recipe,
)
from multiagent.executors.transport import _USAGE_KEYS

FIXTURES = Path(__file__).parent / "fixtures" / "recipe"
HELP_JSON = (FIXTURES / "help_json_cli.txt").read_text(encoding="utf-8")
HELP_STDIN = (FIXTURES / "help_stdin_cli.txt").read_text(encoding="utf-8")
PROGRAM = r"C:\Tools\fakeagent\fakeagent.exe" if os.name == "nt" else "/opt/fakeagent/bin/fakeagent"
OTHER_PROGRAM = r"C:\Tools\pipeagent\pipeagent.cmd" if os.name == "nt" else "/opt/pipeagent/bin/pipeagent"


def json_recipe(**over) -> dict:
    data = {
        "id": "recipe_fakeagent",
        "name": "Fake agent",
        "program": PROGRAM,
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


def stdin_recipe(**over) -> dict:
    data = {
        "id": "recipe_pipeagent",
        "name": "Pipe agent",
        "program": OTHER_PROGRAM,
        "argv": ["-q", {"if": "model", "args": ["--model", "{model}"]},
                 {"if": "effort", "args": ["--think", "{effort}"]}],
        "prompt": "stdin",
        "permission_args": {"read": ["--sandbox", "read"], "write": ["--sandbox", "write"]},
        "models": {"values": ["pipe-small"], "source": "typed by the person", "provenance": "person_declared",
                   "scope": "recipe_pipeagent", "observed_at": "2026-12-10"},
        "efforts": {"values": ["none", "light", "deep"], "source": "pipeagent --help", "provenance": "cli_help",
                    "scope": "recipe_pipeagent", "observed_at": "2026-12-10"},
        "help_sha256": help_sha256(HELP_STDIN),
    }
    data.update(over)
    return data


def reason_of(raw, help_text=HELP_JSON) -> str:
    with pytest.raises(RecipeError) as caught:
        validate_recipe(raw, help_text=help_text)
    return caught.value.reason


def with_argv(*argv, **over) -> dict:
    """The JSON recipe with another argv; the evidence of a placeholder the argv does not use is left out."""
    raw = json_recipe(argv=list(argv), **over)
    used = json.dumps(list(argv))
    for name, key in (("{model}", "models"), ("{effort}", "efforts")):
        if name not in used:
            raw.pop(key)
    return raw


# --------------------------------------------------------------------------- recipes that pass

def test_a_hand_written_recipe_passes_every_gate_with_the_invented_help():
    recipe = validate_recipe(json_recipe(), help_text=HELP_JSON)
    assert isinstance(recipe, CliRecipe)
    assert recipe.id == "recipe_fakeagent" and recipe.program == PROGRAM and recipe.prompt == "file"
    assert recipe.argv[:3] == ("run", "--format", "json")
    assert recipe.argv[3] == OptionalArgs("model", ("--model", "{model}"))
    assert recipe.placeholders == frozenset({"model", "effort", "cwd", "task_file"})
    assert recipe.read_args == ("--read-only",) and recipe.write_args == ("--allow-writes",)
    assert recipe.models.values == ("fake-model-1", "fake-model-2")
    assert recipe.efforts.provenance == "cli_help"
    assert recipe.success.exit_codes == (0,) and recipe.success.json_path == "status"
    assert recipe.output.format == "json" and recipe.output.text_path == "result.text"
    assert dict(recipe.usage.fields) == {"input_tokens": "stats.tokens.input", "output_tokens": "stats.tokens.output"}


def test_a_stdin_recipe_with_defaults_passes():
    recipe = validate_recipe(stdin_recipe(), help_text=HELP_STDIN)
    assert recipe.prompt == "stdin" and recipe.usage is None
    assert recipe.success.exit_codes == (0,) and recipe.success.json_path is None
    assert recipe.output.format == "text" and recipe.output.text_path is None
    assert recipe.placeholders == frozenset({"model", "effort"})


def test_the_models_and_efforts_carry_the_shape_of_capability_evidence():
    recipe = validate_recipe(json_recipe(), help_text=HELP_JSON)
    models = recipe.models.to_capability()
    assert models.status.value == "supported" and models.values == frozenset({"fake-model-1", "fake-model-2"})
    assert (models.source, models.provenance, models.scope, models.observed_at) == (
        "typed by the person", "person_declared", "recipe_fakeagent", "2026-12-10")
    assert recipe.efforts.to_capability().provenance == "cli_help"


def test_the_canonical_form_round_trips_and_its_digest_is_stable():
    recipe = validate_recipe(json_recipe(), help_text=HELP_JSON)
    data = recipe.to_dict()
    assert data["schema"] == RECIPE_SCHEMA
    again = validate_recipe(data, help_text=HELP_JSON)
    assert again == recipe and recipe_sha256(again) == recipe_sha256(recipe)
    assert len(recipe_sha256(recipe)) == 64
    # Leaving out what has a default gives the same recipe and the same digest.
    bare = stdin_recipe()
    full = stdin_recipe(success={"exit_codes": [0]}, output={"format": "text"}, schema=RECIPE_SCHEMA)
    assert recipe_sha256(validate_recipe(bare, help_text=HELP_STDIN)) == recipe_sha256(
        validate_recipe(full, help_text=HELP_STDIN))
    # Any change of the data changes the digest.
    other = validate_recipe(json_recipe(name="Fake agent 2"), help_text=HELP_JSON)
    assert recipe_sha256(other) != recipe_sha256(recipe)


def test_the_help_digest_does_not_depend_on_line_endings():
    assert help_sha256(HELP_JSON) == help_sha256(HELP_JSON.replace("\n", "\r\n"))
    assert validate_recipe(json_recipe(), help_text=HELP_JSON.replace("\n", "\r\n")).id == "recipe_fakeagent"


def test_the_effort_flag_is_the_flag_of_the_effort_group():
    assert effort_flags(validate_recipe(json_recipe(), help_text=HELP_JSON)) == ("--effort",)
    assert effort_flags(validate_recipe(stdin_recipe(), help_text=HELP_STDIN)) == ("--think",)
    joined = stdin_recipe(argv=["-q", {"if": "effort", "args": ["--think={effort}"]}], models=None)
    joined.pop("models")
    assert effort_flags(validate_recipe(joined, help_text=HELP_STDIN)) == ("--think",)
    plain = stdin_recipe(argv=["-q"])
    plain.pop("models"), plain.pop("efforts")
    assert effort_flags(validate_recipe(plain, help_text=HELP_STDIN)) == ()


def test_a_cmd_or_bat_program_is_allowed():
    for suffix in (".cmd", ".bat", ".CMD"):
        program = PROGRAM.rsplit(".", 1)[0] + suffix if os.name == "nt" else PROGRAM + suffix
        assert validate_recipe(json_recipe(program=program), help_text=HELP_JSON).program == program


def test_validation_is_pure_the_program_file_need_not_exist(tmp_path):
    missing = str(tmp_path / "nowhere" / ("agent.exe" if os.name == "nt" else "agent"))
    assert validate_recipe(json_recipe(program=missing), help_text=HELP_JSON).program == missing


def test_the_five_placeholders_are_the_closed_set():
    assert PLACEHOLDERS == ("model", "effort", "cwd", "task_file", "task_instruction")


# --------------------------------------------------------------------------- gate 1: recipe_shape_invalid

@pytest.mark.parametrize("change", [
    lambda r: r.update(extra="x"),                                    # an unknown key
    lambda r: r.pop("prompt"),                                        # a missing key
    lambda r: r.update(schema="maf.cli-recipe/2"),
    lambda r: r.update(id="codex_cli"),                               # without the prefix
    lambda r: r.update(id="recipe_X1"),
    lambda r: r.update(id="recipe_a"),                                # a slug of one character
    lambda r: r.update(id="recipe_" + "a" * 32),                      # a slug of 32 characters
    lambda r: r.update(id="recipe_1abc"),                             # a slug that starts with a digit
    lambda r: r.update(name=""),
    lambda r: r.update(name="Two\nlines"),
    lambda r: r.update(name="x" * 61),
    lambda r: r.update(prompt="argv"),
    lambda r: r.update(argv=["run"] * 33),
    lambda r: r.update(argv=["run", "x" * 257]),
    lambda r: r.update(argv=["run", "--no-color\x07"]),
    lambda r: r.update(argv=["run", ""]),
    lambda r: r.update(argv=["run", 7]),
    lambda r: r.update(argv=["run", {"if": "cwd", "args": ["--cwd", "{cwd}"]}, "--prompt-file", "{task_file}"]),
    lambda r: r.update(argv=["run", {"if": "model", "args": ["--model", "{model}"], "x": 1}, "--prompt-file",
                             "{task_file}"]),
    lambda r: r.update(argv=["run", {"if": "model", "args": [{"if": "model", "args": ["{model}"]}]}]),
    lambda r: r.update(permission_args={"admin": ["--read-only"]}),
    lambda r: r.update(permission_args={"read": "--read-only"}),
    lambda r: r.pop("permission_args"),                               # declared explicitly, always
    lambda r: r.update(permission_args=None),
    lambda r: r.update(permission_args={"read": ["--read-only"]}),    # both permissions, even an empty list
    lambda r: r["models"].update(provenance="cli_help"),
    lambda r: r["models"].update(values=["-rf"]),
    lambda r: r["models"].update(values=[]),
    lambda r: r["models"].update(values=["fake-model-1", "fake-model-1"]),
    lambda r: r["models"].update(extra="x"),
    lambda r: r["efforts"].update(provenance="person_declared"),
    lambda r: r["efforts"].update(values=[f"l{index}" for index in range(13)]),
    lambda r: r["efforts"].pop("observed_at"),
    lambda r: r.update(output={"format": "yaml"}),
    lambda r: r.update(output={"format": "json"}),                    # json needs text_path
    lambda r: r.update(output={"format": "text", "text_path": "a"}),  # text takes no text_path
    lambda r: r.update(output={"format": "json", "text_path": "a..b"}),
    lambda r: r.update(usage={"format": "xml", "fields": {"input_tokens": "a"}}),
    lambda r: r.update(help_sha256="abc"),
    lambda r: r.pop("models"),                                        # {model} with no evidence of models
])
def test_shape_problems_are_recipe_shape_invalid(change):
    raw = copy.deepcopy(json_recipe())
    change(raw)
    assert reason_of(raw) == "recipe_shape_invalid"


def test_a_non_mapping_and_evidence_without_its_placeholder_are_shape_problems():
    assert reason_of(["not", "a", "mapping"]) == "recipe_shape_invalid"
    no_model = stdin_recipe(argv=["-q", {"if": "effort", "args": ["--think", "{effort}"]}])
    assert reason_of(no_model, HELP_STDIN) == "recipe_shape_invalid"          # models given, no {model}


# --------------------------------------------------------------------------- gate 2: argv_not_list

@pytest.mark.parametrize("argv", [
    "run --format json --model {model} --prompt-file {task_file}",
    ("run", "--format", "json"),
    {"run": "--format"},
    None,
])
def test_an_argv_that_is_not_a_list_is_refused(argv):
    assert reason_of(json_recipe(argv=argv)) == "argv_not_list"


def test_the_args_of_a_group_must_be_a_list():
    raw = with_argv("run", {"if": "model", "args": "--model {model}"}, "--prompt-file", "{task_file}")
    assert reason_of(raw) == "argv_not_list"


# --------------------------------------------------------------------------- gate 3: unknown_placeholder

@pytest.mark.parametrize("item", ["{prompt}", "{Model}", "{ model }", "{}", "--x={objective}", "{model", "model}",
                                  "$(whoami)", "${model}", "%PATH%", "`id`", "<in", "out>"])
def test_an_unknown_placeholder_or_a_substitution_character_is_refused(item):
    assert reason_of(with_argv("run", item, "--prompt-file", "{task_file}")) == "unknown_placeholder"


def test_a_placeholder_in_the_permission_args_is_refused():
    raw = json_recipe(permission_args={"read": ["--read-only", "{cwd}"], "write": []})
    assert reason_of(raw) == "unknown_placeholder"


# --------------------------------------------------------------------------- gate 4: placeholder_misplaced

@pytest.mark.parametrize("argv", [
    ["run", {"if": "effort", "args": ["--{effort}"]}, "--prompt-file", "{task_file}"],
    ["run", {"if": "model", "args": ["-{model}x"]}, "--prompt-file", "{task_file}"],
    ["run", "--x={model}{effort}", "--prompt-file", "{task_file}"],
    ["run", "x{cwd}", "--prompt-file", "{task_file}"],
    ["run", "--cwd=pre{cwd}", "--prompt-file", "{task_file}"],
    ["run", "--cwd", "{cwd}", "--cwd", "{cwd}", "--prompt-file", "{task_file}"],            # repeated
    ["run", {"if": "model", "args": ["--model", "{model}"]}, {"if": "model", "args": ["-m", "{model}"]},
     "--prompt-file", "{task_file}"],                                                       # repeated in two groups
    ["run", {"if": "model", "args": ["--cwd", "{cwd}"]}, "--prompt-file", "{task_file}"],   # not the group's own
    ["run", {"if": "model", "args": ["--model"]}, "--prompt-file", "{task_file}"],          # a group without it
    ["run", {"if": "effort", "args": ["{effort}"]}, "--prompt-file", "{task_file}"],        # effort with no flag
    ["run", "--format", "json"],                                                            # file prompt, no file
])
def test_a_misplaced_placeholder_is_refused(argv):
    assert reason_of(with_argv(*argv)) == "placeholder_misplaced"


def test_a_stdin_recipe_cannot_name_the_prompt_file():
    raw = stdin_recipe(argv=["-q", "--model", "{task_file}"])
    raw.pop("models"), raw.pop("efforts")
    assert reason_of(raw, HELP_STDIN) == "placeholder_misplaced"
    raw = stdin_recipe(argv=["-q", "{task_instruction}"])
    raw.pop("models"), raw.pop("efforts")
    assert reason_of(raw, HELP_STDIN) == "placeholder_misplaced"


def test_a_placeholder_is_valid_as_a_whole_element_or_as_the_whole_value_after_equals():
    raw = with_argv("run", "--format=json", {"if": "model", "args": ["--model={model}"]},
                    {"if": "effort", "args": ["--effort={effort}"]}, "--cwd={cwd}", "-p", "{task_instruction}")
    recipe = validate_recipe(raw, help_text=HELP_JSON)
    assert recipe.placeholders == frozenset({"model", "effort", "cwd", "task_instruction"})


# --------------------------------------------------------------------------- gates 5 and 6: the help text

def test_a_flag_that_is_not_in_the_help_is_refused():
    assert reason_of(with_argv("run", "--temperature", "--prompt-file", "{task_file}")) == "flag_not_in_help"
    assert reason_of(with_argv("run", "--temperature=1", "--prompt-file", "{task_file}")) == "flag_not_in_help"
    assert reason_of(json_recipe(permission_args={"read": ["--sandbox-read"], "write": []})) == "flag_not_in_help"


def test_a_flag_counts_only_as_a_whole_word_of_the_help():
    # "--prompt" is in the help, "--prompt-f" only as a part of "--prompt-file", "-file" only inside it.
    assert validate_recipe(with_argv("run", "--prompt", "{task_instruction}"), help_text=HELP_JSON)
    assert reason_of(with_argv("run", "--prompt-f", "{task_file}")) == "flag_not_in_help"
    assert reason_of(with_argv("run", "-file", "{task_file}")) == "flag_not_in_help"


def test_a_literal_that_is_not_in_the_help_is_refused():
    assert reason_of(with_argv("exec", "--prompt-file", "{task_file}")) == "literal_not_in_help"
    assert reason_of(with_argv("run", "--format", "yaml", "--prompt-file", "{task_file}")) == "literal_not_in_help"
    assert reason_of(with_argv("run", "--format=yaml", "--prompt-file", "{task_file}")) == "literal_not_in_help"
    # "json" is a word of the help; "jso" is only a part of one.
    assert reason_of(with_argv("run", "--format", "jso", "--prompt-file", "{task_file}")) == "literal_not_in_help"


def test_the_help_must_be_the_one_the_recipe_was_checked_against():
    assert reason_of(json_recipe(), HELP_STDIN) == "help_mismatch"
    assert reason_of(json_recipe(help_sha256="0" * 64)) == "help_mismatch"


# --------------------------------------------------------------------------- gate 7: flag_bypasses_permissions

@pytest.mark.parametrize("raw", [
    with_argv("run", "--yolo", "--prompt-file", "{task_file}"),                       # it IS in the help
    with_argv("run", "--dangerously-skip-permissions", "--prompt-file", "{task_file}"),
    with_argv("run", "--allow-all-tools", "--prompt-file", "{task_file}"),             # even when not in the help
    with_argv("run", "--approval=yolo", "--prompt-file", "{task_file}"),
    with_argv("run", "--sandbox", "danger-full-access", "--prompt-file", "{task_file}"),
    with_argv("run", "--no_sandbox", "--prompt-file", "{task_file}"),
    with_argv("run", "--Trust-All", "--prompt-file", "{task_file}"),
    with_argv("run", "--bypass-approvals", "--prompt-file", "{task_file}"),
    with_argv("run", "--skip-permission-checks", "--prompt-file", "{task_file}"),
    json_recipe(permission_args={"read": ["--read-only"], "write": ["--yolo"]}),
])
def test_a_flag_that_skips_permissions_is_refused_even_when_the_help_has_it(raw):
    assert reason_of(raw) == "flag_bypasses_permissions"


# Gate 7 after the review: an invented help whose options decide approvals, permissions and the sandbox.
HELP_GATES = """Usage: gateagent [options]

Options:
  -a, --approval-mode <mode>    When to ask before acting: default, never, always
  --ask-for-approval <policy>   untrusted, on-request, never
  -s, --sandbox <mode>          read-only, workspace-write, off
  --permission-mode <mode>      default, plan, acceptEdits, dontAsk
  --approve <when>              always, ask
  --trust-folder[=<bool>]       Trust the folder: true, false
  --no-confirm                  Do not ask before running commands
  --skip-git-check              Skip the git check
  -y, --yes                     Answer yes to every question
  --read-only                   Do not change any file
  --prompt-file <path>          Read the instruction from a file
"""


def gated(*, read=("--read-only",), write=("--sandbox", "workspace-write"), argv=("--prompt-file", "{task_file}")):
    return with_argv(*argv, permission_args={"read": list(read), "write": list(write)},
                     help_sha256=help_sha256(HELP_GATES))


@pytest.mark.parametrize("raw", [
    gated(write=["--approval-mode", "never"]),                     # the case of the review
    gated(write=["--approval-mode=never"]),
    gated(write=["-a", "never"]),                                  # a short flag, read with its help line's long name
    gated(write=["--ask-for-approval", "never"]),
    gated(write=["--sandbox", "off"]),
    gated(write=["-s", "off"]),
    gated(write=["--permission-mode", "acceptEdits"]),
    gated(write=["--permission-mode=dontAsk"]),
    gated(write=["--approve", "always"]),
    gated(read=["--trust-folder=true"]),
    gated(write=["--no-confirm"]),
    gated(write=["--skip-git-check"]),
    gated(write=["-y"]),                                           # "-y, --yes"
    gated(argv=["--approval-mode", "never", "--prompt-file", "{task_file}"]),
])
def test_an_option_or_value_that_turns_approvals_or_the_sandbox_off_is_refused(raw):
    assert reason_of(raw, HELP_GATES) == "flag_bypasses_permissions"


@pytest.mark.parametrize("argv", [
    ["--sandbox", "read-only", "--prompt-file", "{task_file}"],
    ["-s", "read-only", "--prompt-file", "{task_file}"],
    ["--approval-mode=default", "--prompt-file", "{task_file}"],
    ["--prompt-file", "{task_file}", {"if": "model", "args": ["--approval-mode", "{model}"]}],
])
def test_an_approval_permission_or_sandbox_option_belongs_only_in_permission_args(argv):
    assert reason_of(gated(argv=argv), HELP_GATES) == "permission_flag_misplaced"


@pytest.mark.parametrize("read,write", [
    (["--read-only"], ["--sandbox", "workspace-write"]),
    (["-s", "read-only"], ["--approval-mode", "default"]),
    (["--ask-for-approval", "untrusted"], ["--ask-for-approval=on-request"]),
    ([], []),                                                      # declared, and empty: the CLI's own defaults
])
def test_approval_and_sandbox_options_that_keep_their_gate_on_pass_in_permission_args(read, write):
    recipe = validate_recipe(gated(read=read, write=write), help_text=HELP_GATES)
    assert recipe.read_args == tuple(read) and recipe.write_args == tuple(write)


def test_the_module_says_what_the_permission_gate_cannot_see():
    doc = recipe_module.__doc__
    assert "EXA-T21b" in doc and "reviewed by the person" in doc


# --------------------------------------------------------------------------- gate 8: program_invalid

@pytest.mark.parametrize("program", [
    "fakeagent", "bin/fakeagent", r".\fakeagent.exe", "",
    PROGRAM.replace("fakeagent.exe", "fake*.exe").replace("bin/fakeagent", "bin/fake*"),
    PROGRAM + " && whoami", PROGRAM + ";x", PROGRAM.replace("fakeagent", "fake%x%agent"),
    r"C:\Windows\System32\cmd.exe" if os.name == "nt" else "/bin/sh",
    r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe" if os.name == "nt" else "/bin/bash",
    r"C:\Tools\pwsh.exe" if os.name == "nt" else "/usr/bin/env",
    r"C:\Tools\bash.cmd" if os.name == "nt" else "/usr/local/bin/zsh",
    (r"C:\Tools\agent.ps1" if os.name == "nt" else "/opt/agent.ps1"),
    (r"C:\Tools\agent.vbs" if os.name == "nt" else "/opt/agent.vbs"),
    (r"C:\Tools\agent.sh" if os.name == "nt" else "/opt/agent.sh"),
    PROGRAM + "\n",
])
def test_an_invalid_program_is_refused(program):
    assert reason_of(json_recipe(program=program)) == "program_invalid"


# --------------------------------------------------------------------------- gate 9: usage_field_unknown, success_invalid

@pytest.mark.parametrize("usage", [
    {"format": "json", "fields": {"cost_usd": "stats.cost"}},
    {"format": "json", "fields": {"input_tokens": "stats..input"}},
    {"format": "json", "fields": {"input_tokens": "a.b.c.d.e.f.g.h"}},                  # seven dots
    {"format": "json", "fields": {"input_tokens": "stats.tokens[0]"}},
    {"format": "json", "fields": {"input_tokens": 3}},
])
def test_a_usage_field_outside_the_closed_set_or_with_a_bad_path_is_refused(usage):
    assert reason_of(json_recipe(usage=usage)) == "usage_field_unknown"


def test_the_usage_keys_are_those_of_the_transport():
    fields = {key: "stats.value" for key in sorted(_USAGE_KEYS)}
    recipe = validate_recipe(json_recipe(usage={"format": "jsonl", "fields": fields}), help_text=HELP_JSON)
    assert {key for key, _ in recipe.usage.fields} == set(_USAGE_KEYS)
    assert validate_recipe(json_recipe(usage={"format": "json", "fields": {"input_tokens": "a.b.c.d.e.f.g"}}),
                           help_text=HELP_JSON)                                       # six dots


@pytest.mark.parametrize("success", [
    {"exit_codes": []},
    {"exit_codes": [256]},
    {"exit_codes": [-1]},
    {"exit_codes": [True]},
    {"exit_codes": ["0"]},
    {"exit_codes": [0, 0]},
    {"exit_codes": list(range(9))},
    {"exit_codes": [0], "extra": 1},
    {"json_field": {"path": "status"}},
    {"json_field": {"path": "status..x", "equals": "ok"}},
    {"json_field": {"path": "status", "equals": ["ok"]}},
    {"json_field": {"path": "status", "equals": "x" * 81}},
    {"json_field": {"path": "status", "equals": float("nan")}},
    {"line_contains": ""},
    {"line_contains": "x" * 81},
    {"line_contains": "two\nlines"},
    "exit 0",
])
def test_an_invalid_success_rule_is_refused(success):
    assert reason_of(json_recipe(success=success)) == "success_invalid"


def test_a_json_field_needs_a_json_output():
    assert reason_of(stdin_recipe(success={"json_field": {"path": "status", "equals": "ok"}}),
                     HELP_STDIN) == "success_invalid"


def test_a_success_rule_takes_text_numbers_and_booleans():
    for equals in ("ok", 0, 1.5, True):
        recipe = validate_recipe(json_recipe(success={"exit_codes": [0, 2], "json_field": {"path": "a.b", "equals": equals},
                                                      "line_contains": "Task finished"}), help_text=HELP_JSON)
        assert recipe.success.json_equals == equals and type(recipe.success.json_equals) is type(equals)
        assert recipe.success.exit_codes == (0, 2) and recipe.success.line_contains == "Task finished"


# --------------------------------------------------------------------------- gate 10: effort_not_in_help

@pytest.mark.parametrize("values", [["low", "turbo"], ["High"], ["-high"], ["low high"], ["x" * 33]])
def test_an_effort_level_the_help_does_not_name_is_refused(values):
    raw = json_recipe()
    raw["efforts"]["values"] = values
    assert reason_of(raw) == "effort_not_in_help"


# --------------------------------------------------------------------------- the error

def test_the_error_says_the_reason_and_where():
    with pytest.raises(RecipeError) as caught:
        validate_recipe(with_argv("run", "{prompt}", "--prompt-file", "{task_file}"), help_text=HELP_JSON)
    assert caught.value.reason == caught.value.code == "unknown_placeholder"
    assert caught.value.where == "argv[1]"
    assert isinstance(caught.value, ValueError)


def test_the_help_text_is_required():
    with pytest.raises(RecipeError) as caught:
        validate_recipe(json_recipe(), help_text=None)
    assert caught.value.reason == "recipe_shape_invalid"


def test_the_recipe_module_never_starts_a_process():
    source = Path(recipe_module.__file__).read_text(encoding="utf-8")
    for word in ("subprocess", "os.system", "Popen", "shell=True", "from . import process", "import process"):
        assert word not in source
