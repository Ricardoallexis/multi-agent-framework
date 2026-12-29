# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""EXA-T20a: the effort levels an app lists in its own ``--help``, read without spending quota.

Pure: no program is started, nothing goes to the network and no file is read here. The detection
(``setup/detect.py``) runs ``<app> --help`` only after the person said yes on the Apps card, hands the text to
``read_help_levels`` and keeps only what comes back: the level names and an outcome. The text itself is never kept,
shown, recorded or sent to a model.

A reading has two halves:

* **The proposal.** By default it is deterministic: the words after a list marker (``possible values``, ``choices``,
  ``one of``), the items of a bullet list right after such a marker, or a list in parentheses or braces. ``propose`` is
  the hook a model could use later; no model is connected here.
* **The gate.** Always the same, whoever proposed: a level stays only when it is written, as a whole word, inside the
  block of the flag; when it has the shape of a level (``^[a-z][a-z0-9_-]{0,31}$``); and, when the adapter has a closed
  list, when it is in that list. At most twelve levels are kept; more than that keeps none (``help_unreadable``).

Each adapter that knows how to pass the level says where its help names it (``EFFORT_HELP_FLAGS``); that constant is
also the mark that the adapter passes the level. An adapter without it (agy, a new app) has no help to read. Claude's is on
its class, not on its module: it passes the level, and its help is not read.
"""
from __future__ import annotations

import importlib
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass

LEVEL_SHAPE = re.compile(r"[a-z][a-z0-9_-]{0,31}")
MAX_LEVELS = 12
MAX_HELP_CHARS = 262_144
LEVEL_ORDER = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")
LEVEL_PATTERN = "^(?:" + "|".join(LEVEL_ORDER) + ")$"      # a request with any other word is refused, never started without a level


def fit_level(levels: Iterable[str] | None, wanted: str | None) -> str | None:
    """Use the requested level, the nearest lower one, or the lowest known level."""
    if wanted not in LEVEL_ORDER:
        return None
    offered = set(levels or ())
    if wanted in offered:
        return wanted
    known = [level for level in LEVEL_ORDER if level in offered]
    if not known:
        return None
    lower = [level for level in known if LEVEL_ORDER.index(level) < LEVEL_ORDER.index(wanted)]
    return lower[-1] if lower else known[0]


LISTED_IN_HELP = "listed_in_help"
NONE_FOUND = "none_found"
HELP_UNREADABLE = "help_unreadable"
OUTCOMES = (LISTED_IN_HELP, NONE_FOUND, HELP_UNREADABLE)
# Where a recorded level comes from, and how sure it is: read from the app's own help, not run yet.
PROVENANCE = "cli_help"
VERIFICATION = "unverified"
# The adapter module of each app the detection knows. Only the constant inside it decides whether its help is read.
ADAPTER_MODULES = {"claude": "claude", "codex": "codex", "copilot": "copilot", "agy": "antigravity"}

_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_OPTION_LINE = re.compile(r"^\s*-{1,2}[A-Za-z0-9]")
_MARKER = re.compile(r"possible values|choices|one of", re.IGNORECASE)
_LIST_END = re.compile(r"[)\]};]|\.(?=\s|$)|\n[ \t]*\n")
_GROUP = re.compile(r"\(([^()]*)\)|\{([^{}]*)\}")
_BULLET = re.compile(r"^\s*[-*•]\s+([A-Za-z][A-Za-z0-9_-]*)")
_SEPARATOR = re.compile(r"\s*(?:,|\||/|\bor\b|\band\b)\s*")
_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")
_QUOTES = "\"'“”‘’"


@dataclass(frozen=True)
class HelpReading:
    """What a help says about the effort: the kept levels (in order) and one of ``OUTCOMES``."""
    levels: tuple[str, ...]
    outcome: str


@dataclass(frozen=True)
class HelpSource:
    """Where the help of ``app`` names the effort (``flags``) and the adapter's closed list (``None``: shape only)."""
    app: str
    flags: tuple[str, ...]
    accepted: tuple[str, ...] | None


def help_source(app: str) -> HelpSource | None:
    """The flags and closed list of ``app``'s adapter, or ``None`` when its adapter does not pass the effort."""
    name = ADAPTER_MODULES.get(app)
    if name is None:
        return None
    module = importlib.import_module(f"{__package__}.{name}")
    flags = getattr(module, "EFFORT_HELP_FLAGS", None)
    if not flags:
        return None
    accepted = getattr(module, "EFFORT_LEVELS", None)
    return HelpSource(app, tuple(flags), tuple(accepted) if accepted else None)


def help_apps() -> tuple[str, ...]:
    """The apps whose help may be read, in the detection's order."""
    return tuple(app for app in ADAPTER_MODULES if help_source(app) is not None)


def valid_levels(levels: object) -> tuple[str, ...] | None:
    """``levels`` as a tuple when it is a list of at most twelve distinct level-shaped names, else ``None``."""
    if not isinstance(levels, (list, tuple)) or len(levels) > MAX_LEVELS:
        return None
    if not all(isinstance(level, str) and LEVEL_SHAPE.fullmatch(level) for level in levels):
        return None
    return tuple(levels) if len(set(levels)) == len(levels) else None


def _clean(text: str) -> str:
    text = _ANSI.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    return _CONTROL.sub("", text)


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def _names(text: str, word: str) -> bool:
    return re.search(rf"(?<![A-Za-z0-9_-]){re.escape(word)}(?![A-Za-z0-9_-])", text) is not None


def _starts_block(line: str, flags: Sequence[str]) -> bool:
    """A dash flag starts its block on the line that defines it; another name, on any line that names it."""
    options = re.split(r"\s{2,}", line.strip(), maxsplit=1)[0] if _OPTION_LINE.match(line) else None
    for flag in flags:
        if flag.startswith("-"):
            if options is not None and _names(options, flag):
                return True
        elif _names(line, flag):
            return True
    return False


def flag_blocks(text: str, flags: Sequence[str]) -> list[str]:
    """The blocks of the help that name one of ``flags``: the flag's line and the more indented lines after it, up to
    the next flag (or a line indented as little as the flag's)."""
    lines = text.split("\n")
    blocks, index = [], 0
    while index < len(lines):
        if not _starts_block(lines[index], flags):
            index += 1
            continue
        base, end = _indent(lines[index]), index + 1
        while end < len(lines):
            line = lines[end]
            if line.strip() and (_OPTION_LINE.match(line) or _indent(line) <= base):
                break
            end += 1
        blocks.append("\n".join(lines[index:end]).rstrip())
        index = end
    return blocks


def _items(segment: str) -> list[str]:
    items = []
    for part in _SEPARATOR.split(segment.replace("\n", " ")):
        word = part.strip().strip(_QUOTES).strip()
        if _TOKEN.fullmatch(word):
            items.append(word)
    return items


def _after_marker(block: str, start: int) -> list[str]:
    rest = block[start:]
    first, _, following = rest.partition("\n")
    if not first.strip(" \t:="):           # the marker ends its line: a bullet list may follow
        bullets = []
        for line in following.split("\n"):
            if not line.strip():
                if bullets:
                    break
                continue
            match = _BULLET.match(line)
            if match is None:
                break
            bullets.append(match.group(1))
        if bullets:
            return bullets
    rest = rest.lstrip(" \t:=")
    end = _LIST_END.search(rest)
    return _items(rest[:end.start()] if end else rest)


def propose_from_markers(block: str) -> list[str]:
    """The deterministic proposer: the words of the lists the block writes, in the order they appear."""
    found: list[tuple[int, list[str]]] = []
    for match in _MARKER.finditer(block):
        found.append((match.start(), _after_marker(block, match.end())))
    for match in _GROUP.finditer(block):
        content = match.group(1) if match.group(1) is not None else match.group(2)
        parts = [part.strip().strip(_QUOTES).strip() for part in _SEPARATOR.split(content.replace("\n", " "))]
        if len(parts) >= 2 and all(_TOKEN.fullmatch(part) for part in parts):
            found.append((match.start(), parts))
    return [word for _, words in sorted(found, key=lambda item: item[0]) for word in words]


def gate(proposed: Iterable[object], block: str, accepted: Sequence[str] | None = None) -> list[str]:
    """The levels of ``proposed`` that are written in ``block`` as whole words, have the shape of a level and, with a
    closed list, are in ``accepted``. Order of the proposal, without repeats."""
    kept: list[str] = []
    seen: set[str] = set()  # a repeated candidate is looked up in the block once
    for level in proposed:
        if not isinstance(level, str) or level in seen:
            continue
        seen.add(level)
        if LEVEL_SHAPE.fullmatch(level) and (accepted is None or level in accepted) and _names(block, level):
            kept.append(level)
    return kept


def read_help_levels(text: object, flags: Sequence[str], accepted: Sequence[str] | None = None,
                     propose: Callable[[str], Iterable[object]] | None = None) -> HelpReading:
    """Read the effort levels the help ``text`` lists for ``flags``; see the module docstring for the gate."""
    if isinstance(flags, str) or not flags or not all(isinstance(flag, str) and flag.strip() for flag in flags):
        raise ValueError("flags must be a non-empty sequence of names")
    if not isinstance(text, str) or len(text) > MAX_HELP_CHARS:
        return HelpReading((), HELP_UNREADABLE)
    cleaned = _clean(text)
    if not cleaned.strip():
        return HelpReading((), HELP_UNREADABLE)
    proposer = propose or propose_from_markers
    kept: list[str] = []
    for block in flag_blocks(cleaned, flags):
        try:
            proposed = list(proposer(block))
        except Exception:  # noqa: BLE001 - a failing proposer keeps nothing
            return HelpReading((), HELP_UNREADABLE)
        kept += [level for level in gate(proposed, block, accepted) if level not in kept]
    if len(kept) > MAX_LEVELS:
        return HelpReading((), HELP_UNREADABLE)
    return HelpReading(tuple(kept), LISTED_IN_HELP if kept else NONE_FOUND)


def levels_from_help(text: object, flags: Sequence[str], accepted: Sequence[str] | None = None,
                     propose: Callable[[str], Iterable[object]] | None = None) -> tuple[str, ...]:
    """The kept levels of ``read_help_levels`` (empty when none passed the gate)."""
    return read_help_levels(text, flags, accepted, propose).levels


# -------- EXA-T20b: the effective evidence (catalog + help + what real runs showed) --------
OBSERVED_EVENT = "executor.effort_observed"
CHECKED = "checked"                   # a run accepted it with this model, or the catalog has it from an operator test
UNVERIFIED = "unverified"             # read from the app's help, or from the catalog's vendor documents: not run yet
ACCEPTED = "accepted"
REFUSED = "refused"
OUTCOMES_OBSERVED = (ACCEPTED, REFUSED)
CHECKED_PROVENANCES = ("operator_test",)
MAX_OBSERVED_TEXT = 128               # ``level`` and ``model`` of an observation are cut to this many characters


@dataclass(frozen=True)
class EffortView:
    """The levels one executor offers for one model in one app version, the state of each and the refused ones."""
    levels: tuple[str, ...]
    states: Mapping[str, str]
    refused: tuple[str, ...] = ()


def observed_record(payload: object) -> dict[str, object] | None:
    """The four fields of a stored ``executor.effort_observed`` payload that count, or ``None`` when it is malformed."""
    if not isinstance(payload, Mapping):
        return None
    model, level, version = payload.get("model"), payload.get("level"), payload.get("version")
    if (not isinstance(model, str) or len(model) > MAX_OBSERVED_TEXT or not isinstance(level, str)
            or LEVEL_SHAPE.fullmatch(level) is None or payload.get("outcome") not in OUTCOMES_OBSERVED
            or not (version is None or isinstance(version, str))):
        return None
    return {"model": model, "level": level, "version": version, "outcome": payload["outcome"]}


def effective_levels(catalog: Iterable[str] | None, catalog_provenance: str | None, help_levels: Iterable[str] | None,
                     observations: Iterable[Mapping[str, object]], *, model: str | None,
                     version: str | None) -> EffortView:
    """The effort levels offered for ``model`` at app ``version``. Pure: the caller hands in everything it knows.

    * Offered: the catalog's levels, then the help's, without repeats, minus the ones this model refused in this version.
    * ``checked``: a run accepted it with this model (in any version), or it is in the catalog with an operator test.
    * ``unverified``: it comes from the help, or from the catalog's vendor documents, and no run accepted it yet.
    * ``refused``: the model's refusals that stand in this version, in the order they were seen. A refusal of another
      version does not count (the level goes back to unverified); an acceptance always does. The latest word of a
      model about a level wins.
    ``observations`` are ``{model, level, version, outcome}`` in the order they were recorded.
    """
    wanted = model or ""
    from_catalog = [level for level in (catalog or ()) if isinstance(level, str)]
    levels = list(dict.fromkeys(from_catalog))
    levels += [level for level in dict.fromkeys(help_levels or ()) if isinstance(level, str) and level not in levels]
    latest: dict[str, str] = {}
    for item in observations:
        if (item.get("model") or "") != wanted:
            continue
        level, outcome = item.get("level"), item.get("outcome")
        if not isinstance(level, str):
            continue
        if outcome == ACCEPTED:
            latest[level] = ACCEPTED
        elif outcome == REFUSED and item.get("version") == version:
            latest[level] = REFUSED
    refused = tuple(level for level in levels if latest.get(level) == REFUSED)
    offered = tuple(level for level in levels if level not in refused)
    operator_tested = catalog_provenance in CHECKED_PROVENANCES
    states = {level: CHECKED if latest.get(level) == ACCEPTED or (operator_tested and level in from_catalog)
              else UNVERIFIED for level in offered}
    return EffortView(offered, states, refused)


# -------- EXA-T20d: the effective evidence about models (catalog + what people typed and real runs showed) --------
MODEL_EVENT = "executor.model_observed"
TYPED = "typed"                       # a person named a model the catalog does not list and the service let it launch
MODEL_OUTCOMES = (TYPED, ACCEPTED, REFUSED)
MODEL_SHAPE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@/+-]{0,79}")
MAX_UNVERIFIED_MODELS = 10            # at most this many models «not checked yet» are offered per app


def valid_model_shape(model: object) -> bool:
    """True when ``model`` has the shape of a model name: at most 80 characters, no spaces, no ``..``."""
    return isinstance(model, str) and MODEL_SHAPE.fullmatch(model) is not None and ".." not in model


@dataclass(frozen=True)
class ModelView:
    """The models one executor offers in one app version, the state of each and the ones the app refused."""
    models: tuple[str, ...]
    states: Mapping[str, str]
    refused: tuple[str, ...] = ()


def model_record(payload: object) -> dict[str, object] | None:
    """The three fields of a stored ``executor.model_observed`` payload that count, or ``None`` when it is malformed."""
    if not isinstance(payload, Mapping):
        return None
    model, version = payload.get("model"), payload.get("version")
    if (not isinstance(model, str) or not model or len(model) > MAX_OBSERVED_TEXT
            or payload.get("outcome") not in MODEL_OUTCOMES or not (version is None or isinstance(version, str))):
        return None
    return {"model": model, "version": version, "outcome": payload["outcome"]}


def effective_models(catalog: Iterable[str] | None, observations: Iterable[Mapping[str, object]], *,
                     version: str | None) -> ModelView:
    """The models offered at app ``version``. Pure: the caller hands in everything it knows.

    * ``checked``: the catalog's models, and the others a real run accepted in this version.
    * ``unverified``: the others a person typed, or a run accepted in another version, with no word of this version.
      At most the ``MAX_UNVERIFIED_MODELS`` most recently seen are offered, newest first.
    * ``refused``: the others a real run refused in this version, in the order they were seen. They are not offered.
    ``observations`` are ``{model, version, outcome}`` in the order they were recorded. The latest word of this version
    about a model wins; a record of another version only keeps the model in sight. The catalog's models stay as they are.
    """
    listed = list(dict.fromkeys(name for name in (catalog or ()) if isinstance(name, str)))
    known = set(listed)
    latest: dict[str, str] = {}
    recency: dict[str, int] = {}
    for position, item in enumerate(observations):
        name, outcome = item.get("model"), item.get("outcome")
        if not isinstance(name, str) or name in known:
            continue
        recency[name] = position
        latest.setdefault(name, TYPED)
        if item.get("version") == version and outcome in (ACCEPTED, REFUSED):
            latest[name] = outcome
    refused = tuple(name for name in sorted(latest, key=recency.__getitem__) if latest[name] == REFUSED)
    accepted = sorted(name for name, state in latest.items() if state == ACCEPTED)
    unverified = sorted((name for name, state in latest.items() if state == TYPED), key=recency.__getitem__,
                        reverse=True)[:MAX_UNVERIFIED_MODELS]
    states = {name: CHECKED for name in (*listed, *accepted)}
    states.update({name: UNVERIFIED for name in unverified})
    return ModelView((*listed, *accepted, *unverified), states, refused)


def model_refusal_in_text(text: object, model: str) -> bool:
    """True when ``text`` names ``model`` as a whole word next to the word model. Read in memory only."""
    if not isinstance(text, str) or not model:
        return False
    lowered, wanted = text.lower(), model.lower()
    if not _names(lowered, wanted):
        return False
    # The id may itself hold the word (``model-x``): only the rest of the text counts as saying «model».
    rest = re.sub(rf"(?<![A-Za-z0-9_-]){re.escape(wanted)}(?![A-Za-z0-9_-])", " ", lowered)
    return re.search(r"\bmodel\b", rest) is not None


def refusal_in_text(text: object, level: str) -> bool:
    """True when ``text`` names ``level`` as a whole word next to the word effort or reasoning. Read in memory only."""
    if not isinstance(text, str) or not level:
        return False
    return _names(text.lower(), level.lower()) and re.search(r"effort|reasoning", text, re.IGNORECASE) is not None
