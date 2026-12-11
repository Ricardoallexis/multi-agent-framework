# Copyright 2026 Contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T42: simple sessions count technical records without showing them."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR


JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def node(body: str):
    imports = f"import * as text from {json.dumps((JS / 'session-text.js').as_uri())};"
    result = subprocess.run([NODE, "--input-type=module", "-e", imports + "\n" + body], capture_output=True, text=True,
                            encoding="utf-8", cwd=STATIC_DIR, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@needs_node
def test_simple_items_count_subagent_and_compaction_without_showing_them():
    out = node("""
      const items = [
        { kind: "user_message", text: "Please review" },
        { kind: "subagent", text: "Child task", child_id: "claude:child-1" },
        { kind: "compaction", text: "Summary" },
        { kind: "assistant_message", text: "Done" },
      ];
      const view = text.simpleItems(items);
      console.log(JSON.stringify({ kinds: view.items.map((item) => item.kind), hidden: view.hidden }));
    """)
    assert out == {"kinds": ["user_message", "assistant_message"], "hidden": 2}


@needs_node
def test_linked_subagent_is_hidden_in_simple_and_visible_in_advanced():
    out = node(f"""
      import {{ Items }} from {json.dumps((JS / 'session-items.js').as_uri())};
      import {{ setLanguage }} from {json.dumps((JS / 'i18n.js').as_uri())};
      setLanguage("es");
      const items = [
        {{ kind: "user_message", text: "Please review" }},
        {{ kind: "subagent", text: "Child task", child_id: "claude:child-1" }},
        {{ kind: "compaction", text: "Summary" }},
        {{ kind: "assistant_message", text: "Done" }},
      ];
      function inspect(value, result = {{ nodes: [], words: [] }}) {{
        if (Array.isArray(value)) value.forEach((part) => inspect(part, result));
        else if (value == null || typeof value === "boolean") return result;
        else if (typeof value !== "object") result.words.push(String(value));
        else if (typeof value.type === "function") inspect(value.type(value.props), result);
        else {{
          result.nodes.push({{ tag: value.type, className: value.props.class || "", href: value.props.href || "" }});
          inspect(value.props.children, result);
        }}
        return result;
      }}
      console.log(JSON.stringify({{
        simple: inspect(Items({{ items, mode: "simple" }})),
        advanced: inspect(Items({{ items, mode: "advanced" }})),
      }}));
    """)
    simple, advanced = out["simple"], out["advanced"]
    assert not [n for n in simple["nodes"] if n["tag"] == "a" and "sessions/" in n["href"]]
    assert not [n for n in simple["nodes"] if "subagent" in n["className"] or "compaction" in n["className"]]
    assert "2 registros técnicos ocultos" in "".join(simple["words"])
    assert [n for n in advanced["nodes"] if n["tag"] == "a" and "sessions/" in n["href"]]
    assert "Subagente" in "".join(advanced["words"])
