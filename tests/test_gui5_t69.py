# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T69: the two settings of agy's quota warning read plainly, and their radios sit next to their text.

A radio is as big as a checkbox (20 px), on the first line of its text, and its whole row is the 44 px target; the radios of
the chat pickers, which have their own size, do not move. The settings and their help say what a review is and what the
Continuity decides, and the quota windows of agy have a name in each language.

The texts and the window names run without a browser; the geometry runs in Edge (MAF_EDGE=1)."""
from __future__ import annotations

import functools
import http.server
import json
import os
import re
import subprocess
import threading
from pathlib import Path

import pytest

from edge_gate import EDGE, EDGE_CLOSE_JS, STYLES_IN_JS, EdgeServer, needs_edge
from multiagent.gui import STATIC_DIR
from tests.test_ux_t02 import NODE, needs_node

JS = STATIC_DIR / "js"
I18N = STATIC_DIR / "i18n"
WARNING, SCOPE = "customize.chain_quota_warning", "customize.chain_quota_accept_scope"
KEYS = [WARNING, WARNING + "_legend", WARNING + "_ask", WARNING + "_accept_on_confirm", WARNING + "_info",
        WARNING + "_read_error", WARNING + "_save_error", SCOPE, SCOPE + "_one_step", SCOPE + "_whole_chain", SCOPE + "_info",
        SCOPE + "_read_error"]


def dictionary(lang: str, name: str) -> dict:
    source = (I18N / lang / f"{name}.js").read_text(encoding="utf-8")
    return dict(re.findall(r'^  "([^"]+)": "((?:[^"\\]|\\.)*)"', source, re.M))


def help_entry(lang: str, topic: str) -> dict:
    path, key = (JS / "help-text-shell.js", topic) if lang == "en" else (I18N / "es" / "shell.js", "help." + topic)
    match = re.search(rf'^  "{re.escape(key)}": (\{{.*?^  \}}),$', path.read_text(encoding="utf-8"), re.S | re.M)
    assert match, (lang, topic)
    return json.loads(match[1])


def shown(lang: str) -> dict[str, str]:
    """Every text of the two settings and of their help, by key."""
    texts = {key: dictionary(lang, "customize")[key] for key in KEYS}
    for topic in (WARNING, SCOPE):
        entry = help_entry(lang, topic)
        texts["help." + topic] = " ".join([entry["title"], entry["hint"], *entry["more"]])
    return texts


# --------------------------------------------------------------------------- the words

def test_the_settings_keep_their_keys_in_both_languages():
    found = {lang: dictionary(lang, "customize") for lang in ("en", "es")}
    assert list(found["en"]) == list(found["es"])
    order = list(found["en"])
    at = order.index(WARNING)
    assert order[at:at + len(KEYS)] == KEYS
    for topic in (WARNING, SCOPE):
        assert len(help_entry("en", topic)["more"]) == len(help_entry("es", topic)["more"])


@pytest.mark.parametrize("lang, words", [("en", r"\bchains?\b|\bagy steps?\b|the Continuity"),
                                         ("es", r"\bcadenas?\b|\bpasos? de agy\b|la Continuidad|\bcupos?\b")])
def test_the_settings_and_their_help_use_no_word_of_the_framework(lang, words):
    for key, text in shown(lang).items():
        assert not re.search(words, text, re.I), (key, text)


@pytest.mark.parametrize("lang, review, continuity", [
    ("en", "another app reviews the work", ("“Continuity” (in “Usage”)", "when an app reaches its limit")),
    ("es", "otra app revisa el trabajo", ("«Continuidad» (en «Uso»)", "cuando una app llega a su límite"))])
def test_the_settings_and_their_help_explain_a_review_and_the_continuity(lang, review, continuity):
    texts = shown(lang)
    for key in (WARNING + "_info", "help." + WARNING):
        assert review in texts[key], key
    for key in (SCOPE + "_info", "help." + SCOPE):
        assert all(words in texts[key] for words in continuity), key
    # The name of each place is the one its own screen shows.
    assert dictionary(lang, "main")["main.usage"] in continuity[0]
    assert dictionary(lang, "pending")["pending.continuity"] in continuity[0]


@pytest.mark.parametrize("lang, only, always, same", [
    ("en", "only for the warning of antigravity", "0 % always stops", "folder permissions and secrets do not change"),
    ("es", "solo cubre el aviso de antigravity", "al 0 % siempre se detiene",
     "no cambian los permisos de carpeta ni los secretos")])
def test_the_meaning_of_the_settings_does_not_change(lang, only, always, same):
    texts = shown(lang)
    info = texts[WARNING + "_info"]
    assert only in info.lower() and always in info and same in info and "15 %" in info and "10 %" in info
    assert always in texts[SCOPE + "_info"]
    for topic in (WARNING, SCOPE):
        assert always in texts["help." + topic], topic


# --------------------------------------------------------------------------- the names of the windows

@needs_node
@pytest.mark.parametrize("lang, names", [
    ("en", ["Gemini models · Five hours", "Claude and GPT models · Week", "Gemini 4 Argon · Week by model", "Copilot · Month",
            "toString · Week", "Week", "Gemini models"]),
    ("es", ["Modelos de Gemini · Cinco horas", "Modelos de Claude y GPT · Semana", "Gemini 4 Argon · Semana por modelo",
            "Copilot · Mes", "toString · Semana", "Semana", "Modelos de Gemini"])])
def test_the_windows_of_agy_have_a_name_in_each_language_and_an_unknown_one_shows_as_it_came(lang, names):
    windows = [{"group": "Gemini Models", "window": "five_hour"}, {"group": "Claude and GPT models", "window": "weekly"},
               {"group": "Gemini 4 Argon", "window": "model_weekly"}, {"group": "Copilot", "window": "monthly"},
               {"group": "toString", "window": "weekly"}, {"group": None, "window": "weekly"}, {"group": "Gemini Models"}]
    script = f"""
      const {{ setLanguage }} = await import({json.dumps((JS / "i18n.js").as_uri())});
      const quota = await import({json.dumps((JS / "quota-text.js").as_uri())});
      setLanguage({json.dumps(lang)});
      const windows = {json.dumps(windows)};
      console.log(JSON.stringify({{ titles: windows.map(quota.windowTitle),
        lines: quota.formatQuotaLines({{ windows: windows.slice(0, 1).map((item) => ({{ ...item, used_percent: 40 }})) }}) }}));
    """
    done = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8",
                          timeout=60, env=os.environ.copy())
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    assert out["titles"] == names
    assert len(out["lines"]) == 1 and out["lines"][0].startswith(names[0] + ": 40 %")


# --------------------------------------------------------------------------- the radios

def test_every_radio_of_the_gui_is_in_a_row_that_the_geometry_test_measures():
    rows = {}
    for path in sorted(STATIC_DIR.rglob("*.js")):
        if "vendor" in path.parts:
            continue
        source = path.read_text(encoding="utf-8")
        for match in re.finditer(r'<input type="radio"', source):
            label = source.rfind("<label", 0, match.start())
            rows.setdefault(re.search(r'class="([^"\s]+)', source[label:match.start()])[1], set()).add(path.name)
    assert rows == {"check-inline": {"customize.js", "who-prepares.js", "question-cards.js", "office-step.js"}, "ns-executor-choice": {"new-session.js", "chat-switch.js", "effort-control.js"}}


PAGE = r"""<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>t69</title><link rel="stylesheet" href="/app.css"><link rel="stylesheet" href="/new-session.css"></head>
<body><main class="content" id="root"></main><main class="content" id="chat">
  <fieldset class="ns-review-choices"><legend>App que revisa</legend>
    <label class="ns-executor-choice"><input type="radio" name="a" checked><span>Antigravity (agy)</span></label>
    <label class="ns-executor-choice"><input type="radio" name="a"><span>Un nombre de modelo tan largo que en una pantalla de
      teléfono ocupa por fuerza más de una sola línea de texto</span></label></fieldset>
  <div class="ns-executor-panel"><fieldset><legend>Modelo</legend>
    <label class="ns-executor-choice"><input type="radio" name="b" checked><span>Modelo de la app</span></label></fieldset></div>
  <label class="ns-picker-choice"><input type="radio" name="c"><span class="ns-picker-facts">Modelo</span></label>
  <div id="effort"></div></main>
<script type="module">
  import { render, html } from "/vendor/htm-preact-standalone.module.js";
  import { setLanguage } from "/js/i18n.js";
  import { Customize } from "/js/customize.js";
  import { EffortControl } from "/js/effort-control.js";
  window.fetch = async (url) => ({ ok: true, status: 200, json: async () => ({ mode: String(url).endsWith("scope") ? "one_step" : "ask" }) });
  // The effort list of the chat and the offices (UX-T33), drawn by its own component.
  const EFFORTS = [{ value: "low", label: "Low", checked: true }, { value: "medium", label: "Normal", checked: false },
    { value: "high", label: "High", checked: false, unverified: true }];
  window.draw = (lang) => { setLanguage(lang);
    render(null, document.getElementById("root"));
    render(html`<${Customize} token="fake" sections=${[]} mode="advanced" />`, document.getElementById("root"));
    render(html`<${EffortControl} id="d" efforts=${EFFORTS} onChoose=${() => {}} />`, document.getElementById("effort")); };
  // The box of each radio, the first line of its text, what follows it and its row.
  window.measure = (selector) => [...document.querySelectorAll(selector + ' input[type="radio"]')].map((input) => {
    const row = input.closest("label");
    const box = input.getBoundingClientRect();
    const range = document.createRange();
    const walker = document.createTreeWalker(row, NodeFilter.SHOW_TEXT);
    while (walker.nextNode() && !walker.currentNode.data.trim());
    range.selectNodeContents(walker.currentNode);
    const line = range.getClientRects()[0];
    const beside = input.nextElementSibling?.getBoundingClientRect() || line;
    return { name: input.name, lines: new Set([...range.getClientRects()].map((rect) => Math.round(rect.top))).size,
      width: box.width, height: box.height, x: box.x - row.getBoundingClientRect().x, y: box.y - row.getBoundingClientRect().y,
      off: box.y + box.height / 2 - line.y - line.height / 2, gap: beside.x - box.right, row: row.getBoundingClientRect().height };
  });
  // Without the rules of this card, to compare the radios that have their own size.
  window.withoutTheRule = () => { let removed = 0;
    for (const sheet of document.styleSheets) for (let at = sheet.cssRules.length - 1; at >= 0; at--)
      if (sheet.cssRules[at].selectorText?.includes('input[type="radio"]')) { sheet.deleteRule(at); removed += 1; }
    return removed; };
  window.ready = true;
</script></body></html>"""

DRIVE = EDGE_CLOSE_JS + r"""
  import { spawn } from "node:child_process";
  import { createServer } from "node:net";
  const [url, edge, profile] = process.argv.slice(1);
  const port = await new Promise((resolve) => { const probe = createServer();
    probe.listen(0, "127.0.0.1", () => { const value = probe.address().port; probe.close(() => resolve(value)); }); });
  const browser = spawn(edge, ["--headless=new", "--disable-gpu", "--no-first-run", `--remote-debugging-port=${port}`,
    "--remote-debugging-address=127.0.0.1", `--user-data-dir=${profile}`, "about:blank"], { stdio: "ignore" });
  let ws;
  try {
    let up;
    for (let i = 0; i < 150 && !up; i++) {
      try { up = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json(); }
      catch { await new Promise((resolve) => setTimeout(resolve, 100)); }
    }
    if (!up) throw new Error("Edge did not open its debugging port");
    const target = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: "PUT" })).json();
    ws = new WebSocket(target.webSocketDebuggerUrl);
    await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
    let next = 0; const pending = new Map(); const problems = [];
    ws.onmessage = ({ data }) => { const m = JSON.parse(data);
      if (pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
      else if (m.method === "Runtime.exceptionThrown") problems.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text); };
    const send = (method, params = {}) => new Promise((resolve) => { const id = ++next; pending.set(id, resolve);
      ws.send(JSON.stringify({ id, method, params })); }).then((m) => { if (m.error) throw new Error(method + ": " + m.error.message); return m.result; });
    const evaluate = async (expression) => (await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true })).result.value;
    const until = async (expression, label) => {
      const deadline = Date.now() + 20000;
      while (Date.now() < deadline) { if (await evaluate(expression)) return; await new Promise((resolve) => setTimeout(resolve, 25)); }
      throw new Error("timeout waiting for " + label + " | " + problems.join("; "));
    };
    await send("Page.enable"); await send("Runtime.enable");
    const out = { cases: [] };
    for (const width of [390, 1280]) for (const scheme of ["light", "dark"]) {
      await send("Emulation.setDeviceMetricsOverride", { width, height: 900, deviceScaleFactor: 1, mobile: width < 600 });
      await send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-color-scheme", value: scheme }] });
      await send("Page.navigate", { url: url + "?" + width + scheme });
      await until(`window.ready === true && document.readyState === "complete" && __STYLES_IN__ && location.search === "?${width}${scheme}"`, "the page");
      for (const lang of ["es", "en"]) {
        await evaluate(`draw("${lang}")`);
        await until(`document.querySelectorAll('#root input[name^="chain-quota"]:checked').length === 2`, "the two settings");
        out.cases.push({ width, scheme, lang, settings: await evaluate(`measure("#root")`),
          page: await evaluate("document.documentElement.scrollWidth - innerWidth"),
          dark: await evaluate(`matchMedia("(prefers-color-scheme: dark)").matches`) });
        const shot = process.env.T69_SHOTS;
        if (shot && lang === "es") {
          await evaluate(`document.querySelector('input[name="chain-quota-warning"]').closest("section").scrollIntoView({ block: "start" })`);
          const { writeFileSync } = await import("node:fs");
          writeFileSync(`${shot}/${width}-${scheme}.png`, Buffer.from((await send("Page.captureScreenshot")).data, "base64"));
        }
      }
      const chat = await evaluate(`measure("#chat")`);
      const removed = await evaluate("withoutTheRule()");
      out.cases.at(-1).chat = { now: chat, removed, before: await evaluate(`measure("#chat")`) };
    }
    out.problems = problems;
    console.log(JSON.stringify(out));
  } finally { ws?.close(); await closeEdge(browser, port); }
"""


@needs_node
@needs_edge
def test_in_a_real_browser_each_radio_is_beside_the_first_line_of_its_text_and_the_chat_ones_do_not_move(tmp_path):
    class Handler(http.server.SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"   # one connection for many files, as in CI-T16: with one per file Edge can lose one

        def guess_type(self, path):
            return {".js": "text/javascript", ".css": "text/css"}.get(Path(str(path)).suffix.lower()) or super().guess_type(path)

        def do_GET(self):
            if self.path.split("?")[0] != "/t69.html":
                return super().do_GET()
            body = PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = EdgeServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(STATIC_DIR)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        result = subprocess.run([NODE, "--input-type=module", "-e", DRIVE.replace("__STYLES_IN__", STYLES_IN_JS), f"http://127.0.0.1:{server.server_port}/t69.html",
                                 str(EDGE), str(tmp_path / "edge-profile")], capture_output=True, text=True, encoding="utf-8",
                                timeout=120, env=os.environ.copy())
    finally:
        server.shutdown()
        server.server_close()
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout)
    assert len(out["cases"]) == 8 and out["problems"] == []
    for case in out["cases"]:
        where = (case["width"], case["scheme"], case["lang"])
        assert case["dark"] is (case["scheme"] == "dark") and case["page"] <= 0, where
        assert {"language", "accent", "card-changes", "chain-quota-warning", "chain-quota-accept-scope"} <= \
            {radio["name"] for radio in case["settings"]}, where
        for radio in case["settings"]:
            assert 18 <= radio["width"] <= 24 and radio["width"] == radio["height"], (where, radio)
            assert abs(radio["off"]) <= 1.5, (where, radio)                      # centered on the first line
            assert 0 < radio["gap"] <= 12 and radio["row"] >= 44, (where, radio)
        if case["width"] == 390:
            assert any(radio["lines"] > 1 for radio in case["settings"]), where    # the first line is not the only one
        if "chat" in case:
            assert case["chat"]["removed"] == 3 and len(case["chat"]["now"]) == 7, where
            assert case["chat"]["now"] == case["chat"]["before"], where
            levels = [radio for radio in case["chat"]["now"] if radio["name"] == "d-choice"]
            assert len(levels) == 3, where
            for radio in levels:                                                 # the levels of effort: centered, and 44 px too
                assert abs(radio["off"]) <= 1.5 and 0 < radio["gap"] <= 12 and radio["row"] >= 44, (where, radio)
