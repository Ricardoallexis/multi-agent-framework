# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI3-T04: the «Contexto» panel is closed by default, offered only with a session or run, and draws the cards by mode,
content and urgency (Node, no server)."""
from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from tests.gui_text import ui_text
from multiagent.gui import STATIC_DIR

JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def uri(path) -> str:
    return json.dumps(path.as_uri())


def run_node(source: str):
    result = subprocess.run([NODE, "--input-type=module", "-e", source], capture_output=True, text=True,
                            encoding="utf-8", cwd=STATIC_DIR, timeout=30)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@needs_node
def test_cards_are_drawn_by_mode_content_and_urgency():
    out = run_node(f"""
      import {{ cardShown, shownCards, anyContent, modeOf, contentOf }} from {uri(JS / "context-model.js")};
      const table = {{}};
      for (const mode of ["auto", "always", "never"]) {{
        table[mode] = [cardShown(mode, {{ has: true }}), cardShown(mode, {{ has: false }}),
                       cardShown(mode, {{ has: false, urgent: true }}), cardShown(mode, undefined)];
      }}
      const cards = [{{ name: "changes" }}, {{ name: "task_waiting", defaultMode: "never" }}, {{ name: "ext" }}];
      const contents = {{ changes: {{ has: false }}, task_waiting: {{ has: true }} }};      // ext never reports
      const plain = shownCards(cards, {{}}, contents);
      const chosen = shownCards(cards, {{ changes: "always", task_waiting: "auto", ext: "never" }}, contents);
      const urgent = shownCards(cards, {{}}, {{ ...contents, task_waiting: {{ has: true, urgent: true }} }});
      console.log(JSON.stringify({{ table, plain, chosen, urgent,
        dot: [anyContent(cards, {{}}, contents), anyContent([cards[0]], {{ changes: "always" }}, contents),
              anyContent([cards[1]], {{}}, contents), anyContent([cards[1]], {{}}, {{ task_waiting: {{ has: true, urgent: true }} }})],
        modes: [modeOf(cards[1], {{}}), modeOf(cards[1], {{ task_waiting: "always" }}), modeOf(cards[1], {{ task_waiting: "x" }}),
                modeOf(cards[0], null)],
        completed: [contentOf(undefined), contentOf({{ urgent: true, has: false }})] }}));
    """)
    # auto: only with content; always: also empty; never: only what is urgent; a card that does not report has content
    assert out["table"]["auto"] == [True, False, True, True]
    assert out["table"]["always"] == [True, True, True, True]
    assert out["table"]["never"] == [False, False, True, False]
    assert out["plain"] == {"changes": False, "task_waiting": False, "ext": True}
    assert out["chosen"] == {"changes": True, "task_waiting": True, "ext": False}
    assert out["urgent"]["task_waiting"] is True                              # urgent shows in «Nunca» too
    assert out["dot"] == [True, False, False, True]                           # an empty card drawn by «Siempre» does not light the dot
    assert out["modes"] == ["never", "always", "never", "auto"]               # an invalid stored mode falls back to the registered one
    assert out["completed"] == [{"has": True, "urgent": False}, {"has": True, "urgent": True}]


@needs_node
def test_the_own_cards_calculate_their_content_from_their_data():
    out = run_node(f"""
      import {{ ownContents }} from {uri(JS / "context-model.js")};
      const session = {{ kind: "session", sessionId: "claude:1", key: "session:claude:1" }};
      const run = {{ kind: "run", runId: "r1", sessionId: "framework:r1", key: "run:r1" }};
      const view = (extra) => ({{ edits: [], reads: [], urls: [], searches: 0, attachments: 0, more: false, ...extra }});
      const ready = (extra) => ({{ status: "ready", summary: {{}}, children: null, view: view({{}}), ...extra }});
      const edit = {{ path: "a.py", edits: 1, additions: null, deletions: null, tools: [] }};
      console.log(JSON.stringify({{
        none: ownContents(null, ready({{}})),
        loading: ownContents(session, {{ status: "loading" }}),
        empty: ownContents(session, ready({{}})),
        edits: ownContents(session, ready({{ view: view({{ edits: [edit] }}) }})),
        reads: ownContents(session, ready({{ view: view({{ searches: 1 }}) }})),
        tokens: ownContents(session, ready({{ summary: {{ tokens: {{ input: 5, output: 2 }} }} }})),
        emptyRun: ownContents(run, {{ status: "ready", run: {{ artifacts: [], steps: [], events: [], inputs: {{}} }}, usage: null }}),
        run: ownContents(run, {{ status: "ready", run: {{ workflow_id: "w", artifacts: [], steps: [], events: [], inputs: {{}} }}, usage: null }}),
      }}));
    """)
    off = {"has": False}
    assert out["none"] == out["loading"] == {"changes": off, "tokens": off, "sources": off}
    assert out["empty"] == {"changes": off, "tokens": off, "sources": off}      # nothing to show: nothing drawn in «Automática»
    assert out["edits"]["changes"] == {"has": True} and out["edits"]["sources"] == off
    assert out["reads"]["sources"] == {"has": True}
    assert out["tokens"]["tokens"] == {"has": True}
    assert out["emptyRun"] == {"changes": off, "tokens": off, "sources": off}
    assert out["run"]["sources"] == {"has": True}                               # the workflow of a run is a source


@needs_node
def test_card_modes_are_remembered_and_fall_back_without_storage():
    out = run_node(f"""
      const store = new Map();
      let mode = "ok";
      globalThis.window = {{
        get localStorage() {{ if (mode === "getter") throw new Error("denied"); return {{
          getItem(key) {{ if (mode === "throw") throw new Error("blocked"); return store.has(key) ? store.get(key) : null; }},
          setItem(key, value) {{ if (mode === "throw") throw new Error("blocked"); store.set(key, String(value)); }},
        }}; }},
      }};
      const state = await import({uri(JS / "shell-state.js")});
      const out = {{}};
      out.fresh = state.readCardModes();
      state.writeCardModes({{ task_waiting: "always", changes: "never", bad: "sometimes", Bad_Name: "auto" }});
      out.saved = state.readCardModes();
      store.set("multiagent.gui.context-cards", "not json"); out.garbage = state.readCardModes();
      store.set("multiagent.gui.context-cards", "[1,2]"); out.array = state.readCardModes();
      mode = "throw"; out.thrown = state.readCardModes(); state.writeCardModes({{ a: "auto" }});
      mode = "getter"; out.getter = state.readCardModes(); state.writeCardModes({{ a: "auto" }});
      console.log(JSON.stringify(out));
    """)
    assert out["fresh"] == {}
    assert out["saved"] == {"task_waiting": "always", "changes": "never"}      # only valid names and modes are kept
    assert out["garbage"] == {} and out["array"] == {} and out["thrown"] == {} and out["getter"] == {}


@needs_node
def test_a_closed_panel_without_subject_has_no_toggle_and_the_aside_stays():
    shell = ui_text((JS / "shell.js"))
    assert "hasSubject = false" in shell and "panelOpen && hasSubject" in shell
    toolbar = shell[shell.index("${hasSubject && html`<div class=\"content-toolbar\">"):shell.index("${children}")]
    assert 'aria-expanded=${panelOpen ? "true" : "false"}' in toolbar and 'aria-controls="right-panel"' in toolbar
    assert "Contexto" in toolbar and "context-dot" in toolbar and "contextDot" in toolbar
    assert "!panelOpen && contextDot" in toolbar                                # the dot is for a closed panel
    # the aside is outside the condition: it is always in the DOM, so aria-controls points at something
    aside = re.search(r'<aside id="right-panel"[^>]*>', shell)[0]
    assert "hidden=${!panelShown}" in aside and shell.index(aside) > shell.index("${children}")
    main = ui_text((JS / "main.js"))
    assert "subjectOf(context" in main and "hasSubject=${hasSubject}" in main and "onDot=${setContextDot}" in main
    out = run_node(f"""
      import {{ subjectOf }} from {uri(JS / "panel-model.js")};
      console.log(JSON.stringify([subjectOf({{ section: "usage", id: null }}, null), subjectOf({{ section: "sessions", id: null }}, null),
        subjectOf({{ section: "sessions", id: "claude:abc" }}, "claude:abc"), subjectOf({{ section: "runs", id: "r1" }}, null)].map((s) => s && s.kind)));
    """)
    assert out == [None, None, "session", "run"]


@needs_node
def test_context_toggle_is_available_in_a_simple_run_thread():
    shell = ui_text((JS / "shell.js"))
    main = ui_text((JS / "main.js"))
    assert "${hasSubject && html`<div class=\"content-toolbar\">" in shell
    assert "subjectOf(context" in main and "hasSubject=${hasSubject}" in main
    out = run_node(f"""
      import {{ subjectOf }} from {uri(JS / "panel-model.js")};
      const thread = subjectOf({{ section: "new", id: "r1" }}, null);
      console.log(JSON.stringify({{
        hasSubject: Boolean(thread),
        subject: thread,
        emptyNew: Boolean(subjectOf({{ section: "new" }}, null)),
        teamThread: Boolean(subjectOf({{ section: "new", kind: "team", id: "x" }}, null)),
        planThread: Boolean(subjectOf({{ section: "new", kind: "plan", id: "x" }}, null)),
      }}));
    """)
    assert out == {
        "hasSubject": True,
        "subject": {"kind": "run", "runId": "r1", "sessionId": "framework:r1", "key": "run:r1"},
        "emptyNew": False,
        "teamThread": False,
        "planThread": False,
    }


@needs_node
def test_slots_that_do_not_report_are_drawn_and_the_panel_honours_the_modes():
    panel = ui_text((JS / "right-panel.js"))
    assert "readCardModes()" in panel and "shownCards(cards, modes, contents)" in panel
    assert "defaultMode: entry.defaultMode" in panel                            # the mode a card registered
    assert panel.count("hidden=${!shown.") == 4 and "hidden=${!shown}" in panel   # not drawn means hidden, never unmounted
    assert "onContent=${reporter(entry.name)}" in panel and "onDot" in panel
    out = run_node(f"""
      import {{ registerSlot, registeredSlots }} from {uri(JS / "extensions.js")};
      const View = () => null;
      registerSlot("silent", View, {{ title: "Silenciosa" }});
      registerSlot("never_by_default", View, {{ title: "Nunca", defaultMode: "never" }});
      const {{ shownCards }} = await import({uri(JS / "context-model.js")});
      const cards = registeredSlots().map((e) => ({{ name: e.name, defaultMode: e.defaultMode }}));
      console.log(JSON.stringify({{ cards, shown: shownCards(cards, {{}}, {{}}) }}));
    """)
    assert sorted(out["cards"], key=lambda c: c["name"]) == [{"name": "never_by_default", "defaultMode": "never"}, {"name": "silent", "defaultMode": "auto"}]
    assert out["shown"] == {"silent": True, "never_by_default": False}


def test_the_extension_slots_report_their_content_and_task_waiting_starts_in_never():
    static = STATIC_DIR / "extensions"
    for path, call in (("project/index.js", "useContentReport(onContent, projects !== null"),
                       ("continuity/slot.js", "useContentReport(onContent, held, held)"),
                       ("document_alerts/index.js", "useContentReport(onContent, data.alerts.length > 0, pendingCount(data.alerts) > 0)"),
                       ("task_waiting/index.js", "useContentReport(onContent, waitingForUser(data.tasks).length > 0)")):
        assert call in (static / path).read_text(encoding="utf-8"), path
    # with no run open, «Alertas de documentos» says it has nothing, through a component that draws nothing
    alerts = (static / "document_alerts/index.js").read_text(encoding="utf-8")
    assert "<${ContentReport} onContent=${onContent} has=${false} />" in alerts
    report = ui_text((JS / "context-report.js"))
    assert re.search(r"export function ContentReport\(\{ onContent, has = false, urgent = false \}\) \{\s*useContentReport\(onContent, has, urgent\);\s*return null;", report)
    waiting =(static / "task_waiting/index.js").read_text(encoding="utf-8")
    assert re.search(r'registerSlot\("task_waiting".*?defaultMode: "never"', waiting, re.S)
    # the same list stays reachable: its screen is still registered
    assert 'registerView({ id: "task_waiting"' in waiting
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    block = css[css.index("/* GUI3-T04"):css.index("/* GUI3-T09 */")]   # the palettes of T09 come after and set --accent
    assert ".context-dot" in block and "--accent:" not in block and "z-index: " not in block.replace("z-index 20 against 30", "")


def test_the_subagents_panel_reports_whether_it_has_subagents():
    panel = ui_text((JS / "subagents-panel.js"))
    mount = ui_text((JS / "subagents-mount.js"))
    assert "onContent({ has: data.loaded && data.children.length > 0 })" in panel
    assert "onContent({ has: false })" in mount and "onContent=${onContent}" in mount


def _shell_dom_prelude() -> str:
    """Return a minimal browser DOM shim for mounting ``Shell`` in Node."""
    return r"""
const matchesSelector = (node, selector) => {
  const classes = (node.getAttribute?.("class") || "").split(/\s+/).filter(Boolean);
  for (const part of selector.split(",").map((s) => s.trim()).filter(Boolean)) {
    if (part === ".topbar" && classes.includes("topbar")) return true;
    if (part === ".help-block.open" && classes.includes("help-block") && classes.includes("open")) return true;
    if (part === "dialog[open]" && node.localName === "dialog" && (node.open || node.hasAttribute("open"))) return true;
  }
  return false;
};
class FakeNode {
  constructor(name, nodeType = 1, ownerDocument = null) {
    this.nodeType = nodeType;
    this.localName = name;
    this.nodeName = nodeType === 3 ? "#text" : String(name).toUpperCase();
    this.ownerDocument = ownerDocument;
    this.parentNode = null;
    this.childNodes = [];
    this._attributes = new Map();
    this._events = new Map();
    this._props = new Map();
    this.style = {
      cssText: "",
      setProperty: (k, v) => { this._props.set(k, String(v)); },
      removeProperty: (k) => { this._props.delete(k); },
    };
    this.value = "";
    this.checked = false;
    this.disabled = false;
    this.hidden = false;
    this.inert = false;
    this.open = false;
    this.type = "";
    this.id = "";
    this.data = "";
    this.onclick = this.oninput = this.onsubmit = this.onkeydown = this.onchange = this.onblur = this.onfocus = null;
  }
  get firstChild() { return this.childNodes[0] || null; }
  get nextSibling() {
    if (!this.parentNode) return null;
    const siblings = this.parentNode.childNodes;
    return siblings[siblings.indexOf(this) + 1] || null;
  }
  get className() { return this.getAttribute("class") || ""; }
  set className(value) { this.setAttribute("class", value); }
  get attributes() { return [...this._attributes].map(([name, value]) => ({ name, value })); }
  get textContent() { return this.nodeType === 3 ? this.data : this.childNodes.map((child) => child.textContent).join(""); }
  set textContent(value) {
    if (this.nodeType === 3) { this.data = String(value); return; }
    this.childNodes.splice(0).forEach((child) => { child.parentNode = null; });
    if (String(value)) this.appendChild(this.ownerDocument.createTextNode(String(value)));
  }
  setAttribute(name, value) {
    if (name === "id") this.id = String(value);
    this._attributes.set(name, String(value));
  }
  getAttribute(name) {
    if (name === "id" && this.id) return this.id;
    if (name === "type" && this.type) return this.type;
    return this._attributes.has(name) ? this._attributes.get(name) : null;
  }
  hasAttribute(name) { return this._attributes.has(name); }
  removeAttribute(name) { if (name === "id") this.id = ""; this._attributes.delete(name); }
  appendChild(child) {
    if (child.parentNode) child.parentNode.removeChild(child);
    this.childNodes.push(child); child.parentNode = this; return child;
  }
  insertBefore(child, reference) {
    if (!reference) return this.appendChild(child);
    if (child.parentNode) child.parentNode.removeChild(child);
    const index = this.childNodes.indexOf(reference);
    if (index < 0) return this.appendChild(child);
    this.childNodes.splice(index, 0, child); child.parentNode = this; return child;
  }
  removeChild(child) {
    const index = this.childNodes.indexOf(child);
    if (index >= 0) this.childNodes.splice(index, 1);
    child.parentNode = null; return child;
  }
  contains(target) {
    let cur = target;
    while (cur) { if (cur === this) return true; cur = cur.parentNode; }
    return false;
  }
  closest(selector) {
    let cur = this;
    while (cur && cur.nodeType === 1) { if (matchesSelector(cur, selector)) return cur; cur = cur.parentNode; }
    return null;
  }
  querySelector(selector) {
    for (const child of this.childNodes) {
      if (child.nodeType === 1 && matchesSelector(child, selector)) return child;
      const hit = child.querySelector?.(selector);
      if (hit) return hit;
    }
    return null;
  }
  addEventListener(type, callback, capture = false) {
    const key = type + ":" + Boolean(capture);
    if (!this._events.has(key)) this._events.set(key, new Set());
    this._events.get(key).add(callback);
  }
  removeEventListener(type, callback, capture = false) {
    this._events.get(type + ":" + Boolean(capture))?.delete(callback);
  }
  dispatchEvent(event) {
    event.target ||= this;
    const path = [];
    for (let cur = this; cur; cur = cur.parentNode) path.push(cur);
    for (let i = path.length - 1; i >= 0 && !event._stop; i--) {
      event.currentTarget = path[i];
      for (const cb of [...(path[i]._events.get(event.type + ":true") || [])]) {
        cb.call(path[i], event);
        if (event._stopImmediate) break;
      }
      if (event._stopImmediate) break;
    }
    for (let i = 0; i < path.length && !event._stop; i++) {
      event.currentTarget = path[i];
      for (const cb of [...(path[i]._events.get(event.type + ":false") || [])]) {
        cb.call(path[i], event);
        if (event._stopImmediate) break;
      }
      if (!event.bubbles || event._stopImmediate) break;
    }
    return !event.defaultPrevented;
  }
  emit(type, extra = {}) {
    const event = {
      type, bubbles: true, defaultPrevented: false, _stop: false, _stopImmediate: false,
      preventDefault() { this.defaultPrevented = true; },
      stopPropagation() { this._stop = true; },
      stopImmediatePropagation() { this._stop = true; this._stopImmediate = true; },
      ...extra,
    };
    this.dispatchEvent(event);
    return event;
  }
  focus() { if (this.ownerDocument) this.ownerDocument.activeElement = this; }
  close() { this.open = false; this.emit("close", { bubbles: false }); }
}
class FakeDocument {
  constructor() {
    this.documentElement = { lang: "" };
    this.body = new FakeNode("body", 1, this);
    this.activeElement = null;
    this._events = new Map();
  }
  createElement(name) { return new FakeNode(name, 1, this); }
  createElementNS(_namespace, name) { return this.createElement(name); }
  createTextNode(value) { const node = new FakeNode("#text", 3, this); node.data = String(value); return node; }
  getElementById(id) {
    const visit = (node) => {
      if (node.nodeType === 1 && node.id === id) return node;
      for (const child of node.childNodes) { const hit = visit(child); if (hit) return hit; }
      return null;
    };
    return visit(this.body);
  }
  contains(node) { return this.body.contains(node); }
  querySelector(selector) { return this.body.querySelector(selector); }
  addEventListener(type, callback, capture = false) {
    const key = type + ":" + Boolean(capture);
    if (!this._events.has(key)) this._events.set(key, new Set());
    this._events.get(key).add(callback);
  }
  removeEventListener(type, callback, capture = false) {
    this._events.get(type + ":" + Boolean(capture))?.delete(callback);
  }
  dispatchEvent(event) {
    event.target ||= this.body;
    for (const capture of ["true", "false"]) {
      for (const cb of [...(this._events.get(event.type + ":" + capture) || [])]) {
        event.currentTarget = this;
        cb.call(this, event);
        if (event._stopImmediate) return !event.defaultPrevented;
      }
    }
    return !event.defaultPrevented;
  }
}
const store = new Map();
const windowListeners = new Map();
const mediaListeners = new Map();
let narrowState = false;
const location = { pathname: "/", search: "", hash: "#sessions/claude:1" };
globalThis.document = new FakeDocument();
globalThis.location = location;
globalThis.history = { replaceState() {} };
globalThis.window = {
  location,
  localStorage: { getItem: (k) => store.has(k) ? store.get(k) : null, setItem: (k, v) => store.set(k, String(v)) },
  sessionStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  addEventListener(type, cb) { if (!windowListeners.has(type)) windowListeners.set(type, new Set()); windowListeners.get(type).add(cb); },
  removeEventListener(type, cb) { windowListeners.get(type)?.delete(cb); },
  dispatchEvent(event) { for (const cb of windowListeners.get(event.type) || []) cb(event); },
  matchMedia(query) {
    const matches = () => (query.includes("max-width: 899.98px") ? narrowState : false);
    return {
      get matches() { return matches(); },
      addEventListener(type, cb) {
        if (!mediaListeners.has(query)) mediaListeners.set(query, new Set());
        mediaListeners.get(query).add(cb);
      },
      removeEventListener(type, cb) { mediaListeners.get(query)?.delete(cb); },
    };
  },
};
globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => ({ connections: [] }) });
const setNarrow = (value) => {
  narrowState = value;
  for (const [query, listeners] of mediaListeners.entries()) {
    const event = { matches: query.includes("max-width: 899.98px") ? value : false };
    for (const cb of [...listeners]) cb(event);
  }
};
const allElements = (root) => {
  const out = [];
  const visit = (node) => { for (const child of node.childNodes || []) { out.push(child); visit(child); } };
  visit(root);
  return out;
};
const hasClass = (node, name) => (node.getAttribute?.("class") || "").split(/\s+/).includes(name);
const waitUntil = async (predicate, timeout = 3000, label = "UI state") => {
  const end = Date.now() + timeout;
  while (Date.now() < end) {
    if (predicate()) return;
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
  throw new Error("Timed out waiting for " + label);
};
"""


def test_single_context_button_per_width_and_no_edge_panel_in_shell_or_css():
    """Verify the lateral .edge-panel tab is removed while one Context button stays visible per viewport."""
    shell = ui_text((JS / "shell.js"))
    sheet = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    assert "edge-panel" not in shell
    assert ".edge-panel" not in sheet
    assert "edge-side" in shell and ".edge-side" in sheet
    narrow = sheet[sheet.index("@media (max-width: 899.98px)"):]
    assert ".panel-only { display: flex; }" in narrow
    assert ".content-toolbar { display: none; }" in narrow
    assert ".tool-btn" in sheet and "min-height: var(--target)" in sheet


def test_the_context_help_says_the_narrow_panel_opens_over_the_content():
    """GUI5-T15: below 900 px the panel is laid over the content (app.css), so the help no longer says it stacks below."""
    help_en = (JS / "help-text-shell.js").read_text(encoding="utf-8")
    help_es = (STATIC_DIR / "i18n" / "es" / "shell.js").read_text(encoding="utf-8")
    en = help_en[help_en.index('"shell.panel": {'):]
    en = en[:en.index("}")]
    es = help_es[help_es.index('"help.shell.panel": {'):]
    es = es[:es.index("}")]
    assert "below the content" not in en and "debajo del contenido" not in es
    assert "opens over the content" in en and "Esc" in en
    assert "encima del contenido" in es and "Esc" in es


@needs_node
def test_shell_context_control_desktop_and_mobile_dom_keyboard_and_focus():
    """Verify Context button toggles, keyboard activation, Escape/scrim focus return, dot, and zero .edge-panel in DOM."""
    preact = json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())
    shell_uri = json.dumps((JS / "shell.js").as_uri())
    i18n_uri = json.dumps((JS / "i18n.js").as_uri())
    out = run_node(_shell_dom_prelude() + f"""
      const {{ render, html }} = await import({preact});
      const {{ Shell }} = await import({shell_uri});
      const {{ setLanguage }} = await import({i18n_uri});
      const root = document.createElement("div");
      document.body.appendChild(root);

      const draw = (props) => render(html`<${{Shell}} status="connected" statusText="Connected" mock=${{true}}
        sidebar=${{html`<div>side</div>`}} panel=${{html`<div>panel body</div>`}} ...${{props}}>
        <div>main view</div>
      <//>`, root);

      const dispatchDocEscape = () => {{
        const event = {{
          type: "keydown", key: "Escape", isComposing: false, bubbles: true, defaultPrevented: false,
          _stop: false, _stopImmediate: false, target: document.body,
          preventDefault() {{ this.defaultPrevented = true; }},
          stopPropagation() {{ this._stop = true; }},
          stopImmediatePropagation() {{ this._stop = true; this._stopImmediate = true; }},
        }};
        document.dispatchEvent(event);
        return event;
      }};
      const activateByKey = (button, key) => {{
        button.focus();
        const keyEvent = button.emit("keydown", {{ key, isComposing: false }});
        if (!keyEvent.defaultPrevented && button.localName === "button" && !button.disabled) button.emit("click");
        return keyEvent.defaultPrevented;
      }};

      // 1. Without a subject, there are zero Context controls and the aside remains mounted and hidden.
      draw({{ hasSubject: false, contextDot: false }});
      await waitUntil(() => mediaListeners.size > 0, 3000, "media subscription");
      const noSubject = {{
        edgePanels: allElements(root).filter((n) => hasClass(n, "edge-panel")).length,
        contextButtons: allElements(root).filter((n) => n.localName === "button" && n.getAttribute("aria-controls") === "right-panel").length,
        asideHidden: Boolean(document.getElementById("right-panel")?.hidden),
      }};

      // 2. Desktop (narrow = false) with subject: only the content-toolbar button is visible; zero .edge-panel.
      setNarrow(false);
      draw({{ hasSubject: true, contextDot: true }});
      const appNode = () => allElements(root).find((n) => hasClass(n, "app"));
      const aside = () => document.getElementById("right-panel");
      const toolbarBtn = () => {{
        const bar = allElements(root).find((n) => hasClass(n, "content-toolbar"));
        return bar ? allElements(bar).find((n) => n.localName === "button" && n.getAttribute("aria-controls") === "right-panel") : null;
      }};
      const topbarBtn = () => {{
        const box = allElements(root).find((n) => hasClass(n, "panel-only"));
        return box ? allElements(box).find((n) => n.localName === "button" && n.getAttribute("aria-controls") === "right-panel") : null;
      }};
      await waitUntil(() => Boolean(toolbarBtn()) && allElements(root).some((n) => hasClass(n, "resize-side")), 3000, "desktop toolbar button");
      const desktopClosed = {{
        edgePanels: allElements(root).filter((n) => hasClass(n, "edge-panel")).length,
        hasToolbarBtn: Boolean(toolbarBtn()),
        btnTag: toolbarBtn()?.localName,
        btnType: toolbarBtn()?.getAttribute("type"),
        ariaExpanded: toolbarBtn()?.getAttribute("aria-expanded"),
        ariaControls: toolbarBtn()?.getAttribute("aria-controls"),
        hasDot: allElements(toolbarBtn()).some((n) => hasClass(n, "context-dot")),
        helpHintExists: Boolean(document.getElementById(toolbarBtn()?.getAttribute("aria-describedby") || "")),
        asideHidden: Boolean(aside()?.hidden),
        dataPanel: appNode()?.getAttribute("data-panel"),
      }};

      toolbarBtn().emit("click");
      await waitUntil(() => toolbarBtn()?.getAttribute("aria-expanded") === "true", 3000, "desktop open click");
      const desktopOpenedClick = {{
        edgePanels: allElements(root).filter((n) => hasClass(n, "edge-panel")).length,
        ariaExpanded: toolbarBtn()?.getAttribute("aria-expanded"),
        asideHidden: Boolean(aside()?.hidden),
        dataPanel: appNode()?.getAttribute("data-panel"),
        hasDot: allElements(toolbarBtn()).some((n) => hasClass(n, "context-dot")),
        stored: store.get("multiagent.gui.right-panel"),
      }};

      const enterPrevented = activateByKey(toolbarBtn(), "Enter");
      await waitUntil(() => toolbarBtn()?.getAttribute("aria-expanded") === "false", 3000, "desktop close Enter");
      const desktopClosedEnter = {{
        enterPrevented,
        ariaExpanded: toolbarBtn()?.getAttribute("aria-expanded"),
        asideHidden: Boolean(aside()?.hidden),
        dataPanel: appNode()?.getAttribute("data-panel"),
        stored: store.get("multiagent.gui.right-panel"),
      }};

      const spacePrevented = activateByKey(toolbarBtn(), " ");
      await waitUntil(() => toolbarBtn()?.getAttribute("aria-expanded") === "true", 3000, "desktop open Space");
      const desktopOpenedSpace = {{
        spacePrevented,
        ariaExpanded: toolbarBtn()?.getAttribute("aria-expanded"),
        asideHidden: Boolean(aside()?.hidden),
        dataPanel: appNode()?.getAttribute("data-panel"),
      }};

      // Keep the desktop preference open before switching to mobile: phone must still start closed.
      // 3. Mobile (narrow = true): top-bar button opens overlay, moves focus to aside, and Escape / scrim restore focus.
      setNarrow(true);
      await waitUntil(() => !allElements(root).some((n) => hasClass(n, "resize-side")), 3000, "narrow breakpoint");
      const mobileClosed = {{
        edgePanels: allElements(root).filter((n) => hasClass(n, "edge-panel")).length,
        hasTopbarBtn: Boolean(topbarBtn()),
        ariaExpanded: topbarBtn()?.getAttribute("aria-expanded"),
        ariaControls: topbarBtn()?.getAttribute("aria-controls"),
        helpHintExists: Boolean(document.getElementById(topbarBtn()?.getAttribute("aria-describedby") || "")),
        hasDot: allElements(topbarBtn()).some((n) => hasClass(n, "context-dot")),
        asideHidden: Boolean(aside()?.hidden),
        scrimHidden: Boolean(allElements(root).find((n) => hasClass(n, "panel-scrim"))?.hidden),
        mainInert: Boolean(document.getElementById("main-content")?.inert),
        stored: store.get("multiagent.gui.right-panel"),
      }};

      topbarBtn().emit("click");
      await waitUntil(() => document.activeElement === aside(), 3000, "mobile overlay focus to aside");
      const mobileOpened = {{
        edgePanels: allElements(root).filter((n) => hasClass(n, "edge-panel")).length,
        ariaExpanded: topbarBtn()?.getAttribute("aria-expanded"),
        asideHidden: Boolean(aside()?.hidden),
        scrimHidden: Boolean(allElements(root).find((n) => hasClass(n, "panel-scrim"))?.hidden),
        mainInert: Boolean(document.getElementById("main-content")?.inert),
        focusInAside: document.activeElement === aside(),
        hasDot: allElements(topbarBtn()).some((n) => hasClass(n, "context-dot")),
      }};

      const escEvent = dispatchDocEscape();
      await waitUntil(() => document.activeElement === topbarBtn(), 3000, "mobile Escape focus return");
      const mobileAfterEscape = {{
        escPrevented: escEvent.defaultPrevented,
        ariaExpanded: topbarBtn()?.getAttribute("aria-expanded"),
        asideHidden: Boolean(aside()?.hidden),
        scrimHidden: Boolean(allElements(root).find((n) => hasClass(n, "panel-scrim"))?.hidden),
        mainInert: Boolean(document.getElementById("main-content")?.inert),
        focusReturned: document.activeElement === topbarBtn(),
        stored: store.get("multiagent.gui.right-panel"),
      }};

      // Re-open with Space and close with the scrim.
      activateByKey(topbarBtn(), " ");
      await waitUntil(() => document.activeElement === aside(), 3000, "mobile reopen Space");
      const reopenedSpace = {{
        asideHidden: Boolean(aside()?.hidden),
        focusInAside: document.activeElement === aside(),
      }};
      allElements(root).find((n) => hasClass(n, "panel-scrim")).emit("click");
      await waitUntil(() => document.activeElement === topbarBtn(), 3000, "mobile scrim focus return");
      const mobileAfterScrim = {{
        ariaExpanded: topbarBtn()?.getAttribute("aria-expanded"),
        asideHidden: Boolean(aside()?.hidden),
        mainInert: Boolean(document.getElementById("main-content")?.inert),
        focusReturned: document.activeElement === topbarBtn(),
      }};

      // The same top button closes the overlay too (the help says so) and restores focus without changing desktop storage.
      topbarBtn().emit("click");
      await waitUntil(() => document.activeElement === aside(), 3000, "mobile reopen click");
      topbarBtn().emit("click");
      await waitUntil(() => document.activeElement === topbarBtn(), 3000, "mobile close click focus return");
      const mobileClosedByButton = {{
        ariaExpanded: topbarBtn()?.getAttribute("aria-expanded"),
        asideHidden: Boolean(aside()?.hidden),
        scrimHidden: Boolean(allElements(root).find((n) => hasClass(n, "panel-scrim"))?.hidden),
        mainInert: Boolean(document.getElementById("main-content")?.inert),
        focusReturned: document.activeElement === topbarBtn(),
        stored: store.get("multiagent.gui.right-panel"),
      }};

      // Returning to desktop restores the untouched saved desktop preference.
      setNarrow(false);
      await waitUntil(() => allElements(root).some((n) => hasClass(n, "resize-side")), 3000, "back to desktop");
      const desktopRecovered = {{
        ariaExpanded: toolbarBtn()?.getAttribute("aria-expanded"),
        asideHidden: Boolean(aside()?.hidden),
        dataPanel: appNode()?.getAttribute("data-panel"),
        stored: store.get("multiagent.gui.right-panel"),
      }};
      setNarrow(true);
      await waitUntil(() => !allElements(root).some((n) => hasClass(n, "resize-side")), 3000, "back to mobile");

      // 4. English language parity check (conftest.py sets es-ES by default).
      const spanishText = topbarBtn()?.textContent;
      setLanguage("en");
      draw({{ hasSubject: true, contextDot: true }});
      await waitUntil(() => (topbarBtn()?.textContent || "").startsWith("Context "), 3000, "English render");
      const englishText = topbarBtn()?.textContent;
      const englishAsideLabel = aside()?.getAttribute("aria-label");

      render(null, root);
      console.log(JSON.stringify({{
        noSubject, desktopClosed, desktopOpenedClick, desktopClosedEnter, desktopOpenedSpace,
        mobileClosed, mobileOpened, mobileAfterEscape, reopenedSpace, mobileAfterScrim, mobileClosedByButton,
        desktopRecovered, spanishText, englishText, englishAsideLabel,
      }}));
    """)
    assert out["noSubject"] == {"edgePanels": 0, "contextButtons": 0, "asideHidden": True}
    assert out["desktopClosed"] == {
        "edgePanels": 0, "hasToolbarBtn": True, "btnTag": "button", "btnType": "button",
        "ariaExpanded": "false", "ariaControls": "right-panel", "hasDot": True,
        "helpHintExists": True, "asideHidden": True, "dataPanel": "closed",
    }
    assert out["desktopOpenedClick"] == {
        "edgePanels": 0, "ariaExpanded": "true", "asideHidden": False,
        "dataPanel": "open", "hasDot": False, "stored": "open",
    }
    assert out["desktopClosedEnter"] == {
        "enterPrevented": False, "ariaExpanded": "false", "asideHidden": True,
        "dataPanel": "closed", "stored": "closed",
    }
    assert out["desktopOpenedSpace"] == {
        "spacePrevented": False, "ariaExpanded": "true", "asideHidden": False, "dataPanel": "open",
    }
    assert out["mobileClosed"] == {
        "edgePanels": 0, "hasTopbarBtn": True, "ariaExpanded": "false", "ariaControls": "right-panel",
        "helpHintExists": True, "hasDot": True, "asideHidden": True, "scrimHidden": True, "mainInert": False,
        "stored": "open",
    }
    assert out["mobileOpened"] == {
        "edgePanels": 0, "ariaExpanded": "true", "asideHidden": False, "scrimHidden": False,
        "mainInert": True, "focusInAside": True, "hasDot": False,
    }
    assert out["mobileAfterEscape"] == {
        "escPrevented": True, "ariaExpanded": "false", "asideHidden": True, "scrimHidden": True,
        "mainInert": False, "focusReturned": True, "stored": "open",
    }
    assert out["reopenedSpace"] == {"asideHidden": False, "focusInAside": True}
    assert out["mobileAfterScrim"] == {
        "ariaExpanded": "false", "asideHidden": True, "mainInert": False, "focusReturned": True,
    }
    assert out["mobileClosedByButton"] == {
        "ariaExpanded": "false", "asideHidden": True, "scrimHidden": True, "mainInert": False,
        "focusReturned": True, "stored": "open",
    }
    assert out["desktopRecovered"] == {
        "ariaExpanded": "true", "asideHidden": False, "dataPanel": "open", "stored": "open",
    }
    assert out["spanishText"] == "Contexto (hay contenido)"
    assert out["englishText"] == "Context (has content)"
    assert out["englishAsideLabel"] == "Session context"


@needs_node
def test_mobile_mount_starts_closed_even_when_desktop_preference_is_open():
    """Pre-loading right-panel='open' on mobile (390 px) starts closed, keeps desktop storage intact, and restores on >= 900 px."""
    preact = json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())
    shell_uri = json.dumps((JS / "shell.js").as_uri())
    out = run_node(_shell_dom_prelude() + f"""
      const {{ render, html }} = await import({preact});
      const {{ Shell }} = await import({shell_uri});
      store.set("multiagent.gui.right-panel", "open");
      setNarrow(true);
      const root = document.createElement("div");
      document.body.appendChild(root);
      render(html`<${{Shell}} status="connected" statusText="Connected" mock=${{true}}
        hasSubject=${{true}} contextDot=${{true}}
        sidebar=${{html`<div>side</div>`}} panel=${{html`<div>panel body</div>`}}>
        <div>main view</div>
      <//>`, root);

      const appNode = () => allElements(root).find((n) => hasClass(n, "app"));
      const aside = () => document.getElementById("right-panel");
      const topbarBtn = () => {{
        const box = allElements(root).find((n) => hasClass(n, "panel-only"));
        return box ? allElements(box).find((n) => n.localName === "button" && n.getAttribute("aria-controls") === "right-panel") : null;
      }};
      const toolbarBtn = () => {{
        const bar = allElements(root).find((n) => hasClass(n, "content-toolbar"));
        return bar ? allElements(bar).find((n) => n.localName === "button" && n.getAttribute("aria-controls") === "right-panel") : null;
      }};
      await waitUntil(() => Boolean(topbarBtn()), 3000, "mobile mount topbar button");

      const initial = {{
        ariaExpanded: topbarBtn()?.getAttribute("aria-expanded"),
        asideHidden: Boolean(aside()?.hidden),
        scrimHidden: Boolean(allElements(root).find((n) => hasClass(n, "panel-scrim"))?.hidden),
        dataPanel: appNode()?.getAttribute("data-panel"),
        mainInert: Boolean(document.getElementById("main-content")?.inert),
        stored: store.get("multiagent.gui.right-panel"),
      }};

      topbarBtn().emit("click");
      await waitUntil(() => document.activeElement === aside(), 3000, "mobile mount open");
      const opened = {{
        ariaExpanded: topbarBtn()?.getAttribute("aria-expanded"),
        asideHidden: Boolean(aside()?.hidden),
        stored: store.get("multiagent.gui.right-panel"),
      }};

      document.dispatchEvent({{
        type: "keydown", key: "Escape", isComposing: false, bubbles: true, defaultPrevented: false,
        _stop: false, _stopImmediate: false, target: document.body,
        preventDefault() {{ this.defaultPrevented = true; }},
        stopPropagation() {{ this._stop = true; }},
        stopImmediatePropagation() {{ this._stop = true; this._stopImmediate = true; }},
      }});
      await waitUntil(() => document.activeElement === topbarBtn(), 3000, "mobile mount Escape");
      const afterEscape = {{
        ariaExpanded: topbarBtn()?.getAttribute("aria-expanded"),
        asideHidden: Boolean(aside()?.hidden),
        focusReturned: document.activeElement === topbarBtn(),
        stored: store.get("multiagent.gui.right-panel"),
      }};

      topbarBtn().emit("click");
      await waitUntil(() => document.activeElement === aside(), 3000, "mobile mount reopen for scrim");
      allElements(root).find((n) => hasClass(n, "panel-scrim")).emit("click");
      await waitUntil(() => document.activeElement === topbarBtn(), 3000, "mobile mount scrim close");
      const afterScrim = {{
        ariaExpanded: topbarBtn()?.getAttribute("aria-expanded"),
        asideHidden: Boolean(aside()?.hidden),
        focusReturned: document.activeElement === topbarBtn(),
        stored: store.get("multiagent.gui.right-panel"),
      }};

      topbarBtn().emit("click");
      await waitUntil(() => document.activeElement === aside(), 3000, "mobile mount reopen for button");
      topbarBtn().emit("click");
      await waitUntil(() => document.activeElement === topbarBtn(), 3000, "mobile mount button close");
      const afterButton = {{
        ariaExpanded: topbarBtn()?.getAttribute("aria-expanded"),
        asideHidden: Boolean(aside()?.hidden),
        focusReturned: document.activeElement === topbarBtn(),
        stored: store.get("multiagent.gui.right-panel"),
      }};

      setNarrow(false);
      await waitUntil(() => Boolean(toolbarBtn()) && !aside()?.hidden, 3000, "desktop recovery");
      const atDesktop = {{
        ariaExpanded: toolbarBtn()?.getAttribute("aria-expanded"),
        asideHidden: Boolean(aside()?.hidden),
        dataPanel: appNode()?.getAttribute("data-panel"),
        stored: store.get("multiagent.gui.right-panel"),
      }};

      render(null, root);
      console.log(JSON.stringify({{ initial, opened, afterEscape, afterScrim, afterButton, atDesktop }}));
    """)
    assert out["initial"] == {
        "ariaExpanded": "false", "asideHidden": True, "scrimHidden": True,
        "dataPanel": "closed", "mainInert": False, "stored": "open",
    }
    assert out["opened"] == {"ariaExpanded": "true", "asideHidden": False, "stored": "open"}
    assert out["afterEscape"] == {"ariaExpanded": "false", "asideHidden": True, "focusReturned": True, "stored": "open"}
    assert out["afterScrim"] == {"ariaExpanded": "false", "asideHidden": True, "focusReturned": True, "stored": "open"}
    assert out["afterButton"] == {"ariaExpanded": "false", "asideHidden": True, "focusReturned": True, "stored": "open"}
    assert out["atDesktop"] == {"ariaExpanded": "true", "asideHidden": False, "dataPanel": "open", "stored": "open"}
