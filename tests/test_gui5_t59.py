# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T59: «Settings» never says a value it could not read.

The two settings of a review chain (``chain-quota-warning`` and ``chain-quota-accept-scope``) live on the server. While the first
read has not answered, or after a read that failed, no option is marked: the line says the one already in place still applies and
«Read again» reads it. Any option can then be saved, the default one too; a save that fails goes back to «none marked» and keeps the
line. An old answer never replaces a choice made meanwhile, only one PUT is sent at a time, and the radios keep the keyboard focus while it is.

The screen runs in Node over a fake DOM (skipped without it); the real focus and the geometry run in Edge (MAF_EDGE=1)."""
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

from edge_gate import EDGE, EDGE_CLOSE_JS, EdgeServer, needs_edge
from multiagent.gui import STATIC_DIR
from tests.test_ux_t02 import ALL_VIEWS, CUSTOMIZE, NODE, _browser, needs_node, run_node

JS = STATIC_DIR / "js"
I18N = STATIC_DIR / "i18n"
DOCS = STATIC_DIR.parents[2] / "docs" / "GUI.md"

# name of the setting (its path and its radios) -> (the default option, the other one)
SETTINGS = {"chain-quota-warning": ("ask", "accept_on_confirm"), "chain-quota-accept-scope": ("one_step", "whole_chain")}
both = pytest.mark.parametrize("name", list(SETTINGS))
UNREAD = {"en": "This setting could not be read. The one you already had still applies.",
          "es": "No se pudo leer este ajuste. Sigue valiendo el que ya tenías."}
READING = {"en": "Reading this setting…", "es": "Leyendo este ajuste…"}
NOT_SAVED = {"en": "The setting was not saved. Try again.", "es": "No se guardó el ajuste. Inténtalo de nuevo."}
REREAD = {"en": "Read again", "es": "Volver a leer"}

# Every call of the setting under test waits in `calls` until the scene answers it; the other setting answers at once.
SCENE = r"""
  const NAME = __NAME__;
  const [BASE, OTHER] = __OPTIONS__;
  const path = "/gui/api/settings/" + NAME;
  const calls = [];
  const answer = (payload, status = 200) => ({ ok: status < 400, status, json: async () => payload });
  globalThis.fetch = (url, options = {}) => {
    const method = options.method || "GET";
    if (url !== path) return Promise.resolve(answer({ mode: url.endsWith("accept-scope") ? "one_step" : "ask", source: "default" }));
    return new Promise((resolve) => calls.push({ method, body: options.body ? JSON.parse(options.body) : null,
      reply: async (mode) => { resolve(answer({ mode, source: "gui" })); await pause(); },
      fail: async () => { resolve(answer({ detail: { code: "internal", message: "Broken" } }, 500)); await pause(); } }));
  };
"""
FACTS = r"""
  const block = () => all().find((node) => node.localName === "section" && /agy/.test(node.getAttribute("aria-label") || ""));
  const radio = (value) => all().find((node) => node.localName === "input" && node.getAttribute("name") === NAME && node.value === value);
  const roles = (role) => all(block()).filter((node) => node.getAttribute?.("role") === role).map(text);
  const reread = () => buttons(block()).find((node) => /^(Read again|Volver a leer)$/.test(text(node))) || null;
  // «disabled» as the browser would see it: Preact writes the property.
  const look = () => ({ checked: [BASE, OTHER].filter((value) => radio(value).checked), statuses: roles("status"), alerts: roles("alert"),
    held: [BASE, OTHER].filter((value) => radio(value).getAttribute("aria-disabled") === "true"),
    disabled: [BASE, OTHER].filter((value) => radio(value).disabled), reread: text(reread()),
    calls: calls.map((call) => call.body ? [call.method, call.body] : [call.method]) });
  // What a browser does with a radio: a click that nobody prevents marks it, clears its group and tells the change.
  const choose = async (value) => {
    const node = radio(value);
    const event = node.emit("click", { target: node, currentTarget: node });
    if (!event.defaultPrevented && !node.checked) {
      for (const each of [BASE, OTHER]) radio(each).checked = each === value;
      node.emit("change", { target: node, currentTarget: node });
    }
    await pause();
    return event.defaultPrevented;
  };
  const readAgain = async () => { click(reread()); await pause(); };
  await waitUntil(() => calls.length === 1, 5000, "the first read");
  const out = {};
"""


def scene(name: str, steps: str, lang: str = "en") -> dict:
    body = (SCENE.replace("__NAME__", json.dumps(name)).replace("__OPTIONS__", json.dumps(SETTINGS[name]))
            + CUSTOMIZE.replace("__VIEWS__", json.dumps(ALL_VIEWS)).replace("__START_MODE__", '"simple"')
            + FACTS + steps + "\n  console.log(JSON.stringify(out));\n  render(null, root);\n")
    return run_node(_browser(body, mode="simple", lang=lang, permission="default", saved=None, blocked=False))


@needs_node
@both
def test_no_option_is_marked_until_the_first_read_answers(name):
    base, other = SETTINGS[name]
    out = scene(name, r"""
      out.waiting = look();
      await calls[0].reply(OTHER);
      out.read = look();
      out.again = await choose(OTHER);
      out.after = look();
    """)
    assert out["waiting"] == {"checked": [], "statuses": [], "alerts": [], "held": [], "disabled": [], "reread": None,
                              "calls": [["GET"]]}
    # With a good read nothing else shows, and the marked option still sends nothing.
    assert out["read"] == {**out["waiting"], "checked": [other]} == out["after"]


@needs_node
@both
@pytest.mark.parametrize("lang", ["en", "es"])
def test_after_a_failed_read_no_option_is_marked_and_the_default_one_can_be_saved(name, lang):
    base, _other = SETTINGS[name]
    out = scene(name, r"""
      await calls[0].fail();
      out.failed = look();
      await choose(BASE);
      out.saving = look();
      await calls[1].reply(BASE);
      out.saved = look();
    """, lang)
    assert out["failed"]["checked"] == [] and out["failed"]["alerts"] == []
    assert out["failed"]["statuses"] == [UNREAD[lang]] and out["failed"]["reread"] == REREAD[lang]
    assert out["saving"]["checked"] == [base] and out["saving"]["calls"] == [["GET"], ["PUT", {"mode": base}]]
    assert out["saved"]["checked"] == [base] and out["saved"]["calls"] == out["saving"]["calls"]       # one PUT
    assert out["saved"]["statuses"] == [] and out["saved"]["alerts"] == [] and out["saved"]["reread"] is None


@needs_node
@both
def test_an_answer_with_no_known_option_is_not_a_read_value(name):
    out = scene(name, "await calls[0].reply('something_else'); out.odd = look();")
    assert out["odd"]["checked"] == [] and out["odd"]["statuses"] == [UNREAD["en"]]


@needs_node
@both
@pytest.mark.parametrize("option", [0, 1])
@pytest.mark.parametrize("lang", ["en", "es"])
def test_a_failed_save_after_a_failed_read_marks_nothing_and_keeps_both_messages(name, option, lang):
    chosen = SETTINGS[name][option]
    out = scene(name, f"const pick = {json.dumps(chosen)};" + r"""
      await calls[0].fail();
      await choose(pick);
      await calls[1].fail();
      out.refused = look();
      await choose(pick);
      out.retry = look();
      await calls[2].reply(pick);
      out.saved = look();
    """, lang)
    assert out["refused"]["checked"] == [] and out["refused"]["calls"] == [["GET"], ["PUT", {"mode": chosen}]]
    assert out["refused"]["alerts"] == [NOT_SAVED[lang]] and out["refused"]["statuses"] == [UNREAD[lang]]
    assert out["refused"]["reread"] == REREAD[lang] and out["refused"]["held"] == []
    assert out["retry"]["calls"][-1] == ["PUT", {"mode": chosen}] and len(out["retry"]["calls"]) == 3   # the same one again
    assert out["retry"]["alerts"] == []
    assert out["saved"]["checked"] == [chosen] and out["saved"]["statuses"] == [] == out["saved"]["alerts"]


@needs_node
@both
@pytest.mark.parametrize("lang", ["en", "es"])
def test_read_again_reads_once_and_brings_back_the_real_value(name, lang):
    _base, other = SETTINGS[name]
    out = scene(name, r"""
      await calls[0].fail();
      await readAgain();
      out.reading = look();
      await readAgain();
      out.twice = look();
      await calls[1].fail();
      out.failed = look();
      await readAgain();
      await calls[2].reply(OTHER);
      out.read = look();
    """, lang)
    assert out["reading"]["statuses"] == [READING[lang]] and out["reading"]["checked"] == []
    assert out["reading"]["calls"] == [["GET"], ["GET"]] == out["twice"]["calls"]          # a second click waits for the first
    assert out["reading"]["reread"] == REREAD[lang]                                        # the focus keeps its place
    assert out["failed"]["statuses"] == [UNREAD[lang]] and out["failed"]["checked"] == []
    assert out["read"]["checked"] == [other] and out["read"]["statuses"] == [] and out["read"]["reread"] is None
    assert out["read"]["calls"] == [["GET"], ["GET"], ["GET"]]


@needs_node
@both
@pytest.mark.parametrize("late", ["reply(OTHER)", "fail()"])
@pytest.mark.parametrize("which", ["first", "again"])
def test_an_old_answer_does_not_replace_a_choice_made_meanwhile(name, late, which):
    base, _other = SETTINGS[name]
    start = "" if which == "first" else "await calls[0].fail(); await readAgain();"
    out = scene(name, start + r"""
      const old = calls.at(-1);
      await choose(BASE);
      await calls.at(-1).reply(BASE);
      out.saved = look();
      await old.LATE;
      out.late = look();
    """.replace("LATE", late))
    assert out["saved"]["checked"] == [base] and out["saved"]["statuses"] == []
    assert out["late"] == out["saved"]


@needs_node
@both
def test_a_read_that_answers_during_a_save_is_what_a_failed_save_goes_back_to(name):
    base, other = SETTINGS[name]
    out = scene(name, r"""
      await calls[0].fail();
      await readAgain();
      await choose(BASE);
      await calls[1].reply(OTHER);
      out.during = look();
      await calls[2].fail();
      out.refused = look();
    """)
    assert out["during"]["checked"] == [base]                                  # the choice in the air still shows
    assert out["refused"]["checked"] == [other] and out["refused"]["alerts"] == [NOT_SAVED["en"]]
    assert out["refused"]["statuses"] == []


@needs_node
@both
def test_one_save_at_a_time_and_the_radios_are_never_disabled(name):
    base, other = SETTINGS[name]
    out = scene(name, r"""
      await calls[0].fail();
      await choose(OTHER);
      out.saving = look();
      out.prevented = await choose(BASE);                                     // the browser leaves the mark where it was
      radio(BASE).emit("change", { target: radio(BASE), currentTarget: radio(BASE) });
      await readAgain();
      out.held = look();
      await calls[1].reply(OTHER);
      out.saved = look();
      out.free = await choose(BASE);
      await calls[2].fail();
      out.refused = look();
    """)
    assert out["saving"]["disabled"] == [] and out["saving"]["held"] == [base, other]        # aria-disabled keeps the focus
    assert out["prevented"] is True and out["held"]["calls"] == [["GET"], ["PUT", {"mode": other}]]
    assert out["held"]["checked"] == [other]
    assert out["saved"]["held"] == [] and out["saved"]["checked"] == [other] and out["free"] is False
    assert out["refused"]["checked"] == [other] and out["refused"]["alerts"] == [NOT_SAVED["en"]]   # what the server has
    assert out["refused"]["statuses"] == [] and out["refused"]["reread"] is None


def test_the_texts_the_help_and_the_guide_say_the_same_in_both_languages():
    found = {}
    for lang in ("en", "es"):
        source = (I18N / lang / "customize.js").read_text(encoding="utf-8")
        found[lang] = dict(re.findall(r'^  "([^"]+)": "((?:[^"\\]|\\.)*)"', source, re.M))
        assert found[lang]["customize.chain_quota_warning_read_error"] == UNREAD[lang]
        assert found[lang]["customize.chain_quota_accept_scope_read_error"] == UNREAD[lang]
        assert found[lang]["customize.chain_quota_reading"] == READING[lang]
        order = list(found[lang])
        assert order[order.index("customize.chain_quota_accept_scope_read_error") + 1] == "customize.chain_quota_reading"
        assert f'"new_session.chain_confirm_reread": "{REREAD[lang]}"' in \
            (I18N / lang / "new-session.js").read_text(encoding="utf-8")                      # the wording the chat already uses
    assert list(found["en"]) == list(found["es"])
    source = (JS / "customize.js").read_text(encoding="utf-8")
    assert "innerHTML" not in source and "style=" not in source
    assert 'helpFor("panel.retry", { scope' in source and '<${Help} topic="panel.retry"' in source
    guide = DOCS.read_text(encoding="utf-8")
    assert "a read that fails shows the" not in guide and "«Volver a leer»" in guide


# --------------------------------------------------------------------------- the real browser

PAGE = r"""<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>t59</title><link rel="stylesheet" href="/app.css"></head><body><main class="content" id="root"></main>
<script type="module">
  import { render, html } from "/vendor/htm-preact-standalone.module.js";
  import { setLanguage } from "/js/i18n.js";
  import { Customize } from "/js/customize.js";
  setLanguage("es");
  window.calls = [];
  const answer = (payload, status = 200) => ({ ok: status < 400, status, json: async () => payload });
  window.fetch = (url, options = {}) => new Promise((resolve) => window.calls.push({ url: String(url), method: options.method || "GET",
    body: options.body || null, reply: (mode) => resolve(answer({ mode })), fail: () => resolve(answer({ detail: { code: "x", message: "x" } }, 500)) }));
  render(html`<${Customize} token="fake" sections=${[]} mode="simple" />`, document.getElementById("root"));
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
    let ready;
    for (let i = 0; i < 150 && !ready; i++) {
      try { ready = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json(); }
      catch { await new Promise((resolve) => setTimeout(resolve, 100)); }
    }
    if (!ready) throw new Error("Edge did not open its debugging port");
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
    const settle = () => evaluate("new Promise((resolve) => setTimeout(resolve, 120))");
    const press = async (key, code, windowsVirtualKeyCode) => {
      const text = key === " " ? " " : key === "Enter" ? "\r" : undefined;
      await send("Input.dispatchKeyEvent", { type: text ? "keyDown" : "rawKeyDown", key, code, windowsVirtualKeyCode, text });
      await send("Input.dispatchKeyEvent", { type: "keyUp", key, code, windowsVirtualKeyCode });
      await settle();
    };
    const NAME = "chain-quota-warning";
    const look = () => evaluate(`(() => { const group = [...document.querySelectorAll('input[name="${NAME}"]')];
      const active = document.activeElement;
      return { checked: group.filter((node) => node.checked).map((node) => node.value), focus: active.name === "${NAME}" ? active.value : active.localName,
        puts: calls.filter((call) => call.method === "PUT").map((call) => JSON.parse(call.body).mode) }; })()`);
    const last = (what) => evaluate(`(() => { calls.filter((call) => call.url.endsWith("${NAME}")).at(-1).${what}; })()`).then(settle);
    await send("Page.enable"); await send("Runtime.enable");
    await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
    await send("Page.navigate", { url });
    await until(`Boolean(window.calls && calls.length === 2)`, "the two reads");
    const out = {};
    await evaluate(`calls.slice(0, 2).forEach((call) => call.fail())`);
    await until(`document.querySelectorAll('.customize [role="status"]').length === 2`, "the two notices");
    out.unread = await look();
    await evaluate(`document.querySelector('input[name="${NAME}"][value="ask"]').focus()`);
    await press(" ", "Space", 32);
    out.saving = await look();                      // the default option was saved from the keyboard
    await press("ArrowDown", "ArrowDown", 40);
    out.held = await look();                        // a key during the save changes nothing and stays in the group
    await last("fail()");
    out.refused = await look();
    out.size = await evaluate(`(() => { const box = document.querySelector(".customize");
      const block = [...document.querySelectorAll(".customize-block")].find((node) => node.querySelector('input[name="${NAME}"]'));
      const parts = [...block.querySelectorAll("p, div, label, fieldset, button")].filter((node) => node.getClientRects().length);
      const targets = [...block.querySelectorAll("label.check-inline, .customize-actions .btn")].map((node) => node.getBoundingClientRect());
      return { page: document.documentElement.scrollWidth - innerWidth, outside: Math.max(...parts.map((node) =>
          node.getBoundingClientRect().right - box.getBoundingClientRect().right)), targets: targets.length,
        height: Math.min(...targets.map((rect) => rect.height)), width: Math.min(...targets.map((rect) => rect.width)),
        alerts: block.querySelectorAll('[role="alert"]').length, statuses: block.querySelectorAll('[role="status"]').length }; })()`);
    await evaluate(`document.querySelector('[aria-describedby^="help-panel-retry-chain-quota-warning"]').focus()`);
    await press("Enter", "Enter", 13);
    out.rereading = await look();
    await last('reply("accept_on_confirm")');
    out.read = await look();                        // the button went away: the focus lands on the marked option
    out.problems = problems;
    console.log(JSON.stringify(out));
  } finally { ws?.close(); await closeEdge(browser, port); }
"""


@needs_node
@needs_edge
def test_in_a_real_browser_the_focus_stays_in_the_group_and_everything_fits_at_390_pixels(tmp_path):
    class Handler(http.server.SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"   # one connection for many files, as in CI-T16: with one per file Edge can lose one

        def guess_type(self, path):
            return {".js": "text/javascript", ".css": "text/css"}.get(Path(str(path)).suffix.lower()) or super().guess_type(path)

        def do_GET(self):
            if self.path != "/t59.html":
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
        result = subprocess.run([NODE, "--input-type=module", "-e", DRIVE, f"http://127.0.0.1:{server.server_port}/t59.html",
                                 str(EDGE), str(tmp_path / "edge-profile")], capture_output=True, text=True, encoding="utf-8",
                                timeout=120, env=os.environ.copy())
    finally:
        server.shutdown()
        server.server_close()
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout)
    assert out["unread"]["checked"] == [] and out["unread"]["puts"] == []
    assert out["saving"] == {"checked": ["ask"], "focus": "ask", "puts": ["ask"]}
    assert out["held"]["checked"] == ["ask"] and out["held"]["puts"] == ["ask"]
    assert out["held"]["focus"] in ("ask", "accept_on_confirm")
    assert out["refused"]["checked"] == [] and out["refused"]["focus"] in ("ask", "accept_on_confirm")
    size = out["size"]
    assert size["page"] <= 0 and size["outside"] <= 0.5, size
    assert size["targets"] == 6 and size["height"] >= 44 and size["width"] >= 44, size       # four options and two «Volver a leer»
    assert size["alerts"] == 1 and size["statuses"] == 2, size
    assert out["rereading"]["focus"] == "button"
    assert out["read"]["checked"] == ["accept_on_confirm"] and out["read"]["focus"] == "accept_on_confirm"
    assert out["problems"] == []
