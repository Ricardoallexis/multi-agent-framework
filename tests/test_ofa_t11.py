# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""OFA-T11: «Create an office» goes from telling what you do to the installation card, with corrections and one approval.

The model of the conversation and the page run in Node with a small DOM; one test walks through the real local server with a double
of the model; one measures the page in Edge at 390 px. Nothing here calls a real model."""
from __future__ import annotations

import functools
import http.server
import json
import re
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest
import uvicorn

from edge_gate import EDGE, EDGE_CLOSE_JS, STYLES_IN_JS, EdgeServer, needs_edge
from multiagent.api import create_app
from multiagent.gui import STATIC_DIR
from multiagent.gui.token import ensure_token
from tests.test_gui9_launch import DOM_PRELUDE
from tests.test_ofa_t09 import GOOD, Scripted, world  # noqa: F401  (world is a fixture)
from tests.test_ofa_t10 import STAGED

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
JS = STATIC_DIR / "js"
EXT = STATIC_DIR / "extensions" / "offices"
PATHS = {"__VIEW__": EXT / "index.js", "__CREATE__": EXT / "create.js", "__CREATE_MODEL__": EXT / "create-model.js",
         "__EXT_I18N__": EXT / "i18n.js", "__I18N__": JS / "i18n.js", "__MODE__": JS / "gui-mode.js",
         "__PREACT__": STATIC_DIR / "vendor" / "htm-preact-standalone.module.js"}
DRAFT_URL, STAGE_URL = "/gui/api/offices/draft", "/gui/api/offices/draft/stage"
REASONS = ["disabled", "cloud_confirmation_required", "secret_review_required", "budget_cut", "budget_unknown_cost", "refused", "limit_reached",
           "invalid_output", "model_error"]


def run_node(body: str, **values):
    for key, path in PATHS.items():
        body = body.replace(key, json.dumps(path.as_uri()))
    for key, value in values.items():
        body = body.replace(f"__{key}__", json.dumps(value))
    done = subprocess.run([NODE, "--input-type=module", "-e", body], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


# --- the conversation ----------------------------------------------------------------------------------------------------

MODEL = r"""
  const ui = await import(__I18N__); await import(__EXT_I18N__); ui.setLanguage("en");
  const m = await import(__CREATE_MODEL__);
  const draft = __DRAFT__;
  const sent = [];
  const send = (path, body) => new Promise((resolve, reject) => sent.push({ path, body, resolve, reject }));
  const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
  const office = m.createOfficeDraft({ now: () => 5 });
  const good = (name = "First") => ({ reason: "", draft: { ...draft, name }, model: "small", tier: "local" });
  await office.loadOptions(async () => ({ options: [{ id: "ollama", kind: "local", selectable: true, enabled: true, available: true }] }));   // OFA-T13
"""


def conversation(body: str):
    return run_node(MODEL + body, DRAFT=GOOD)


@needs_node
def test_a_double_press_asks_once_and_an_old_answer_never_replaces_the_new_one():
    out = conversation(r"""
      office.setText("  I sell cakes  ");
      office.ask(send); office.ask(send); office.stage(send, "en");
      const once = sent.length, first = sent[0].body, waiting = office.state.phase;
      office.stopWaiting();
      const kept = office.state.text;
      office.ask(send);
      sent[1].resolve(good("Second")); await tick();
      sent[0].resolve(good("Late")); await tick();
      const name = office.state.answer.draft.name;
      office.stage(send, "es"); office.stage(send, "es"); office.ask(send);
      console.log(JSON.stringify({ once, first, waiting, kept, name, total: sent.length, stage: [sent[2].path, sent[2].body.language, sent[2].body.draft.name] }));
    """)
    assert out["once"] == 1 and out["first"] == {"text": "I sell cakes"} and out["waiting"] == "drafting"
    assert out["kept"] == "  I sell cakes  " and out["name"] == "Second"
    assert out["total"] == 3 and out["stage"] == [STAGE_URL, "es", "Second"]


@needs_node
def test_a_correction_goes_with_its_draft_and_the_words_it_was_made_from():
    out = conversation(r"""
      office.setText("I sell cakes"); office.ask(send); sent[0].resolve(good()); await tick();
      const before = m.mainAction(office.state);
      office.ask(send, { correct: true });              // nothing written: nothing is sent
      office.setText("something else, not sent yet");
      office.setCorrection("Add deliveries");
      const main = m.mainAction(office.state);
      office.ask(send, { correct: true });
      sent[1].reject({ status: 500, code: "http_500" }); await tick();
      const failed = { correction: office.state.correction, text: office.state.text, name: office.state.answer.draft.name, error: office.state.error };
      office.ask(send, { correct: true });
      sent[2].resolve(good("Corrected")); await tick();
      console.log(JSON.stringify({ before, main, body: sent[1].body, failed, total: sent.length, correction: office.state.correction,
        text: office.state.text, name: office.state.answer.draft.name }));
    """)
    assert out["before"] == "use" and out["main"] == "correct" and out["total"] == 3
    assert out["body"] == {"text": "I sell cakes", "previous": {**GOOD, "name": "First"}, "correction": "Add deliveries"}
    assert out["failed"] == {"correction": "Add deliveries", "text": "something else, not sent yet", "name": "First",
                             "error": {"key": "ext.offices.create.error.draft"}}
    assert out["name"] == "Corrected" and out["correction"] == "" and out["text"] == "something else, not sent yet"


@needs_node
def test_a_remote_model_is_named_and_asked_only_after_a_yes():
    out = conversation(r"""
      const cloud = (model) => ({ reason: "cloud_confirmation_required", draft: null, model, tier: "cloud", local_models: ["tiny"] });
      office.setText("I sell cakes"); office.ask(send); sent[0].resolve(cloud("far-1")); await tick();
      const main = m.mainAction(office.state), question = m.cloudView(office.state.pending), quiet = sent.length;
      office.cancelCloud();
      const cancelled = { pending: office.state.pending, text: office.state.text };
      office.confirmCloud(send);                         // no question open: nothing happens
      const still = sent.length;
      office.ask(send); sent[1].resolve(cloud("far-1")); await tick();
      office.confirmCloud(send); office.confirmCloud(send);
      const yes = sent[2].body;
      sent[2].resolve(cloud("far-2")); await tick();     // another model now: it asks again and the yes is not reused
      const again = m.cloudView(office.state.pending).model, forgotten = office.state.confirmedModel;
      office.confirmCloud(send); sent[3].resolve({ ...good(), model: "far-2", tier: "cloud" }); await tick();
      office.setCorrection("Shorter"); office.ask(send, { correct: true });
      const correction = sent[4].body.cloud_model;
      office.stopWaiting(); office.close(); office.open(); office.ask(send, { correct: true });
      console.log(JSON.stringify({ main, question, quiet, cancelled, still, yes, again, forgotten, correction, reopened: sent[5].body.confirm_cloud ?? null }));
    """)
    assert out["main"] == "cloud" and out["quiet"] == out["still"] == 1
    assert "far-1" in out["question"]["text"] and "far-1" in out["question"]["sendLabel"] and "tiny" in out["question"]["localText"]
    assert out["cancelled"] == {"pending": None, "text": "I sell cakes"}
    assert out["yes"] == {"text": "I sell cakes", "confirm_cloud": True, "cloud_model": "far-1"}
    assert out["again"] == "far-2" and out["forgotten"] == "" and out["correction"] == "far-2" and out["reopened"] is None


@needs_node
def test_the_decision_on_a_secret_goes_only_with_the_same_words():
    out = conversation(r"""
      const secret = { reason: "secret_review_required", draft: null, approval_id: "ap-7", model: "small", tier: "local" };
      office.setText("my key is x"); office.ask(send); sent[0].resolve(secret); await tick();
      office.ask(send); sent[1].resolve(secret); await tick();
      office.setText("other words"); office.ask(send); sent[2].resolve(good()); await tick();
      console.log(JSON.stringify(sent.map((item) => item.body.approval_id ?? null)));
    """)
    assert out == [None, "ap-7", None]


@needs_node
def test_every_reason_says_something_and_has_its_way_out_in_both_languages():
    out = conversation(r"""
      const read = (language) => { ui.setLanguage(language); return __REASONS__.filter((r) => r !== "cloud_confirmation_required")
        .map((reason) => m.noticeView({ reason, draft: null, limit: null })); };
      console.log(JSON.stringify({ en: read("en"), es: read("es"), unknown: m.noticeView({ reason: "new_code" }).kind, none: m.answerKind(null) }));
    """.replace("__REASONS__", json.dumps(REASONS)))
    ways = {row["kind"]: (row["link"] or {}).get("href") for row in out["en"]}
    assert ways == {"disabled": "#apps", "secret_review_required": "#approvals", "budget_cut": None,
                    "budget_unknown_cost": None, "refused": None,
                    "limit_reached": "#apps", "invalid_output": None, "model_error": "#apps"}
    for language in ("en", "es"):
        for row in out[language]:
            assert row["text"] and "ext.offices" not in row["text"] and "_" not in row["text"], row
    assert len({row["text"] for row in out["en"] + out["es"]}) == 16
    assert out["none"] == "model_error"


@needs_node
def test_the_length_is_counted_as_the_server_counts_it_and_nothing_is_cut():
    out = conversation(r"""
      office.setText("😀".repeat(2000) + "  "); office.ask(send); const exact = sent.length;
      office.stopWaiting(); office.setText("x".repeat(2001)); office.ask(send);
      console.log(JSON.stringify({ exact, total: sent.length, kept: office.state.text.length, note: m.tooLongText(office.state.text, m.TEXT_MAX) }));
    """)
    assert out["exact"] == out["total"] == 1 and out["kept"] == 2001 and "2001" in out["note"] and "2000" in out["note"]


@needs_node
def test_a_card_that_expired_while_away_goes_back_to_the_draft():
    out = conversation(r"""
      office.setText("I sell cakes"); office.ask(send); sent[0].resolve(good()); await tick();
      office.stage(send, "en"); sent[1].resolve({ stage_id: "s1" }); await tick();
      await office.reloadCard(async () => { throw { status: 0 }; });
      const offline = office.state.card.stage_id;
      const asked = [];
      await office.reloadCard(async (path) => { asked.push(path); throw { status: 409 }; });
      const gone = { card: office.state.card, name: office.state.answer.draft.name, error: m.errorText(office.state.error) };
      office.stage(send, "en"); sent[2].resolve({ stage_id: "s2" }); await tick();
      const name = office.finish();
      console.log(JSON.stringify({ offline, asked, gone, name, after: [office.state.text, office.state.answer, office.state.open, office.hasWork()] }));
    """)
    assert out["offline"] == "s1" and out["asked"] == ["/gui/api/offices/stage/s1"]
    assert out["gone"]["card"] is None and out["gone"]["name"] == "First" and out["gone"]["error"]
    assert out["name"] == "First" and out["after"] == ["", None, False, False]


# --- the page ------------------------------------------------------------------------------------------------------------

FOCUS = r"""
  let focused = null;
  const within = (node) => { for (let at = node; at; at = at.parentNode) if (at === root) return true; return false; };
  FakeNode.prototype.focus = function focus() { focused = this; };
  Object.defineProperty(document, "activeElement", { configurable: true, get: () => (focused && within(focused) ? focused : document.body) });
"""
READERS = r"""
  const find = (from, cls) => allElements(from).filter((n) => hasClass(n, cls));
  const TECHNICAL = ["offices-details", "offices-import-technical", "offices-ia-technical"];
  const seen = (node) => node.nodeType === 3 ? node.data : node.hidden || TECHNICAL.some((name) => hasClass(node, name)) ? ""
    : node.childNodes.map(seen).join(" ");
  const flat = (text) => text.replace(/\s+/g, " ").replace(/ ([:,.])/g, "$1").trim();
  const read = (node) => node ? flat(seen(node)) : null;
  const isPrimary = (n) => ["a", "button"].includes(n.localName) && hasClass(n, "btn") && !hasClass(n, "secondary");
  const primary = () => allElements(root).filter(isPrimary).map(read);
  const button = (text) => allElements(root).find((n) => n.localName === "button" && read(n) === text);
  const press = (text) => { const node = button(text); if (!node) throw new Error("no button: " + text + " | " + read(root)); node.focus();
    const form = node.type === "submit" || node.getAttribute("type") === "submit" ? (() => { let at = node; while (at.localName !== "form") at = at.parentNode; return at; })() : null;
    if (!node.disabled) form ? form.emit("submit") : node.emit("click"); };
  const box = (id) => allElements(root).find((n) => (n.id || n.getAttribute("id")) === id);
  const write = (id, value) => { const node = box(id); node.value = value; node.emit("input"); };
  const settle = () => new Promise((resolve) => setTimeout(resolve, 30));
"""
PAGE = DOM_PRELUDE + r"""
  document.addEventListener = () => {}; document.removeEventListener = () => {};
  const { setLanguage, t } = await import(__I18N__);
  const { setCurrentMode } = await import(__MODE__);
  const { render, html } = await import(__PREACT__);
  const { OfficesView } = await import(__VIEW__);
  const cfg = __CFG__;
  setLanguage(cfg.language); setCurrentMode(cfg.mode);
  const ok = (body) => ({ ok: true, status: 200, json: async () => body });
  const calls = [], waiting = [];
  globalThis.fetch = async (path, options = {}) => {
    const url = String(path).split("?")[0];
    if (options.method === "POST") {
      const call = { url, body: JSON.parse(options.body) };
      calls.push(call);
      if (url.endsWith("/challenge")) return ok({ code: "once", sha256: "f1" });
      if (url.endsWith("/decision") || url.endsWith("/discard") || url.endsWith("/install")) {
        if (cfg.fail?.[url.split("/").pop()]) return { ok: false, status: 409, json: async () => ({ detail: { code: "conflict", message: "raw text", details: { reason: cfg.fail[url.split("/").pop()] } } }) };
        if (url.endsWith("/install")) cfg.offices = [{ id: "demo_office", name: "First", state: "ok" }];
        return ok({});
      }
      return new Promise((resolve, reject) => waiting.push({ ...call, answer: (body) => resolve(ok(body)), drop: () => reject(new TypeError("down")),
        fail: (status) => resolve({ ok: false, status, json: async () => ({ detail: { code: "x_code", message: "raw server text" } }) }) }));
    }
    if (url === "/gui/api/offices") return ok({ offices: cfg.offices });
    if (url === "/gui/api/composer/options") return ok({ options: cfg.options || [{ id: "ollama", kind: "local", selectable: true, enabled: true, available: true }] });   // OFA-T13
    if (url.includes("/stage/")) { calls.push({ url, body: null }); return ok(cfg.card); }
    if (url.endsWith("/scene")) return ok({ office: { id: "o", name: "O", state: "ok" }, orchestrator: { state: "idle" }, areas: [{ id: "a", name: "Menu", state: "idle", members: [], degraded: [] }] });
    return ok({ ...cfg.offices[0], requirements: { areas: [] }, areas: [] });
  };
  const root = document.createElement("div");
""" + FOCUS + READERS + r"""
  const good = (name = "First") => ({ reason: "", draft: { ...cfg.draft, name }, model: "small", tier: "local" });
  const show = async () => { render(html`<${OfficesView} token="token" route=${null} />`, root); await waitUntil(() => find(root, "offices-empty").length + find(root, "offices-list").length > 0 || find(root, "offices-create").length > 0); await settle(); };
  await show();
  const text = (key, values) => t("ext.offices." + key, values);
  const start = async (words = "I sell cakes") => { press(text("create.button")); await settle(); write("offices-create-text", words); await settle(); };
  const drafted = async () => { await start(); press(text("create.send")); await settle(); waiting.at(-1).answer(good()); await settle(); };
"""
CARD = {**STAGED, "risk_ack_required": False, "level": "data"}


def page(body: str, language="en", mode="simple", offices=(), draft=GOOD, **config):
    return run_node(PAGE + body + "\n  render(null, root);", CFG={"language": language, "mode": mode, "offices": list(offices), "draft": draft, "card": CARD, **config})


OFFICE = {"id": "demo_office", "name": "Demo", "state": "ok"}


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
@pytest.mark.parametrize("language,create,bring,empty", [
    ("en", "Create an office", "Import an office", "Create one by saying what you do"),
    ("es", "Crear una oficina", "Importar una oficina", "Crea una contando a qué te dedicas")])
def test_without_offices_creating_is_the_main_button_and_importing_the_second(mode, language, create, bring, empty):
    out = page(r"""
      const first = { primary: primary(), empty: read(find(root, "offices-empty")[0]), buttons: allElements(root).filter((n) => n.localName === "button" && hasClass(n, "btn")).map(read),
        panels: find(root, "offices-create").length + find(root, "offices-importer").length };
      press(text("create.button")); await settle();
      const open = { primary: primary(), empty: find(root, "offices-empty").length, focus: document.activeElement === box("offices-create-text"), disabled: button(text("create.send")).disabled };
      press(text("import.button")); await settle();
      console.log(JSON.stringify({ first, open, importing: [find(root, "offices-create").length, find(root, "offices-importer").length] }));
    """, language, mode)
    assert out["first"]["primary"] == [create] and out["first"]["buttons"] == [create, bring] and out["first"]["panels"] == 0
    assert empty in out["first"]["empty"] and "to start" not in out["first"]["empty"] and "para empezar" not in out["first"]["empty"]
    assert len(out["open"]["primary"]) == 1 and out["open"]["primary"] != [create]
    assert out["open"]["focus"] is True and out["open"]["disabled"] is True and out["open"]["empty"] == 0
    assert out["importing"] == [0, 1]


@needs_node
def test_with_offices_the_page_keeps_one_main_button_in_every_moment():
    out = page(r"""
      const seenPrimary = [primary()];
      await start(); seenPrimary.push(primary());
      press(text("create.send")); await settle(); seenPrimary.push(primary());
      waiting[0].answer(good()); await settle(); seenPrimary.push(primary());
      write("offices-create-correction", "Add deliveries"); await settle(); seenPrimary.push(primary());
      press(text("create.correct")); await settle();
      waiting[1].answer({ reason: "cloud_confirmation_required", draft: null, model: "far-1", tier: "cloud", local_models: [] }); await settle(); seenPrimary.push(primary());
      press(text("cancel")); await settle(); write("offices-create-correction", ""); await settle();
      press(text("create.use")); await settle(); waiting[2].answer(cfg.card); await settle(); seenPrimary.push(primary());
      console.log(JSON.stringify(seenPrimary));
    """, offices=[OFFICE])
    assert out == [["Ask for a job"], ["Prepare draft"], ["Prepare draft"], ["Use this draft"], ["Correct the draft"], ["Send to far-1"], ["Install office"]]


@needs_node
@pytest.mark.parametrize("language", ["en", "es"])
def test_from_telling_to_installing_with_one_approval_and_no_code_in_view(language):
    out = page(r"""
      await start(); press(text("create.send")); press(text("create.send")); await settle();
      const wait = read(find(root, "offices-create-wait")[0]), sentOnce = calls.length;
      waiting[0].answer(good()); await settle();
      const draftText = read(find(root, "offices-create")[0]), headingFocused = document.activeElement.localName === "h4";
      const areas = find(root, "offices-create-area").map((n) => [read(find(n, "offices-create-private")[0]), hasClass(find(n, "offices-create-private")[0], "is-private")]);
      const beforeUse = calls.length;
      press(text("create.use")); await settle(); waiting[1].answer(cfg.card); await settle();
      const cardText = read(find(root, "offices-importer")[0]), cardFocused = read(document.activeElement);
      press(text("install.button")); await settle(); await settle();
      console.log(JSON.stringify({ wait, sentOnce, draftText, headingFocused, areas, beforeUse, cardText, cardFocused, urls: calls.map((c) => c.url), stage: calls[1].body,
        done: find(root, "offices-create").length + find(root, "offices-importer").length, notice: allElements(root).filter((n) => n.getAttribute("role") === "status").map(read), focus: read(document.activeElement) }));
    """, language)
    assert out["sentOnce"] == out["beforeUse"] == 1 and out["wait"]
    assert out["headingFocused"] is True
    private = {"en": "Handles private data", "es": "Maneja datos privados"}[language]
    assert [row[1] for row in out["areas"]] == [False, True] and out["areas"][1][0] == private != out["areas"][0][0]
    for words in ("First", "Revisar los avisos", "¿Qué aviso?", "Texto para revisar", "No inventar precios: {precio}."):
        assert words in out["draftText"], words
    assert out["stage"] == {"draft": {**GOOD, "name": "First"}, "language": language}
    assert out["urls"] == [DRAFT_URL, STAGE_URL, "/gui/api/approvals/ap1/challenge", "/gui/api/approvals/ap1/decision", "/gui/api/offices/stage/s1/install"]
    title = {"en": "Review and install your office", "es": "Revisa e instala tu oficina"}[language]
    assert out["cardFocused"] == title and title in out["cardText"]
    assert {"en": "An AI wrote the instructions", "es": "Una IA escribió las instrucciones"}[language] in out["cardText"]
    for shown in (out["draftText"], out["cardText"]):
        assert not re.search(r"ext\.offices|codex_cli|menu_writer|cafe__menu|\bs1\b|\bap1\b", shown), shown
    installed = {"en": "First is installed.", "es": "First ya está instalada."}[language]
    assert out["done"] == 0 and installed in out["notice"] and out["focus"] == installed


@needs_node
@pytest.mark.parametrize("language", ["en", "es"])
def test_each_failure_keeps_the_words_says_why_and_takes_the_focus(language):
    out = page(r"""
      await start();
      const rows = [];
      for (const reason of __REASONS__) {
        press(text("create.send")); await settle();
        waiting.at(-1).answer({ reason, draft: null, model: "far-1", tier: "cloud", local_models: [], limit: null, approval_id: "ap-7" }); await settle();
        const note = find(root, "offices-create-notice")[0];
        rows.push({ reason, text: read(note), focus: document.activeElement === note, kept: box("offices-create-text").value, main: primary(),
          links: allElements(note).filter((n) => n.localName === "a").map((n) => n.getAttribute("href")) });
        if (reason === "cloud_confirmation_required") { press(text("cancel")); await settle(); rows.at(-1).back = document.activeElement === box("offices-create-text"); }
      }
      for (const how of ["fail", "drop"]) {
        press(text("create.send")); await settle(); waiting.at(-1)[how](500); await settle();
        const note = find(root, "offices-create-error")[0];
        rows.push({ reason: how, text: read(note), focus: document.activeElement === note, kept: box("offices-create-text").value, main: primary(), links: [] });
      }
      press(text("create.send")); await settle(); waiting.at(-1).answer(good()); await settle();
      if (read(document.activeElement) !== "First") throw new Error("the draft after a failure did not take the focus: " + read(document.activeElement));
      console.log(JSON.stringify(rows));
    """.replace("__REASONS__", json.dumps(REASONS)), language)
    links = {row["reason"]: row["links"] for row in out}
    assert links["disabled"] == links["limit_reached"] == links["model_error"] == ["#apps"] and links["secret_review_required"] == ["#approvals"]
    for row in out:
        assert row["focus"] is True and row["kept"] == "I sell cakes" and len(row["main"]) == 1, row
        assert not re.search(r"_|raw|x_code|ap-7|ext\.", row["text"].replace("far-1", "")), row
    assert next(row for row in out if row["reason"] == "cloud_confirmation_required")["back"] is True


@needs_node
def test_the_focus_is_not_taken_from_someone_who_is_already_elsewhere():
    out = page(r"""
      await start(); press(text("create.send")); await settle();
      const help = allElements(root).find((n) => hasClass(n, "help-toggle")); help.focus();
      waiting[0].answer(good()); await settle();
      const first = document.activeElement === help;
      write("offices-create-correction", "Add deliveries"); await settle(); press(text("create.correct")); await settle();
      press(text("create.stop")); await settle();
      const stopped = [document.activeElement === box("offices-create-correction"), box("offices-create-correction").value, find(root, "offices-create-wait").length];
      waiting[1].answer(good("Late")); await settle();
      console.log(JSON.stringify({ first, stopped, late: read(find(root, "offices-create")[0]).includes("Late") }));
    """)
    assert out == {"first": True, "stopped": [True, "Add deliveries", 0], "late": False}


@needs_node
def test_nothing_is_lost_on_a_visit_to_another_tab():
    out = page(r"""
      await drafted();
      write("offices-create-correction", "Add deliveries"); await settle(); press(text("create.correct")); await settle();
      render(null, root); await settle();
      waiting[1].answer(good("Corrected")); await settle();
      await show();
      const back = { name: read(allElements(root).find((n) => n.localName === "h4")), focus: document.activeElement === document.body };
      write("offices-create-correction", "One more"); await settle();
      press(text("privacy.close")); await settle();
      const closed = { panels: find(root, "offices-create").length, note: read(find(root, "offices-create-saved")[0]), focus: read(document.activeElement) };
      press(text("create.button")); await settle();
      const again = { name: read(document.activeElement), correction: box("offices-create-correction").value, told: box("offices-create-text").value };
      write("offices-create-correction", ""); await settle();
      press(text("create.use")); await settle(); waiting[2].answer(cfg.card); await settle();
      render(null, root); await settle(); await show(); await waitUntil(() => find(root, "offices-importer").length === 1);
      const read_again = calls.at(-1).url;
      press(text("create.back")); await settle();
      console.log(JSON.stringify({ back, closed, again, read_again, discard: calls.at(-1).url, heading: read(document.activeElement) }));
    """)
    assert out["back"] == {"name": "Corrected", "focus": True}
    assert out["closed"]["panels"] == 0 and out["closed"]["note"] and out["closed"]["focus"] == "Create an office"
    assert out["again"] == {"name": "Corrected", "correction": "One more", "told": "I sell cakes"}
    assert out["read_again"] == "/gui/api/offices/stage/s1" and out["discard"] == "/gui/api/offices/stage/s1/discard"
    assert out["heading"] == "Corrected"


@needs_node
@pytest.mark.parametrize("reason", ["office_stage_expired", "office_changed_since_card"])
def test_a_card_that_no_longer_works_goes_back_to_the_draft_with_the_reason(reason):
    out = page(r"""
      await drafted(); press(text("create.use")); await settle(); waiting[1].answer(cfg.card); await settle();
      press(text("install.button")); await settle(); await settle();
      const error = find(root, "offices-create-error")[0];
      console.log(JSON.stringify({ importer: find(root, "offices-importer").length, name: read(allElements(root).find((n) => n.localName === "h4")), error: read(error), focus: document.activeElement === error, main: primary() }));
    """, fail={"install": reason})
    assert out["importer"] == 0 and out["name"] == "First" and out["focus"] is True and out["main"] == ["Use this draft"]
    assert "Use this draft" in out["error"] and reason not in out["error"]


@needs_node
def test_what_a_model_writes_is_text_and_a_long_paste_is_said_not_cut():
    out = page(r"""
      await start("x".repeat(2001));
      const long = { note: read(find(root, "offices-create-form")[0]), disabled: button(text("create.send")).disabled, limit: box("offices-create-text").getAttribute("maxlength") };
      write("offices-create-text", "fine"); await settle(); press(text("create.send")); await settle(); waiting[0].answer(good()); await settle();
      const bad = allElements(root).filter((n) => ["img", "script"].includes(n.localName)).length;
      console.log(JSON.stringify({ long, bad, text: read(find(root, "offices-create-areas")[0]) }));
    """, draft={**GOOD, "areas": [{**GOOD["areas"][0], "purpose": "<img src=x onerror=alert(1)>"}]})
    assert "2001" in out["long"]["note"] and out["long"]["disabled"] is True and out["long"]["limit"] is None
    assert out["bad"] == 0 and "<img src=x onerror=alert(1)>" in out["text"]


# --- the real local server, with a double of the model -------------------------------------------------------------------

WALK = PAGE.replace("globalThis.fetch = async", "const unused = async").replace("const calls = [], waiting = [];", r"""
  const calls = [], realFetch = globalThis.fetch, waiting = [];
  let cookie = "";
  const server = async (path, options = {}) => {
    const answer = await realFetch(cfg.base + path, { ...options, headers: { ...(options.headers || {}), ...(cookie ? { Cookie: cookie } : {}) } });
    const set = answer.headers.getSetCookie?.() || []; if (set.length) cookie = set.map((item) => item.split(";")[0]).join("; ");
    if (options.method === "POST") calls.push([String(path), answer.status]);
    return answer;
  };
  globalThis.fetch = server;
""").replace('token="token"', "token=${cfg.token}")


@needs_node
def test_the_walk_through_the_real_server_installs_the_office_with_one_approval(world):  # noqa: F811
    adapter = Scripted()
    made = world(adapter=adapter)
    made.connections.fresh_snapshot = lambda *args, **kwargs: {"connections": [        # OFA-T13: the choice reads this list
        {"id": "ollama", "kind": "model", "enabled": True, "available": True}]}
    app = create_app(services=made)
    app.state.approval_sessions.bootstrap_code = "synthetic-start-code"
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", timeout_graceful_shutdown=3))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started
    try:
        out = run_node(WALK + r"""
          await server("/gui/api/approvals/session", { method: "POST", headers: { Authorization: "Bearer " + cfg.token, "Content-Type": "application/json" }, body: JSON.stringify({ code: "synthetic-start-code" }) });
          calls.length = 0;
          const until = async (check, label) => { for (const end = performance.now() + 30000; performance.now() < end; await settle()) if (check()) return; throw new Error(label + " | " + read(root) + JSON.stringify(calls)); };
          await start("Tengo una cafetería y quiero preparar el menú de la semana");
          await until(() => button(text("create.send")) && !button(text("create.send")).disabled, "the models are read");   // off until the server answers
          press(text("create.send")); await until(() => find(root, "offices-create-areas").length === 1, "draft");
          write("offices-create-correction", "Que también revise los avisos"); await settle();
          press(text("create.correct")); await until(() => calls.length === 2 && !find(root, "offices-create-wait").length, "correction");
          await settle(); const before = calls.length;
          press(text("create.use")); await until(() => find(root, "offices-import-card").length === 1, "card");
          const card = read(find(root, "offices-importer")[0]);
          press(text("install.button")); await until(() => find(root, "offices-list").length === 1, "installed");
          console.log(JSON.stringify({ before, card, calls: calls.map(([path, status]) => [path.replace(/\/(approvals|stage)\/[^/]+\//, "/$1/*/"), status]), page: read(root) }));
          render(null, root);
        """, CFG={"language": "es", "mode": "simple", "offices": [], "draft": GOOD, "card": CARD, "base": f"http://127.0.0.1:{port}",
                  "token": ensure_token(made.settings.gui_token_file)})
    finally:
        server.should_exit = True
        thread.join(20)
    assert out["calls"] == [[DRAFT_URL, 200], [DRAFT_URL, 200], [STAGE_URL, 200], ["/gui/api/approvals/*/challenge", 200],
                            ["/gui/api/approvals/*/decision", 200], ["/gui/api/offices/stage/*/install", 200]]
    assert out["before"] == 2 and len(adapter.prompts) == 2 and "Que también revise los avisos" in adapter.prompts[1]
    assert "Revisa e instala tu oficina" in out["card"] and "Una IA escribió" in out["card"]
    assert GOOD["name"] + " ya está instalada." in out["page"]


# --- texts ---------------------------------------------------------------------------------------------------------------

def test_the_texts_exist_in_both_languages_and_use_the_words_of_the_glossary():
    text = (EXT / "i18n.js").read_text(encoding="utf-8")
    en, es = re.split(r"\nconst es = ", text, maxsplit=1)
    lines = lambda block: dict(re.findall(r'^  "(ext\.offices\.create\.[a-z0-9_.]+)": (".*"),$', block, re.M))  # noqa: E731
    english, spanish = lines(en), lines(es)
    assert english and sorted(english) == sorted(spanish)
    holes = lambda value: sorted(re.findall(r"\{\w+\}", value))  # noqa: E731
    for key in english:
        assert holes(english[key]) == holes(spanish[key]) and english[key] != spanish[key], key
        assert not re.search(r"executor|ejecutor|bundle|prompt|workflow|YAML|JSON", english[key] + spanish[key], re.I), key
    shared = [STATIC_DIR / "js" / name for name in ("who-prepares.js", "who-prepares-model.js")]           # PRY-T17: the chooser moved there
    code = "".join(path.read_text(encoding="utf-8") for path in [*(EXT / name for name in ("create.js", "create-model.js", "import.js", "index.js")), *shared])
    used = set(re.findall(r'"(ext\.offices\.[a-z0-9_.]*[a-z0-9])"', code))
    twins = {"ext.offices.create.coordinator_simple"}                   # UX-T42: `modeKey` chooses it from the key without «_simple»
    assert {key for key in used if key.startswith("ext.offices.create.")} | twins == set(english)
    assert not [key for key in used if f'"{key}":' not in en]


# --- geometry ------------------------------------------------------------------------------------------------------------

EDGE_PAGE = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>ofat11</title>
<link rel="icon" href="data:,"><link rel="stylesheet" href="/app.css"><link rel="stylesheet" href="/extensions/offices/style.css"><div id="root"></div>
<script type="module">
  import { setCurrentMode } from "/js/gui-mode.js";
  import { setLanguage } from "/js/i18n.js";
  import { OfficesView } from "/extensions/offices/index.js";
  import { officeDraft } from "/extensions/offices/create.js";
  import { render, html } from "/vendor/htm-preact-standalone.module.js";
  const cfg = __CFG__, root = document.getElementById("root");
  const answer = (payload) => ({ ok: true, status: 200, json: async () => payload });
  window.waiting = [];
  window.fetch = async (path, options = {}) => options.method === "POST" ? new Promise((resolve) => window.waiting.push((body) => resolve(answer(body))))
    : answer(String(path).includes("/composer/options") ? { options: cfg.options || [{ id: "ollama", kind: "local", selectable: true, enabled: true, available: true }] } : { offices: [] });
  window.cfg = cfg;
  window.show = (mode, language) => { render(null, root); officeDraft.finish(); window.waiting = []; setCurrentMode(mode); setLanguage(language);
    render(html`<${OfficesView} token="fake" route=${null} />`, root); };
</script>"""

EDGE_RUN = EDGE_CLOSE_JS + r"""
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
  let next = 0; const pending = new Map(), problems = [];
  ws.onmessage = ({ data }) => { const m = JSON.parse(data);
    if (pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
    else if (m.method === "Runtime.exceptionThrown") problems.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text); };
  const send = (method, params = {}) => new Promise((resolve) => { const id = ++next; pending.set(id, resolve); ws.send(JSON.stringify({ id, method, params })); })
    .then((m) => { if (m.error) throw new Error(method + ": " + m.error.message); return m.result; });
  const evaluate = async (expression) => { const done = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    if (done.exceptionDetails) throw new Error(done.exceptionDetails.exception?.description || expression); return done.result.value; };
  const until = async (expression, label) => { const deadline = Date.now() + 20000;
    while (Date.now() < deadline) { if (await evaluate(expression)) return; await new Promise((resolve) => setTimeout(resolve, 50)); }
    throw new Error("timeout: " + label + " | " + problems.join("; ") + " | " + await evaluate("document.activeElement?.outerHTML.slice(0, 200) + ' | ' + document.body.innerText.slice(0, 600)")); };
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
  await send("Page.navigate", { url });
  await until("Boolean(window.show) && document.readyState === 'complete' && __STYLES__", "the page and its style sheets");
  const measure = `(() => { document.querySelectorAll(".offices-create details").forEach((el) => { el.open = true; });
    const seen = (el) => el.getClientRects().length > 0;
    const controls = [...document.querySelectorAll(".offices-view .btn, .offices-view summary, .offices-view textarea, .offices-create a")].filter(seen);
    const small = controls.map((el) => ({ what: el.className || el.localName, text: el.textContent.trim().slice(0, 40), h: el.getBoundingClientRect().height, w: el.getBoundingClientRect().width })).filter((r) => r.h < 43.9 || r.w < 43.9);
    const wide = [...document.querySelectorAll(".offices-view *")].filter(seen).filter((el) => el.getBoundingClientRect().right > innerWidth + 0.5).map((el) => el.className || el.localName).slice(0, 5);
    return { overflow: document.documentElement.scrollWidth - innerWidth, small, wide, controls: controls.length }; })()`;
  const type = (id, value) => evaluate(`(() => { const el = document.getElementById(${JSON.stringify(id)}); el.value = ${JSON.stringify(value)}; el.dispatchEvent(new Event("input", { bubbles: true })); })()`);
  const press = async (selector) => { await until(`Boolean(document.querySelector(${JSON.stringify(selector)})) && !document.querySelector(${JSON.stringify(selector)}).disabled`, selector);
    await evaluate(`(() => { const el = document.querySelector(${JSON.stringify(selector)}); el.focus(); el.click(); })()`); };
  const reply = async (expression) => { await until("window.waiting.length > 0", "a request"); await evaluate(`window.waiting.shift()(${expression})`); };
  const main = ".offices-create .btn:not(.secondary)", cases = [];
  for (const mode of ["simple", "advanced"]) for (const language of ["en", "es"]) {
    const shots = {};
    await evaluate(`window.show(${JSON.stringify(mode)}, ${JSON.stringify(language)})`);
    await until(`Boolean(document.querySelector(".offices-empty"))`, "the empty page"); shots.empty = await evaluate(measure);
    await press(".offices-create-entry .btn"); await until(`document.activeElement?.id === "offices-create-text"`, "the box"); shots.form = await evaluate(measure);
    await type("offices-create-text", "x".repeat(2100)); await until(`Boolean(document.getElementById("offices-create-long"))`, "too long"); shots.long = await evaluate(measure);
    await type("offices-create-text", "I sell cakes"); await press(main); await until(`Boolean(document.querySelector(".offices-create-wait"))`, "the wait"); shots.wait = await evaluate(measure);
    await reply("window.cfg.cloud"); await until(`Boolean(document.querySelector(".offices-create-notice"))`, "the question"); shots.cloud = await evaluate(measure);
    await press(main); await reply("window.cfg.secret"); await until(`document.activeElement?.matches(".offices-create-notice[role=alert]")`, "the focus on the reason"); shots.notice = await evaluate(measure);
    await press(main); await reply("window.cfg.good"); await until(`document.activeElement?.localName === "h4"`, "the focus on the draft"); shots.draft = await evaluate(measure);
    await press(main); await reply("window.cfg.card"); await until(`document.activeElement?.matches(".offices-import-title")`, "the focus on the card"); shots.card = await evaluate(measure);
    cases.push({ mode, language, shots });
  }
  console.log(JSON.stringify({ problems, cases }));
} finally { ws?.close(); await closeEdge(browser, port); }
""".replace("__STYLES__", STYLES_IN_JS.replace('"', '\\"'))


@needs_node
@needs_edge
def test_in_edge_every_moment_fits_at_390_px_with_44_px_controls(tmp_path):
    long_word = "Preparación" * 12
    areas = [{**area, "name": long_word, "purpose": long_word, "rules": [long_word]} for area in GOOD["areas"]]
    config = {"good": {"reason": "", "model": "small-" + "m" * 60, "tier": "cloud", "draft": {**GOOD, "name": long_word, "areas": areas}},
              "cloud": {"reason": "cloud_confirmation_required", "draft": None, "model": "far-" + "m" * 60, "tier": "cloud", "local_models": ["tiny"]},
              "secret": {"reason": "secret_review_required", "draft": None, "approval_id": "a", "model": "x", "tier": "cloud"}, "card": CARD}

    class Handler(http.server.SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def guess_type(self, path):
            return {".js": "text/javascript", ".css": "text/css"}.get(Path(str(path)).suffix.lower()) or super().guess_type(path)

        def do_GET(self):
            if self.path != "/ofat11.html":
                return super().do_GET()
            body = EDGE_PAGE.replace("__CFG__", json.dumps(config)).encode("utf-8")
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
        done = subprocess.run([NODE, "--input-type=module", "-e", EDGE_RUN, f"http://127.0.0.1:{server.server_address[1]}/ofat11.html",
                               str(EDGE), str(tmp_path / "edge-profile")], capture_output=True, text=True, encoding="utf-8", timeout=150)
    finally:
        server.shutdown()
        server.server_close()
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    assert out["problems"] == [] and len(out["cases"]) == 4
    for case in out["cases"]:
        for moment, shot in case["shots"].items():
            assert shot["overflow"] <= 0 and shot["wide"] == [] and shot["small"] == [] and shot["controls"] > 1, (case["mode"], case["language"], moment, shot)
