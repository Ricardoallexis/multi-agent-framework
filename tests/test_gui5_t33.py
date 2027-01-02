"""GUI5-T33: the held tool call in the thread names the tool, the target and whether it is destructive."""
from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR

JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def _render(tool, mode="simple", preview=None, language="en", decide=""):
    """Render a thread whose last entry is a held tool call; returns the text before «Approve» and the whole text."""
    from tests.test_gui9_launch import DOM_PRELUDE

    preact = json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())
    thread_uri = json.dumps((JS / "thread.js").as_uri())
    gui_mode_uri = json.dumps((JS / "gui-mode.js").as_uri())
    i18n_uri = json.dumps((JS / "i18n.js").as_uri())
    decision = {"type": "tool_approval", "step_id": "create", "attempt": 1, "actions": ["approve", "reject"],
                "permission_request_id": "tpr_1"}
    if tool is not None:
        decision["tool"] = tool
    script = DOM_PRELUDE + f"""
      const {{ setCurrentMode }} = await import({gui_mode_uri});
      const {{ setLanguage }} = await import({i18n_uri});
      const {{ render, html }} = await import({preact});
      const {{ RunThread }} = await import({thread_uri});
      document.hidden = false;
      document.scrollingElement = {{ scrollTop: 0, clientHeight: 100, scrollHeight: 100 }};
      document.addEventListener = () => {{}};
      document.removeEventListener = () => {{}};
      document.getElementById = () => null;
      const reply = (payload, status = 200) => ({{ ok: status >= 200 && status < 300, status, json: async () => payload }});
      const page = {{
        status: "waiting_human", cursor: 2, stream_cursor: 2,
        steps: [{{ id: "create", state: "waiting_human" }}],
        entries: [{{
          seq: 2, kind: "waiting", reason: "tool_approval", step_id: "create", attempt: 1, text: "Waiting: tool approval",
          decision: {json.dumps(decision)},
        }}],
      }};
      const runView = {{ id: "run-1", workflow_id: "wf", status: "waiting_human",
        waiting: {{ reason: "tool_approval", step_id: "create", attempt: 1 }},
        steps: [{{ id: "create", state: "waiting_human" }}], artifacts: [] }};
      const posts = [];
      globalThis.fetch = async (path, options = {{}}) => {{
        const value = String(path);
        if (options.method === "POST") {{ posts.push([value, JSON.parse(options.body)]); return reply(runView); }}
        if (value.startsWith("/gui/api/stream")) return reply({{}}, 400);
        if (value === "/gui/api/inbox/policy") return reply({{ enabled: true, reason: "" }});
        if (value.includes("tool-approval/preview")) return reply({json.dumps(preview or {"available": False, "reason": "unsupported_tool"})});
        if (value.startsWith("/gui/api/threads/runs/")) return reply(page);
        if (value === "/gui/api/runs/run-1") return reply(runView);
        throw new Error("Unexpected fetch: " + value);
      }};
      setLanguage({json.dumps(language)});
      setCurrentMode({json.dumps(mode)});
      const root = document.createElement("div");
      location._hash = "#new/run/run-1";
      render(html`<${{RunThread}} token="fake" runId="run-1" />`, root);
      await waitUntil(() => allElements(root).some((n) => hasClass(n, "thread-decision")), 5000, "decision");
      await new Promise((resolve) => setTimeout(resolve, 300));
      const decisionNode = allElements(root).find((n) => hasClass(n, "thread-decision"));
      const text = decisionNode.textContent;
      const classes = allElements(decisionNode).map((n) => n.getAttribute("class") || "").join(" ");
      for (const name of {json.dumps([decide, "Confirm " + decide.lower()] if decide else [])}) {{
        const button = allElements(root).find((n) => n.localName === "button" && n.textContent.trim() === name);
        button.emit("click", {{ target: button, currentTarget: button }});
        await new Promise((resolve) => setTimeout(resolve, 60));
      }}
      render(null, root);
      console.log(JSON.stringify({{ text, classes, posts }}));
    """
    done = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                          encoding="utf-8", cwd=STATIC_DIR, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def _tool(**over):
    value = {"tool_id": "shell.run", "summary": "Delete the old draft", "impacts": ["destructive"],
             "actions": [{"kind": "file", "target": "docs/a.md"}], "actions_total": 1}
    value.update(over)
    return value


@needs_node
def test_held_call_shows_tool_target_and_destructive_mark_before_approve():
    data = _render(_tool())
    text = data["text"]
    assert "Tool: shell.run" in text
    assert "What it will do: Delete the old draft" in text
    assert "Target: docs/a.md" in text
    assert "Destructive" in text
    assert text.index("Tool: shell.run") < text.index("Target: docs/a.md") < text.index("Destructive") < text.index("Approve")
    assert "notice" in data["classes"]


@needs_node
@pytest.mark.parametrize("language,words,approve", [("en", "may have been done already", "Approve"), ("es", "ya se haya hecho", "Aprobar")])
def test_a_call_that_may_be_done_already_says_so_before_approve(language, words, approve):
    told = _render(_tool(maybe_done=True), language=language)["text"]
    assert told.index(words) < told.index(approve)
    assert words not in _render(_tool(maybe_done=False), language=language)["text"]


@needs_node
@pytest.mark.parametrize("decide,path,body", [("Approve", "approve", {"permission_request_id": "tpr_1"}),
                                              ("Reject", "reject", {"feedback": "", "permission_request_id": "tpr_1"})])
def test_the_card_sends_the_wait_it_was_showing(decide, path, body):
    """ORQ-T83: in a window that was left open the run may have gone on; its decision never falls on another wait."""
    posts = _render(_tool(), decide=decide)["posts"]
    assert posts == [["/gui/api/runs/run-1/" + path, {**body, "waiting_reason": "tool_approval", "step_id": "create", "attempt": 1}]]


@needs_node
def test_twelve_actions_with_ten_shown_say_and_2_more():
    actions = [{"kind": "file", "target": f"docs/f{i}.md"} for i in range(10)]
    data = _render(_tool(actions=actions, actions_total=12, impacts=["write"]))
    assert "and 2 more" in data["text"]
    assert "Target: docs/f9.md" in data["text"]
    assert "Destructive" not in data["text"]
    assert "more (total" not in data["text"]


@needs_node
def test_external_mark_and_advanced_effects_and_no_summary():
    simple = _render(_tool(impacts=["external", "read"], summary=""))
    assert "Goes out to the internet" in simple["text"] and "No summary" in simple["text"]
    assert "Effects:" not in simple["text"]
    advanced = _render(_tool(impacts=["external", "read"]), mode="advanced")
    assert "Effects: external, read" in advanced["text"]


@needs_node
def test_file_write_keeps_the_preview_and_adds_the_detail():
    preview = {"available": True, "path": "docs/a.md", "exists": False, "diff": "+hello", "content": "hello",
               "removed_lines": 0}
    data = _render(_tool(tool_id="file.write", impacts=["write"]), preview=preview)
    assert "File-write preview" in data["text"] and "+hello" in data["text"]
    assert "Tool: file.write" in data["text"] and "Target: docs/a.md" in data["text"]


@needs_node
def test_without_call_data_the_thread_looks_as_before():
    data = _render(None)
    assert "Tool:" not in data["text"] and "Target:" not in data["text"]
    assert "Approve" in data["text"]
    empty = _render({})
    assert "Tool:" not in empty["text"] and "Approve" in empty["text"]


def test_texts_exist_in_both_languages_with_the_same_keys_and_no_inline_html():
    keys = {}
    for lang in ("en", "es"):
        source = (JS.parent / "i18n" / lang / "thread.js").read_text(encoding="utf-8")
        keys[lang] = set(re.findall(r'"(thread\.tool\.[a-z_.]+)"', source))
    assert keys["en"] and keys["en"] == keys["es"]
    cards = (JS / "thread-cards.js").read_text(encoding="utf-8")
    assert "innerHTML" not in cards and "style=" not in cards
    assert "role=\"alert\"" not in cards[cards.index("function ToolCallDetail"):cards.index("function Decision")]
    css = (STATIC_DIR / "new-session.css").read_text(encoding="utf-8")
    assert re.search(r"\.tool-call-detail[^{]*\{[^}]*overflow-wrap:\s*anywhere", css)
