# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T10: the jargon left in the chat and in the session view leaves simple mode; advanced mode keeps it as it was.

- No «Full JSON» fold in simple mode, neither in the review result nor in the inputs a function will read.
- The fake model of Mock speaks as «Test model»; another model by its visible name, never «Model (id)».
- With background work off, the run's message box says what happens and what to do, without «availability policy».
- The session's back button keeps Esc as a shortcut without printing it; pausing live follow sits in a «⋯» menu.

The views are drawn with Preact into the small DOM of ``tests/test_gui9_launch.py`` (Node, skipped without it), with fake
API replies only. No server, no browser, no real settings, token or folders."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR
from tests.test_gui9_launch import DOM_PRELUDE

JS = STATIC_DIR / "js"
I18N = STATIC_DIR / "i18n"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

URIS = {
    "__PREACT__": STATIC_DIR / "vendor" / "htm-preact-standalone.module.js",
    "__I18N__": JS / "i18n.js", "__MODE__": JS / "gui-mode.js", "__CARDS__": JS / "thread-cards.js",
    "__THREAD__": JS / "thread.js", "__DETAIL__": JS / "session-detail.js",
}

SETUP = DOM_PRELUDE + r"""
  FakeNode.prototype.focus = function () { document.activeElement = this; };
  const docListeners = new Map();
  document.addEventListener = (type, callback) => {
    if (!docListeners.has(type)) docListeners.set(type, new Set());
    docListeners.get(type).add(callback);
  };
  document.removeEventListener = (type, callback) => { docListeners.get(type)?.delete(callback); };
  document.hidden = false;
  document.scrollingElement = { scrollTop: 0, clientHeight: 100, scrollHeight: 100 };
  document.getElementById = () => null;
  globalThis.getComputedStyle = () => ({ overflowY: "visible" });
  const { setLanguage, t } = await import(__I18N__);
  const { setCurrentMode } = await import(__MODE__);
  const { render, html } = await import(__PREACT__);
  const root = document.createElement("div");
  const reply = (payload, status = 200) => ({ ok: status >= 200 && status < 300, status, json: async () => payload });
  const byClass = (name, scope = root) => allElements(scope).filter((node) => hasClass(node, name));
  const byId = (id) => allElements(root).find((node) => node.id === id);
  // What the person reads without help mode: the text and the attributes outside the help blocks (their wording is not this card's).
  const shownNodes = (scope = root) => { const found = []; const visit = (node) => { for (const child of node.childNodes || []) {
    if (hasClass(child, "help-block")) continue; found.push(child); visit(child); } }; visit(scope); return found; };
  const shownText = (scope = root) => shownNodes(scope).filter((node) => node.nodeType === 3).map((node) => node.data).join("");
  const shownAttributes = () => shownNodes().map((node) => (node.attributes || []).map((item) => item.value).join(" ")).join(" ");
  const insideRole = (node, role) => { for (let up = node.parentNode; up; up = up.parentNode) if (up.getAttribute?.("role") === role) return true;
    return false; };
  // A key press reaches the element's own handlers first, then the document's (where the session listens for Esc).
  const press = (node, key) => {
    const event = node.emit("keydown", { key, bubbles: true, target: node });
    for (const callback of docListeners.get("keydown") || []) callback(event);
    return event;
  };
  const click = (node) => node.emit("click", { target: node, currentTarget: node });
  const done = (value) => process.stdout.write(JSON.stringify(value) + "\n", () => process.exit(0));
"""


def run_node(body: str) -> dict:
    script = SETUP + body
    for name, path in URIS.items():
        script = script.replace(name, json.dumps(path.as_uri()))
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", timeout=90, cwd=STATIC_DIR)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


# --- 1. No «Full JSON» in simple mode ---------------------------------------------------------------------------------

@needs_node
def test_simple_thread_has_no_full_json_fold_while_advanced_keeps_it():
    out = run_node(r"""
      const { ReviewBody, ThreadCard } = await import(__CARDS__);
      const fn = { seq: 5, kind: "waiting", reason: "function_review", text: "Waiting: function_review", step_id: "calc",
        inputs: { amount: "12" }, prior_outputs: { draft: { total: 7 } }, decision: null };
      const draw = (mode, lang) => {
        setLanguage(lang);
        render(html`<ol class="thread-list">
          <li><${ReviewBody} artifact=${{ data: { answer: "hola", score: 3 } }} steps=${[]} earlier=${null} loading=${false}
            loadError=${false} showEarlier=${() => {}} mode=${mode} /></li>
          <${ThreadCard} entry=${fn} status="running" runId="r1" token="t" reviewView=${null} busy=${false}
            onAction=${() => {}} mode=${mode} />
        </ol>`, root);
        const seen = { text: shownText(),
          folds: allElements(root).filter((node) => node.localName === "details" && hasClass(node, "thread-json")).length };
        render(null, root);
        return seen;
      };
      done({ simpleEn: draw("simple", "en"), simpleEs: draw("simple", "es"), advancedEn: draw("advanced", "en") });
    """)
    for name, words in (("simpleEn", ("Full JSON",)), ("simpleEs", ("JSON completo",))):
        seen = out[name]
        assert seen["folds"] == 0, name
        assert not any(word in seen["text"] for word in words), name
        assert '"amount"' not in seen["text"] and '"answer"' not in seen["text"], name   # no JSON text left behind
        assert "hola" in seen["text"] and "12" in seen["text"] and "7" in seen["text"], name   # the readable values stay
    advanced = out["advancedEn"]
    assert "Full JSON" in advanced["text"] and advanced["folds"] == 1   # the review keeps its fold, as before
    assert '"answer": "hola"' in advanced["text"] and "amount" in advanced["text"]


# --- 2. The speaker of a model step ------------------------------------------------------------------------------------

@needs_node
def test_simple_step_speaker_is_a_test_model_or_a_visible_name_never_an_id_in_parentheses():
    out = run_node(r"""
      const { ThreadCard } = await import(__CARDS__);
      const draw = (executor, mode = "simple", lang = "en") => {
        setLanguage(lang);
        const entry = { kind: "step", seq: 2, step_id: "draft", text: "draft completed", executor,
          actor_label: executor.model || executor.provider || "" };
        render(html`<ol><${ThreadCard} entry=${entry} status="running" runId="r1" token="t" reviewView=${null}
          busy=${false} onAction=${() => {}} mode=${mode} /></ol>`, root);
        const head = byClass("thread-card-head")[0];
        const seen = { speaker: allElements(head).find((node) => node.localName === "strong")?.textContent || "",
          text: shownText(), attributes: shownAttributes() };
        render(null, root);
        return seen;
      };
      const fake = { kind: "model", provider: "fake", model: "fixture" };
      done({
        fakeEn: draw(fake), fakeEs: draw(fake, "simple", "es"),
        mock: draw({ kind: "model", provider: "mock", model: "fixture" }),
        known: draw({ kind: "model", provider: "openai", model: "gpt-6-luna" }),
        knownEs: draw({ kind: "model", provider: "openai", model: "gpt-6-luna" }, "simple", "es"),
        localDefault: draw({ kind: "model", provider: "router", model: "local_default" }),
        unknown: draw({ kind: "model", provider: "openai" }),
        unknownEs: draw({ kind: "model", provider: "openai" }, "simple", "es"),
        copilot: draw({ kind: "model", provider: "copilot_cli", model: "gpt-6-luna" }),
        advanced: draw(fake, "advanced"),
      });
    """)
    assert out["fakeEn"]["speaker"] == "Test model" and out["mock"]["speaker"] == "Test model"
    assert out["fakeEs"]["speaker"] == "Modelo de prueba"
    for name in ("fakeEn", "fakeEs", "mock"):
        assert "fixture" not in out[name]["text"] and "fixture" not in out[name]["attributes"], name
    assert out["known"]["speaker"] == "gpt-6-luna" and out["knownEs"]["speaker"] == "gpt-6-luna"
    assert out["localDefault"]["speaker"] == "Local default model"
    assert out["unknown"]["speaker"] == "Model" and out["unknownEs"]["speaker"] == "Modelo"
    assert out["copilot"]["speaker"] == "Copilot"     # USO-T19
    for name in ("fakeEn", "fakeEs", "mock", "known", "knownEs", "localDefault", "unknown", "unknownEs"):
        assert "(" not in out[name]["speaker"], name
    # Advanced mode keeps the event label and the step's model line, as in e44964a.
    assert out["advanced"]["speaker"] == "Step" and "fixture" in out["advanced"]["text"]


# --- 3. Messages to the Coordinator with background work off ----------------------------------------------------------

@needs_node
def test_simple_message_box_says_what_to_do_when_background_work_is_off():
    out = run_node(r"""
      const { RunThread } = await import(__THREAD__);
      let policyEnabled = false;
      const posts = [];
      globalThis.fetch = async (path, options = {}) => {
        const value = String(path);
        const method = options.method || "GET";
        if (value.startsWith("/gui/api/stream")) return reply({}, 400);
        if (value === "/gui/api/inbox/policy") return reply({ enabled: policyEnabled,
          reason: policyEnabled ? "" : "The availability policy is disabled on this server." });
        if (value.startsWith("/gui/api/threads/runs/")) return reply({ status: "running", cursor: 1,
          entries: [{ seq: 1, kind: "launched", workflow_id: "weekly_menu", text: "Started weekly_menu", project_name: "Kitchen" }] });
        if (value === "/gui/api/runs/run-1/messages" && method === "POST") {
          posts.push(JSON.parse(options.body));
          return reply({ detail: { code: "invalid_state", message: "The availability policy is off: the inbox is not in use",
            details: { reason: "availability_disabled" } } }, 409);
        }
        throw new Error("Unexpected fetch: " + method + " " + value);
      };
      const off = async (mode, lang) => {
        policyEnabled = false;
        setLanguage(lang); setCurrentMode(mode);
        render(html`<${RunThread} token="fake" runId="run-1" />`, root);
        await waitUntil(() => byClass("thread-inbox-disabled").length > 0, 5000, "disabled box");
        const box = byId("thread-inbox-text");
        const seen = { text: shownText(), attributes: shownAttributes(), placeholder: box.getAttribute("placeholder"),
          disabled: Boolean(box.disabled), status: byClass("thread-inbox-disabled")[0].textContent };
        render(null, root);
        return seen;
      };
      // The policy was on when the box loaded and the server refuses the message: the same plain sentence in simple mode.
      const refused = async (mode, lang) => {
        policyEnabled = true;
        setLanguage(lang); setCurrentMode(mode);
        render(html`<${RunThread} token="fake" runId="run-1" />`, root);
        await waitUntil(() => { const box = byId("thread-inbox-text"); return Boolean(box && !box.disabled); }, 5000, "ready box");
        const box = byId("thread-inbox-text");
        box.value = "Add Friday snacks";
        box.emit("input", { target: box, currentTarget: box });
        await waitUntil(() => byClass("ns-send").some((node) => !node.disabled), 5000, "send enabled");
        click(byClass("ns-send")[0]);
        await waitUntil(() => allElements(root).some((node) => node.localName === "p" && node.getAttribute("role") === "status"
          && node.textContent.length > 20), 5000, "refusal notice");
        const seen = { text: shownText() };
        render(null, root);
        return seen;
      };
      const result = { simpleEs: await off("simple", "es"), simpleEn: await off("simple", "en"),
        advancedEn: await off("advanced", "en"), refusedSimple: await refused("simple", "en"),
        refusedAdvanced: await refused("advanced", "en"), posts: posts.length,
        plainEn: (setLanguage("en"), t("thread.inbox.plain_disabled")), plainEs: (setLanguage("es"), t("thread.inbox.plain_disabled")) };
      done(result);
    """)
    assert out["plainEn"] != "thread.inbox.plain_disabled" and out["plainEs"] != "thread.inbox.plain_disabled"
    for name, plain in (("simpleEs", out["plainEs"]), ("simpleEn", out["plainEn"])):
        seen = out[name]
        assert plain in seen["status"] and seen["disabled"] is True, name
        for jargon in ("availability policy", "política de disponibilidad", "availability", "disponibilidad"):
            assert jargon not in seen["text"] and jargon not in seen["attributes"], (name, jargon)
    assert out["plainEs"] == "Podrás escribir cuando termine."
    assert out["plainEn"] == "You can write when it finishes."
    advanced = out["advancedEn"]
    assert "The availability policy is disabled on this server." in advanced["text"]
    assert advanced["placeholder"] == "Messages are unavailable while the availability policy is off."
    assert out["posts"] == 2
    assert out["plainEn"] in out["refusedSimple"]["text"] and "availability policy" not in out["refusedSimple"]["text"]
    assert "The availability policy is disabled on this server." in out["refusedAdvanced"]["text"]


# --- 4 and 5. The session view: back with Esc, pause in «⋯» -----------------------------------------------------------

SESSION = r"""
  const { SessionDetail } = await import(__DETAIL__);
  const summary = {
    id: "framework:run-1", source: "framework", native_id: "run-1", title: "Run one", surface: "framework",
    status: "running", cwd: null, parent_id: null, models: [], tokens: null, child_count: 0,
    created_at: new Date().toISOString(), updated_at: new Date().toISOString(),
    open_in_app: { kind: "url", value: "/gui/#run=run-1", needs_confirmation: false },
  };
  const streams = [];
  globalThis.fetch = async (path, options = {}) => {
    const value = String(path);
    if (value.includes("/items?")) return reply({ items: [], next_cursor: null, done: true, warnings: [] });
    if (value.startsWith("/gui/api/sessions/")) return reply(summary);
    if (value.startsWith("/gui/api/stream")) {
      streams.push(options.signal || null);
      return { ok: true, status: 200, body: { getReader: () => ({ read: () => new Promise(() => {}) }) } };
    }
    return reply({});
  };
  let backs = 0;
  const draw = (mode, lang = "en") => {
    setLanguage(lang); setCurrentMode(mode);
    render(html`<${SessionDetail} token="fake" sessionId="framework:run-1" onBack=${() => { backs += 1; }} mode=${mode} />`, root);
  };
  const liveBar = () => byClass("live-bar")[0];
  const badge = () => allElements(liveBar()).find((node) => hasClass(node, "live"));
  const buttons = (scope) => allElements(scope).filter((node) => node.localName === "button");
  const backButton = () => buttons(byClass("back-bar")[0])[0];
"""


@needs_node
def test_simple_session_back_button_keeps_esc_as_a_shortcut_without_printing_it():
    out = run_node(SESSION + r"""
      const look = async (mode, lang) => {
        draw(mode, lang);
        await waitUntil(() => root.textContent.includes("Run one"), 5000, "session");
        const button = backButton();
        const seen = { text: root.textContent, label: button.textContent.trim(),
          keys: button.getAttribute("aria-keyshortcuts"), title: button.getAttribute("title") };
        render(null, root);
        return seen;
      };
      const simpleEn = await look("simple", "en");
      const simpleEs = await look("simple", "es");
      const advancedEn = await look("advanced", "en");
      draw("simple", "en");
      await waitUntil(() => root.textContent.includes("Run one"), 5000, "session again");
      press(root, "Escape");
      const escBacks = backs;
      render(null, root);
      done({ simpleEn, simpleEs, advancedEn, escBacks });
    """)
    simple = out["simpleEn"]
    assert "Shortcut: Esc key" not in simple["text"] and "Atajo: tecla Esc" not in out["simpleEs"]["text"]
    assert simple["label"].startswith("← Back") and out["simpleEs"]["label"].startswith("← Volver")
    assert simple["keys"] == "Escape" and out["simpleEs"]["keys"] == "Escape"
    assert "Esc" in simple["title"] and "Esc" in out["simpleEs"]["title"]
    assert out["escBacks"] == 1   # Esc still goes back to the list
    advanced = out["advancedEn"]   # as in e44964a: the shortcut is printed and the button has no new attributes
    assert "Shortcut: Esc key" in advanced["text"]
    assert advanced["keys"] is None and advanced["title"] is None


@needs_node
def test_simple_session_pause_lives_in_a_more_menu_that_works_by_mouse_and_keyboard():
    out = run_node(SESSION + r"""
      draw("simple", "en");
      await waitUntil(() => badge() && hasClass(badge(), "live-live"), 5000, "live");
      const seen = {};
      const toggle = () => buttons(liveBar()).find((node) => node.getAttribute("aria-haspopup") === "menu");
      const menu = () => allElements(liveBar()).find((node) => node.getAttribute("role") === "menu");
      const item = () => allElements(menu()).find((node) => node.getAttribute("role") === "menuitem");
      seen.closed = { label: toggle()?.getAttribute("aria-label"), text: toggle()?.textContent.trim(),
        expanded: toggle()?.getAttribute("aria-expanded"), controls: toggle()?.getAttribute("aria-controls") === menu()?.id,
        open: hasClass(menu(), "open"), badge: badge().textContent.trim(),
        pauseOutside: buttons(liveBar()).filter((node) => !insideRole(node, "menu")
          && /Pause|Resume/.test(node.textContent)).length,
        item: item()?.textContent.trim() };
      click(toggle());
      // Opening moves the focus to the item (after the render, as an effect).
      await waitUntil(() => toggle().getAttribute("aria-expanded") === "true" && document.activeElement === item(), 5000,
        "menu open with the focus on its item");
      seen.opened = { open: hasClass(menu(), "open"), focusInMenu: document.activeElement === item() };
      // Esc closes only the menu: focus returns to «⋯» and the session does not go back.
      const escape = press(item(), "Escape");
      seen.escape = { focusOnToggle: document.activeElement === toggle(), prevented: escape.defaultPrevented, backs };
      await waitUntil(() => toggle().getAttribute("aria-expanded") === "false", 5000, "menu closed by Esc");
      seen.escape.expanded = toggle().getAttribute("aria-expanded");
      click(toggle());
      await waitUntil(() => toggle().getAttribute("aria-expanded") === "true", 5000, "menu open again");
      click(item());
      // The badge says it at once; the live connection closes when the follow effect is cleaned up, right after.
      await waitUntil(() => hasClass(badge(), "live-paused") && Boolean(streams[0]?.aborted), 5000, "paused and stream closed");
      seen.paused = { badge: badge().textContent.trim(), expanded: toggle().getAttribute("aria-expanded"),
        streamStopped: Boolean(streams[0]?.aborted), item: item().textContent.trim(), focusOnToggle: document.activeElement === toggle() };
      click(toggle());
      await waitUntil(() => toggle().getAttribute("aria-expanded") === "true", 5000, "menu open to resume");
      click(item());
      await waitUntil(() => hasClass(badge(), "live-live") && streams.length === 2, 5000, "live again");
      seen.resumed = { badge: badge().textContent.trim(), item: item().textContent.trim() };
      render(null, root);
      draw("simple", "es");
      await waitUntil(() => badge() && hasClass(badge(), "live-live"), 5000, "live in Spanish");
      seen.spanish = { label: toggle()?.getAttribute("aria-label"), item: item()?.textContent.trim() };
      render(null, root);
      draw("advanced", "en");
      await waitUntil(() => badge() && hasClass(badge(), "live-live"), 5000, "live in advanced");
      const direct = buttons(liveBar()).filter((node) => !insideRole(node, "menu") && node.textContent.trim() === "Pause live follow");
      seen.advanced = { direct: direct.length, menus: buttons(liveBar()).filter((node) => node.getAttribute("aria-haspopup")).length };
      click(direct[0]);
      await waitUntil(() => hasClass(badge(), "live-paused"), 5000, "advanced paused");
      seen.advanced.paused = badge().textContent.trim();
      render(null, root);
      done(seen);
    """)
    closed = out["closed"]
    assert closed["label"] == "More actions" and closed["text"] == "⋯" and closed["expanded"] == "false"
    assert closed["controls"] is True and closed["open"] is False
    assert closed["badge"] == "Live" and closed["pauseOutside"] == 0 and closed["item"] == "Pause live follow"
    assert out["opened"] == {"open": True, "focusInMenu": True}
    assert out["escape"] == {"expanded": "false", "focusOnToggle": True, "prevented": True, "backs": 0}
    paused = out["paused"]
    assert paused["badge"] == "Paused" and paused["expanded"] == "false" and paused["streamStopped"] is True
    assert paused["item"] == "Resume live follow" and paused["focusOnToggle"] is True
    assert out["resumed"] == {"badge": "Live", "item": "Pause live follow"}
    assert out["spanish"] == {"label": "Más acciones", "item": "Pausar seguimiento"}
    # Advanced mode keeps the button in the open, with no menu, as in e44964a.
    assert out["advanced"] == {"direct": 1, "menus": 0, "paused": "Paused"}


# --- 6. Texts ------------------------------------------------------------------------------------------------------------

def test_new_texts_exist_in_both_languages_and_the_advanced_keys_stay():
    thread = {lang: (I18N / lang / "thread.js").read_text(encoding="utf-8") for lang in ("en", "es")}
    sessions = {lang: (I18N / lang / "sessions.js").read_text(encoding="utf-8") for lang in ("en", "es")}
    for lang in ("en", "es"):
        for key in ("thread.speaker.test_model", "thread.inbox.plain_disabled",
                    "thread.json.full", "thread.inbox.policy.disabled_server", "thread.inbox.disabled_placeholder"):
            assert f'"{key}":' in thread[lang], (lang, key)
        for key in ("sessions.more_actions", "sessions.esc_shortcut", "sessions.pause", "sessions.resume"):
            assert f'"{key}":' in sessions[lang], (lang, key)
    assert '"thread.speaker.test_model": "Test model"' in thread["en"]
    assert '"thread.speaker.test_model": "Modelo de prueba"' in thread["es"]
    for lang in ("en", "es"):
        plain = next(line for line in thread[lang].splitlines() if '"thread.inbox.plain_disabled"' in line)
        assert "availability" not in plain and "disponibilidad" not in plain and "policy" not in plain


def test_policy_loading_and_error_texts_use_plain_words_in_both_languages():
    """The «checking» and «could not check» lines of the message box are shown in simple mode, so they name no policy."""
    for lang in ("en", "es"):
        lines = (I18N / lang / "thread.js").read_text(encoding="utf-8").splitlines()
        for key in ("thread.inbox.policy.loading", "thread.inbox.policy.error"):
            line = next(item for item in lines if f'"{key}"' in item).split(":", 1)[1].lower()   # the text, not the key
            assert "policy" not in line and "política" not in line and "disponibilidad" not in line, (lang, key)
            assert "availability" not in line, (lang, key)
