# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Read GUI source as the selected language for static source assertions."""
from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path

from multiagent.gui import STATIC_DIR

_HELP_PART = re.compile(r'^import \{ HELP as \w+ \} from "\./(help-text-[\w-]+\.js)";$', re.M)
_HELP_BLOCK = re.compile(r"^export const HELP = (\{.*?^\});$", re.S | re.M)
_HELP_ORDER = re.compile(r"^const ORDER = (\[.*?^\]);$", re.S | re.M)
_HELP_JOIN = re.compile(r"^export const HELP = (?!\{).*?;$", re.M)
_TRANSLATION = re.compile(
    r'(?P<attribute>[\w-]+)=\$\{t\("(?P<attribute_key>[^"]+)"\)\}'
    r'|\$\{t\("(?P<template_key>[^"]+)"\)\}'
    r'|t\("(?P<call_key>[^"]+)"\)'
)
_TEXT_CALL = re.compile(r'\bt\((?=((?:[^()]|\([^()]*\))*))')
_KEY = re.compile(r'"(\w+(?:\.\w+)+)"')


def _with_help_parts(path: Path, source: str) -> str:
    """help-text.js joins one part per view (help-text-<part>.js) into HELP; read it as the one catalog it was.

    The joined HELP comes back as a strict JSON block in the catalog order, followed by the text of every part, so a
    test that looks for an entry or parses ``export const HELP = {...};`` works whichever part holds the entry."""
    parts = _HELP_PART.findall(source)
    if not parts:
        return source
    texts = [(path.parent / name).read_text(encoding="utf-8") for name in parts]
    joined: dict = {}
    for name, text in zip(parts, texts):
        for key, entry in json.loads(_HELP_BLOCK.search(text)[1]).items():
            if key in joined:
                raise ValueError(f"help topic {key} is in two parts ({name})")
            joined[key] = entry
    order = _HELP_ORDER.search(source)
    listed = [key for key in json.loads(order[1]) if key in joined] if order else []
    keys = listed + [key for key in joined if key not in set(listed)]
    block = "export const HELP = " + json.dumps({key: joined[key] for key in keys}, ensure_ascii=False, indent=2) + ";"
    return "\n".join([_HELP_JOIN.sub(lambda _: block, source, count=1), *texts])


def _dictionary_source(path: Path, lang: str) -> str:
    """The text of one dictionary in one language: a view file as it is, an extension i18n.js only its ``lang`` block."""
    contents = path.read_text(encoding="utf-8")
    if path.name != "i18n.js":
        return contents
    block = re.search(r"^const " + lang + r" = (\{.*?^\});$", contents, re.S | re.M)
    return block[1] if block else ""


@cache
def _dictionary_modules(static_dir: Path, lang: str) -> tuple[tuple[Path, str], ...]:
    """Read each dictionary module once for this static directory and language."""
    modules = [*sorted((static_dir / "i18n" / lang).glob("*.js")), *sorted((static_dir / "extensions").glob("*/i18n.js"))]
    return tuple((path, _dictionary_source(path, lang)) for path in modules)


def _text_keys(source: str) -> dict[str, None]:
    """The keys inside the t(...) calls of this source, in order. Not any string: a help topic can have the name of a key."""
    return dict.fromkeys(key for call in _TEXT_CALL.findall(source) for key in _KEY.findall(call))


def _dictionaries(source: str, lang: str) -> list[tuple[Path, str]]:
    """Find dictionary modules used by this source, including future views and extensions."""
    keys = _text_keys(source)
    if not keys:
        return []
    return [(path, contents) for path, contents in _dictionary_modules(STATIC_DIR.resolve(), lang)
            if any(f'"{key}"' in contents for key in keys)]


def _words(found: list[tuple[Path, str]]) -> dict[str, str]:
    words: dict[str, str] = {}
    for _path, source in found:
        for key, value in re.findall(r'"([^"\\]+)"\s*:\s*("(?:\\.|[^"\\])*")', source):
            words[key] = json.loads(value)
    return words


@cache
def _render_text(path: Path, lang: str, source: str) -> str:
    """Cache rendering by resolved path, language, and complete source text."""
    selected = _dictionaries(source, lang)
    if not selected:
        return source
    english = _dictionaries(source, "en")
    words = {**_words(english), **_words(selected)}

    def replace(match: re.Match[str]) -> str:
        key = match.group("attribute_key") or match.group("template_key") or match.group("call_key")
        if key not in words:
            return match[0]
        value = words[key]
        if match.group("attribute") is not None:
            return match.group("attribute") + "=" + json.dumps(value, ensure_ascii=False)
        if match.group("template_key") is not None:
            return value
        return json.dumps(value, ensure_ascii=False)

    rendered = _TRANSLATION.sub(replace, source)
    # A key with values or behind a condition stays in its call, and its text goes at the end. Nothing else of the
    # dictionary: a text that the page no longer shows must not be found.
    return "\n".join((rendered, *(words[key] for key in _text_keys(rendered) if key in words)))


def ui_text(path: Path | str, lang: str = "es") -> str:
    """Reconstruct literal UI strings in source without executing browser code."""
    source_path = Path(path)
    source = _with_help_parts(source_path, source_path.read_text(encoding="utf-8"))
    return _render_text(source_path.resolve(), lang, source)
