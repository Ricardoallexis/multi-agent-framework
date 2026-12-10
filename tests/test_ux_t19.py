# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T19: a failed function step reads in plain words in simple mode; advanced mode keeps the code and the raw detail.

The card is drawn in Node (skipped without it) with invented entries. No server, no browser, no real settings."""
from __future__ import annotations

import re

import pytest

from multiagent.gui import STATIC_DIR
from tests.test_gui9_thread import CARDS, UI, needs_node, node

I18N = STATIC_DIR / "i18n"
KEYS = ("thread.function.simple_failed", "thread.function.simple_output_invalid", "thread.function.simple_other")

DRAW = """
  m1.setLanguage(LANG);
  const entry = (code, detail) => ({seq: 8, kind: "waiting", reason: "function_failure", text: "Waiting: function_failure",
    step_id: "calc", code, detail, decision: null});
  const card = (e, mode) => flat(m0.ThreadCard({entry: e, status: "running", runId: "r1", token: "t", reviewView: null,
    busy: false, onAction() {}, mode}));
  const out = {};
  out.failed = card(entry("function_failed", "division by zero"), "simple");
  out.invalid = card(entry("function_output_invalid", "missing key"), "simple");
  out.unknown = card(entry("function_error", "division by zero"), "simple");
  out.none = card(entry(undefined, "division by zero"), "simple");
  out.sensitive = card(entry("function_failed", ""), "simple");
  out.advanced = card(entry("function_failed", "division by zero"), "advanced");
  console.log(JSON.stringify(out));
"""


def draw(lang: str) -> dict:
    return node({CARDS: 0, UI: 1}, DRAW.replace("LANG", f'"{lang}"'))


@needs_node
def test_simple_mode_says_one_plain_sentence_without_the_code_or_the_detail():
    out = draw("en")
    for name in ("failed", "invalid", "unknown", "none", "sensitive"):
        text = out[name]["text"]
        assert "Error code" not in text and "function_failed" not in text and "division by zero" not in text
        assert "missing key" not in text and "function_output_invalid" not in text and "function_error" not in text
        assert "<pre" not in out[name]["classes"] and "thread-output" not in out[name]["classes"]
    assert "The function stopped because of an error." in out["failed"]["text"]
    assert "The function finished, but its result does not have the expected shape." in out["invalid"]["text"]
    assert "The function could not finish." in out["unknown"]["text"]
    assert "The function could not finish." in out["none"]["text"]


@needs_node
def test_a_sensitive_run_with_an_empty_detail_gets_the_same_plain_sentence():
    out = draw("en")
    assert "The function stopped because of an error." in out["sensitive"]["text"]


@needs_node
def test_simple_mode_in_spanish_has_no_code_label():
    out = draw("es")
    assert "La función se detuvo por un error." in out["failed"]["text"]
    assert "La función terminó, pero su resultado no tiene la forma esperada." in out["invalid"]["text"]
    assert "La función no pudo terminar." in out["unknown"]["text"]
    for name in ("failed", "invalid", "unknown", "none", "sensitive"):
        text = out[name]["text"]
        assert "Código de error" not in text and "Error code" not in text and "division by zero" not in text


@needs_node
def test_advanced_mode_keeps_the_code_and_the_raw_detail():
    out = draw("en")["advanced"]
    assert "Error code: function_failed" in out["text"] and "division by zero" in out["text"]
    assert "thread-function-failure" in out["classes"] and "thread-output" in out["classes"]
    assert "The function stopped because of an error." not in out["text"]


def test_the_three_keys_exist_in_english_and_spanish():
    for lang in ("en", "es"):
        source = (I18N / lang / "thread.js").read_text(encoding="utf-8")
        for key in KEYS:
            assert re.search(rf'"{re.escape(key)}":\s*"[^"]+"', source), (lang, key)


def test_the_block_uses_the_mode_rule_and_t_not_inner_html():
    source = (STATIC_DIR / "js" / "thread-cards.js").read_text(encoding="utf-8")
    block = source[source.index('entry.reason === "function_failure" && !raw'):]
    block = block[:block.index("<${ReviewOutput}")]
    assert "raw" in block and "innerHTML" not in block
    for key in KEYS:
        assert key in source
