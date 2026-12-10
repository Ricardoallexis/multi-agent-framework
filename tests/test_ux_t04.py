# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T04: quiet help. With help mode off, only a control that is an icon without text shows the hover hint; with help
mode on, every control helpFor() describes shows it, as before. The «?» of the writing box leave the box for one row under
it, shown only with help on; every control keeps its aria-describedby (Node with a fake DOM; geometry in Edge)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from edge_gate import EDGE, needs_edge
from multiagent.gui import STATIC_DIR
from tests.test_gui5_t16 import EDGE_BOOT, EDGE_END
from tests.test_gui5_t36 import SERIALIZE
from tests.test_gui9_launch import DOM_PRELUDE

JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
URIS = {
    "__HELP__": JS / "help.js", "__HELP_TEXT__": JS / "help-text.js", "__I18N__": JS / "i18n.js", "__MODE__": JS / "gui-mode.js",
    "__NS__": JS / "new-session.js", "__ICON__": JS / "ui" / "icon.js",
    "__PREACT__": STATIC_DIR / "vendor" / "htm-preact-standalone.module.js",
}
BOX_TOPICS = ["chat.composer", "chat.box_menu", "chat.model_picker", "chat.send"]
SINGLE_TOPICS = ["chat.composer", "chat.box_menu", "chat.single_model", "chat.single_task"]


def _more_id(topic: str) -> str:
    return "help-" + re.sub(r"[^A-Za-z0-9]+", "-", topic).strip("-") + "-more"


def run_node(body: str) -> dict:
    for name, path in URIS.items():
        body = body.replace(name, json.dumps(path.as_uri()))
    result = subprocess.run([NODE, "--input-type=module", "-e", body], capture_output=True, text=True,
                            encoding="utf-8", timeout=90, cwd=STATIC_DIR)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


# The fake DOM of test_gui9_launch with what the hover delegate reads (classList, closest, matches, contains and a box),
# the delegate installed on a document whose timers run on a fake clock, and the page: «+ New session» (a button with
# text, as in sidebar.js), a search button that is only an icon (the magnifier UX-T01a puts in the header) and the real
# writing box of NewSession, all inside an `.app` that carries data-help as the shell does.
SCENE = DOM_PRELUDE + r"""
  const matchOne = (node, selector) => {
    const one = selector.trim();
    let found = /^\[([\w-]+)(?:=([^\]]+))?\]$/.exec(one);
    if (found) return node.hasAttribute(found[1]) && (found[2] === undefined || node.getAttribute(found[1]) === found[2].replace(/^"|"$/g, ""));
    found = /^\.([\w-]+)$/.exec(one);
    if (found) return hasClass(node, found[1]);
    return node.localName === one;
  };
  let focusVisible = true;
  Object.defineProperty(FakeNode.prototype, "classList", { get() {
    const node = this;
    const names = () => (node.getAttribute("class") || "").split(/\s+/).filter(Boolean);
    return { contains: (name) => names().includes(name),
      add: (...more) => node.setAttribute("class", [...new Set([...names(), ...more])].join(" ")),
      remove: (...less) => node.setAttribute("class", names().filter((name) => !less.includes(name)).join(" ")) };
  } });
  FakeNode.prototype.matches = function (selector) {
    return selector === ":focus-visible" ? focusVisible : selector.split(",").some((part) => matchOne(this, part));
  };
  FakeNode.prototype.closest = function (selector) {
    for (let node = this; node && node.nodeType === 1; node = node.parentNode) if (node.matches(selector)) return node;
    return null;
  };
  FakeNode.prototype.contains = function (other) { for (let node = other; node; node = node.parentNode) if (node === this) return true; return false; };
  FakeNode.prototype.getBoundingClientRect = () => ({ left: 100, right: 144, top: 300, bottom: 344, width: 44, height: 44 });
  Object.defineProperty(FakeNode.prototype, "isConnected", { get() {
    for (let node = this; node; node = node.parentNode) if (node === document.body) return true;
    return false;
  } });
  let stored = null;
  storage.getItem = (key) => (key === "multiagent.gui.help-mode" ? stored : null);

  const { setLanguage, t } = await import(__I18N__);
  setLanguage("en");
  const { setCurrentMode } = await import(__MODE__);
  setCurrentMode("advanced"); // UX-T07: the Coordinator box; simple mode opens on an app
  const { render, html } = await import(__PREACT__);
  const help = await import(__HELP__);
  const { Help, helpFor, installHoverHint } = help;
  const { localizedHelp } = await import(__HELP_TEXT__);
  const { Icon } = await import(__ICON__);
  const { NewSession } = await import(__NS__);

  let now = 0, nextTimer = 1;
  const timers = new Map();
  const winListeners = {};
  const win = { innerWidth: 1280, innerHeight: 800, addEventListener: (type, callback) => { winListeners[type] = callback; },
    setTimeout: (callback, ms) => { const id = nextTimer++; timers.set(id, { callback, at: now + ms }); return id; },
    clearTimeout: (id) => { timers.delete(id); } };
  const advance = (ms) => {
    const end = now + ms;
    for (;;) {
      const due = [...timers].filter(([, timer]) => timer.at <= end).sort((a, b) => a[1].at - b[1].at)[0];
      if (!due) break;
      timers.delete(due[0]); now = due[1].at; due[1].callback();
    }
    now = end;
  };
  const listeners = {};
  const doc = { defaultView: win, body: document.body,
    getElementById: (id) => allElements(document.body).find((node) => node.id === id) || null,
    createElement: (name) => { const node = document.createElement(name); node.style.setProperty = (key, value) => { node.style[key] = value; }; return node; },
    addEventListener: (type, callback) => { listeners[type] = callback; } };
  installHoverHint(doc);
  const shown = () => { const pop = doc.getElementById("hover-hint"); return Boolean(pop && !pop.hidden); };
  const reset = () => { winListeners.hashchange(); advance(1000); };
  const hoverAt = (control, ms) => { reset(); listeners.pointerover({ pointerType: "mouse", target: control }); advance(ms); return shown(); };
  const hoverTiming = (control) => {
    reset();
    listeners.pointerover({ pointerType: "mouse", target: control });
    advance(399); const before = shown();
    advance(1); const at400 = shown();
    advance(200); return { before, at400, at600: shown() };
  };
  const focusOn = (control) => { reset(); listeners.focusin({ target: control }); return shown(); };
  const holdOn = (control) => { reset(); listeners.pointerdown({ pointerType: "touch", target: control }); advance(500); return shown(); };

  const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
  let routes = () => undefined;              // more answers for one test, set before the render (scene(before=...))
  globalThis.fetch = async (path) => {
    const extra = routes(path);
    if (extra !== undefined) return reply(extra);
    if (path === "/gui/api/offices") return reply({ offices: [] });
    if (path === "/gui/api/bundles") return reply([]);
    if (path.startsWith("/gui/api/workflows")) return reply([]);
    if (path === "/gui/api/connections") return reply({ connections: [] });
    if (path.startsWith("/gui/api/composer/options")) return reply({ options: [] });
    if (path === "/gui/api/composer/executors") return reply({ executors: [] });
    if (path === "/gui/api/runs/preview") return reply({ routing: { steps: [] } });
    if (path.startsWith("/gui/api/runs")) return reply([]);
    return reply({});
  };
  location._hash = "#new";
  const app = document.createElement("div");
  app.setAttribute("class", "app");
  app.setAttribute("data-help", "off");
  document.body.appendChild(app);
  const root = document.createElement("div");
  app.appendChild(root);
  const setHelp = (value) => app.setAttribute("data-help", value);
  render(html`<div class="side-new">
      <button type="button" class="btn side-new-btn" ...${helpFor("shell.new_session")}><span aria-hidden="true">+ </span>${t("shell.new_session")}</button>
      <${Help} topic="shell.new_session" compact=${true} />
    </div>
    <div class="side-search">
      <button type="button" class="side-search-icon" aria-label=${t("shell.search")} ...${helpFor("shell.search")}><${Icon} name="search" /></button>
      <${Help} topic="shell.search" compact=${true} />
    </div>
    <${NewSession} token="fake" mock=${true} />`, root);
  const byClass = (name, scope = root) => allElements(scope).find((node) => hasClass(node, name));
  const byId = (id) => allElements(document.body).find((node) => node.id === id);
  const visible = (node) => { for (let item = node; item; item = item.parentNode) if (item.hidden) return false; return true; };
  const toggles = (scope) => scope ? allElements(scope).filter((node) => hasClass(node, "help-toggle")) : [];
  await waitUntil(() => Boolean(byClass("ns-plus")) && Boolean(byClass("ns-auto-trigger")), 5000, "the writing box");
  const newSession = byClass("side-new-btn"), search = byClass("side-search-icon"), plus = byClass("ns-plus");
  const results = {};
"""


def scene(steps: str, before: str = "") -> dict:
    page = SCENE.replace('  location._hash = "#new";', before + '\n  location._hash = "#new";', 1)
    return run_node(page + steps + "\n  render(null, root);\n  console.log(JSON.stringify(results));\n")


# --- the hover hint follows help mode ---------------------------------------------------------------------------------

@needs_node
def test_with_help_off_a_button_with_text_shows_no_hint_and_an_icon_button_shows_it_after_400_ms():
    out = scene(r"""
      setHelp("off");
      results.newSession = hoverAt(newSession, 600);
      results.search = hoverTiming(search);
      results.plus = hoverTiming(plus);
      results.plusGlyph = hoverTiming(plus.childNodes.find((node) => node.nodeType === 1) || plus);
    """)
    assert out["newSession"] is False                                   # criterion 1
    for name in ("search", "plus", "plusGlyph"):                         # criterion 2
        assert out[name] == {"before": False, "at400": True, "at600": True}, name


@needs_node
def test_with_help_on_every_described_control_shows_its_hint_as_before():
    out = scene(r"""
      setHelp("on");
      results.newSession = hoverTiming(newSession);
      results.search = hoverTiming(search);
      results.plus = hoverTiming(plus);
      results.focus = focusOn(newSession);
      results.hold = holdOn(newSession);
    """)
    for name in ("newSession", "search", "plus"):                        # criterion 3
        assert out[name] == {"before": False, "at400": True, "at600": True}, name
    assert out["focus"] is True and out["hold"] is True


@needs_node
def test_with_help_off_keyboard_focus_and_a_finger_follow_the_same_rule_and_the_description_stays():
    out = scene(r"""
      setHelp("off");
      results.focusText = focusOn(newSession);
      results.focusIcon = focusOn(plus);
      results.holdText = holdOn(newSession);
      results.holdIcon = holdOn(search);
      const describedBy = newSession.getAttribute("aria-describedby");
      const source = byId(describedBy);
      results.describedBy = describedBy;
      results.source = source ? { hint: hasClass(source, "hint-text"), text: source.textContent.trim() } : null;
      results.expected = localizedHelp("shell.new_session").hint;
      // Every control of the box keeps pointing at its help line, with help on or off.
      const box = byClass("ns-composer-shell");
      const described = () => allElements(box).filter((node) => node.getAttribute("aria-describedby") && visible(node))
        .map((node) => [node.id || node.getAttribute("class"), node.getAttribute("aria-describedby")]);
      results.off = described();
      setHelp("on");
      results.on = described();
      results.missing = results.on.flatMap(([, ids]) => ids.split(" ")).filter((id) => id.endsWith("-hint") && !byId(id));
    """)
    assert out["focusText"] is False and out["holdText"] is False        # criterion 4: Tab on a button with text
    assert out["focusIcon"] is True and out["holdIcon"] is True
    assert out["describedBy"] == "help-shell-new-session-hint"
    assert out["source"] == {"hint": True, "text": out["expected"]}
    assert out["off"] == out["on"] and out["missing"] == []
    ids = dict(out["on"])
    assert ids["ns-composer-input"].split(" ")[0] == "help-chat-composer-hint"
    assert ids["ns-plus"] == "help-chat-box-menu-hint"
    assert ids["btn ns-send"] == "help-chat-send-hint"


@needs_node
def test_without_a_shell_the_hint_reads_the_stored_help_mode():
    out = scene(r"""
      const outside = document.createElement("div");
      document.body.appendChild(outside);
      render(html`<button type="button" class="outside-btn" ...${helpFor("shell.new_session", { scope: "outside" })}>${t("shell.new_session")}</button>
        <${Help} topic="shell.new_session" scope="outside" compact=${true} />`, outside);
      const button = allElements(outside).find((node) => hasClass(node, "outside-btn"));
      stored = null;
      results.unset = hoverAt(button, 600);
      stored = "off";
      results.off = hoverAt(button, 600);
      stored = "on";
      results.on = hoverAt(button, 600);
      render(null, outside);
    """)
    assert out == {"unset": False, "off": False, "on": True}


@needs_node
def test_icon_only_means_an_aria_label_and_no_visible_text():
    out = scene(r"""
      const box = document.createElement("div");
      document.body.appendChild(box);
      render(html`
        <button type="button" data-case="svg" aria-label="Search"><${Icon} name="search" /></button>
        <button type="button" data-case="hidden-glyph" aria-label="Send"><span aria-hidden="true">↑</span></button>
        <button type="button" data-case="sr-only" aria-label="Close"><span class="sr-only">Close</span></button>
        <button type="button" data-case="class" class="icon-only" aria-label="Close">×</button>
        <button type="button" data-case="glyph" aria-label="More">＋</button>
        <button type="button" data-case="no-label"><${Icon} name="search" /></button>
        <button type="button" data-case="text" aria-label="Search"><${Icon} name="search" />Search</button>
        <button type="button" data-case="text-and-hidden" aria-label="New"><span aria-hidden="true">+ </span>New session</button>
        <a data-case="link" href="#apps" aria-label="Apps"><${Icon} name="apps" /></a>
        <select data-case="select" aria-label="Mode"><option>Coordinator</option></select>
        <input data-case="checkbox" type="checkbox" aria-label="Confirm" />
        <textarea data-case="textarea" aria-label="Message"></textarea>`, box);
      results.cases = Object.fromEntries(allElements(box).filter((node) => node.getAttribute("data-case"))
        .map((node) => [node.getAttribute("data-case"), help.isIconOnly(node)]));
      results.plus = help.isIconOnly(plus);
      results.newSession = help.isIconOnly(newSession);
      results.nothing = help.isIconOnly(null);
      render(null, box);
    """)
    assert out["cases"] == {"svg": True, "hidden-glyph": True, "sr-only": True, "class": True, "glyph": False,
                            "no-label": False, "text": False, "text-and-hidden": False, "link": True, "select": False,
                            "checkbox": False, "textarea": False}
    assert out["plus"] is True and out["newSession"] is False and out["nothing"] is False


# --- the «?» of the box leave it --------------------------------------------------------------------------------------

@needs_node
def test_the_four_help_buttons_of_the_box_sit_in_one_row_under_it_and_open_the_same_text():
    out = scene(r"""
      setHelp("on");
      const shell = byClass("ns-composer-shell");
      const form = byClass("ns-composer");
      const row = byClass("ns-composer-help");
      const elements = shell.childNodes.filter((node) => node.nodeType === 1);
      results.inForm = toggles(form).map((node) => node.getAttribute("aria-controls"));
      results.inRow = toggles(row).map((node) => node.getAttribute("aria-controls"));
      results.rowAfterForm = Boolean(row) && elements.indexOf(row) === elements.indexOf(form) + 1;
      results.oldBlocks = allElements(root).filter((node) => hasClass(node, "ns-control-help")).length;
      results.opened = {};
      for (const toggle of toggles(row)) {
        toggle.emit("click", { target: toggle, currentTarget: toggle });
        const id = toggle.getAttribute("aria-controls");
        await waitUntil(() => byId(id) && !byId(id).hidden, 5000, id);
        results.opened[id] = byId(id).textContent;
        toggle.emit("click", { target: toggle, currentTarget: toggle });
      }
      results.expected = Object.fromEntries(__TOPICS__.map((topic) => {
        const data = localizedHelp(topic);
        return [topic, (Array.isArray(data.more) ? data.more : [data.more]).join(" ")];
      }));
      // The «?» inside the «＋» menu stay in the menu.
      plus.emit("click", { target: plus, currentTarget: plus });
      await waitUntil(() => Boolean(byClass("ns-plus-menu")), 5000, "the «＋» menu");
      results.inMenu = toggles(byClass("ns-plus-menu")).map((node) => node.getAttribute("aria-controls"));
    """.replace("__TOPICS__", json.dumps(BOX_TOPICS)))
    assert out["inForm"] == []                                           # criterion 5
    assert out["inRow"] == [_more_id(topic) for topic in BOX_TOPICS] and out["rowAfterForm"] is True
    assert out["oldBlocks"] == 0
    assert out["opened"] == {_more_id(topic): out["expected"][topic] for topic in BOX_TOPICS}
    assert {"help-chat-executor-launch-more", "help-chat-starters-more"} <= set(out["inMenu"])


@needs_node
def test_a_single_session_box_also_keeps_its_help_in_the_row_under_it():
    out = scene(r"""
      const mode = byId("ns-mode-select");
      mode.value = "single";
      mode.emit("change", { target: mode, currentTarget: mode });
      await waitUntil(() => Boolean(byId("ns-single-model-trigger")), 5000, "the single session box");
      const form = byClass("ns-composer");
      results.inForm = toggles(form).filter(visible).map((node) => node.getAttribute("aria-controls"));
      results.inRow = toggles(byClass("ns-composer-help")).map((node) => node.getAttribute("aria-controls"));
    """)
    assert out["inForm"] == []                     # the picker's own «?» live in its closed popover
    assert out["inRow"] == [_more_id(topic) for topic in SINGLE_TOPICS]


# One workflow with a required question and then an optional one: at the second question the box shows «Previous
# question» and «Skip».
WORKFLOW_ROUTES = r"""
  routes = (path) => {
    if (path === "/gui/api/workflows") return [{ id: "review_orders", label: "Review orders" }];
    if (path === "/gui/api/workflows/review_orders/inputs") return { description: "Orders review", steps: [], inputs: [
      { name: "ticket", label: "Ticket to review", required: true, type: "text" },
      { name: "notes", label: "Extra notes", required: false, type: "text" },
    ] };
    return undefined;
  };
"""


@needs_node
def test_previous_question_and_skip_send_their_help_to_the_row_under_the_box_too():
    out = scene(r"""
      setHelp("on");
      const button = (text) => allElements(root).find((node) => node.localName === "button" && node.textContent.trim() === text);
      const click = (node) => node.emit("click", { target: node, currentTarget: node });
      // A starter chosen while the catalog still loads does nothing, so the box first counts the one workflow.
      await waitUntil(() => root.textContent.includes(t("new_session.workflow_count_one", { count: 1 })), 5000, "the catalog");
      click(plus);
      await waitUntil(() => Boolean(button(t("new_session.starter_workflow"))), 5000, "the workflow starter");
      click(button(t("new_session.starter_workflow")));
      await waitUntil(() => Boolean(byClass("ns-card")), 5000, "the workflow card");
      click(byClass("ns-card"));
      await waitUntil(() => root.textContent.includes("Ticket to review"), 5000, "the first question");
      results.firstQuestion = Boolean(byClass("ns-composer-row"));
      // The answer reaches the box through its input event; the form is sent until the second question shows.
      const input = byId("ns-composer-input");
      input.value = "Order 42";
      input.emit("input", { target: input, currentTarget: input });
      await waitUntil(() => {
        if (button(t("new_session.skip"))) return true;
        const form = byClass("ns-composer");
        form.emit("submit", { target: form, currentTarget: form });
        return false;
      }, 5000, "the second question");
      const form = byClass("ns-composer"), row = byClass("ns-composer-help");
      const back = button(t("new_session.previous_question")), skip = button(t("new_session.skip"));
      results.inForm = toggles(form).filter(visible).map((node) => node.getAttribute("aria-controls"));
      results.inRow = toggles(row).map((node) => node.getAttribute("aria-controls"));
      results.buttonsInForm = [back, skip].map((node) => Boolean(node) && form.contains(node));
      results.describedBy = [back, skip].map((node) => node.getAttribute("aria-describedby"));
      results.hintsInRow = results.describedBy.map((id) => Boolean(byId(id)) && row.contains(byId(id)));
      results.opened = {};
      for (const toggle of toggles(row).slice(-2)) {
        click(toggle);
        const id = toggle.getAttribute("aria-controls");
        await waitUntil(() => byId(id) && !byId(id).hidden, 5000, id);
        results.opened[id] = byId(id).textContent;
        click(toggle);
      }
      results.expected = Object.fromEntries(["chat.back", "chat.skip"].map((topic) => {
        const data = localizedHelp(topic);
        return [topic, (Array.isArray(data.more) ? data.more : [data.more]).join(" ")];
      }));
      setHelp("off");
      results.hoverOff = hoverAt(back, 600);
      setHelp("on");
      results.hoverOn = hoverAt(back, 600);
    """, before=WORKFLOW_ROUTES)
    assert out["firstQuestion"] is False                 # a first, required question has neither Back nor Skip
    assert out["inForm"] == []                           # criterion 5: no «?» left in the form
    assert out["inRow"][0] == _more_id("chat.composer")
    assert out["inRow"][-2:] == [_more_id("chat.back"), _more_id("chat.skip")]
    assert out["buttonsInForm"] == [True, True]
    assert out["describedBy"] == ["help-chat-back-hint", "help-chat-skip-hint"] and out["hintsInRow"] == [True, True]
    assert out["opened"] == {_more_id(topic): out["expected"][topic] for topic in ("chat.back", "chat.skip")}
    assert out["hoverOff"] is False and out["hoverOn"] is True        # buttons with text: quiet with help off


def test_the_row_hides_with_help_off_and_the_old_per_control_blocks_are_gone():
    css = (STATIC_DIR / "new-session.css").read_text(encoding="utf-8")
    view = (JS / "new-session.js").read_text(encoding="utf-8")
    assert re.search(r'\[data-help="off"\] \.ns-composer-help \{ display: none; \}', css)    # criterion 6
    assert ".ns-control-help" not in css and "ns-control-help" not in view
    box = view[view.index("function SessionBox("):view.index("// GUI5-T30: the mark above the welcome title")]
    assert box.count('<div class="ns-composer-help">') == 1
    form = box[box.index('<form class="ns-composer"'):box.index("</form>")]
    menu_start = form.index("${menuOpen && menuAvailable")
    menu_end = form.index("</div>`}", menu_start)
    # Outside the «＋» menu, whose «?» stay, the form keeps no «?»; the row lists them in the order of their controls
    # (the model's comes from its picker as modelHelp).
    assert "Help}" not in form[:menu_start] + form[menu_end:]
    row = box[box.index('<div class="ns-composer-help">'):]
    assert re.findall(r'topic="([\w.]+)"', row) == ["chat.composer", "chat.box_menu", "chat.send", "chat.back", "chat.skip"]
    assert row.index("modelHelp") < row.index('topic="chat.send"')


def test_the_hover_delegate_reads_help_mode_before_it_schedules_a_hint():
    source = (JS / "help.js").read_text(encoding="utf-8")
    assert 'import { readHelpMode } from "./shell-state.js";' in source
    assert 'closest("[data-help]")' in source
    delegate = source[source.index("export function installHoverHint("):]
    for event in ("pointerover", "focusin", "pointerdown"):
        handler = delegate[delegate.index(f'"{event}"'):]
        handler = handler[:handler.index("doc.addEventListener", 1)]
        assert "quiet(control)" in handler, event
    assert "It does not depend on help mode" not in source


@needs_node
def test_with_help_off_a_button_with_text_does_not_even_schedule_a_hint():
    out = scene(r"""
      const scheduled = (control) => {
        reset();
        const before = timers.size;
        listeners.pointerover({ pointerType: "mouse", target: control });
        return timers.size - before;
      };
      setHelp("off");
      results.offText = scheduled(newSession);
      results.offIcon = scheduled(search);
      setHelp("on");
      results.onText = scheduled(newSession);
    """)
    assert out == {"offText": 0, "offIcon": 1, "onText": 1}


# --- geometry in Edge (MAF_EDGE=1) ------------------------------------------------------------------------------------

def _box_markup(lang: str) -> str:
    out = run_node(DOM_PRELUDE + SERIALIZE + r"""
      const { setLanguage } = await import(__I18N__);
      setLanguage(__LANG__);
      const { setCurrentMode } = await import(__MODE__);
      setCurrentMode("advanced"); // UX-T07: the Coordinator box; simple mode opens on an app
      const { render, html } = await import(__PREACT__);
      const { NewSession } = await import(__NS__);
      const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
      let pending = 0;                           // requests the box started and has no answer to yet
      const answer = (path) => {
        if (path === "/gui/api/offices") return reply({ offices: [] });
        if (path === "/gui/api/bundles") return reply([]);
        if (path.startsWith("/gui/api/workflows")) return reply([]);
        if (path === "/gui/api/connections") return reply({ connections: [] });
        if (path.startsWith("/gui/api/composer/options")) return reply({ options: [] });
        if (path.startsWith("/gui/api/runs")) return reply([]);
        return reply({});
      };
      globalThis.fetch = async (path) => { pending += 1; try { return answer(path); } finally { pending -= 1; } };
      location._hash = "#new";
      const root = document.createElement("div");
      render(html`<${NewSession} token="fake" mock=${true} />`, root);
      await waitUntil(() => allElements(root).some((node) => hasClass(node, "ns-auto-trigger")), 5000, "the writing box");
      // Ready when no request is open, the help row is drawn and the markup is the same at two polls in a row.
      const markup = () => root.childNodes.map(toHtml).join("");
      let last = null;
      await waitUntil(() => {
        const ready = pending === 0 && allElements(root).some((node) => hasClass(node, "ns-composer-help"));
        const now = ready ? markup() : null;
        const settled = now !== null && now === last;
        last = now;
        return settled;
      }, 5000, "a settled writing box");
      console.log(JSON.stringify({ html: markup() }));
      render(null, root);
    """.replace("__LANG__", json.dumps(lang)))
    return out["html"]


MEASURE = r"""(() => {
  const box = (el) => el.getBoundingClientRect();
  const shown = (el) => Boolean(el) && getComputedStyle(el).display !== "none" && el.getClientRects().length > 0;
  const center = (el) => { const r = box(el); return (r.top + r.bottom) / 2; };
  const shell = document.querySelector(".ns-composer-shell");
  const form = shell.querySelector(".ns-composer");
  const bar = shell.querySelector(".ns-box-controls");
  const controls = [...bar.querySelectorAll(".ns-plus, .ns-auto-trigger, .ns-send")];
  const row = shell.querySelector(".ns-composer-help");
  const grown = (el) => { const r = box(el); const grow = Math.max(0, -parseFloat(getComputedStyle(el, "::after").top) || 0);
    return { left: r.left - grow, right: r.right + grow, top: r.top - grow, bottom: r.bottom + grow }; };
  const overlaps = (a, b) => a.left < b.right - .5 && b.left < a.right - .5 && a.top < b.bottom - .5 && b.top < a.bottom - .5;
  const toggles = shown(row) ? [...row.querySelectorAll(".help-toggle")].filter(shown) : [];
  const result = {
    barRow: Math.max(...controls.map(center)) - Math.min(...controls.map(center)),
    barScroll: bar.scrollWidth - bar.clientWidth,
    scroll: document.documentElement.scrollWidth - innerWidth,
    formToggles: [...form.querySelectorAll(".help-toggle")].filter(shown).length,
    rowShown: shown(row),
    toggles: toggles.length,
  };
  if (!result.rowShown) return result;
  const r = box(row);
  result.rowScroll = row.scrollWidth - row.clientWidth;
  result.rowInside = r.left >= -.5 && r.right <= innerWidth + .5;
  result.rowBelow = r.top >= box(form).bottom - .5;
  result.togglesInside = toggles.every((el) => grown(el).left >= -.5 && grown(el).right <= innerWidth + .5
    && box(el).right <= r.right + .5);
  result.overlap = toggles.some((el, i) => toggles.slice(i + 1).some((other) => overlaps(grown(el), grown(other)))
    || controls.some((control) => overlaps(grown(el), box(control))));
  result.targetMin = Math.min(...toggles.map((el) => { const g = grown(el); return Math.min(g.right - g.left, g.bottom - g.top); }));
  // An open help takes its own line under the row and still fits the screen.
  const block = row.querySelector(".help-block");
  block.classList.add("open");
  block.querySelectorAll("[hidden]").forEach((el) => { el.hidden = false; });
  result.openScroll = Math.max(document.documentElement.scrollWidth - innerWidth, row.scrollWidth - row.clientWidth);
  block.classList.remove("open");
  block.querySelectorAll(".hint-text, .help-more").forEach((el) => { el.hidden = true; });
  return result;
})()"""


@needs_node
@needs_edge
def test_at_390_px_the_bar_stays_on_one_row_and_the_help_row_fits_in_edge(tmp_path):
    pages = tmp_path / "pages.json"          # the markup is too long for a command line: Edge's script reads it from a file
    pages.write_text(json.dumps({lang: _box_markup(lang) for lang in ("en", "es")}), encoding="utf-8")
    body = f"""
      const pages = JSON.parse(readFileSync({json.dumps(str(pages))}, "utf8"));
      for (const [width, height] of [[390, 844], [1280, 800]]) {{
        await resize(width, height);
        for (const lang of ["en", "es"]) for (const helpOn of [true, false]) {{
          await load(`<main class="content">${{pages[lang]}}</main>`, ".ns-composer-shell");
          await evaluate(`document.body.dataset.help = ${{JSON.stringify(helpOn ? "on" : "off")}}; true`);
          cases.push({{ width, lang, helpOn, ...(await evaluate({json.dumps(MEASURE)})) }});
        }}
      }}
    """
    styles = tmp_path / "app-and-panels.css"
    styles.write_text((STATIC_DIR / "app.css").read_text(encoding="utf-8") + "\n"
                      + (STATIC_DIR / "panels.css").read_text(encoding="utf-8"), encoding="utf-8")
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END, str(styles), str(STATIC_DIR / "new-session.css"),
         str(EDGE), str(tmp_path / "edge-profile")],
        capture_output=True, text=True, encoding="utf-8", timeout=120, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    cases = json.loads(result.stdout)
    assert len(cases) == 8
    for case in cases:                                                    # criterion 7 (and 6 in a real browser)
        assert case["barRow"] <= 4 and case["barScroll"] <= 0 and case["scroll"] <= 0, case
        assert case["formToggles"] == 0, case
        if not case["helpOn"]:
            assert case["rowShown"] is False and case["toggles"] == 0, case
            continue
        assert case["rowShown"] is True and case["toggles"] == 4, case
        assert case["rowScroll"] <= 0 and case["rowInside"] and case["rowBelow"] and case["togglesInside"], case
        assert case["overlap"] is False and case["targetMin"] >= 44 and case["openScroll"] <= 0, case
