# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""PRY-T16b: segmented progress in project and task-group views."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from copy import deepcopy

import pytest

from edge_gate import EDGE, needs_edge
from multiagent.gui import STATIC_DIR
from tests.test_gui3_context_panel import _shell_dom_prelude
from tests.test_gui5_t16 import EDGE_BOOT, EDGE_END
from tests.test_gui5_t36 import SERIALIZE


NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
JS = STATIC_DIR / "js"
PROJECT = STATIC_DIR / "extensions" / "project"


def run_node(body: str):
    result = subprocess.run([NODE, "--input-type=module", "-e", body], capture_output=True, text=True,
                            encoding="utf-8", cwd=STATIC_DIR, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def uri(path) -> str:
    return json.dumps(path.as_uri())


DATA = {
    "segmented": True, "scope": {"kind": "group", "id": "G1", "title": "Finish the board", "authorized": True},
    "goal": "Finish the board", "percent": 46, "last_change": {"seq": 7},
    "segments": [
        {"task_id": "T-1", "title": "First", "key": "done", "unauthorized": False},
        {"task_id": "T-2", "title": "Second", "key": "doing", "unauthorized": False},
        {"task_id": "T-3", "title": "Third", "key": "review", "unauthorized": False},
        {"task_id": "T-4", "title": "Fourth", "key": "ready", "unauthorized": False},
    ],
    "now": [{"task_id": "T-2", "title": "Second", "app": "codex_cli", "model": "gpt-test",
             "since": "2026-12-10T09:00:00Z"}],
    "for_you": {"reviews": [{"task_id": "T-3", "title": "Third"}], "approvals": [], "waiting": [], "blocked": []},
    "next": [{"task_id": "T-4", "title": "Fourth"}], "notes": {"T-2": "Working carefully."},
}


@needs_node
def test_pure_model_uses_four_pieces_plain_names_and_sequence():
    out = run_node(f"""
      const model = await import({uri(JS / "work-progress-model.js")});
      const data = {json.dumps(DATA)};
      console.log(JSON.stringify({{
        pieces: model.pieces(data), simple: model.nowLines(data, true), advanced: model.nowLines(data, false),
        yours: model.forYouLines(data), same: model.sameAs(data, {{...data, last_change: {{seq: 7}}}}),
        changed: model.sameAs(data, {{...data, last_change: {{seq: 8}}}})
      }}));
    """)
    assert len(out["pieces"]) == 4
    assert [piece["state"] for piece in out["pieces"]] == ["done", "doing", "review", "ready"]
    assert "gpt-test" not in json.dumps(out["simple"])
    assert "gpt-test" in json.dumps(out["advanced"])
    assert len(out["yours"]["reviews"]) == 1
    assert out["same"] is True and out["changed"] is False


def scene(data, *, simple=True, hidden=False, repeat=False):
    script = _shell_dom_prelude() + SERIALIZE + f"""
      const {{render, html}} = await import({uri(STATIC_DIR / "vendor" / "htm-preact-standalone.module.js")});
      const {{setLanguage}} = await import({uri(JS / "i18n.js")});
      const {{setCurrentMode}} = await import({uri(JS / "gui-mode.js")});
      const {{WorkProgress}} = await import({uri(JS / "work-progress.js")});
      setLanguage("en"); setCurrentMode({"simple" if simple else "advanced"!r});
      let data = {json.dumps(data)};
      let reads = 0;
      let openedTask = "";
      const openTask = (id) => {{ openedTask = id; }};
      const methods = [];
      Object.defineProperty(document, "hidden", {{value: {str(hidden).lower()}, configurable: true}});
      globalThis.fetch = async (path, options) => {{
        if (!String(path).startsWith("/gui/api/work-progress?")) throw new Error(String(path));
        reads++;
        methods.push(options?.method || "GET");
        return {{ok: true, status: 200, json: async () => data}};
      }};
      const root = document.createElement("div"); document.body.appendChild(root);
      render(html`<${{WorkProgress}} group="G1" token="fake" onOpenTask=${{openTask}} />`, root);
      await new Promise(resolve => setTimeout(resolve, 220));
      const first = root.textContent;
      const pieces = allElements(root).filter(node => node.getAttribute?.("data-state"));
      const controls = allElements(root).filter(node => node.localName === "button" || node.localName === "a");
      const links = controls.filter(node => node.localName === "a").map(node => node.getAttribute("href"));
      const buttons = controls.filter(node => node.localName === "button");
      const second = buttons.find(node => node.getAttribute("aria-label")?.startsWith("Second:"));
      if (second) second.emit("click", {{target: second, currentTarget: second}});
      await new Promise(resolve => setTimeout(resolve, 20));
      const opened = root.textContent;
      const review = controls.find(node => node.localName === "a" && node.textContent.includes("Review: Third"));
      if (review) review.emit("click", {{preventDefault() {{}}, target: review, currentTarget: review}});
      if ({str(repeat).lower()}) {{
        document.dispatchEvent({{type: "visibilitychange"}});
        await new Promise(resolve => setTimeout(resolve, 120));
      }}
      const afterRepeat = root.textContent;
      console.log(JSON.stringify({{first, opened, pieces: pieces.length, reads, links, openedTask, methods, hidden: document.hidden,
        afterRepeat, nodes: allElements(root).length,
        helped: buttons.filter(node => node.getAttribute("aria-describedby")).length,
        markup: root.childNodes.map(toHtml).join("")}}));
      render(null, root);
    """
    return run_node(script)


@needs_node
def test_segmented_dom_shows_sections_notes_and_safe_links():
    out = scene(DATA)
    assert out["pieces"] == 4
    assert "Codex" in out["first"] and "gpt-test" not in out["first"]
    assert "T-2" not in out["first"] and "T-3" not in out["first"]
    assert "Working carefully." in out["opened"]
    assert any("tasks" in (link or "") for link in out["links"])
    assert out["openedTask"] == "T-3" and out["methods"] == ["GET"]
    assert out["helped"] >= 8
    assert scene(DATA, simple=False)["first"].find("gpt-test") >= 0


@needs_node
def test_unsegmented_or_hidden_does_not_draw_or_read():
    assert scene({"segmented": False})["nodes"] == 0
    assert scene(DATA, hidden=True)["reads"] == 0


@needs_node
def test_unauthorized_piece_and_approval_link_stay_read_only():
    data = deepcopy(DATA)
    data["segments"][3]["unauthorized"] = True
    data["for_you"]["approvals"] = [{"group_id": "G1", "title": "Finish the board"}]
    out = scene(data, repeat=True)
    assert "Not authorized" in out["first"]
    assert "#approvals" in out["links"]
    assert out["reads"] == 2 and out["methods"] == ["GET", "GET"]
    assert out["afterRepeat"] == out["opened"]


@needs_node
@needs_edge
def test_phone_progress_has_no_horizontal_overflow(tmp_path):
    markup = scene(DATA)["markup"]
    body = f"""
      await resize(390, 844);
      await load('<main class="content">' + {json.dumps(markup)} + '</main>', '.work-progress');
      cases.push(await evaluate(`(() => ({{overflow: document.documentElement.scrollWidth - innerWidth,
        width: document.querySelector(".work-progress-bar").getBoundingClientRect().width,
        target: document.querySelector(".work-progress-row").getBoundingClientRect().height,
        piece: Math.min(...[...document.querySelectorAll(".work-progress-piece-buttons button")]
          .map(el => Math.min(el.getBoundingClientRect().width, el.getBoundingClientRect().height)))}}))()`));
    """
    styles = tmp_path / "app-and-project.css"
    styles.write_text((STATIC_DIR / "app.css").read_text(encoding="utf-8") + "\n" +
                      (PROJECT / "style.css").read_text(encoding="utf-8"), encoding="utf-8")
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END, str(styles),
         str(PROJECT / "style.css"), str(EDGE), str(tmp_path / "edge-profile")],
        capture_output=True, text=True, encoding="utf-8", timeout=120, env=os.environ.copy(),
    )
    assert result.returncode == 0, result.stderr
    cases = json.loads(result.stdout)
    assert cases[0]["overflow"] <= 1
    assert cases[0]["width"] > 200 and cases[0]["target"] >= 44 and cases[0]["piece"] >= 44
