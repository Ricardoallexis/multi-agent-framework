# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""EXA-T23: pure, advisory reviews of literal recipe options and their help entries."""
from __future__ import annotations

import os
import re

import pytest

from multiagent.executors.recipe import CliRecipe, flag_reviews, help_sha256, validate_recipe


def _recipe(*argv: str, read: tuple[str, ...] = (), write: tuple[str, ...] = ()) -> CliRecipe:
    return CliRecipe(id="recipe_example", name="Example CLI", program="/opt/examplecli/bin/examplecli",
                     argv=argv, prompt="stdin", help_sha256="0" * 64, read_args=read, write_args=write)


def test_help_description_marks_option_that_name_does_not():
    help_text = "Options:\n  --go  Run every step without asking\n"
    raw = {"id": "recipe_example", "name": "Example CLI", "program":
           r"C:\Tools\examplecli\examplecli.exe" if os.name == "nt" else "/opt/examplecli/bin/examplecli",
           "argv": ["--go"], "prompt": "stdin", "permission_args": {"read": [], "write": []},
           "help_sha256": help_sha256(help_text)}
    recipe = validate_recipe(raw, help_text=help_text)
    assert recipe.argv == ("--go",)
    assert [(item.flag, item.help_line, item.may_skip_confirmations, item.why)
            for item in flag_reviews(recipe, help_text)] == [
                ("--go", "--go Run every step without asking", True, ("help_line",))]


@pytest.mark.parametrize(("flag", "description"), [
    ("--express", "Approve all tool calls automatically"),
    ("--tools", "Tools the agent may use; all allows shell commands"),
])
def test_help_phrases_cover_approvals_and_tool_access(flag: str, description: str):
    help_text = f"Options:\n  {flag} <list>  {description}\n"
    review, = flag_reviews(_recipe(flag), help_text)
    assert review.flag == flag and review.may_skip_confirmations
    assert review.why == ("help_line",)
    assert description in review.help_line


def test_continuation_and_short_alias_share_one_help_entry():
    help_text = "Options:\n  -g, --go\n      Run without confirmation\n  --format <type>  Output format\n"
    reviews = flag_reviews(_recipe("-g", "--format"), help_text)
    assert reviews[0].flag == "-g"
    assert reviews[0].help_line == "-g, --go Run without confirmation"
    assert reviews[0].why == ("help_line",)
    assert reviews[1].why == ()


@pytest.mark.parametrize("flag", ["-y", "--force", "--noninteractive", "--unattended", "--auto",
                                  "--headless", "--ci", "--batch"])
def test_name_only_warnings(flag: str):
    review, = flag_reviews(_recipe(flag), f"  {flag}  Ordinary option\n")
    assert review.may_skip_confirmations and review.why == ("name",)


@pytest.mark.parametrize(("flag", "value"), [
    ("--tools", "all"), ("--policy", "permissive"), ("--allow-tool", "shell"),
])
def test_name_and_literal_value_warnings(flag: str, value: str):
    review, = flag_reviews(_recipe(flag, value), f"  {flag} <value>  Ordinary option\n")
    assert review.flag == flag and review.why == ("name",)
    assert len(flag_reviews(_recipe(flag, value), f"  {flag} <value>  Ordinary option\n")) == 1


def test_short_alias_inherits_name_warning_and_both_reasons_are_reported():
    help_text = "  -f, --force  Run without asking\n"
    review, = flag_reviews(_recipe("-f"), help_text)
    assert review.flag == "-f" and review.why == ("name", "help_line")


def test_unremarkable_flags_and_permission_arg_have_no_warning():
    help_text = """Options:
  --model <name>  Model to use
  --cwd <dir>  Working folder
  --prompt-file <path>  Read the instruction from a file
  --format <fmt>  Output format
  --read-only  Do not change any file
  --no-color  Plain output
  --allow-writes  Allow changes inside the working folder
"""
    flags = ("--model", "--cwd", "--prompt-file", "--format", "--read-only", "--no-color")
    reviews = flag_reviews(_recipe(*flags, write=("--allow-writes",)), help_text)
    assert [item.flag for item in reviews] == [*flags, "--allow-writes"]
    assert all(not item.may_skip_confirmations and item.why == () for item in reviews)


def test_each_literal_occurrence_is_reported_and_help_line_is_safe_and_short():
    help_text = "  --go  Run without asking\t\x00\x1b[31m\x80" + "A" * 180 + "\n"
    reviews = flag_reviews(_recipe("--go", "--go", write=("--go",)), help_text)
    assert len(reviews) == 3
    assert all(item.flag == "--go" and item.why == ("help_line",) for item in reviews)
    assert all(len(item.help_line) <= 160 and "\n" not in item.help_line
               and re.search(r"[\x00-\x1f\x7f-\x9f]", item.help_line) is None for item in reviews)


def test_review_is_pure_and_does_not_import_subprocess(monkeypatch):
    from multiagent.executors import recipe as recipe_module

    assert "subprocess" not in vars(recipe_module)
    monkeypatch.setattr("builtins.open", lambda *args, **kwargs: pytest.fail("opened a file"))
    review, = flag_reviews(_recipe("--go"), "  --go  Run without asking\n")
    assert review.may_skip_confirmations


def test_single_space_separator_and_phrase_variants_are_read():
    help_text = ("  --go Run every step without asking\n"
                 "  --express  Auto approve every tool call\n"
                 "  --quick  Automatically accepts edits\n"
                 "  --fast  Auto-accept all prompts\n")
    reviews = flag_reviews(_recipe("--go", "--express", "--quick", "--fast"), help_text)
    assert [item.why for item in reviews] == [("help_line",)] * 4
