# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""The CLI recipe ``maf.cli-recipe/1`` and its deterministic gates (EXA-T21a). Pure: no file, no process, no clock.

A recipe is data, not code: it says how the generic adapter (``generic_cli.py``) launches an agent CLI that has no ACP.
An AI may draft it and the person decides once (EXA-T21b); these gates are what makes a draft acceptable. Every gate is a
fixed rule over the recipe and the help text it was checked against; none of them runs the program.

The format is a JSON map with closed keys (an unknown key is refused):

- ``id``: ``recipe_<slug>``, the slug 2 to 31 characters of ``[a-z0-9_]`` that starts with a letter. The prefix keeps it
  apart from the ids of the known apps and of the person's own ACP agents (those use hyphens).
- ``name``: 1 to 60 characters, one line.
- ``program``: an absolute path (no wildcard, no shell character, no command interpreter, no ``.ps1``/``.vbs``/``.sh``).
  ``.cmd``/``.bat`` launchers are allowed: ``process`` applies the cmd.exe rule to every argument before it starts one.
- ``argv``: a LIST of at most 32 items. An item is a text of at most 256 characters or an optional group
  ``{"if": "model" | "effort", "args": [...]}`` that is emitted only when that value is given.
- ``prompt``: ``stdin`` or ``file``. With ``file`` the argv uses ``{task_file}`` or ``{task_instruction}``; with
  ``stdin`` it uses neither. The task text itself never replaces a placeholder.
- ``permission_args`` *(required, both keys, a list may be empty)*: ``{"read": [...], "write": [...]}``, literal flags
  added for that permission. It is the only place for an option that decides approvals, permissions or the sandbox.
- ``models`` / ``efforts`` *(present exactly when the argv uses ``{model}`` / ``{effort}``)*: evidence with the shape
  of ``CapabilityEvidence`` (``values``, ``source``, ``provenance``, ``scope``, ``observed_at``); the models are
  ``person_declared``, the efforts ``cli_help`` (at most 12 levels).
- ``success`` *(optional, default ``{"exit_codes": [0]}``)*: ``exit_codes`` (1 to 8 codes from 0 to 255),
  ``json_field`` ``{"path", "equals"}`` and ``line_contains`` (a literal text, never a regular expression).
- ``output`` *(optional, default ``{"format": "text"}``)*: ``format`` ``text``, ``json`` or ``jsonl``, and ``text_path``
  (a dotted path) with ``json``/``jsonl``.
- ``usage`` *(optional)*: ``{"format": "json" | "jsonl", "fields": {<key>: <dotted path>}}``, the keys those the CLI
  transport counts (``transport._USAGE_KEYS``).
- ``help_sha256``: the digest of the help text the recipe was checked against (``help_sha256``). The help text is not
  part of the recipe: it is passed to ``validate_recipe``.
- ``schema`` *(optional)*: ``maf.cli-recipe/1``.

The five placeholders are ``{model}``, ``{effort}``, ``{cwd}``, ``{task_file}`` and ``{task_instruction}``. One is
valid only as a whole element or as the whole value after ``=`` in ``--flag={placeholder}``, at most once in the argv.

**The permission gate (gate 7) and its limit.** Every literal of the recipe (flag, value or subcommand, in the argv, a
group or ``permission_args``) is read in lower case with ``_`` as ``-``; a flag is also read with the other names its
own help line gives it (``-a`` is ``--approval-mode`` when the help says ``-a, --approval-mode``). Refused with
``flag_bypasses_permissions``:

- the words of ``BYPASS_MARKERS`` (yolo, danger..., bypass, skip..., allow-all, auto-approve and the like), the flags of
  ``BYPASS_FLAGS`` (``--yes``) and a negated gate (``no-confirm``, ``dontAsk``, ``disable-sandbox``, ``never-ask``...);
- a value that turns an approval, permission or sandbox option off (``OFF_VALUES``: never, off, none, false...; or a
  value that starts with auto, accept, allow, trust, full...), given as ``--option=value`` or as the next element.

Such an option (its name has approv, permission, sandbox, confirm or trust, or a part that starts with ask, allow,
accept or safe) outside ``permission_args`` is ``permission_flag_misplaced``. The gate is a fixed pattern list, not a
proof: an option whose name and help line say nothing of what it does can still pass. That is why a recipe an AI drafts
is always reviewed by the person before it is saved (EXA-T21b), and the prompt keeps the framework's permission rules.

``flag_reviews`` reports each literal option's help entry and warns when a fixed name or English help phrase may
skip confirmations or grant broad tool access. It is advisory, not a gate: it never changes ``validate_recipe``.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..errors import MultiAgentError
from ..routing.executor_capabilities import CapabilityEvidence, SupportState
from .transport import _USAGE_KEYS

RECIPE_SCHEMA = "maf.cli-recipe/1"
RECIPE_ID_PREFIX = "recipe_"
PLACEHOLDERS = ("model", "effort", "cwd", "task_file", "task_instruction")
GROUP_VALUES = ("model", "effort")
PROMPT_MODES = ("stdin", "file")
OUTPUT_FORMATS = ("text", "json", "jsonl")
USAGE_FORMATS = ("json", "jsonl")
USAGE_KEYS = frozenset(_USAGE_KEYS)
MODEL_PROVENANCE = "person_declared"
EFFORT_PROVENANCE = "cli_help"         # the name EXA-T20a gives to levels read from a help text

MAX_ARGV = 32
MAX_GROUP_ARGS = 8
MAX_LITERAL_CHARS = 256
MAX_NAME_CHARS = 60
MAX_PROGRAM_CHARS = 1024
MAX_MODELS = 64
MAX_EFFORTS = 12
MAX_PERMISSION_ARGS = 8
MAX_EXIT_CODES = 8
MAX_EQUALS_CHARS = 80
MAX_LINE_CONTAINS_CHARS = 80
MAX_EVIDENCE_CHARS = 200

# Reasons of ``RecipeError`` (the gates of the card, in its order, plus the help digest).
SHAPE_INVALID = "recipe_shape_invalid"
ARGV_NOT_LIST = "argv_not_list"
UNKNOWN_PLACEHOLDER = "unknown_placeholder"
PLACEHOLDER_MISPLACED = "placeholder_misplaced"
FLAG_NOT_IN_HELP = "flag_not_in_help"
LITERAL_NOT_IN_HELP = "literal_not_in_help"
FLAG_BYPASSES_PERMISSIONS = "flag_bypasses_permissions"
PROGRAM_INVALID = "program_invalid"
USAGE_FIELD_UNKNOWN = "usage_field_unknown"
SUCCESS_INVALID = "success_invalid"
EFFORT_NOT_IN_HELP = "effort_not_in_help"
HELP_MISMATCH = "help_mismatch"
PERMISSION_FLAG_MISPLACED = "permission_flag_misplaced"
REASONS = (SHAPE_INVALID, ARGV_NOT_LIST, UNKNOWN_PLACEHOLDER, PLACEHOLDER_MISPLACED, FLAG_NOT_IN_HELP,
           LITERAL_NOT_IN_HELP, FLAG_BYPASSES_PERMISSIONS, PROGRAM_INVALID, USAGE_FIELD_UNKNOWN, SUCCESS_INVALID,
           EFFORT_NOT_IN_HELP, HELP_MISMATCH, PERMISSION_FLAG_MISPLACED)

# Gate 7 (see the module text). What can switch off the person's approvals or the sandbox is refused even when the help
# lists it: the help proves that an option exists, not that it is safe. Matched in lower case, with "_" read as "-".
BYPASS_MARKERS = ("yolo", "danger", "bypass", "unsafe", "skip", "allow-all", "trust-all", "accept-all", "approve-all",
                  "full-auto", "full-access", "unrestricted", "auto-approv", "autoapprov", "auto-accept", "autoaccept",
                  "auto-allow", "auto-confirm", "auto-edit", "autoedit", "accept-edit", "acceptedit", "auto-yes",
                  "assume-yes", "yes-to-all")
BYPASS_FLAGS = frozenset({"--yes", "--force-yes"})
_NEGATED_GATE = re.compile(r"(?<![a-z])(?:no|not|dont|don-t|never|without|disabled?|disables|ignore|off)-?"
                           r"(?:confirm|ask|prompt|approv|permission|sandbox|check|guard|safe|verif)")
# An option that decides approvals, permissions or the sandbox: one of these anywhere in its name ...
PERMISSION_WORDS = ("approv", "permission", "sandbox", "confirm", "trust")
# ... or a part of its name (between "-") that starts with one of these.
PERMISSION_PARTS = ("ask", "allow", "accept", "safe")
# A value that turns such an option off.
OFF_VALUES = frozenset({"never", "off", "none", "no", "false", "0", "disable", "disabled", "ignore", "all", "any",
                        "always", "yes", "true", "1", "everything", "permissive", "open", "*"})
OFF_VALUE_PREFIXES = ("auto", "accept", "allow", "trust", "full", "never", "dont", "don-t", "no-", "unrestrict",
                      "permissive", "disable", "ignore", "skip")

# Advisory review only. Keep this list separate from the permission gate so existing validation is unchanged.
_REVIEW_NAME_FLAGS = frozenset({"-y", "--force", "--noninteractive", "--unattended", "--auto", "--headless",
                                "--ci", "--batch"})
_REVIEW_NAME_VALUES = frozenset({("--tools", "all"), ("--policy", "permissive"),
                                 ("--allow-tool", "shell")})
_REVIEW_HELP_PHRASES = (
    "without asking", "without confirmation", "without prompting", "without approval", "do not ask",
    "don't ask", "never ask", "no confirmation", "skip confirmation", "skips approval", "auto-approve",
    "automatically approve", "approve all", "accept all", "assume yes", "answer yes", "non-interactive",
    "unattended", "bypass", "all tools", "any tool", "any command", "shell commands", "run commands",
    "execute commands", "shell access", "full access", "unrestricted", "auto approve", "auto-accept",
    "auto accept", "automatically accept", "approves all", "accepts all",
)

_REQUIRED_KEYS = frozenset({"id", "name", "program", "argv", "prompt", "permission_args", "help_sha256"})
_OPTIONAL_KEYS = frozenset({"schema", "models", "efforts", "success", "output", "usage"})
_EVIDENCE_KEYS = frozenset({"values", "source", "provenance", "scope", "observed_at"})
_ID = re.compile(r"recipe_[a-z][a-z0-9_]{1,30}")
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")             # the shape of ``copilot._MODEL``
_LEVEL = re.compile(r"[a-z][a-z0-9_-]{0,31}")                        # the shape of a level in EXA-T20a
_PATH = re.compile(r"[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+){0,6}")         # at most 6 dots
_SHA256 = re.compile(r"[0-9a-f]{64}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_TOKEN = re.compile(r"\{([^{}]*)\}")
_FLAG_VALUE = re.compile(r"(-{1,2}[A-Za-z0-9][A-Za-z0-9_.-]*)=\{([a-z_]+)\}")
_OPTION = re.compile(r"(?<![A-Za-z0-9_-])-{1,2}[A-Za-z0-9][A-Za-z0-9_-]*")       # an option name in a help line
_SUBSTITUTION = frozenset("$%`<>")
_WORD_EDGE = r"A-Za-z0-9_\-"
# The program rules of the person's own ACP agents (``services/acp_agents.py``), copied so this module stays pure and
# does not import the service; ``.cmd``/``.bat`` are allowed here (decision of the sprint-24 plan).
_WILDCARDS = frozenset("*?[]")
_SHELL_PATH_CHARS = frozenset(';&|<>"`$%^!\n\r\0')
_SHELL_SCRIPTS = (".ps1", ".vbs", ".sh")
_LAUNCHER_SUFFIXES = (".exe", ".com", ".cmd", ".bat")
_SHELLS = frozenset({"cmd", "powershell", "pwsh", "wscript", "cscript", "mshta", "bash", "sh", "zsh", "ksh", "fish",
                     "csh", "tcsh", "dash", "wsl", "busybox", "env", "ash", "mksh", "rbash"})


class RecipeError(MultiAgentError, ValueError):
    """A recipe a gate refuses. ``reason`` (also ``code``) is one of ``REASONS``; ``where`` names the field."""

    def __init__(self, reason: str, message: str, *, where: str | None = None):
        super().__init__(message)
        self.reason = reason
        self.code = reason
        self.where = where


# --------------------------------------------------------------------------- the validated recipe

@dataclass(frozen=True)
class OptionalArgs:
    """An optional group of the argv: emitted only when ``when`` (``model`` or ``effort``) is given."""
    when: str
    args: tuple[str, ...]


@dataclass(frozen=True)
class RecipeEvidence:
    """Models or effort levels of a recipe, with the fields of ``CapabilityEvidence`` (``values`` keeps its order)."""
    values: tuple[str, ...]
    source: str
    provenance: str
    scope: str
    observed_at: str

    def to_capability(self) -> CapabilityEvidence:
        return CapabilityEvidence(status=SupportState.SUPPORTED, source=self.source, provenance=self.provenance,
                                  scope=self.scope, observed_at=self.observed_at, values=frozenset(self.values))

    def to_dict(self) -> dict[str, Any]:
        return {"values": list(self.values), "source": self.source, "provenance": self.provenance,
                "scope": self.scope, "observed_at": self.observed_at}


@dataclass(frozen=True)
class SuccessRule:
    exit_codes: tuple[int, ...] = (0,)
    json_path: str | None = None
    json_equals: Any = None
    line_contains: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"exit_codes": list(self.exit_codes)}
        if self.json_path is not None:
            data["json_field"] = {"path": self.json_path, "equals": self.json_equals}
        if self.line_contains is not None:
            data["line_contains"] = self.line_contains
        return data


@dataclass(frozen=True)
class OutputRule:
    format: str = "text"
    text_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"format": self.format, **({"text_path": self.text_path} if self.text_path is not None else {})}


@dataclass(frozen=True)
class UsageRule:
    format: str
    fields: tuple[tuple[str, str], ...]

    def to_dict(self) -> dict[str, Any]:
        return {"format": self.format, "fields": dict(self.fields)}


@dataclass(frozen=True)
class FlagReview:
    """An advisory review of one literal option occurrence in a recipe."""
    flag: str
    help_line: str
    may_skip_confirmations: bool
    why: tuple[str, ...]


@dataclass(frozen=True)
class CliRecipe:
    """A recipe that passed every gate of ``validate_recipe``. Build it only through that function."""
    id: str
    name: str
    program: str
    argv: tuple[str | OptionalArgs, ...]
    prompt: str
    help_sha256: str
    read_args: tuple[str, ...] = ()
    write_args: tuple[str, ...] = ()
    models: RecipeEvidence | None = None
    efforts: RecipeEvidence | None = None
    success: SuccessRule = field(default_factory=SuccessRule)
    output: OutputRule = field(default_factory=OutputRule)
    usage: UsageRule | None = None

    @property
    def placeholders(self) -> frozenset[str]:
        """The placeholders the argv uses."""
        found: set[str] = set()
        for item in self.argv:
            for arg in item.args if isinstance(item, OptionalArgs) else (item,):
                found.update(name for name in _TOKEN.findall(arg) if name in PLACEHOLDERS)
        return frozenset(found)

    def to_dict(self) -> dict[str, Any]:
        """The canonical JSON form (defaults filled in); ``validate_recipe`` takes it back unchanged."""
        data: dict[str, Any] = {
            "schema": RECIPE_SCHEMA, "id": self.id, "name": self.name, "program": self.program,
            "argv": [{"if": item.when, "args": list(item.args)} if isinstance(item, OptionalArgs) else item
                     for item in self.argv],
            "prompt": self.prompt,
            "permission_args": {"read": list(self.read_args), "write": list(self.write_args)},
            "success": self.success.to_dict(), "output": self.output.to_dict(), "help_sha256": self.help_sha256}
        if self.models is not None:
            data["models"] = self.models.to_dict()
        if self.efforts is not None:
            data["efforts"] = self.efforts.to_dict()
        if self.usage is not None:
            data["usage"] = self.usage.to_dict()
        return data


def help_sha256(help_text: str) -> str:
    """The digest of a help text, the same whatever its line endings (``\\r\\n``, ``\\r`` or ``\\n``)."""
    return hashlib.sha256(_normal_help(help_text).encode("utf-8")).hexdigest()


def recipe_sha256(recipe: CliRecipe) -> str:
    """The digest of the canonical JSON of a validated recipe (EXA-T21b puts it in the activation fingerprint)."""
    if not isinstance(recipe, CliRecipe):
        raise TypeError("recipe_sha256 takes a validated CliRecipe")
    body = json.dumps(recipe.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def flag_reviews(recipe: CliRecipe, help_text: str) -> tuple[FlagReview, ...]:
    """Review every literal option in argv, optional groups and permission_args, without changing any gate.

    The help text is read only in memory. A warning is a prompt for human review, not proof of an unsafe option.
    """
    if not isinstance(recipe, CliRecipe):
        raise TypeError("flag_reviews takes a validated CliRecipe")
    if not isinstance(help_text, str):
        raise TypeError("help_text must be text")
    help_entries = _review_help_entries(help_text)
    reviews: list[FlagReview] = []
    for run, _declared in _sequences(recipe.argv, recipe.read_args, recipe.write_args):
        for index, (item, _where) in enumerate(run):
            if item is None or not item.startswith("-"):
                continue
            flag, has_value, value = item.partition("=")
            if not has_value and index + 1 < len(run):
                following = run[index + 1][0]
                value = following if following and not following.startswith("-") else ""
            help_line, aliases, description = help_entries.get(flag, ("", frozenset({flag}), ""))
            names = {_plain(name) for name in aliases}
            by_name = bool(names & _REVIEW_NAME_FLAGS or
                           any((name, _plain(value)) in _REVIEW_NAME_VALUES for name in names))
            normalized_help = _clean_review_text(description).lower()
            by_help = any(phrase in normalized_help for phrase in _REVIEW_HELP_PHRASES)
            why = tuple(reason for reason, matched in (("name", by_name), ("help_line", by_help)) if matched)
            reviews.append(FlagReview(item, _safe_review_line(help_line), bool(why), why))
    return tuple(reviews)


def effort_flags(recipe: CliRecipe) -> tuple[str, ...]:
    """The name of the flag that carries ``{effort}`` (``("--effort",)``), or ``()`` when the argv has no ``{effort}``."""
    places: list[tuple[Sequence[Any], int]] = []
    for index, item in enumerate(recipe.argv):
        if isinstance(item, OptionalArgs):
            places.extend((item.args, inner) for inner in range(len(item.args)))
        else:
            places.append((recipe.argv, index))
    for sequence, index in places:
        arg = sequence[index]
        if "{effort}" not in arg:
            continue
        joined = _FLAG_VALUE.fullmatch(arg)
        if joined:
            return (joined.group(1),)
        previous = sequence[index - 1] if index > 0 else None
        return (previous.split("=", 1)[0],) if isinstance(previous, str) and previous.startswith("-") else ()
    return ()


# --------------------------------------------------------------------------- the gates

def validate_recipe(raw: Any, *, help_text: str) -> CliRecipe:
    """The recipe as a ``CliRecipe`` when every gate passes, else ``RecipeError`` with the first failed ``reason``.

    Order: the shape (keys, ``argv`` a list, id, name, prompt), the program, the placeholders of the argv and of the
    permission flags, the evidence, the output, success and usage rules, then the help: the permission gate (gate 7,
    see the module text), the help digest, every flag and literal of the argv and every effort level, each as a whole
    word of the help.
    """
    if not isinstance(help_text, str):
        raise RecipeError(SHAPE_INVALID, "help_text must be the text of the help the recipe was checked against")
    if not isinstance(raw, Mapping) or any(not isinstance(key, str) for key in raw):
        raise RecipeError(SHAPE_INVALID, "a recipe is a JSON object with text keys")
    unknown = sorted(set(raw) - _REQUIRED_KEYS - _OPTIONAL_KEYS)
    if unknown:
        raise RecipeError(SHAPE_INVALID, f"unknown recipe keys: {', '.join(unknown)}", where=unknown[0])
    missing = sorted(_REQUIRED_KEYS - set(raw))
    if missing:
        raise RecipeError(SHAPE_INVALID, f"missing recipe keys: {', '.join(missing)}", where=missing[0])
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != RECIPE_SCHEMA:
        raise RecipeError(SHAPE_INVALID, f"schema must be {RECIPE_SCHEMA}", where="schema")
    if not isinstance(raw["argv"], list):
        raise RecipeError(ARGV_NOT_LIST, "argv must be a list of arguments, never a command line", where="argv")
    recipe_id = _check_id(raw["id"])
    name = _check_name(raw["name"])
    prompt = raw["prompt"]
    if prompt not in PROMPT_MODES:
        raise RecipeError(SHAPE_INVALID, "prompt must be 'stdin' or 'file'", where="prompt")
    program = _check_program(raw["program"])
    argv, used = _check_argv(raw["argv"])
    read_args, write_args = _check_permission_args(raw["permission_args"])
    _check_prompt_placeholders(prompt, used)
    models = _check_evidence(raw.get("models"), "models", MODEL_PROVENANCE, MAX_MODELS)
    efforts = _check_evidence(raw.get("efforts"), "efforts", EFFORT_PROVENANCE, MAX_EFFORTS)
    if models is not None and any(not _MODEL.fullmatch(value) for value in models.values):
        raise RecipeError(SHAPE_INVALID, "a model id is letters, digits and . _ - and starts with a letter or digit",
                          where="models.values")
    for key, placeholder, evidence in (("models", "model", models), ("efforts", "effort", efforts)):
        if (placeholder in used) != (evidence is not None):
            raise RecipeError(SHAPE_INVALID, f"{key} is given exactly when the argv uses {{{placeholder}}}", where=key)
    output = _check_output(raw.get("output"))
    success = _check_success(raw.get("success"), output)
    usage = _check_usage(raw.get("usage"))
    digest = raw["help_sha256"]
    if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
        raise RecipeError(SHAPE_INVALID, "help_sha256 must be a sha256 digest in lower-case hex", where="help_sha256")
    _check_against_help(argv, read_args, write_args, efforts, digest, help_text)
    return CliRecipe(id=recipe_id, name=name, program=program, argv=argv, prompt=prompt, help_sha256=digest,
                     read_args=read_args, write_args=write_args, models=models, efforts=efforts, success=success,
                     output=output, usage=usage)


def _clip(value: object) -> str:
    text = repr(value)
    return text if len(text) <= 60 else text[:57] + "..."


def _short_text(value: object, maximum: int) -> bool:
    return isinstance(value, str) and bool(value.strip()) and len(value) <= maximum and not _CONTROL.search(value)


def _check_id(value: object) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise RecipeError(SHAPE_INVALID, "id must be recipe_<slug>: 2 to 31 characters of a-z, 0-9 and _ that start with "
                          "a letter", where="id")
    return value


def _check_name(value: object) -> str:
    if not _short_text(value, MAX_NAME_CHARS):
        raise RecipeError(SHAPE_INVALID, f"name is 1 to {MAX_NAME_CHARS} characters on one line", where="name")
    return value.strip()  # type: ignore[union-attr]


def _check_program(value: object) -> str:
    """An absolute path to the program itself: no wildcard, no shell character, no command interpreter, no shell script."""
    if (not isinstance(value, str) or not value.strip() or value != value.strip() or len(value) > MAX_PROGRAM_CHARS
            or _CONTROL.search(value)):
        raise RecipeError(PROGRAM_INVALID, "program must be an absolute path on one line", where="program")
    if any(char in _WILDCARDS for char in value):
        raise RecipeError(PROGRAM_INVALID, "the program path cannot contain wildcards", where="program")
    if any(char in _SHELL_PATH_CHARS for char in value):
        raise RecipeError(PROGRAM_INVALID, "the program path cannot contain shell characters", where="program")
    if not Path(value).is_absolute() or (os.name == "nt" and not os.path.splitdrive(value)[0]
                                         and not value.startswith("\\\\")):
        raise RecipeError(PROGRAM_INVALID, "program must be an absolute path", where="program")
    base = os.path.basename(value.replace("\\", "/")).lower()
    if base.endswith(_SHELL_SCRIPTS):
        raise RecipeError(PROGRAM_INVALID, "a script that needs a shell cannot be the program", where="program")
    stem = next((base[:-len(suffix)] for suffix in _LAUNCHER_SUFFIXES if base.endswith(suffix)), base)
    if base in _SHELLS or stem in _SHELLS:
        raise RecipeError(PROGRAM_INVALID, "a command interpreter cannot be the program", where="program")
    return value


def _check_literal(item: object, where: str) -> str:
    if not isinstance(item, str) or not item or len(item) > MAX_LITERAL_CHARS or _CONTROL.search(item):
        raise RecipeError(SHAPE_INVALID, f"each argument is a text of 1 to {MAX_LITERAL_CHARS} characters on one line",
                          where=where)
    return item


def _placeholder_of(item: str, where: str) -> str | None:
    """The placeholder ``item`` holds (``None`` for a literal), or a refusal: gates 3 and 4."""
    if any(char in _SUBSTITUTION for char in item):
        raise RecipeError(UNKNOWN_PLACEHOLDER, f"{_clip(item)} has a substitution character ($ % ` < >)", where=where)
    names = _TOKEN.findall(item)
    rest = _TOKEN.sub("", item)
    if "{" in rest or "}" in rest or any(name not in PLACEHOLDERS for name in names):
        raise RecipeError(UNKNOWN_PLACEHOLDER, f"{_clip(item)} has a placeholder outside {{{'}, {'.join(PLACEHOLDERS)}}}",
                          where=where)
    if not names:
        return None
    if len(names) == 1:
        name = names[0]
        joined = _FLAG_VALUE.fullmatch(item)
        if item == "{" + name + "}" or (joined is not None and joined.group(2) == name):
            return name
    raise RecipeError(PLACEHOLDER_MISPLACED, f"{_clip(item)}: a placeholder is a whole argument or the whole value of "
                      "--flag={placeholder}", where=where)


def _flag_before(sequence: Sequence[Any], index: int) -> bool:
    previous = sequence[index - 1] if index > 0 else None
    return isinstance(previous, str) and previous.startswith("-") and "{" not in previous


def _use(used: dict[str, str], name: str, where: str) -> None:
    if name in used:
        raise RecipeError(PLACEHOLDER_MISPLACED, f"{{{name}}} is used twice ({used[name]} and {where})", where=where)
    used[name] = where


def _check_effort_position(item: str, sequence: Sequence[Any], index: int, where: str) -> None:
    if not _FLAG_VALUE.fullmatch(item) and not _flag_before(sequence, index):
        raise RecipeError(PLACEHOLDER_MISPLACED, "{effort} must be the value of a flag (--flag {effort} or "
                          "--flag={effort})", where=where)


def _check_argv(raw: list[Any]) -> tuple[tuple[str | OptionalArgs, ...], dict[str, str]]:
    if len(raw) > MAX_ARGV:
        raise RecipeError(SHAPE_INVALID, f"argv has at most {MAX_ARGV} items", where="argv")
    items: list[str | OptionalArgs] = []
    used: dict[str, str] = {}
    for index, item in enumerate(raw):
        where = f"argv[{index}]"
        if isinstance(item, Mapping):
            items.append(_check_group(item, where, used))
            continue
        literal = _check_literal(item, where)
        name = _placeholder_of(literal, where)
        if name is not None:
            _use(used, name, where)
            if name == "effort":
                _check_effort_position(literal, raw, index, where)
        items.append(literal)
    return tuple(items), used


def _check_group(item: Mapping[str, Any], where: str, used: dict[str, str]) -> OptionalArgs:
    if set(item) != {"if", "args"} or item.get("if") not in GROUP_VALUES:
        raise RecipeError(SHAPE_INVALID, 'an optional group is {"if": "model" | "effort", "args": [...]}', where=where)
    when, args = item["if"], item["args"]
    if not isinstance(args, list):
        raise RecipeError(ARGV_NOT_LIST, "the args of a group must be a list of arguments", where=f"{where}.args")
    if not 1 <= len(args) <= MAX_GROUP_ARGS:
        raise RecipeError(SHAPE_INVALID, f"a group has 1 to {MAX_GROUP_ARGS} arguments", where=f"{where}.args")
    found = False
    for index, arg in enumerate(args):
        inner = f"{where}.args[{index}]"
        if isinstance(arg, Mapping):
            raise RecipeError(SHAPE_INVALID, "groups cannot be nested", where=inner)
        literal = _check_literal(arg, inner)
        name = _placeholder_of(literal, inner)
        if name is None:
            continue
        if name != when:
            raise RecipeError(PLACEHOLDER_MISPLACED, f"a group for {when} holds only {{{when}}}", where=inner)
        _use(used, name, inner)
        if name == "effort":
            _check_effort_position(literal, args, index, inner)
        found = True
    if not found:
        raise RecipeError(PLACEHOLDER_MISPLACED, f"a group for {when} must use {{{when}}}", where=where)
    return OptionalArgs(when, tuple(args))


def _check_permission_args(raw: object) -> tuple[tuple[str, ...], tuple[str, ...]]:
    # Declared explicitly, always: both permissions, each a list (an empty one keeps the CLI's own defaults).
    if not isinstance(raw, Mapping) or set(raw) != {"read", "write"}:
        raise RecipeError(SHAPE_INVALID, 'permission_args is {"read": [...], "write": [...]}, both keys',
                          where="permission_args")
    result: dict[str, tuple[str, ...]] = {}
    for key in ("read", "write"):
        values = raw[key]
        if not isinstance(values, list) or len(values) > MAX_PERMISSION_ARGS:
            raise RecipeError(SHAPE_INVALID, f"permission_args.{key} is a list of at most {MAX_PERMISSION_ARGS} flags",
                              where=f"permission_args.{key}")
        for index, value in enumerate(values):
            where = f"permission_args.{key}[{index}]"
            literal = _check_literal(value, where)
            if _placeholder_of(literal, where) is not None:
                raise RecipeError(UNKNOWN_PLACEHOLDER, "permission flags are literal: no placeholder", where=where)
        result[key] = tuple(values)
    return result["read"], result["write"]


def _check_prompt_placeholders(prompt: str, used: Mapping[str, str]) -> None:
    named = {"task_file", "task_instruction"} & set(used)
    if prompt == "file" and not named:
        raise RecipeError(PLACEHOLDER_MISPLACED, "with prompt 'file' the argv uses {task_file} or {task_instruction}",
                          where="argv")
    if prompt == "stdin" and named:
        raise RecipeError(PLACEHOLDER_MISPLACED, "with prompt 'stdin' the argv names no prompt file",
                          where=used[sorted(named)[0]])


def _check_evidence(raw: object, key: str, provenance: str, maximum: int) -> RecipeEvidence | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping) or set(raw) != _EVIDENCE_KEYS:
        raise RecipeError(SHAPE_INVALID, f"{key} has exactly values, source, provenance, scope and observed_at", where=key)
    values = raw["values"]
    if (not isinstance(values, list) or any(not isinstance(value, str) for value in values)
            or not 1 <= len(values) <= maximum or len(set(values)) != len(values)):
        raise RecipeError(SHAPE_INVALID, f"{key}.values is a list of 1 to {maximum} different texts", where=f"{key}.values")
    if raw["provenance"] != provenance:
        raise RecipeError(SHAPE_INVALID, f"{key}.provenance must be {provenance}", where=f"{key}.provenance")
    for name in ("source", "scope", "observed_at"):
        if not _short_text(raw[name], MAX_EVIDENCE_CHARS):
            raise RecipeError(SHAPE_INVALID, f"{key}.{name} is a short text on one line", where=f"{key}.{name}")
    return RecipeEvidence(tuple(values), raw["source"], provenance, raw["scope"], raw["observed_at"])


def _check_output(raw: object) -> OutputRule:
    if raw is None:
        return OutputRule()
    if not isinstance(raw, Mapping) or not set(raw) <= {"format", "text_path"} or raw.get("format") not in OUTPUT_FORMATS:
        raise RecipeError(SHAPE_INVALID, 'output is {"format": "text" | "json" | "jsonl", "text_path": ...}', where="output")
    text_path = raw.get("text_path")
    if raw["format"] == "text":
        if text_path is not None:
            raise RecipeError(SHAPE_INVALID, "a text output takes no text_path", where="output.text_path")
        return OutputRule()
    if not isinstance(text_path, str) or not _PATH.fullmatch(text_path):
        raise RecipeError(SHAPE_INVALID, "a json or jsonl output needs text_path, a dotted path", where="output.text_path")
    return OutputRule(raw["format"], text_path)


def _equals_value(value: object) -> bool:
    if isinstance(value, bool):
        return True
    if isinstance(value, int):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    return _short_text(value, MAX_EQUALS_CHARS)


def _check_success(raw: object, output: OutputRule) -> SuccessRule:
    if raw is None:
        return SuccessRule()
    if not isinstance(raw, Mapping) or not set(raw) <= {"exit_codes", "json_field", "line_contains"}:
        raise RecipeError(SUCCESS_INVALID, 'success is {"exit_codes": [...], "json_field": {...}, "line_contains": ...}',
                          where="success")
    codes = raw.get("exit_codes", [0])
    if (not isinstance(codes, list)
            or any(isinstance(code, bool) or not isinstance(code, int) or not 0 <= code <= 255 for code in codes)
            or not 1 <= len(codes) <= MAX_EXIT_CODES or len(set(codes)) != len(codes)):
        raise RecipeError(SUCCESS_INVALID, f"exit_codes is a list of 1 to {MAX_EXIT_CODES} different codes from 0 to 255",
                          where="success.exit_codes")
    json_path = json_equals = None
    if raw.get("json_field") is not None:
        rule = raw["json_field"]
        if (not isinstance(rule, Mapping) or set(rule) != {"path", "equals"} or not isinstance(rule["path"], str)
                or not _PATH.fullmatch(rule["path"]) or not _equals_value(rule["equals"])):
            raise RecipeError(SUCCESS_INVALID, 'json_field is {"path": <dotted path>, "equals": <short text, number or '
                              'boolean>}', where="success.json_field")
        if output.format == "text":
            raise RecipeError(SUCCESS_INVALID, "json_field needs a json or jsonl output", where="success.json_field")
        json_path, json_equals = rule["path"], rule["equals"]
    line = raw.get("line_contains")
    if line is not None and not _short_text(line, MAX_LINE_CONTAINS_CHARS):
        raise RecipeError(SUCCESS_INVALID, f"line_contains is a literal text of 1 to {MAX_LINE_CONTAINS_CHARS} characters",
                          where="success.line_contains")
    return SuccessRule(tuple(codes), json_path, json_equals, line)


def _check_usage(raw: object) -> UsageRule | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping) or set(raw) != {"format", "fields"} or raw["format"] not in USAGE_FORMATS:
        raise RecipeError(SHAPE_INVALID, 'usage is {"format": "json" | "jsonl", "fields": {...}}', where="usage")
    fields = raw["fields"]
    if not isinstance(fields, Mapping) or not 1 <= len(fields) <= len(USAGE_KEYS):
        raise RecipeError(SHAPE_INVALID, "usage.fields maps usage keys to dotted paths", where="usage.fields")
    for key, path in fields.items():
        if key not in USAGE_KEYS:
            raise RecipeError(USAGE_FIELD_UNKNOWN, f"usage key {_clip(key)} is not one of {', '.join(sorted(USAGE_KEYS))}",
                              where=f"usage.fields.{key}")
        if not isinstance(path, str) or not _PATH.fullmatch(path):
            raise RecipeError(USAGE_FIELD_UNKNOWN, f"the path of usage key {key} is not a dotted path of at most 6 dots",
                              where=f"usage.fields.{key}")
    return UsageRule(raw["format"], tuple(sorted(fields.items())))


# --------------------------------------------------------------------------- the help text (gates 5, 6, 7 and 10)

def _normal_help(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _in_help(word: str, help_text: str) -> bool:
    """``word`` appears literally in the help as a whole word (no letter, digit, ``_`` or ``-`` right next to it)."""
    return re.search(rf"(?<![{_WORD_EDGE}]){re.escape(word)}(?![{_WORD_EDGE}])", help_text) is not None


def _plain(text: str) -> str:
    return text.lower().replace("_", "-")


def _bypasses(literal: str) -> bool:
    """A word that switches approvals or the sandbox off (``BYPASS_MARKERS``, ``BYPASS_FLAGS``, a negated gate)."""
    text = _plain(literal)
    return (any(marker in text for marker in BYPASS_MARKERS) or text.partition("=")[0] in BYPASS_FLAGS
            or _NEGATED_GATE.search(text) is not None)


def _decides_permissions(flag: str) -> bool:
    """The option's name says it decides approvals, permissions or the sandbox."""
    name = _plain(flag).lstrip("-")
    return (any(word in name for word in PERMISSION_WORDS)
            or any(part.startswith(PERMISSION_PARTS) for part in name.split("-")))


def _turns_off(value: str) -> bool:
    text = _plain(value)
    return text in OFF_VALUES or text.startswith(OFF_VALUE_PREFIXES)


def _clean_review_text(line: str) -> str:
    return " ".join("".join(char if char.isprintable() else " " for char in line).split())


def _safe_review_line(line: str) -> str:
    """A single text line for the UI, without control characters, clipped to 160 characters."""
    return _clean_review_text(line)[:160]


def _review_help_entries(help_text: str) -> dict[str, tuple[str, frozenset[str], str]]:
    """Map each option name to its help entry, including indented description continuations."""
    entries: dict[str, tuple[str, frozenset[str], str]] = {}
    names: frozenset[str] = frozenset()
    parts: list[str] = []
    descriptions: list[str] = []

    def finish() -> None:
        if names:
            line = " ".join(parts)
            description = " ".join(descriptions)
            for name in names:
                entries.setdefault(name, (line, names, description))

    for line in _normal_help(help_text).split("\n"):
        stripped = line.strip()
        if stripped.startswith("-"):
            finish()
            columns = re.split(r"\s{2,}|\t", stripped, maxsplit=1)
            names = frozenset(_OPTION.findall(columns[0]))
            parts = [stripped] if names else []
            descriptions = [columns[1] if len(columns) > 1 else stripped] if names else []
        elif names and stripped and line[:1].isspace():
            parts.append(stripped)
            descriptions.append(stripped)
        else:
            finish()
            names = frozenset()
            parts = []
            descriptions = []
    finish()
    return entries


def _help_aliases(help_text: str) -> list[frozenset[str]]:
    """The names of each option entry of the help that has more than one (``-a, --approval-mode <mode>``).

    Only a line that starts with ``-`` counts, and only its first column (up to two spaces or a tab), so a usage line
    that lists many options, or a description that names another one, never joins them."""
    entries = []
    for line in _normal_help(help_text).split("\n"):
        text = line.strip()
        if text.startswith("-"):
            names = frozenset(_OPTION.findall(re.split(r"\s{2,}|\t", text, maxsplit=1)[0]))
            if len(names) > 1:
                entries.append(names)
    return entries


def _names(flag: str, aliases: Sequence[frozenset[str]]) -> set[str]:
    names = {flag}
    for entry in aliases:
        if flag in entry:
            names |= entry
    return names


def _sequences(argv: Sequence[str | OptionalArgs], read_args: Sequence[str],
               write_args: Sequence[str]) -> list[tuple[list[tuple[str | None, str]], bool]]:
    """Each run of arguments where a value follows its option, and whether it is ``permission_args``."""
    top: list[tuple[str | None, str]] = [(item if isinstance(item, str) else None, f"argv[{index}]")
                                         for index, item in enumerate(argv)]
    runs = [(top, False)]
    runs.extend(([(arg, f"argv[{index}].args[{inner}]") for inner, arg in enumerate(item.args)], False)
                for index, item in enumerate(argv) if isinstance(item, OptionalArgs))
    runs.append(([(arg, f"permission_args.read[{index}]") for index, arg in enumerate(read_args)], True))
    runs.append(([(arg, f"permission_args.write[{index}]") for index, arg in enumerate(write_args)], True))
    return runs


def _check_permissions(argv: Sequence[str | OptionalArgs], read_args: Sequence[str], write_args: Sequence[str],
                       help_text: str) -> None:
    """Gate 7: the words that skip permissions, the values that turn a gate off, then where such options may go."""
    aliases = _help_aliases(help_text)
    runs = _sequences(argv, read_args, write_args)
    for run, _declared in runs:
        for item, where in run:
            if item is None:
                continue
            words = {_TOKEN.sub("", item)}
            if item.startswith("-"):
                words |= _names(item.partition("=")[0], aliases)
            if any(_bypasses(word) for word in words):
                raise RecipeError(FLAG_BYPASSES_PERMISSIONS, f"{_clip(item)} would skip the person's permissions",
                                  where=where)
    for run, _declared in runs:
        for index, (item, where) in enumerate(run):
            if item is None or not item.startswith("-"):
                continue
            flag, has_value, value = item.partition("=")
            if not any(_decides_permissions(name) for name in _names(flag, aliases)):
                continue
            if not has_value:
                following = run[index + 1][0] if index + 1 < len(run) else None
                value = following if following and not following.startswith("-") and not _TOKEN.search(following) else ""
            if value and _turns_off(value):
                raise RecipeError(FLAG_BYPASSES_PERMISSIONS, f"{_clip(item)} {_clip(value)} turns a permission gate off",
                                  where=where)
    for run, declared in runs:
        for item, where in run:
            if (not declared and item is not None and item.startswith("-")
                    and any(_decides_permissions(name) for name in _names(item.partition("=")[0], aliases))):
                raise RecipeError(PERMISSION_FLAG_MISPLACED, f"{_clip(item)} decides permissions: it goes only in "
                                  "permission_args", where=where)


def _literals(argv: Sequence[str | OptionalArgs], read_args: Sequence[str],
              write_args: Sequence[str]) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for index, item in enumerate(argv):
        if isinstance(item, OptionalArgs):
            found.extend((arg, f"argv[{index}].args[{inner}]") for inner, arg in enumerate(item.args))
        else:
            found.append((item, f"argv[{index}]"))
    found.extend((arg, f"permission_args.read[{index}]") for index, arg in enumerate(read_args))
    found.extend((arg, f"permission_args.write[{index}]") for index, arg in enumerate(write_args))
    return found


def _check_against_help(argv: Sequence[str | OptionalArgs], read_args: Sequence[str], write_args: Sequence[str],
                        efforts: RecipeEvidence | None, digest: str, help_text: str) -> None:
    items = _literals(argv, read_args, write_args)
    _check_permissions(argv, read_args, write_args, help_text)
    if help_sha256(help_text) != digest:
        raise RecipeError(HELP_MISMATCH, "help_sha256 is not the digest of the help text given", where="help_sha256")
    text = _normal_help(help_text)
    for item, where in items:
        joined = _FLAG_VALUE.fullmatch(item)
        if joined is not None:
            if not _in_help(joined.group(1), text):
                raise RecipeError(FLAG_NOT_IN_HELP, f"flag {_clip(joined.group(1))} is not in the help", where=where)
            continue
        if _TOKEN.fullmatch(item):
            continue
        if item.startswith("-"):
            flag, has_value, value = item.partition("=")
            if not _in_help(flag, text):
                raise RecipeError(FLAG_NOT_IN_HELP, f"flag {_clip(flag)} is not in the help", where=where)
            if has_value and value and not _in_help(value, text):
                raise RecipeError(LITERAL_NOT_IN_HELP, f"value {_clip(value)} is not in the help", where=where)
        elif not _in_help(item, text):
            raise RecipeError(LITERAL_NOT_IN_HELP, f"argument {_clip(item)} is not in the help", where=where)
    for index, level in enumerate(efforts.values if efforts is not None else ()):
        if not _LEVEL.fullmatch(level) or not _in_help(level, text):
            raise RecipeError(EFFORT_NOT_IN_HELP, f"effort level {_clip(level)} is not a level word of the help",
                              where=f"efforts.values[{index}]")
