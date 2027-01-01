# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""OFA-T13: in «Create an office» the person chooses which app or model prepares the draft, and sees which one did.

The rules and the page run in Node; one test walks through the real local server, with its real one-use click and a double of the
app; one measures the panel in Edge. Nothing here starts a real app or calls a real model."""
from __future__ import annotations

import functools
import http.server
import json
import os
import re
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest
import uvicorn

from edge_gate import EDGE, STYLES_IN_JS, EdgeServer, needs_edge
from multiagent.api import create_app
from multiagent.gui import STATIC_DIR
from multiagent.gui.token import ensure_token
from tests.test_ofa_t09 import GOOD, Scripted, world  # noqa: F401  (world is a fixture)
from tests.test_ofa_t11 import CARD, DRAFT_URL, EDGE_PAGE, EDGE_RUN, MODEL, NODE, PAGE, STAGE_URL, WALK, needs_node, run_node

OPTIONS_URL = "/gui/api/composer/options"


def option(identifier, ready=True, **more):
    kind = "app" if identifier.endswith("_cli") else "local" if identifier == "ollama" else "cloud"
    return {"id": identifier, "kind": kind, "selectable": ready, "enabled": ready, "available": ready,
            "status": "available" if ready else "blocked", "models": [], "efforts": [], **more}


OLLAMA_OFF = option("ollama", False, enabled=True, reason="unreachable")
CLAUDE = option("claude_cli", models=["opus", "sonnet"])
CLAUDE_LEVELS = {**CLAUDE, "efforts": ["high", "low", "max", "medium", "xhigh"]}
CODEX = option("codex_cli", models=["gpt-a"])
COPILOT = option("copilot_cli", models=["gpt-b", "gpt-c"])
AGY_OFF = option("antigravity_cli", False, reason="disabled", missing_step="enable")
APP_REASONS = ["limit_reached", "app_unavailable", "waiting_turn", "timeout", "invalid_output", "secret_in_text", "app_needs_git",
               "app_folder_configured", "draft_too_long"]


# --- the rules -----------------------------------------------------------------------------------------------------------

# The office of the prelude of OFA-T11 starts with a local model that is ready; here each test brings its own list.
RULES = MODEL + r"""
  const fresh = async (options) => { const made = m.createOfficeDraft({ now: () => 5 }); await made.loadOptions(async () => ({ options })); return made; };
  const pick = __PICK__;
"""


def rules(body, **values):
    return run_node(RULES + "{" + body + "}", DRAFT=GOOD, PICK={"ollama": option("ollama"), "ollamaOff": OLLAMA_OFF, "claude": CLAUDE, "codex": CODEX,
                                                   "copilot": COPILOT, "agyOff": AGY_OFF, "gemini": option("gemini")}, **values)


@needs_node
def test_the_first_choice_is_the_local_model_or_the_only_ready_app_and_never_a_guess():
    out = rules(r"""
      const first = async (...options) => (await fresh(options)).state.choice;
      const rows = { local: await first(pick.ollama, pick.claude), only: await first(pick.ollamaOff, pick.claude, pick.agyOff),
        several: await first(pick.ollamaOff, pick.claude, pick.codex), none: await first(pick.ollamaOff, pick.agyOff) };
      const visit = await fresh([pick.ollamaOff, pick.claude, pick.codex]);
      visit.choose("codex_cli"); visit.close(); visit.open(); visit.finish();
      await visit.loadOptions(async () => ({ options: [pick.ollama, pick.claude, pick.codex] }));
      const kept = visit.state.choice;
      visit.setText("I sell cakes");
      await visit.loadOptions(async () => ({ options: [pick.ollama, pick.claude] }));    // Codex is gone: nobody takes its place
      const gone = [visit.state.choice, visit.ready()];
      await visit.loadOptions(async () => { throw new Error("down"); });                 // an unread list keeps the one from before
      const down = [visit.state.options.length, m.whoView(visit.state).failed];
      visit.choose("agy_unknown"); visit.choose("codex_cli");                            // what cannot be used cannot be chosen
      // UX-T37: the app left marked in «Apps and models» goes before the model, and stays when it cannot be used: nobody takes its place.
      const marked = async (app, ...options) => { const made = m.createOfficeDraft({ now: () => 5 }); made.setText("I sell cakes");
        await made.loadOptions(async (path) => (path === m.DRAFT_MODEL_PATH ? { app } : { options })); return [made.state.choice, made.ready()]; };
      const app = { on: await marked("claude_cli", pick.ollama, pick.claude, pick.codex), off: await marked("antigravity_cli", pick.ollama, pick.claude, pick.agyOff),
        none: await marked(null, pick.ollama, pick.claude) };
      console.log(JSON.stringify({ rows, kept, gone, down, app, last: visit.state.choice, sent: sent.length }));
    """)
    assert out["rows"] == {"local": "model", "only": "claude_cli", "several": "", "none": ""}
    assert out["kept"] == "codex_cli" and out["gone"] == ["codex_cli", False] and out["down"] == [2, True]
    assert out["last"] == "codex_cli" and out["sent"] == 0
    assert out["app"] == {"on": ["claude_cli", True], "off": ["antigravity_cli", False], "none": ["model", True]}


@needs_node
def test_nothing_goes_without_a_choice_and_choosing_sends_nothing():
    out = rules(r"""
      const office = await fresh([pick.ollamaOff, pick.claude, pick.copilot]);
      office.setText("I sell cakes"); office.ask(send);
      const quiet = [sent.length, office.ready()];
      office.choose("copilot_cli"); office.ask(send);                                   // Copilot needs one of its models
      const needs = [sent.length, office.ready(), m.whoView(office.state).hint];
      office.chooseModel("made-up"); const invented = office.ready();
      office.chooseModel("gpt-c"); office.choose("claude_cli"); office.choose("copilot_cli");
      const chosen = [sent.length, office.ready()];
      office.ask(send); office.ask(send); office.choose("claude_cli");                  // one run; the choice waits with the answer
      const running = [sent.length, sent[0].body, office.state.choice];
      office.stopWaiting(); office.choose("claude_cli"); office.ask(send);
      sent[1].resolve({ ...good("New"), tier: "app", executor_id: "claude_cli" }); await tick();
      sent[0].resolve({ ...good("Late"), tier: "app", executor_id: "copilot_cli" }); await tick();
      const answer = [office.state.answer.draft.name, m.draftView(office.state.answer).madeText];
      office.setCorrection("Shorter"); office.ask(send, { correct: true }); office.ask(send, { correct: true });
      sent[2].resolve({ ...good("Shorter"), tier: "app", executor_id: "claude_cli" }); await tick();
      console.log(JSON.stringify({ quiet, needs, invented, chosen, running, bodies: sent.slice(1).map((item) => item.body), answer }));
    """)
    assert out["quiet"] == [0, False] and out["needs"][:2] == [0, False] and "Copilot" in out["needs"][2]
    assert out["invented"] is False and out["chosen"] == [0, True]
    assert out["running"] == [1, {"text": "I sell cakes", "executor_id": "copilot_cli", "model": "gpt-c"}, "copilot_cli"]
    assert out["answer"] == ["New", "Claude prepared it."]
    assert out["bodies"] == [{"text": "I sell cakes", "executor_id": "claude_cli"},
                             {"text": "I sell cakes", "previous": {**GOOD, "name": "New"}, "correction": "Shorter", "executor_id": "claude_cli"}]


@needs_node
def test_the_model_row_names_the_model_in_use_and_where_it_runs():
    out = rules(r"""
      const both = { models: [{ id: "local_default", name: "small", provider: "ollama", tier: "local", available: true },
        { id: "cloud_fast", name: "gemini-x", provider: "gemini", tier: "cloud", available: true }] };
      const read = async (model, options, change = {}) => {
        const made = m.createOfficeDraft({ now: () => 5 });
        const answer = { ...both, model, models: both.models.map((row) => ({ ...row, ...(change[row.id] || {}) })) };
        await made.loadOptions(async (path) => (path === m.DRAFT_MODEL_PATH ? answer : { options }));
        return [m.whoView(made.state).rows[0].usable, m.whoView(made.state).rows[0].note, made.state.choice];
      };
      const geminiOff = { ...pick.gemini, selectable: false, enabled: false, available: false, status: "blocked", reason: "disabled" };
      const unread = m.createOfficeDraft({ now: () => 5 });
      await unread.loadOptions(async (path) => { if (path === m.DRAFT_MODEL_PATH) throw new Error("down"); return { options: [pick.ollama] }; });
      console.log(JSON.stringify({
        here: await read("local_default", [pick.ollama, pick.gemini]),
        hereOff: await read("local_default", [pick.ollamaOff, pick.gemini, pick.claude]),
        cloud: await read("cloud_fast", [pick.ollama, pick.gemini]),
        cloudOnly: await read("cloud_fast", [pick.ollamaOff, pick.gemini, pick.claude, pick.codex]),
        cloudOff: await read("cloud_fast", [pick.ollama, geminiOff, pick.claude]),
        noKey: await read("cloud_fast", [pick.ollama, pick.claude], { cloud_fast: { available: false } }),
        unread: [unread.state.optionsFailed, m.whoView(unread.state).rows[0].note, unread.state.choice],
      }));
    """)
    cloud = [True, "gemini-x, in the cloud. You are asked before it receives anything.", "model"]
    assert out["here"] == [True, "small, on this computer.", "model"]
    assert out["hereOff"][0] is False and out["hereOff"][1].startswith("Ollama: ") and out["hereOff"][2] == "claude_cli"
    assert out["cloud"] == cloud and out["cloudOnly"] == cloud            # Ollama says nothing about a remote model
    for off in (out["cloudOff"], out["noKey"]):
        assert off[0] is False and off[1].startswith("gemini-x: ") and off[2] == "claude_cli"
    assert out["unread"] == [False, "Ollama is ready on this computer.", "model"]


@needs_node
def test_a_yes_to_a_remote_model_and_a_secret_decision_never_travel_to_an_app():
    out = rules(r"""
      const office = await fresh([pick.ollama, pick.claude]);
      office.setText("I sell cakes"); office.ask(send);
      sent[0].resolve({ reason: "cloud_confirmation_required", draft: null, model: "far-1", tier: "cloud", local_models: [] }); await tick();
      office.confirmCloud(send);
      sent[1].resolve({ reason: "secret_review_required", draft: null, approval_id: "ap-7", model: "far-1", tier: "cloud" }); await tick();
      office.choose("claude_cli"); office.ask(send); const app = sent[2].body; office.stopWaiting();
      office.choose("model"); office.ask(send); const model = sent[3].body;
      sent[3].resolve({ reason: "cloud_confirmation_required", draft: null, model: "far-1", tier: "cloud", local_models: [] }); await tick();
      const asks = Boolean(office.state.pending); office.choose("claude_cli");
      console.log(JSON.stringify({ app, model, asks, dropped: office.state.pending }));
    """)
    assert out["app"] == {"text": "I sell cakes", "executor_id": "claude_cli"}
    assert out["model"]["cloud_model"] == "far-1" and "executor_id" not in out["model"] and "approval_id" not in out["model"]
    assert out["asks"] is True and out["dropped"] is None


@needs_node
def test_every_reason_of_an_app_has_its_own_words_and_way_out_in_both_languages():
    out = rules(r"""
      const limit = { code: "limit_reached", target: "claude_cli", resets_at: "2026-12-30T18:00:00Z", suggestions: [] };
      const read = (language) => { ui.setLanguage(language); return [...__REASONS__, "a_new_code"].map((reason) => m.noticeView({ reason, draft: null,
        tier: "app", executor_id: "claude_cli", ...(reason === "limit_reached" ? { limit } : {}) })); };
      const en = read("en"), es = read("es");
      const unknownTime = m.noticeView({ reason: "limit_reached", draft: null, executor_id: "claude_cli", limit: { resets_at: null } }).text;
      ui.setLanguage("en"); const model = m.noticeView({ reason: "invalid_output", draft: null, tier: "local" }).text;
      console.log(JSON.stringify({ en, es, unknownTime, model }));
    """, REASONS=APP_REASONS)
    assert {row["kind"]: (row["link"] or {}).get("href") for row in out["en"]} == {
        "limit_reached": "#apps", "app_unavailable": "#apps", "a_new_code": "#apps", "waiting_turn": None, "timeout": None,
        "invalid_output": None, "secret_in_text": None, "app_needs_git": None, "app_folder_configured": None, "draft_too_long": None}
    for language, way_out in (("en", r"choose|take it out|try again"), ("es", r"elige|quítala|prueba")):
        known = out[language][:-1]
        assert len({row["text"] for row in known}) == len(APP_REASONS)
        for row in out[language]:
            assert not re.search(r"_|ext\.|\{", row["text"]) and re.search(way_out, row["text"], re.I), row
            assert "Claude" in row["text"] or row["kind"] == "draft_too_long", row
    assert re.search(r"30.*:00", out["en"][0]["text"]) and re.search(r"30.*:00", out["es"][0]["text"])    # the day, not only the time
    assert "null" not in out["unknownTime"] and "Claude" not in out["model"]


@needs_node
def test_a_failed_click_or_a_lost_connection_says_what_happened_with_the_app():
    out = rules(r"""
      const office = await fresh([pick.ollamaOff, pick.claude]);
      office.setText("I sell cakes");
      const texts = [];
      for (const failure of [{ status: 409, code: "invalid_state", details: { reason: "user_click_required", cause: "approval_not_valid" } },
        { status: 403, code: "approval_session_unavailable", details: { reason: "user_click_required", cause: "click_failed" } },
        { status: 0, code: "network_error", message: "down", details: {} }, { status: 500, code: "http_500" }]) {
        office.ask(send); sent.at(-1).reject(failure); await tick();
        texts.push(m.errorText(office.state.error));
      }
      console.log(JSON.stringify({ texts, kept: office.state.text, choice: office.state.choice, ready: office.ready() }));
    """)
    click, session, network, other = out["texts"]
    assert "Claude did not start" in click and "start link" in session and "Claude" in network and other
    assert len(set(out["texts"])) == 4 and out["kept"] == "I sell cakes" and out["choice"] == "claude_cli" and out["ready"] is True


@needs_node
def test_the_draft_from_before_is_kept_and_going_back_sends_nothing():
    out = rules(r"""
      const office = await fresh([pick.ollamaOff, pick.claude]);
      const made = (name, more = {}) => ({ ...good(name), tier: "app", executor_id: "claude_cli", ...more });
      const look = () => ({ name: office.state.answer.draft.name, correction: office.state.correction, other: office.state.other && [office.state.other.answer.draft.name, office.state.other.newer],
        lost: m.lostView(office.state.answer) });
      office.setText("First words"); office.ask(send); sent[0].resolve(made("One")); await tick();
      const single = office.state.other; office.showOther();
      office.setText("Other words"); office.setCorrection("Merge them"); office.ask(send, { correct: true });
      office.showOther();                                                    // not while an answer is on its way
      sent[1].resolve(made("Two", { missing_areas: ["Menu", "<b>Billing</b>"], fewer_rules: ["Shop"] })); await tick();
      const after = look(); office.showOther(); const back = look();
      const total = sent.length;
      office.setCorrection("Something typed"); office.showOther(); const forth = look(); office.showOther();
      office.setCorrection("Merge only two"); office.ask(send, { correct: true });
      console.log(JSON.stringify({ single, after, back, forth, total, body: sent[2].body }));
    """)
    assert out["single"] is None and out["total"] == 2
    assert out["after"] == {"name": "Two", "correction": "", "other": ["One", False], "lost": out["after"]["lost"]}
    assert "Menu, <b>Billing</b>" in out["after"]["lost"][0] and "Shop" in out["after"]["lost"][1]
    assert out["back"] == {"name": "One", "correction": "Merge them", "other": ["Two", True], "lost": []}
    assert out["forth"]["name"] == "Two" and out["forth"]["correction"] == "Something typed"
    assert out["body"] == {"text": "First words", "previous": {**GOOD, "name": "One"}, "correction": "Merge only two", "executor_id": "claude_cli"}


# --- the page ------------------------------------------------------------------------------------------------------------

# An app needs its one-use click: the first POST of each request is refused with it, as the server does.
CLICK = r"""
  const plain = globalThis.fetch;
  globalThis.fetch = async (path, options = {}) => {
    const body = options.method === "POST" ? JSON.parse(options.body) : null;
    if (body?.executor_id && !body.approval_id) {
      calls.push({ url: String(path), body });
      return { ok: false, status: 409, json: async () => ({ detail: { code: "invalid_state", message: "raw text", details: { reason: "user_click_required",
        cause: "executor_launch_click", approval_id: "ap9", sha256: "f1" } } }) };
    }
    return plain(path, options);
  };
  const app = (name = "First", more = {}) => ({ ...good(name), tier: "app", executor_id: "claude_cli", ...more });
  const typeOf = (n) => n.type || n.getAttribute("type");
  const radios = (from = root) => allElements(from).filter((n) => n.localName === "input" && typeOf(n) === "radio");
  const rows = (from = root) => find(from, "offices-create-choice").map((n) => ({ text: read(n), off: radios(n)[0].disabled, on: radios(n)[0].checked === true }));
  const choose = async (name) => { const row = find(root, "offices-create-choice").find((n) => read(n).startsWith(name)); radios(row)[0].emit("change"); await settle(); };
"""


def page(body, language="en", options=(), mode="simple"):
    return run_node(PAGE + CLICK + body + "\n  render(null, root);",
                    CFG={"language": language, "mode": mode, "offices": [], "draft": GOOD, "card": CARD, "options": list(options)})


@needs_node
@pytest.mark.parametrize("language,labels", [
    ("en", ["Prepare with Claude", "Claude is preparing the draft", "Claude prepared it.", "Correct with Claude", "does not stop", "does not see your folders"]),
    ("es", ["Preparar con Claude", "Claude está preparando el borrador", "Lo preparó Claude.", "Corregir con Claude", "no detiene a Claude", "No ve tus carpetas"])])
def test_from_telling_to_installing_with_an_app_in_one_press_and_one_approval(language, labels):
    out = page(r"""
      await start();
      const before = { primary: primary(), rows: rows(), panel: read(find(root, "offices-create")[0]) };
      const send = button(cfg.labels[0]); send.focus();
      press(cfg.labels[0]); press(cfg.labels[0]); await settle();
      const wait = read(find(root, "offices-create-wait")[0]), locked = rows().every((row) => row.off) || allElements(root).some((n) => n.localName === "fieldset" && n.disabled);
      waiting.at(-1).answer(app()); await settle();
      const draft = read(find(root, "offices-create-draft")[0]), runs = calls.length;
      write("offices-create-correction", "Shorter"); await settle(); const correct = primary();
      write("offices-create-correction", ""); await settle();
      press(text("create.use")); await settle(); waiting.at(-1).answer(cfg.card); await settle();
      press(text("install.button")); await settle(); await settle();
      console.log(JSON.stringify({ before, wait, locked, draft, runs, correct, urls: calls.map((c) => c.url), first: [calls[0].body, calls[3].body] }));
    """.replace("cfg.labels", json.dumps(labels)), language, [OLLAMA_OFF, CLAUDE, AGY_OFF])
    assert out["before"]["primary"] == [labels[0]] and labels[5] in out["before"]["panel"]
    assert [row["on"] for row in out["before"]["rows"]] == [False, True, False]
    assert [row["off"] for row in out["before"]["rows"]] == [True, False, True]
    assert labels[1] in out["wait"] and labels[4] in out["wait"] and out["locked"] is True
    assert labels[2] in out["draft"] and out["correct"] == [labels[3]]
    click = ["/gui/api/approvals/ap9/challenge", "/gui/api/approvals/ap9/decision"]
    assert out["runs"] == 4 and out["urls"] == [DRAFT_URL, *click, DRAFT_URL, STAGE_URL, "/gui/api/approvals/ap1/challenge",
                                                "/gui/api/approvals/ap1/decision", "/gui/api/offices/stage/s1/install"]
    assert out["first"] == [{"text": "I sell cakes", "executor_id": "claude_cli"},
                            {"text": "I sell cakes", "executor_id": "claude_cli", "approval_id": "ap9"}]
    shown = json.dumps([out["before"], out["wait"], out["draft"]], ensure_ascii=False)
    assert not re.search(r"claude_cli|copilot_cli|ext\.offices|unreachable|missing_step", shown), shown


@needs_node
@pytest.mark.parametrize("language,hint,needs,model", [("en", "Choose who prepares it", "choose a model", "Model of Copilot"),
                                                       ("es", "Elige quién lo prepara", "elegir un modelo", "Modelo de Copilot")])
def test_with_several_apps_the_button_waits_and_copilot_asks_for_its_model(language, hint, needs, model):
    out = page(r"""
      await start();
      const form = () => find(root, "offices-create-form")[0];
      const selects = () => allElements(form()).filter((n) => n.localName === "select");
      const more = () => find(form(), "offices-create-more").length;
      const none = { text: read(form()), disabled: button(text("create.send")).disabled, on: rows().filter((row) => row.on).length, selects: selects().length };
      await choose("Copilot");
      const copilot = { text: read(form()), disabled: primary().length && allElements(form()).find((n) => typeOf(n) === "submit").disabled, selects: selects().length, more: more() };
      selects()[0].value = "gpt-c"; selects()[0].emit("change"); await settle();
      const ready = allElements(form()).find((n) => typeOf(n) === "submit").disabled;
      await choose("Claude");
      console.log(JSON.stringify({ none, copilot, ready, claude: { more: more(), names: rows().map((row) => row.text) }, calls: calls.length }));
    """, language, [OLLAMA_OFF, CLAUDE, COPILOT])
    assert hint in out["none"]["text"] and out["none"]["disabled"] is True and out["none"]["on"] == out["none"]["selects"] == 0
    assert needs in out["copilot"]["text"] and model in out["copilot"]["text"] and out["copilot"]["disabled"] is True
    assert out["copilot"]["selects"] == 1 and out["copilot"]["more"] == 0
    assert out["ready"] is False and out["claude"]["more"] == 1 and out["calls"] == 0


@needs_node
@pytest.mark.parametrize("language,labels,note", [
    ("en", ["Low", "Normal", "High", "Extra", "Max"], "This model goes up to High."), ("es", ["Bajo", "Normal", "Alto", "Extra", "Máximo"], "Este modelo llega hasta Alto.")])
def test_the_level_is_chosen_once_and_goes_with_whoever_prepares_or_reviews_it(language, labels, note):
    out = page(r"""
      await start(); await choose("Claude");
      const levels = (id) => { const box = allElements(root).find((n) => n.id === id); return box && { note: read(find(box, "ns-effort-note")[0]),
        rows: find(box, "ns-executor-choice").map((n) => [read(allElements(n).find((item) => item.localName === "span")), radios(n)[0].checked === true]) }; };
      const level = async (id, value) => { radios(allElements(root).find((n) => n.id === id)).find((n) => n.getAttribute("data-value") === value).emit("click"); await settle(); };
      const first = levels("offices-create-effort-tell");
      await level("offices-create-effort-tell", "max"); const heavy = levels("offices-create-effort-tell");
      await choose("Codex"); const other = levels("offices-create-effort-tell");
      await choose("Claude");
      press(text("create.send_app", { app: "Claude" })); await settle(); waiting.at(-1).answer(app("One")); await settle();
      const pick = allElements(root).find((n) => n.id === "offices-create-reviewer"); pick.value = "codex_cli"; pick.emit("change"); await settle();
      const reviewer = levels("offices-create-review-effort");
      press(text("create.review.ask")); await settle();
      console.log(JSON.stringify({ first, heavy, other, reviewer, asked: calls.filter((c) => c.body?.executor_id && !c.body.approval_id).map((c) => [c.body.executor_id, c.body.effort]) }));
    """, language, [OLLAMA_OFF, CLAUDE_LEVELS, {**CODEX, "efforts": ["low", "medium", "high"]}])
    assert out["first"] == {"note": "", "rows": [[name, name == "Normal"] for name in labels]}
    assert out["heavy"] == {"note": "", "rows": [[name, name == labels[4]] for name in labels]}
    assert out["other"] == out["reviewer"] == {"note": note, "rows": [[name, name == labels[2]] for name in labels[:3]]}
    assert out["asked"] == [["claude_cli", "max"], ["codex_cli", "high"]]


@needs_node
@pytest.mark.parametrize("language,missing", [("en", "No app or model is ready"), ("es", "No hay ninguna app ni modelo listos")])
def test_with_nothing_ready_it_says_what_is_missing_and_links_to_the_apps(language, missing):
    out = page(r"""
      await start();
      const who = find(root, "offices-create-who")[0];
      console.log(JSON.stringify({ text: read(who), rows: rows(), links: allElements(who).filter((n) => n.localName === "a").map((n) => n.getAttribute("href")),
        disabled: button(text("create.send")).disabled }));
    """, language, [OLLAMA_OFF, option("claude_cli", False, reason="not_installed", missing_step="install"), AGY_OFF])
    assert missing in out["text"] and out["links"] == ["#apps"] and out["disabled"] is True
    assert all(row["off"] and not row["on"] for row in out["rows"]) and len(out["rows"]) == 3
    assert len({row["text"] for row in out["rows"]}) == 3 and "_" not in out["text"]


@needs_node
def test_a_list_that_cannot_be_read_offers_to_check_again_and_the_configured_model():
    out = page(r"""
      const before = globalThis.fetch; let down = true;
      globalThis.fetch = async (path, options = {}) => { if (String(path).includes("/composer/options") && down) throw new TypeError("down"); return before(path, options); };
      await start();
      const failed = { text: read(find(root, "offices-create-who")[0]), rows: rows() };
      down = false; press(text("create.who.retry")); await settle();
      console.log(JSON.stringify({ failed, after: rows().length, calls: calls.length }));
    """, options=[OLLAMA_OFF, CLAUDE])
    assert "could not be checked" in out["failed"]["text"]
    assert len(out["failed"]["rows"]) == 1 and out["failed"]["rows"][0]["off"] is False and out["failed"]["rows"][0]["on"] is False
    assert out["after"] == 2 and out["calls"] == 0


@needs_node
@pytest.mark.parametrize("language,gone,back,newer", [
    ("en", "no longer includes: Menu", "Go back to the previous draft", "Go to the newer draft"),
    ("es", "ya no incluye: Menu", "Volver al borrador anterior", "Ir al borrador más nuevo")])
def test_a_limit_shows_the_choices_and_a_correction_says_what_it_left_out(language, gone, back, newer):
    out = page(r"""
      await start(); await choose("Claude");
      press(text("create.send_app", { app: "Claude" })); await settle(); waiting.at(-1).answer(app("One")); await settle();
      const fold = () => find(root, "offices-create-who-fold")[0];
      const folded = Boolean(fold().open), told = read(fold()).includes("Claude");
      write("offices-create-correction", "Merge"); await settle();
      press(text("create.correct_app", { app: "Claude" })); await settle();
      waiting.at(-1).answer({ reason: "limit_reached", draft: null, tier: "app", executor_id: "claude_cli", limit: { resets_at: null } }); await settle();
      const limited = { open: fold().open, notice: read(find(root, "offices-create-notice")[0]), focus: document.activeElement === find(root, "offices-create-notice")[0],
        correction: box("offices-create-correction").value, name: read(allElements(root).find((n) => n.localName === "h4")), main: primary() };
      const posts = calls.length;
      radios(fold()).find((n) => !n.disabled && !n.checked).emit("change"); await settle();
      const switched = { main: primary(), posts: calls.length - posts };
      press(primary()[0]); await settle();
      waiting.at(-1).answer({ ...app("Two", { missing_areas: ["Menu"], fewer_rules: [] }), executor_id: "codex_cli" }); await settle();
      const changed = { notice: read(find(root, "offices-create-lost")[0]), made: read(find(root, "offices-create-draft")[0]).includes("Codex"), buttons: allElements(root).filter((n) => n.localName === "button").map(read) };
      const asked = calls.length;
      press(cfg.back); await settle();
      const returned = { name: read(document.activeElement), lost: find(root, "offices-create-lost").length, posts: calls.length - asked, correction: box("offices-create-correction").value, newer: Boolean(button(cfg.newer)) };
      console.log(JSON.stringify({ folded, told, limited, switched, changed, returned }));
    """.replace("cfg.back", json.dumps(back)).replace("cfg.newer", json.dumps(newer)), language, [OLLAMA_OFF, CLAUDE, CODEX])
    assert out["folded"] is False and out["told"] is True
    assert out["limited"]["open"] is True and out["limited"]["focus"] is True and "Claude" in out["limited"]["notice"]
    assert out["limited"]["correction"] == "Merge" and out["limited"]["name"] == "One"
    assert "Claude" in out["limited"]["main"][0]                     # nothing changes by itself
    assert "Codex" in out["switched"]["main"][0] and out["switched"]["posts"] == 0
    assert gone in out["changed"]["notice"] and out["changed"]["made"] is True and back in out["changed"]["buttons"]
    assert out["returned"] == {"name": "One", "lost": 0, "posts": 0, "correction": "Merge", "newer": True}


# --- the real local server, with a double of the app ----------------------------------------------------------------------

@needs_node
def test_the_walk_through_the_real_server_with_an_app_runs_it_once_per_press(world, monkeypatch):  # noqa: F811
    adapter = Scripted()
    made = world(adapter=adapter)
    runs = []
    result = {"summary": "Panadería\nPrepara el menú.", "decisions": ["A1 | Menú | Prepara el menú | private no", "A1 | ¿Qué platos? | Un menú"],
              "risks": ["A1 | No inventar precios."]}
    second = {**result, "decisions": [line.replace("| Menú |", "| Avisos |") for line in result["decisions"]]}

    def run_task(task_id, executor_id, model, **kwargs):
        runs.append((executor_id, model, kwargs["timeout_seconds"]))
        return {"outcome": "submitted"}

    monkeypatch.setattr(made.executors, "run_task", run_task)
    monkeypatch.setattr(made.executors, "_executor", lambda executor_id: (object(), object(), {}))
    monkeypatch.setattr(made.executors, "_check_model", lambda *args: None)
    monkeypatch.setattr(made.executors, "_composer_options", lambda: {"executors": [
        {"executor_id": "claude_cli", "available": True, "models": ["sonnet"], "efforts": []}]})
    monkeypatch.setattr(made.review_requests, "enforces_read_only", lambda executor_id: True)
    monkeypatch.setattr(made.envelopes, "get_result", lambda task_id: result if len(runs) == 1 else second)
    monkeypatch.setattr(made.connections, "fresh_snapshot", lambda *args, **kwargs: {"connections": [
        {"id": "ollama", "kind": "model", "enabled": True, "available": False, "reason": "unreachable"},
        {"id": "claude_cli", "kind": "executor", "enabled": True, "available": True}]})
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
          await start("Tengo una panadería"); await until(() => button("Preparar con Claude"), "the only ready app");
          press("Preparar con Claude"); press("Preparar con Claude"); await until(() => find(root, "offices-create-areas").length === 1, "draft");
          const draft = read(find(root, "offices-create-draft")[0]);
          write("offices-create-correction", "Cambia el área"); await settle(); press("Corregir con Claude");
          await until(() => find(root, "offices-create-lost").length === 1, "correction");
          const lost = read(find(root, "offices-create-lost")[0]);
          press("Volver al borrador anterior"); await settle(); write("offices-create-correction", ""); await settle();
          press(text("create.use")); await until(() => find(root, "offices-import-card").length === 1, "card");
          press(text("install.button")); await until(() => find(root, "offices-list").length === 1, "installed");
          console.log(JSON.stringify({ draft, lost, calls: calls.map(([path, status]) => [path.replace(/\/(approvals|stage)\/[^/]+\//, "/$1/*/"), status]), page: read(root) }));
          render(null, root);
        """, CFG={"language": "es", "mode": "simple", "offices": [], "draft": GOOD, "card": CARD, "base": f"http://127.0.0.1:{port}",
                  "token": ensure_token(made.settings.gui_token_file)})
    finally:
        server.should_exit = True
        thread.join(20)
    click = [[DRAFT_URL, 409], ["/gui/api/approvals/*/challenge", 200], ["/gui/api/approvals/*/decision", 200], [DRAFT_URL, 200]]
    assert out["calls"] == [*click, *click, [STAGE_URL, 200], ["/gui/api/approvals/*/challenge", 200],
                            ["/gui/api/approvals/*/decision", 200], ["/gui/api/offices/stage/*/install", 200]]
    assert runs == [("claude_cli", None, 180)] * 2 and adapter.prompts == []
    assert "Lo preparó Claude." in out["draft"] and "ya no incluye: Menú" in out["lost"]
    assert "Panadería ya está instalada." in out["page"]


# --- geometry ------------------------------------------------------------------------------------------------------------

EDGE_WALK = EDGE_RUN.split('  const main = ".offices-create')[0] + r"""
  const shotsDir = process.argv[4] || "";
  const { writeFile } = await import("node:fs/promises");
  const size = (width) => send("Emulation.setDeviceMetricsOverride", { width, height: 900, deviceScaleFactor: 1, mobile: width < 600 });
  const look = async (name) => {
    const seen = await evaluate(`(() => { const shown = (el) => el.getClientRects().length > 0;
      const controls = [...document.querySelectorAll(".offices-create .btn, .offices-create summary, .offices-create textarea, .offices-create a, .offices-create select, .offices-create-choice, .offices-create .ns-effort .ns-executor-choice")].filter(shown);
      const small = controls.map((el) => ({ what: el.className || el.localName, text: el.textContent.trim().slice(0, 40), h: el.getBoundingClientRect().height, w: el.getBoundingClientRect().width })).filter((r) => r.h < 43.9 || r.w < 43.9);
      const wide = [...document.querySelectorAll(".offices-view *")].filter(shown).filter((el) => el.getBoundingClientRect().right > innerWidth + 0.5).map((el) => el.className || el.localName).slice(0, 5);
      const radios = [...document.querySelectorAll(".offices-create-choice input")].filter(shown).map((input) => {
        const box = input.getBoundingClientRect(), row = input.closest("label").getBoundingClientRect(), range = document.createRange();
        range.selectNodeContents(input.nextElementSibling); const line = range.getClientRects()[0];
        return { width: box.width, height: box.height, off: box.y + box.height / 2 - line.y - line.height / 2, gap: line.x - box.right, row: row.height }; });
      return { overflow: document.documentElement.scrollWidth - innerWidth, small, wide, radios, controls: controls.length,
        levels: [...document.querySelectorAll(".offices-create .ns-effort input")].filter(shown).map((input) => [input.dataset.value, input.checked]) }; })()`);
    if (shotsDir) { const { data } = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: true }); await writeFile(shotsDir + "/" + name + ".png", Buffer.from(data, "base64")); }
    return seen;
  };
  const key = async (name, code, extra = {}) => { for (const type of ["keyDown", "keyUp"]) await send("Input.dispatchKeyEvent", { type, key: name, code: name, windowsVirtualKeyCode: code, ...extra }); };
  const cases = [], main = ".offices-create .btn:not(.secondary)";
  for (const width of [390, 1280]) for (const language of ["en", "es"]) {
    await size(width); const shots = {}, tag = width + "-" + language + "-";
    await send("Page.navigate", { url: url + "?" + tag });                 // the choice is kept for the visit: each case starts a new one
    await until(`location.search === "?${tag}" && Boolean(window.show) && document.readyState === "complete" && __SHEETS__`, "the page of " + tag);
    await evaluate(`window.show("simple", ${JSON.stringify(language)})`);
    await press(".offices-create-entry .btn"); await until(`document.querySelectorAll(".offices-create-choice").length === 5`, "the choices");
    await type("offices-create-text", "I sell cakes"); shots.none = await look(tag + "1-none");
    // The keyboard: Tab goes from the box to the first ready choice, an arrow to the next one, and nothing is sent.
    await evaluate(`document.getElementById("offices-create-text").focus()`);
    for (let i = 0; i < 8 && !(await evaluate(`document.activeElement?.type === "radio"`)); i++) await key("Tab", 9);
    const ring = await evaluate(`(() => { const s = getComputedStyle(document.activeElement); return document.activeElement.type + " " + (s.outlineStyle !== "none" || s.boxShadow !== "none"); })()`);
    await key("ArrowDown", 40); await key("ArrowDown", 40);
    const keyboard = await evaluate(`document.activeElement.type + " " + document.activeElement.checked + " " + window.waiting.length`);
    await until(`Boolean(document.querySelector(".offices-create select"))`, "the model of Copilot"); shots.copilot = await look(tag + "2-copilot");
    await evaluate(`document.querySelector(".offices-create-choice input:not(:disabled)").click()`);
    await until(`!document.querySelector(${JSON.stringify(main)}).disabled`, "Claude"); await evaluate(`document.querySelector(".offices-create-more").open = true`);
    shots.claude = await look(tag + "3-claude");
    await press(main); await until(`Boolean(document.querySelector(".offices-create-wait"))`, "the wait"); shots.wait = await look(tag + "4-wait");
    await reply("window.cfg.limit"); await until(`document.activeElement?.matches(".offices-create-notice")`, "the limit"); shots.limit = await look(tag + "5-limit");
    await press(main); await reply("window.cfg.good"); await until(`document.activeElement?.localName === "h4"`, "the draft"); shots.draft = await look(tag + "6-draft");
    await type("offices-create-correction", "Shorter"); await until(`document.querySelector(${JSON.stringify(main)}).type === "submit"`, "the correction");
    await press(main); await reply("window.cfg.lost"); await until(`Boolean(document.querySelector(".offices-create-lost"))`, "what it left out");
    await evaluate(`document.querySelectorAll(".offices-create details").forEach((el) => { el.open = true; })`); shots.lost = await look(tag + "7-lost");
    cases.push({ width, language, shots, ring, keyboard });
  }
  console.log(JSON.stringify({ problems, cases }));
} finally { ws?.close(); await closeEdge(browser, port); }
""".replace("__SHEETS__", STYLES_IN_JS)


@needs_node
@needs_edge
def test_in_edge_choosing_fits_works_with_the_keyboard_and_has_44_px_controls(tmp_path):
    long_word = "Preparación" * 12
    draft = {"reason": "", "model": None, "tier": "app", "executor_id": "claude_cli", "draft": GOOD}
    config = {"options": [OLLAMA_OFF, CLAUDE_LEVELS, CODEX, option("copilot_cli", models=["gpt-" + "m" * 70]), AGY_OFF], "good": draft,
              "limit": {"reason": "limit_reached", "draft": None, "tier": "app", "executor_id": "claude_cli", "limit": {"resets_at": "2026-12-30T18:00:00Z"}},
              "lost": {**draft, "missing_areas": [long_word, "Menu"], "fewer_rules": ["Shop"]}}

    class Handler(http.server.SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def guess_type(self, path):
            return {".js": "text/javascript", ".css": "text/css"}.get(Path(str(path)).suffix.lower()) or super().guess_type(path)

        def do_GET(self):
            if self.path.split("?")[0] != "/ofat13.html":
                return super().do_GET()
            sheet = '<link rel="stylesheet" href="/new-session.css">'          # the effort control has its rules there
            body = EDGE_PAGE.replace('<div id="root">', sheet + '<div id="root">').replace("__CFG__", json.dumps(config)).encode("utf-8")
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
        done = subprocess.run([NODE, "--input-type=module", "-e", EDGE_WALK, f"http://127.0.0.1:{server.server_address[1]}/ofat13.html", str(EDGE),
                               str(tmp_path / "edge-profile"), os.environ.get("MAF_EDGE_SHOTS", "")],
                              capture_output=True, text=True, encoding="utf-8", timeout=200)
    finally:
        server.shutdown()
        server.server_close()
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    assert out["problems"] == [] and len(out["cases"]) == 4
    for case in out["cases"]:
        assert case["ring"] == "radio true" and case["keyboard"] == "radio true 0", case
        for moment, shot in case["shots"].items():
            assert shot["overflow"] <= 0 and shot["wide"] == [] and shot["small"] == [] and shot["controls"] > 1, (case["width"], case["language"], moment, shot)
            for radio in shot["radios"]:                                 # the same measures as the other radios of the page (test_gui5_t69.py)
                assert 18 <= radio["width"] <= 24 and radio["width"] == radio["height"] and abs(radio["off"]) <= 1.5, (moment, radio)
                assert 0 < radio["gap"] <= 12 and radio["row"] >= 44, (moment, radio)
        assert len(case["shots"]["none"]["radios"]) == 5 and len(case["shots"]["lost"]["radios"]) == 10
        levels = [["low", False], ["medium", True], ["high", False], ["xhigh", False], ["max", False]]      # only of an app with its model
        assert case["shots"]["none"]["levels"] == case["shots"]["copilot"]["levels"] == []
        assert case["shots"]["claude"]["levels"] == levels and case["shots"]["lost"]["levels"] == levels * 2
