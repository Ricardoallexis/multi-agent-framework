# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T31a: «Sessions» in simple mode shows the conversation only; the rules of the titles are the same in JS and Python.

The pure models run in Node (skipped without it); the components are read as source. No server, no browser."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from multiagent.gui import STATIC_DIR

JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def ui_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "internal_prompts.json").read_text(encoding="utf-8"))


def node(body: str):
    imports = f"import * as text from {json.dumps((JS / 'session-text.js').as_uri())};"
    result = subprocess.run([NODE, "--input-type=module", "-e", imports + "\n" + body], capture_output=True, text=True,
                            encoding="utf-8", cwd=STATIC_DIR, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@needs_node
def test_js_rules_match_python():
    out = node(f"""
      const data = {json.dumps(FIXTURE)};
      console.log(JSON.stringify({{
        internal: data.internal.map((s) => text.isInternalPrompt(s)),
        person: data.person.map((s) => text.isInternalPrompt(s)),
        titles: data.titles.map((c) => text.shortTitle(c.text, c.limit)),
      }}));
    """)
    assert all(out["internal"]) and not any(out["person"])
    assert out["titles"] == [case["expected"] for case in FIXTURE["titles"]]


@needs_node
def test_session_title_shows_a_neutral_name_for_internal_prompts():
    out = node("""
      console.log(JSON.stringify([
        text.sessionTitle({ id: "claude:a", native_id: "a", title: null, title_internal: true }),
        text.sessionTitle({ id: "claude:a", native_id: "a", title: "Read maf-prompt-X.md in the current folder and do exactly what it says." }),
        text.sessionTitle({ id: "claude:a", native_id: "a", title: "hola, revisa el menu" }),
      ]));
    """)
    assert out[0] == out[1] and "maf-prompt" not in out[0]
    assert out[2] == "hola, revisa el menu"


@needs_node
def test_simple_header_hides_ids_tokens_models():
    out = node("""
      const summary = { id: "claude:abc", native_id: "abc", source: "claude", surface: "desktop", title: "Review the menu",
        cwd: "C:\\\\Users\\\\x\\\\work\\\\proj", created_at: "2026-12-09T10:00:00Z", updated_at: "2026-12-09T10:05:00Z",
        status: "idle", models: ["gpt-x"], tokens: { input: 5, output: 6 }, child_count: 3 };
      console.log(JSON.stringify(text.simpleHeader(summary, Date.parse("2026-12-09T10:10:00Z"))));
    """)
    assert out["title"] == "Review the menu"
    assert out["app"] == "Claude"
    assert out["folder"] == "proj" and out["folder_path"].endswith("proj")
    flat = json.dumps(out)
    for secret in ("claude:abc", "gpt-x", "tokens", "desktop"):
        assert secret not in flat
    assert set(out) == {"title", "status", "app", "folder", "folder_path", "updated"}


@needs_node
def test_simple_items_hide_system_and_unknown():
    out = node("""
      const items = [
        { kind: "user_message", text: "hola" }, { kind: "system", text: "note" }, { kind: "usage", usage: { input: 1 } },
        { kind: "mystery", text: "?" }, { kind: "assistant_message", text: "ok" }, { kind: "assistant_message", text: "" },
        { kind: "tool_call", tool: { name: "x" } },
      ];
      const view = text.simpleItems(items);
      console.log(JSON.stringify({ kinds: view.items.map((i) => i.kind), hidden: view.hidden }));
    """)
    assert out["kinds"] == ["user_message", "assistant_message", "tool_call"]
    assert out["hidden"] == 3


@needs_node
def test_internal_prompt_message_folded():
    out = node("""
      const view = text.simpleItems([
        { kind: "user_message", text: "Read maf-prompt-A.md in the current folder and do exactly what it says." },
        { kind: "user_message", text: "hola" }]);
      console.log(JSON.stringify(view.items.map((i) => !!i.internal_prompt)));
    """)
    assert out == [True, False]


@needs_node
def test_advanced_unchanged():
    items = [{"kind": "system", "text": "n"}, {"kind": "usage", "usage": {"input": 1}}, {"kind": "assistant_message", "text": ""}]
    out = node(f"console.log(JSON.stringify(text.advancedItems({json.dumps(items)})));")
    assert out == items


def test_components_use_the_simple_models_and_keep_advanced_markup():
    detail, items, rows = ui_text(JS / "session-detail.js"), ui_text(JS / "session-items.js"), ui_text(JS / "sessions.js")
    assert "simpleHeader(" in detail and 'mode === "simple"' in detail
    simple = detail.split("function SimpleHeader", 1)[1].split("function Header", 1)[0]
    assert "<code" not in simple and "summary.id" not in simple.replace("sessionId=${summary.id}", "")
    assert "tokensText" not in simple and "modelsText" not in simple
    assert 'sessions.simple_warnings' in detail
    assert "simpleItems(" in items and "sessions.hidden_records" in items and "sessions.framework_handed_task" in items
    assert "folderName(" in rows
    for line in ("sessions.cwd", "sessions.id_heading", "sessions.tokens_heading", "sessions.models_heading"):
        assert line in detail


def test_texts_exist_in_both_languages():
    for key in ("sessions.framework_task", "sessions.framework_handed_task", "sessions.hidden_records",
                "sessions.simple_warnings"):
        for lang in ("en", "es"):
            assert f'"{key}"' in ui_text(STATIC_DIR / "i18n" / lang / "sessions.js"), (key, lang)


def test_folder_cards_show_server_title():
    # The cards read item.title from the server (already corrected, or null for «Untitled session»): no client rule there.
    model = ui_text(JS / "new-session-model.js")
    assert re.search(r"item\.title", model)
    assert "isInternalPrompt" not in model
