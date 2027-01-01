# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI4-T12: the hover hint shows next to a control that helpFor() describes (UX-T04: with help mode off, only on an icon)."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR

HELP = STATIC_DIR / "js" / "help.js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
from edge_gate import EDGE, EDGE_CLOSE_JS, needs_edge


def run_node(script: str):
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


# A minimal DOM: listeners keep their capture flag, timers run on a fake clock, the pop can be a popover or not.
HARNESS = """
  import { installHoverHint } from %(help)s;
  function build({ popover = false, focusVisible = true, help = "on" } = {}) {
    const app = { getAttribute: (n) => (n === "data-help" ? help : null) }; // UX-T04: the shell's .app with its help mode
    const docListeners = {}, winListeners = {};
    let now = 0, nextId = 1; const timers = new Map();
    const win = { innerWidth: 1280, innerHeight: 800,
      setTimeout: (f, ms) => { const id = nextId++; timers.set(id, { f, at: now + ms }); return id; },
      clearTimeout: (id) => timers.delete(id),
      addEventListener: (t, f) => { winListeners[t] = f; }, MutationObserver: class { constructor(f) { win.observed = f; } observe() {} } };
    const advance = (ms) => { now += ms; for (const [id, t] of [...timers]) if (t.at <= now) { timers.delete(id); t.f(); } };
    const hintEl = { classList: { contains: (c) => c === "hint-text" }, textContent: " One line. ",
      getAttribute: (n) => n === "data-hint-title" ? "Title" : null };
    function makeEl() {
      const el = { children: [], classes: new Set(), attrs: {}, popoverOpen: false, hidden: false, isConnected: false, listeners: {}, _text: "",
        style: { props: {}, setProperty(k, v) { this.props[k] = v; } },
        set textContent(v) { this._text = v; if (v === "") this.children = []; }, get textContent() { return this._text; },
        classList: { add(...c) { c.forEach((x) => el.classes.add(x)); }, remove(...c) { c.forEach((x) => el.classes.delete(x)); } },
        setAttribute(k, v) { el.attrs[k] = v; }, hasAttribute: (k) => k in el.attrs,
        appendChild(c) { el.children.push(c); c.isConnected = true; }, contains: (n) => n === el || el.children.includes(n),
        addEventListener(t, f) { el.listeners[t] = f; }, getBoundingClientRect: () => ({ width: 200, height: 60 }),
        matches: (sel) => sel === ":popover-open" ? el.popoverOpen : true };
      if (popover) { el.showPopover = () => { el.popoverOpen = true; el.shown = (el.shown || 0) + 1; }; el.hidePopover = () => { el.popoverOpen = false; }; }
      return el;
    }
    const makeControl = (props = {}) => {
      const { typeAttr, ...rest } = props;
      const el = {
        isConnected: true,
        getAttribute: (n) => (n === "aria-describedby" ? "help-x-hint" : n === "type" && typeAttr !== undefined ? typeAttr : n === "title" ? (rest.title || null) : null),
        closest(selector) { if (selector === "[data-help]") return app; return String(selector).includes("aria-describedby") || el.inPopup ? el : null; },
        contains: (n) => n === el,
        matches: (sel) => sel === ":focus-visible" ? focusVisible : true,
        getBoundingClientRect: () => ({ left: 100, right: 130, top: 10, bottom: 40 }),
      };
      return Object.assign(el, rest);
    };
    const control = makeControl();
    const other = { closest: () => null, contains: () => false };
    const doc = { defaultView: win, body: makeEl(), getElementById: (id) => id === "help-x-hint" ? hintEl : null, createElement: makeEl,
      addEventListener: (t, f, capture) => { docListeners[t] = { f, capture: capture === true }; } };
    doc.body.isConnected = true;
    installHoverHint(doc);
    const pop = () => doc.body.children[0];
    const key = (extra = {}) => { const e = { key: "Escape", isComposing: false, prevented: false, immediate: false,
      preventDefault() { this.prevented = true; }, stopImmediatePropagation() { this.immediate = true; }, ...extra };
      docListeners.keydown.f(e); return e; };
    return { doc, win, docListeners, winListeners, advance, control, makeControl, other, pop, key };
  }
""" % {"help": json.dumps(HELP.as_uri())}


def scenario(body: str):
    return run_node(HARNESS + "\n" + body)


def test_source_installs_a_delegate_with_classes_and_cssom_only():
    source = HELP.read_text(encoding="utf-8")
    assert "installHoverHint" in source and "pointerover" in source and "focusin" in source
    assert '"Escape"' in source and "preventDefault" in source and "stopImmediatePropagation" in source
    assert "isComposing" in source and "hashchange" in source and "popover" in source
    assert 'role", "tooltip"' in source
    for side in ("hint-top", "hint-bottom", "hint-left", "hint-right"):
        assert side in source
    for bad in ("innerHTML", "__html", "eval(", "style=", "setAttribute(\"style\"", "document.write"):
        assert bad not in source, bad
    assert "data-help-mode" not in source and 'closest("[data-help]")' in source  # UX-T04: help mode is read as the screen shows it
    assert 'typeof document.addEventListener === "function"' in source


def test_css_block_is_last_and_marked():
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    assert "/* GUI4-T12 */" in css
    block = css[css.index("/* GUI4-T12 */"):]
    assert ".hover-hint" in block and "style=" not in block and "!important" not in block
    assert "margin: 0" in block  # a popover would otherwise be centred by the user agent


@needs_node
def test_placement_prefers_below_then_above_and_stays_in_the_viewport():
    out = run_node(f"""
      import {{ placeHint }} from {json.dumps(HELP.as_uri())};
      const view = {{ width: 1280, height: 800 }}, size = {{ width: 200, height: 60 }};
      console.log(JSON.stringify({{
        below: placeHint({{ left: 100, right: 130, top: 10, bottom: 40 }}, size, view),
        above: placeHint({{ left: 100, right: 130, top: 740, bottom: 780 }}, size, view),
        edge: placeHint({{ left: 1250, right: 1280, top: 10, bottom: 40 }}, size, view),
        left_edge: placeHint({{ left: 0, right: 20, top: 10, bottom: 40 }}, size, view),
        narrow: placeHint({{ left: 300, right: 340, top: 10, bottom: 40 }}, size, {{ width: 390, height: 800 }}),
      }}));
    """)
    assert out["below"]["side"] == "bottom" and out["below"]["top"] == 48
    assert out["above"]["side"] == "top" and out["above"]["top"] == 740 - 8 - 60
    assert out["edge"]["left"] == 1280 - 200 and out["left_edge"]["left"] == 0
    assert 0 <= out["narrow"]["left"] and out["narrow"]["left"] + 200 <= 390


@needs_node
def test_focus_shows_and_escape_closes_only_the_hint():
    out = scenario("""
      const d = build(); const { docListeners, control } = d;
      docListeners.focusin.f({ target: control });
      const p = d.pop();
      const shown = { hidden: p.hidden, role: p.attrs.role, title: p.children[0]._text, line: p.children[1]._text,
        side: [...p.classes].filter((c) => c.startsWith("hint-")), top: p.style.props.top, describedby: control.getAttribute("aria-describedby") };
      const composing = d.key({ isComposing: true }); const stillOpen = !p.hidden;
      const e = d.key();
      console.log(JSON.stringify({ shown, composing: composing.immediate, stillOpen, afterEscape: p.hidden, e: [e.prevented, e.immediate],
        capture: docListeners.keydown.capture }));
    """)
    assert out["shown"] == {"hidden": False, "role": "tooltip", "title": "Title", "line": "One line.", "side": ["hint-bottom"],
                            "top": "48px", "describedby": "help-x-hint"}
    assert out["composing"] is False and out["stillOpen"] is True  # an IME Escape is left alone
    assert out["afterEscape"] is True and out["e"] == [True, True]
    assert out["capture"] is True  # a capture listener on the document, ahead of the shell's own


@needs_node
def test_mouse_waits_400_ms_and_leaves_after_150_ms_unless_over_the_hint():
    out = scenario("""
      const d = build(); const L = d.docListeners;
      L.pointerover.f({ pointerType: "mouse", target: d.control });
      d.advance(399); const before = d.pop() === undefined;
      d.advance(1); const p = d.pop(); const after = p.hidden;
      L.pointerout.f({ pointerType: "mouse", target: d.control, relatedTarget: d.other });
      p.listeners.pointerenter(); d.advance(500); const overHint = p.hidden;
      p.listeners.pointerleave(); d.advance(149); const grace = p.hidden; d.advance(1);
      console.log(JSON.stringify({ before, after, overHint, grace, closed: p.hidden }));
    """)
    assert out == {"before": True, "after": False, "overHint": False, "grace": False, "closed": True}


@needs_node
def test_touch_hold_500_ms_opens_and_a_touch_outside_closes_but_not_on_the_hint():
    out = scenario("""
      const d = build(); const L = d.docListeners;
      L.pointerover.f({ pointerType: "touch", target: d.control }); d.advance(1000); const noHover = d.pop() === undefined;
      L.pointerdown.f({ pointerType: "touch", target: d.control });
      d.advance(499); const early = d.pop() === undefined;
      L.pointerup.f({}); d.advance(10); const released = d.pop() === undefined;
      L.pointerdown.f({ pointerType: "touch", target: d.control }); d.advance(500); const p = d.pop(); const open = !p.hidden;
      L.pointerdown.f({ pointerType: "touch", target: p }); const onHint = !p.hidden;
      L.pointerdown.f({ pointerType: "touch", target: d.other }); const outside = p.hidden;
      console.log(JSON.stringify({ noHover, early, released, open, onHint, outside }));
    """)
    assert out == {"noHover": True, "early": True, "released": True, "open": True, "onHint": True, "outside": True}


@needs_node
def test_focus_visible_false_does_not_show():
    out = scenario("""
      const d = build({ focusVisible: false }); d.docListeners.focusin.f({ target: d.control });
      console.log(JSON.stringify({ none: d.pop() === undefined }));
    """)
    assert out == {"none": True}


@needs_node
def test_popover_is_used_when_the_browser_has_it_and_closed_with_the_hint():
    out = scenario("""
      const d = build({ popover: true }); d.docListeners.focusin.f({ target: d.control });
      const p = d.pop(); const open = { attr: p.attrs.popover, open: p.popoverOpen, shown: p.shown };
      d.docListeners.focusin.f({ target: d.control }); // shown again: showPopover is not called twice
      d.key();
      console.log(JSON.stringify({ open, again: p.shown, closed: p.popoverOpen, hidden: p.hidden }));
    """)
    assert out == {"open": {"attr": "manual", "open": True, "shown": 1}, "again": 1, "closed": False, "hidden": True}


@needs_node
def test_without_popover_support_the_pop_stays_a_plain_element():
    out = scenario("""
      const d = build(); d.docListeners.focusin.f({ target: d.control });
      console.log(JSON.stringify({ attr: "popover" in d.pop().attrs, hidden: d.pop().hidden }));
    """)
    assert out == {"attr": False, "hidden": False}


@needs_node
def test_hint_closes_when_its_control_leaves_the_document_or_the_hash_changes():
    out = scenario("""
      const d = build(); d.docListeners.focusin.f({ target: d.control }); const p = d.pop();
      d.win.observed(); const kept = !p.hidden;
      d.control.isConnected = false; d.win.observed(); const orphan = p.hidden;
      const e = build(); e.docListeners.focusin.f({ target: e.control }); const q = e.pop();
      e.winListeners.hashchange(); console.log(JSON.stringify({ kept, orphan, hash: q.hidden }));
    """)
    assert out == {"kept": True, "orphan": True, "hash": True}


@needs_node
def test_installing_twice_on_the_same_document_adds_no_second_set_of_listeners():
    out = scenario("""
      const d = build(); const before = d.docListeners.keydown.f;
      installHoverHint(d.doc);
      console.log(JSON.stringify({ same: d.docListeners.keydown.f === before, flag: d.doc.__hoverHintInstalled === true }));
    """)
    assert out == {"same": True, "flag": True}


@needs_node
def test_text_inputs_open_no_hint_by_focus_hover_or_long_press_and_non_text_focus_still_works():
    out = scenario("""
      const textSpecs = [
        ["textarea", { localName: "textarea" }],
        ["textarea_tag", { tagName: "TEXTAREA" }],
        ["contenteditable", { localName: "div", isContentEditable: true }],
        ["input_no_type", { localName: "input" }],
        ...["text", "search", "email", "url", "tel", "password", "number"].map((t) => [`input_${t}`, { localName: "input", typeAttr: t, type: t }]),
        ["input_prop_only", { localName: "input", type: "search" }],
        ["input_upper", { localName: "input", typeAttr: "TEXT" }],
      ];
      const focusBlocked = {};
      for (const [name, props] of textSpecs) {
        const d = build({ focusVisible: true });
        const ctrl = d.makeControl(props);
        d.docListeners.focusin.f({ target: ctrl });
        focusBlocked[name] = d.pop() === undefined || d.pop().hidden === true;
      }

      const hoverAndTouch = {};
      for (const [name, props] of [
        ["textarea", { localName: "textarea" }],
        ["contenteditable", { localName: "div", isContentEditable: true }],
        ["input_no_type", { localName: "input" }],
        ["input_search", { localName: "input", typeAttr: "search", type: "search" }],
      ]) {
        const d = build({ focusVisible: true });
        const ctrl = d.makeControl(props);
        const L = d.docListeners;
        L.pointerover.f({ pointerType: "mouse", target: ctrl });
        d.advance(400);
        const hoverOpen = Boolean(d.pop() && !d.pop().hidden);
        L.pointerout.f({ pointerType: "mouse", target: ctrl, relatedTarget: d.other });
        d.advance(150);
        const hoverClosed = Boolean(d.pop() && d.pop().hidden);
        L.pointerdown.f({ pointerType: "touch", target: ctrl });
        d.advance(500);
        const touchOpen = Boolean(d.pop() && !d.pop().hidden);
        L.pointerdown.f({ pointerType: "touch", target: d.other });
        const touchClosed = Boolean(d.pop() && d.pop().hidden);
        hoverAndTouch[name] = { hoverOpen, hoverClosed, touchOpen, touchClosed };
      }

      const nonTextSpecs = [
        ["checkbox", { localName: "input", typeAttr: "checkbox", type: "checkbox" }],
        ["date", { localName: "input", typeAttr: "date", type: "date" }],
        ["file", { localName: "input", typeAttr: "file", type: "file" }],
        ["range", { localName: "input", typeAttr: "range", type: "range" }],
        ["color", { localName: "input", typeAttr: "color", type: "color" }],
        ["hidden", { localName: "input", typeAttr: "hidden", type: "hidden" }],
        ["non_editable_div", { localName: "div", isContentEditable: false }],
        ["button", { localName: "button" }],
        ["select", { localName: "select" }],
        ["link", { localName: "a" }],
      ];
      const nonTextShown = {};
      for (const [name, props] of nonTextSpecs) {
        const d = build({ focusVisible: true });
        const ctrl = d.makeControl(props);
        d.docListeners.focusin.f({ target: ctrl });
        nonTextShown[name] = Boolean(d.pop() && !d.pop().hidden);
      }

      console.log(JSON.stringify({ focusBlocked, hoverAndTouch, nonTextShown }));
    """)
    assert all(out["focusBlocked"].values()), out["focusBlocked"]
    # GUI5-T37: the hint over a text box covers what is typed, so hover and long press no longer open it either.
    for name, states in out["hoverAndTouch"].items():
        assert states["hoverOpen"] is False and states["touchOpen"] is False, (name, states)
    assert all(out["nonTextShown"].values()), out["nonTextShown"]


@needs_node
def test_is_text_input_handles_mocks_and_input_types():
    out = run_node(f"""
      import {{ isTextInput }} from {json.dumps(HELP.as_uri())};
      const getAttr = (val) => (name) => name === "type" ? val : null;
      console.log(JSON.stringify({{
        nil: isTextInput(null),
        undef: isTextInput(undefined),
        emptyMock: isTextInput({{}}),
        textarea: isTextInput({{ localName: "textarea" }}),
        textareaTag: isTextInput({{ tagName: "TEXTAREA" }}),
        editableTrue: isTextInput({{ localName: "div", isContentEditable: true }}),
        editableFalse: isTextInput({{ localName: "div", isContentEditable: false }}),
        inputNoAttr: isTextInput({{ localName: "input", getAttribute: getAttr(null) }}),
        inputEmptyAttr: isTextInput({{ localName: "input", getAttribute: getAttr("") }}),
        textual: ["text", "search", "email", "url", "tel", "password", "number", "Email"]
          .map((t) => isTextInput({{ localName: "input", getAttribute: getAttr(t) }})),
        nonTextInputs: ["checkbox", "date", "file", "range", "color", "hidden", "radio", "submit"]
          .map((t) => isTextInput({{ localName: "input", getAttribute: getAttr(t) }})),
        otherTags: ["button", "select", "a"].map((localName) => isTextInput({{ localName }})),
      }}));
    """)
    assert out["nil"] is False and out["undef"] is False and out["emptyMock"] is False
    assert out["textarea"] is True and out["textareaTag"] is True
    assert out["editableTrue"] is True and out["editableFalse"] is False
    assert out["inputNoAttr"] is True and out["inputEmptyAttr"] is True
    assert all(out["textual"])
    assert not any(out["nonTextInputs"])
    assert not any(out["otherTags"])


@needs_node
@needs_edge
def test_new_session_composer_focus_keeps_controls_unobstructed_and_help_toggle_works(tmp_path):
    """Mount real Shell + NewSession in Edge with help on at 390x844 and 1280x800 in EN and ES."""
    script = r"""
      import { spawn } from "node:child_process";
      import { existsSync, readFileSync } from "node:fs";
      import { createServer as createHttpServer } from "node:http";
      import { createServer as createNetServer } from "node:net";
      import { extname, resolve } from "node:path";

      const staticDir = resolve(process.argv[1]);
      const edge = process.argv[2];
      const profile = process.argv[3];
      const MIME = {
        ".html": "text/html; charset=utf-8",
        ".js": "application/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".svg": "image/svg+xml",
        ".json": "application/json; charset=utf-8",
      };
      const freePort = () => new Promise((res) => {
        const s = createNetServer();
        s.listen(0, "127.0.0.1", () => { const p = s.address().port; s.close(() => res(p)); });
      });
      const httpServer = createHttpServer((req, res) => {
        const urlPath = (req.url || "/").split("?")[0];
        if (urlPath === "/test-new.html") {
          res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
          res.end(`<!doctype html><html><head>
            <meta charset="utf-8">
            <meta name="viewport" content="width=device-width,initial-scale=1">
            <link rel="stylesheet" href="/gui/static/app.css">
            <link rel="stylesheet" href="/gui/static/panels.css">
            <link rel="stylesheet" href="/gui/static/new-session.css">
          </head><body><div id="app"></div><script type="module">
            import { html, render } from "/gui/static/vendor/htm-preact-standalone.module.js";
            import { Shell } from "/gui/static/js/shell.js";
            import { NewSession } from "/gui/static/js/new-session.js";
            import { setLanguage } from "/gui/static/js/i18n.js";
            import { setCurrentMode } from "/gui/static/js/gui-mode.js";
            import { writeHelpMode } from "/gui/static/js/shell-state.js";

            window.__mountNew = ({ lang = "en", help = true, mode = "simple" } = {}) => {
              setLanguage(lang);
              setCurrentMode(mode);
              writeHelpMode(help);
              location.hash = "#new";
              render(html\`<\${Shell} status="connected" statusText="Connected" mock=\${true} hasSubject=\${false}
                sidebar=\${html\`<div>side</div>\`} panel=\${html\`<div>panel</div>\`}>
                <\${NewSession} token="fake" mock=\${true} />
              <//>\`, document.getElementById("app"));
            };
            window.__ready = true;
          </script></body></html>`);
          return;
        }
        if (urlPath.startsWith("/gui/api/")) {
          res.writeHead(200, { "Content-Type": "application/json" });
          if (urlPath === "/gui/api/offices") { res.end(JSON.stringify({ offices: [] })); return; }
          if (urlPath === "/gui/api/connections") { res.end(JSON.stringify({ connections: [] })); return; }
          if (urlPath === "/gui/api/composer/options") { res.end(JSON.stringify({ options: [] })); return; }
          if (urlPath === "/gui/api/bundles" || urlPath === "/gui/api/workflows" || urlPath === "/gui/api/runs") {
            res.end(JSON.stringify([])); return;
          }
          res.end(JSON.stringify({}));
          return;
        }
        if (urlPath.startsWith("/gui/static/")) {
          const rel = urlPath.slice("/gui/static/".length);
          const full = resolve(staticDir, rel);
          if (full.startsWith(staticDir) && existsSync(full)) {
            res.writeHead(200, { "Content-Type": MIME[extname(full)] || "application/octet-stream" });
            res.end(readFileSync(full));
            return;
          }
        }
        res.writeHead(404);
        res.end("not found");
      });

      const httpPort = await freePort();
      await new Promise((r) => httpServer.listen(httpPort, "127.0.0.1", r));
      const port = await freePort();
      const browser = spawn(edge, [
        "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
        `--remote-debugging-port=${port}`, "--remote-debugging-address=127.0.0.1",
        `--user-data-dir=${profile}`, "about:blank",
      ], { stdio: "ignore" });

      let ws;
      try {
        let version;
        for (let i = 0; i < 150 && !version; i++) {
          try { version = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json(); }
          catch { await new Promise((resolve) => setTimeout(resolve, 100)); }
        }
        if (!version) throw new Error("Edge did not open its debugging port");
        const target = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: "PUT" })).json();
        ws = new WebSocket(target.webSocketDebuggerUrl);
        await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
        let next = 0;
        const pending = new Map();
        ws.onmessage = ({ data }) => {
          const message = JSON.parse(data);
          if (pending.has(message.id)) { pending.get(message.id)(message); pending.delete(message.id); }
        };
        const send = (method, params = {}) => new Promise((resolve) => {
          const id = ++next;
          pending.set(id, resolve);
          ws.send(JSON.stringify({ id, method, params }));
        }).then((message) => {
          if (message.error) throw new Error(`${method}: ${message.error.message}`);
          return message.result;
        });
        const evaluate = async (expression) => (await send("Runtime.evaluate",
          { expression, returnByValue: true, awaitPromise: true })).result.value;

        await send("Page.enable");
        await send("Runtime.enable");

        const clickAt = async (x, y) => {
          await send("Input.dispatchMouseEvent", { type: "mousePressed", x, y, button: "left", clickCount: 1 });
          await send("Input.dispatchMouseEvent", { type: "mouseReleased", x, y, button: "left", clickCount: 1 });
        };
        const tapAt = async (x, y) => {
          await send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x, y }] });
          await send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
        };
        const centerOf = async (selector) => evaluate(`(() => {
          const el = document.querySelector(${JSON.stringify(selector)});
          el.scrollIntoView({ block: "center" });
          const r = el.getBoundingClientRect();
          return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
        })()`);

        const checkHintHidden = () => evaluate(`(() => {
          const h = document.getElementById("hover-hint");
          return !h || h.hidden || getComputedStyle(h).display === "none";
        })()`);

        const checkControlsFree = () => evaluate(`(() => {
          const out = {};
          for (const [name, sel] of [["plus", ".ns-plus"], ["model", ".ns-auto-trigger"], ["send", ".ns-send"]]) {
            const el = document.querySelector(sel);
            el.scrollIntoView({ block: "nearest" });
            const r = el.getBoundingClientRect();
            const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
            out[name] = { w: r.width, h: r.height, unobstructed: Boolean(hit && el.contains(hit)) };
          }
          return out;
        })()`);

        const cases = {};
        for (const [width, height] of [[390, 844], [1280, 800]]) {
          for (const lang of ["en", "es"]) {
            await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: width < 600 });
            await send("Page.navigate", { url: `http://127.0.0.1:${httpPort}/test-new.html` });
            for (let i = 0; i < 600; i++) {
              if (await evaluate(`Boolean(window.__ready)`)) break;
              await new Promise((resolve) => setTimeout(resolve, 50));
            }
            await evaluate(`window.__mountNew(${JSON.stringify({ lang, help: true, mode: "advanced" })}); true`);
            for (let i = 0; i < 600; i++) {
              if (await evaluate(`Boolean(document.getElementById("ns-composer-input") && document.querySelector(".ns-box-controls .ns-auto-trigger"))`)) break;
              await new Promise((resolve) => setTimeout(resolve, 50));
            }
            await new Promise((resolve) => setTimeout(resolve, 60));

            const helpAttr = await evaluate(`document.querySelector(".app")?.dataset.help`);
            const entryHidden = await checkHintHidden();
            const entryFocused = await evaluate(`document.activeElement === document.getElementById("ns-composer-input")`);
            const entryControls = await checkControlsFree();

            // Click and tap the composer input (blurring first so each interaction triggers a fresh focusin), then focus programmatically.
            const inputPt = await centerOf("#ns-composer-input");
            await evaluate(`document.getElementById("ns-composer-input").blur(); true`);
            await clickAt(inputPt.x, inputPt.y);
            await new Promise((resolve) => setTimeout(resolve, 30));
            const clickFocused = await evaluate(`document.activeElement === document.getElementById("ns-composer-input")`);
            const afterClickHidden = await checkHintHidden();
            const afterClickControls = await checkControlsFree();

            await evaluate(`document.getElementById("ns-composer-input").blur(); true`);
            await tapAt(inputPt.x, inputPt.y);
            await new Promise((resolve) => setTimeout(resolve, 30));
            const tapFocused = await evaluate(`document.activeElement === document.getElementById("ns-composer-input")`);
            const afterTapHidden = await checkHintHidden();

            await evaluate(`const el = document.getElementById("ns-composer-input"); el.blur(); el.focus(); true`);
            await new Promise((resolve) => setTimeout(resolve, 30));
            const programFocused = await evaluate(`document.activeElement === document.getElementById("ns-composer-input")`);
            const afterProgramFocusHidden = await checkHintHidden();
            const afterFocusControls = await checkControlsFree();

            // Verify the "+" button actually opens its menu when clicked.
            const plusPt = await centerOf(".ns-plus");
            await clickAt(plusPt.x, plusPt.y);
            await new Promise((resolve) => setTimeout(resolve, 30));
            const plusMenuOpened = await evaluate(`Boolean(document.querySelector(".ns-plus-menu"))`);
            await clickAt(plusPt.x, plusPt.y);
            await new Promise((resolve) => setTimeout(resolve, 30));

            // Verify the compact "?" help button for chat.composer still opens the inline explanation.
            const togglePt = await centerOf(".ns-composer-help .help-toggle");
            await clickAt(togglePt.x, togglePt.y);
            await new Promise((resolve) => setTimeout(resolve, 30));
            const helpOpen = await evaluate(`(() => {
              const toggle = document.querySelector(".ns-composer-help .help-toggle");
              const more = document.getElementById("help-chat-composer-more");
              const hint = document.getElementById("help-chat-composer-hint");
              return {
                expanded: toggle?.getAttribute("aria-expanded"),
                moreHidden: more ? more.hidden : true,
                moreText: more ? more.textContent : "",
                hintHidden: hint ? hint.hidden : true,
                hoverHintHidden: !document.getElementById("hover-hint") || document.getElementById("hover-hint").hidden,
              };
            })()`);

            cases[`${width}_${lang}`] = {
              helpAttr, entryHidden, entryFocused, entryControls,
              clickFocused, afterClickHidden, afterClickControls,
              tapFocused, afterTapHidden,
              programFocused, afterProgramFocusHidden, afterFocusControls,
              plusMenuOpened, helpOpen,
            };
          }
        }
        console.log(JSON.stringify(cases));
      } finally {
        ws?.close();
        await closeEdge(browser, port);
        httpServer.close();
      }
    """
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", EDGE_CLOSE_JS + script, str(STATIC_DIR), str(EDGE), str(tmp_path / "edge-hover-hint-profile")],
        capture_output=True, text=True, encoding="utf-8", timeout=90,
    )
    assert result.returncode == 0, result.stderr
    cases = json.loads(result.stdout)
    for name, c in cases.items():
        assert c["helpAttr"] == "on", name
        assert c["entryHidden"] is True, f"{name}: hover-hint opened on #new entry"
        if name.startswith("1280_"):
            assert c["entryFocused"] is True, f"{name}: desktop autofocus lost"
        assert c["clickFocused"] is True and c["afterClickHidden"] is True, f"{name}: click focus failed or opened hover-hint"
        if name.startswith("390_"):
            assert c["tapFocused"] is True, f"{name}: mobile tap did not focus composer"
        assert c["afterTapHidden"] is True, f"{name}: hover-hint opened on touch tap"
        assert c["programFocused"] is True and c["afterProgramFocusHidden"] is True, f"{name}: .focus() failed or opened hover-hint"
        for phase in ("entryControls", "afterClickControls", "afterFocusControls"):
            for ctrl, info in c[phase].items():
                assert info["w"] > 0 and info["h"] > 0 and info["unobstructed"] is True, (name, phase, ctrl, info)
        assert c["plusMenuOpened"] is True, f"{name}: .ns-plus click did not open .ns-plus-menu"
        expected_more = "Shift+Enter" if name.endswith("_en") else "Mayús+Intro"
        assert c["helpOpen"]["expanded"] == "true", name
        assert c["helpOpen"]["moreHidden"] is False and expected_more in c["helpOpen"]["moreText"], (name, c["helpOpen"])
        assert c["helpOpen"]["hintHidden"] is False and c["helpOpen"]["hoverHintHidden"] is True, (name, c["helpOpen"])
