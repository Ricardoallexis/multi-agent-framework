# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Regression tests for static GUI text rendering."""
from pathlib import Path

from tests import gui_text


def test_ui_text_renders_forms_help_parts_and_caches_by_source(tmp_path, monkeypatch):
    source_path = tmp_path / "help-text.js"
    source_path.write_text(
        'import { HELP as PART_HELP } from "./help-text-part.js";\n'
        'const ORDER = ["topic"];\n'
        'export const HELP = PART_HELP;\n'
        'const lookup = localizedHelp("topic");\n'
        'const view = `title=${t("shell.help")} ${t("shell.menu")}`;\n'
        'const label = t("shell.help");\n'
        'const unknown = t("missing.key");\n',
        encoding="utf-8",
    )
    (tmp_path / "help-text-part.js").write_text(
        'export const HELP = {\n  "topic": {"title": "Details"}\n};\n',
        encoding="utf-8",
    )
    calls = []

    def dictionaries(_source, lang):
        calls.append(lang)
        values = {
            "en": '"shell.help": "Help",\n"shell.menu": "Menu"',
            "es": '"shell.help": "Ayuda",\n"shell.menu": "Menú"',
        }
        return [(Path(f"{lang}.js"), values[lang])]

    monkeypatch.setattr(gui_text, "_dictionaries", dictionaries)
    expected_prefix = (
        'import { HELP as PART_HELP } from "./help-text-part.js";\n'
        'const ORDER = ["topic"];\n'
        'export const HELP = {\n  "topic": {\n    "title": "Details"\n  }\n};\n'
        'const lookup = localizedHelp("topic");\n'
    )
    expected_suffix = (
        'const unknown = t("missing.key");\n\n'
        'export const HELP = {\n  "topic": {"title": "Details"}\n};\n\n'
    )
    expected_en = (
        expected_prefix
        + 'const view = `title="Help" Menu`;\nconst label = "Help";\n'
        + expected_suffix
        + "shell.help\nHelp\nshell.menu\nMenu"
    )
    expected_es = (
        expected_prefix
        + 'const view = `title="Ayuda" Menú`;\nconst label = "Ayuda";\n'
        + expected_suffix
        + "shell.help\nAyuda\nshell.menu\nMenú"
    )

    assert gui_text.ui_text(source_path, "en") == expected_en
    calls_after_en = list(calls)
    assert gui_text.ui_text(source_path, "en") == expected_en
    assert calls == calls_after_en
    assert gui_text.ui_text(source_path, "es") == expected_es
    calls_after_es = list(calls)
    assert gui_text.ui_text(source_path, "es") == expected_es
    assert calls == calls_after_es

    source_path.write_text(source_path.read_text(encoding="utf-8") + "// changed\n", encoding="utf-8")
    changed = gui_text.ui_text(source_path, "en")
    assert changed != expected_en
    assert '// changed\n\nexport const HELP = {\n  "topic"' in changed
    assert changed.endswith("shell.help\nHelp\nshell.menu\nMenu")

    (tmp_path / "help-text-part.js").write_text(
        'export const HELP = {\n  "topic": {"title": "Updated"}\n};\n',
        encoding="utf-8",
    )
    updated = gui_text.ui_text(source_path, "en")
    assert updated != changed
    assert '"title": "Updated"' in updated


def test_dictionary_modules_are_read_once_per_language(tmp_path, monkeypatch):
    for lang, value in (("en", "Help"), ("es", "Ayuda")):
        directory = tmp_path / "i18n" / lang
        directory.mkdir(parents=True)
        (directory / "sample.js").write_text(f'"test.key": "{value}"', encoding="utf-8")
    monkeypatch.setattr(gui_text, "STATIC_DIR", tmp_path)
    first = tmp_path / "first.js"
    second = tmp_path / "second.js"
    first.write_text('t("test.key")', encoding="utf-8")
    second.write_text('t("test.key")', encoding="utf-8")
    reads = []
    original = gui_text._dictionary_source

    def counted(path, lang):
        reads.append((path, lang))
        return original(path, lang)

    monkeypatch.setattr(gui_text, "_dictionary_source", counted)
    assert gui_text.ui_text(first) == '"Ayuda"\ntest.key\nAyuda'
    assert gui_text.ui_text(second) == '"Ayuda"\ntest.key\nAyuda'
    assert len(reads) == 2
