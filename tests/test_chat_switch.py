# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T64: continuing an app chat with another app or model, in a linked chat.

The pill of a finished chat opens the menu of apps; a choice opens a card with the exact text the new app will receive, and
only its button sends it: the link, the launch and, if the person asked for it, the end of the old wait, in that order.
Nothing the person wrote is lost on a refusal, a new read or a closed card. The network and the clock are fakes."""

from pathlib import Path
import functools
import http.server
import json
import re
import threading

import pytest

from edge_gate import STYLES_IN_JS, EdgeServer, needs_edge
from multiagent.gui import STATIC_DIR
from multiagent.services.chat_context import CONTEXT_SEPARATOR
from test_orq_t71b import world  # noqa: F401  (the fixtures are used by name)
from test_orq_t73a_backend import agy  # noqa: F401
from tests.test_gui5_t16 import run_edge
from tests.test_gui5_t49 import needs_node, scene
from tests.test_gui5_t68 import AUTHOR, live, live_chat  # noqa: F401
from tests.test_gui5_t70 import FOCUS

pytestmark = needs_node

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "multiagent/gui/static/js"


def test_switch_view_is_wired_to_the_existing_chat():
    source = (JS / "new-session.js").read_text(encoding="utf-8")
    card = (JS / "chat-switch.js").read_text(encoding="utf-8")
    assert 'from "./chat-switch.js"' in source
    assert "continue-link" in card
    assert "stop-waiting" in card
    assert "launchWithClick" in source
    assert "composeSwitchPrompt" in card
    assert "ChatSwitchCard" in card


def test_context_separator_matches_the_server_contract():
    source = (JS / "chat-switch-model.js").read_text(encoding="utf-8")
    value = re.search(r'export const CONTEXT_SEPARATOR = ("[^"\n]*");', source)
    assert value and json.loads(value[1]) == CONTEXT_SEPARATOR


def test_stop_waiting_follows_link_and_launch_only_when_new_chat_works():
    out = scene(r"""
      twoApps();
      api.routes["GET " + STATUS_PATH + "/context?executor_id=copilot_cli&model=gpt-6-luna"] = () => reply({
        task_id: TASK_ID, revision: 7, state: "paused", executor_id: "codex_cli", model: "gpt-test",
        can_switch: { ok: true }, summary: { text: "Work so far", tokens_estimated: 4, left_out: {} },
        full: { text: "Person: Fix the page title", tokens_estimated: 8 }, masked: 0,
        hold: { reason: "quota" } });
      api.routes["POST " + STATUS_PATH + "/continue-link"] = () => reply({ linked: true });
      api.routes["POST " + STATUS_PATH + "/stop-waiting"] = () => reply({ state: "cancelled" });
      api.routes["POST /gui/api/executors/launch"] = (body) => reply({ task_id: "gui-executor-" + body.launch_ref,
        status: { task: { state: "running" } } }, 202);
      const root = await open({ lang: "en", mode: "simple" });
      click(executorPill(root));
      await waitUntil(() => Boolean(allElements(root).find((node) => node.getAttribute?.("data-executor") === "copilot_cli")), 5000, "app row");
      click(allElements(root).find((node) => node.getAttribute?.("data-executor") === "copilot_cli"));
      await waitUntil(() => Boolean(allElements(root).find((node) => node.getAttribute?.("data-value") === "gpt-6-luna")), 5000, "model");
      click(allElements(root).find((node) => node.getAttribute?.("data-value") === "gpt-6-luna"));
      await waitUntil(() => Boolean(byClass(root, "ns-switch-card")), 5000, "switch card");
      const message = byId(root, "ns-switch-message");
      message.value = "Finish the footer";
      message.emit("input", { target: message, currentTarget: message });
      await pause(80);
      click(buttonNamed(root, "Send to Copilot"));
      await waitUntil(() => calls.some((call) => call.path.endsWith("/stop-waiting")), 5000, "old wait stopped");
      console.log(JSON.stringify({ order: calls.filter((call) => call.method === "POST").map((call) => call.path),
        stop: calls.find((call) => call.path.endsWith("/stop-waiting"))?.body, errors: consoleProblems }));
      render(null, root);
    """)
    assert out["order"][0].endswith("/continue-link")
    assert out["order"][1] == "/gui/api/executors/launch"
    assert out["order"][2].endswith("/stop-waiting") and len(out["order"]) == 3   # the old result is never accepted
    assert out["stop"] == {"expected_revision": 7}
    assert out["errors"] == []


def test_the_app_button_opens_the_switch_picker_in_a_reopened_chat_and_plus_does_not_repeat_it():
    """UX-T34: «＋» had «Switch app» and «Empty this chat»; the first repeated this button and the second is beside the title."""
    out = scene(r"""
      twoApps();
      const root = await open({ lang: "en", mode: "simple" });
      const plus = byClass(root, "ns-plus");
      if (plus) click(plus);
      await pause(50);
      const repeated = Boolean(byClass(root, "ns-plus-menu") && allElements(byClass(root, "ns-plus-menu")).some((node) => /Switch app|Fresh chat/.test(node.textContent)));
      if (plus) click(plus);
      click(byId(root, "ns-executor-trigger"));
      await waitUntil(() => byId(root, "ns-executor-trigger")?.getAttribute("aria-expanded") === "true", 5000, "picker");
      console.log(JSON.stringify({ repeated, expanded: byId(root, "ns-executor-trigger").getAttribute("aria-expanded"),
        posts: writes().length, errors: consoleProblems }));
      render(null, root);
    """)
    assert out == {"repeated": False, "expanded": "true", "posts": 0, "errors": []}


def test_card_focus_starts_on_its_title_and_returns_to_the_pill():
    out = scene(FOCUS + r"""
      twoApps();
      api.routes["GET " + STATUS_PATH + "/context?executor_id=copilot_cli&model=gpt-6-luna"] = () => reply({
        task_id: TASK_ID, revision: 7, state: "submitted", executor_id: "codex_cli", model: "gpt-test",
        can_switch: { ok: true }, summary: { text: "Work so far", tokens_estimated: 4, left_out: {} },
        full: { text: "Person: Fix the page title", tokens_estimated: 8 }, masked: 0, hold: null });
      const root = shownRoot = await open({ lang: "en", mode: "simple" });
      click(executorPill(root));
      await waitUntil(() => Boolean(allElements(root).find((node) => node.getAttribute?.("data-executor") === "copilot_cli")), 5000, "app row");
      click(allElements(root).find((node) => node.getAttribute?.("data-executor") === "copilot_cli"));
      await waitUntil(() => Boolean(allElements(root).find((node) => node.getAttribute?.("data-value") === "gpt-6-luna")), 5000, "model");
      click(allElements(root).find((node) => node.getAttribute?.("data-value") === "gpt-6-luna"));
      await waitUntil(() => Boolean(byClass(root, "ns-switch-card")), 5000, "switch card");
      await waitUntil(() => at().tag === "h4", 5000, "focus on the title");
      const opened = at();
      click(buttonNamed(root, "Stay with Codex"));
      await waitUntil(() => !byClass(root, "ns-switch-card"), 5000, "closed card");
      await waitUntil(() => at().id === "ns-executor-trigger", 5000, "focus on the pill");
      console.log(JSON.stringify({ opened, closed: at(), errors: consoleProblems }));
      render(null, root);
    """)
    assert out["opened"]["text"] == "Continue with Copilot"
    assert out["opened"]["tag"] == "h4"
    assert out["closed"]["id"] == "ns-executor-trigger"
    assert out["errors"] == []


@pytest.mark.parametrize("retired", [False, True])      # MOD-T11: also when the app does not have the model of the chat any more
def test_simple_mode_can_choose_a_different_model_of_the_same_app(retired):
    out = scene(r"""
      twoApps();
      if (__RETIRED__) api.executors = api.executors.map((item) => (item.executor_id === "codex_cli"
        ? { ...item, models: item.models.filter((name) => name !== "gpt-test"), model_retired: ["gpt-test"] } : item));
      api.routes["GET " + STATUS_PATH + "/context?executor_id=codex_cli&model=gpt-other"] = () => reply({
        task_id: TASK_ID, revision: 7, state: "submitted", executor_id: "codex_cli", model: "gpt-test",
        can_switch: { ok: true }, summary: { text: "Work so far", tokens_estimated: 4, left_out: {} },
        full: { text: "Person: Fix the page title", tokens_estimated: 8 }, masked: 0, hold: null });
      const root = await open({ lang: "en", mode: "simple" });
      click(executorPill(root));
      await waitUntil(() => Boolean(allElements(root).find((node) => node.getAttribute?.("data-executor") === "codex_cli")), 5000, "same app row");
      click(allElements(root).find((node) => node.getAttribute?.("data-executor") === "codex_cli"));
      await waitUntil(() => Boolean(allElements(root).find((node) => node.getAttribute?.("data-value") === "gpt-other")), 5000, "new model");
      click(allElements(root).find((node) => node.getAttribute?.("data-value") === "gpt-other"));
      await waitUntil(() => Boolean(byClass(root, "ns-switch-card")), 5000, "model switch card");
      console.log(JSON.stringify({ title: byClass(root, "ns-switch-title")?.textContent,
        body: byClass(root, "ns-switch-card")?.textContent, posts: writes().length, errors: consoleProblems }));
      render(null, root);
    """.replace("__RETIRED__", json.dumps(retired)))
    assert "another Codex model" in out["title"] and "is no longer in" not in out["body"]      # the card is about the new model
    assert "gpt-other" in out["body"]
    assert out["posts"] == 0 and out["errors"] == []


@pytest.mark.parametrize("kind", ["reviews", "analyzes"])
def test_reviewer_chat_does_not_offer_switch_or_read_context(kind):
    out = scene(r"""
      twoApps();
      review = { __KIND__: TASK_ID };
      const root = await open({ lang: "en", mode: "simple" });
      click(executorPill(root));
      await pause(100);
      console.log(JSON.stringify({ menu: Boolean(byId(root, "ns-executor-popover")),
        reads: calls.filter((call) => call.path.includes("/context")).length,
        note: byClass(root, "ns-chat-choice-note")?.textContent, errors: consoleProblems }));
      render(null, root);
    """.replace("__KIND__", kind))
    assert out["menu"] is False and out["reads"] == 0
    assert out["note"]
    assert out["errors"] == []


def test_reopened_chat_selects_without_post_then_links_before_launch():
    out = scene(r"""
      twoApps();
      api.routes["GET " + STATUS_PATH + "/context?executor_id=copilot_cli&model=gpt-6-luna"] = () => reply({
        task_id: TASK_ID, revision: 7, state: "submitted", executor_id: "codex_cli", model: "gpt-test",
        can_switch: { ok: true, reason: null }, summary: { text: "Work so far", tokens_estimated: 4, left_out: {} },
        full: { text: "Person: Fix the page title", tokens_estimated: 8 }, masked: 0, hold: null });
      api.routes["POST " + STATUS_PATH + "/continue-link"] = () => reply({ linked: true });
      api.routes["POST /gui/api/executors/launch"] = (body) => reply({ task_id: "gui-executor-" + body.launch_ref,
        status: { task: { state: "running" } } }, 202);
      const root = await open({ lang: "en", mode: "simple" });
      click(executorPill(root));
      await waitUntil(() => Boolean(allElements(root).find((node) => node.getAttribute?.("data-executor") === "copilot_cli")), 5000, "app row");
      const row = allElements(root).find((node) => node.getAttribute?.("data-executor") === "copilot_cli");
      click(row);
      await waitUntil(() => Boolean(allElements(root).find((node) => node.getAttribute?.("data-value") === "gpt-6-luna")), 5000, "model");
      click(allElements(root).find((node) => node.getAttribute?.("data-value") === "gpt-6-luna"));
      await waitUntil(() => Boolean(byClass(root, "ns-switch-card") && byId(root, "ns-switch-message")), 5000, "switch card");
      const locked = Boolean(byClass(root, "ns-switch-composer-locked")) && !box(root);
      const before = writes().length;
      const message = byId(root, "ns-switch-message");
      message.value = "Finish the footer";
      message.emit("input", { target: message, currentTarget: message });
      await pause(80);
      click(buttonNamed(root, "Send to Copilot"));
      await waitUntil(() => launches().length > 0, 5000, "linked launch");
      await pause(100);
      const linked = calls.find((call) => call.path === STATUS_PATH + "/continue-link");
      console.log(JSON.stringify({ before, locked, linked: linked?.body, launched: launches()[0].body,
        order: calls.filter((call) => call.method === "POST").map((call) => call.path), hash: location.hash,
        errors: consoleProblems }));
      render(null, root);
    """)
    assert out["before"] == 0
    assert out["locked"] is True
    assert out["linked"]["task"] == out["launched"]["task"]
    assert out["order"][0].endswith("/continue-link")
    assert out["order"][1] == "/gui/api/executors/launch"
    assert out["hash"].startswith("#new/exec/gui-executor-")
    assert out["errors"] == []


def test_link_refusal_keeps_the_card_and_never_launches():
    out = scene(r"""
      twoApps();
      api.routes["GET " + STATUS_PATH + "/context?executor_id=copilot_cli&model=gpt-6-luna"] = () => reply({
        task_id: TASK_ID, revision: 7, state: "submitted", executor_id: "codex_cli", model: "gpt-test",
        can_switch: { ok: true }, summary: { text: "Work so far", tokens_estimated: 4, left_out: {} },
        full: { text: "Person: Fix the page title", tokens_estimated: 8 }, masked: 0, hold: null });
      api.routes["POST " + STATUS_PATH + "/continue-link"] = () => reply({
        detail: { code: "chat_changed", message: "Changed", details: {} } }, 409);
      const root = await open({ lang: "en", mode: "simple" });
      click(executorPill(root));
      await waitUntil(() => Boolean(allElements(root).find((node) => node.getAttribute?.("data-executor") === "copilot_cli")), 5000, "app row");
      click(allElements(root).find((node) => node.getAttribute?.("data-executor") === "copilot_cli"));
      await waitUntil(() => Boolean(allElements(root).find((node) => node.getAttribute?.("data-value") === "gpt-6-luna")), 5000, "model");
      click(allElements(root).find((node) => node.getAttribute?.("data-value") === "gpt-6-luna"));
      await waitUntil(() => Boolean(byClass(root, "ns-switch-card")), 5000, "switch card");
      const message = byId(root, "ns-switch-message");
      message.value = "Finish the footer";
      message.emit("input", { target: message, currentTarget: message });
      await pause(80);
      click(buttonNamed(root, "Send to Copilot"));
      await waitUntil(() => Boolean(buttonNamed(root, "Read the chat again")), 5000, "reread button");
      console.log(JSON.stringify({ launches: launches().length, message: byId(root, "ns-switch-message").value,
        card: Boolean(byClass(root, "ns-switch-card")), hash: location.hash, errors: consoleProblems }));
      render(null, root);
    """)
    assert out["launches"] == 0
    assert out["message"] == "Finish the footer"
    assert out["card"] is True
    assert out["errors"] == []


def test_running_status_moves_to_the_new_chat_while_launch_post_is_open():
    out = scene(r"""
      twoApps();
      api.routes["GET " + STATUS_PATH + "/context?executor_id=copilot_cli&model=gpt-6-luna"] = () => reply({
        task_id: TASK_ID, revision: 7, state: "submitted", executor_id: "codex_cli", model: "gpt-test",
        can_switch: { ok: true }, summary: { text: "Work so far", tokens_estimated: 4, left_out: {} },
        full: { text: "Person: Fix the page title", tokens_estimated: 8 }, masked: 0, hold: null });
      api.routes["POST " + STATUS_PATH + "/continue-link"] = () => reply({ linked: true });
      let release = null;
      api.routes["POST /gui/api/executors/launch"] = (body) => {
        const id = "gui-executor-" + body.launch_ref;
        api.routes["GET /gui/api/executors/launch/" + id] = () => reply({ task: { state: "running" } });
        return new Promise((resolve) => { release = () => resolve(reply({ task_id: id, status: { task: { state: "submitted" } } })); });
      };
      const root = await open({ lang: "en", mode: "simple" });
      click(executorPill(root));
      await waitUntil(() => Boolean(allElements(root).find((node) => node.getAttribute?.("data-executor") === "copilot_cli")), 5000, "app row");
      click(allElements(root).find((node) => node.getAttribute?.("data-executor") === "copilot_cli"));
      await waitUntil(() => Boolean(allElements(root).find((node) => node.getAttribute?.("data-value") === "gpt-6-luna")), 5000, "model");
      click(allElements(root).find((node) => node.getAttribute?.("data-value") === "gpt-6-luna"));
      await waitUntil(() => Boolean(byClass(root, "ns-switch-card")), 5000, "switch card");
      const message = byId(root, "ns-switch-message");
      message.value = "Finish the footer";
      message.emit("input", { target: message, currentTarget: message });
      await pause(80);
      click(buttonNamed(root, "Send to Copilot"));
      await waitUntil(() => Boolean(release), 5000, "open POST");
      await advance(4000);
      await waitUntil(() => location.hash.startsWith("#new/exec/gui-executor-"), 5000, "new chat");
      const before = location.hash;
      release();
      await pause(100);
      console.log(JSON.stringify({ before, after: location.hash, launches: launches().length,
        linked: calls.filter((call) => call.path.endsWith("/continue-link")).length, errors: consoleProblems }));
      render(null, root);
    """)
    assert out["before"] == out["after"]
    assert out["launches"] == 1 and out["linked"] == 1
    assert out["errors"] == []


# --- GUI5-T64, second round: nothing the person wrote is lost, and every refusal says why ------------------------------

# The steps of these scenes: what the chat answers (`context`), the menu, the card and its fields.
SWITCH = r"""
  document.getElementById ||= () => null;             // the page of these scenes finds nothing by id unless FOCUS is used
  const contextOf = (extra = {}) => ({ task_id: TASK_ID, revision: 7, state: "submitted", executor_id: "codex_cli", model: "gpt-test",
    can_switch: { ok: true, reason: null }, summary: { text: "Goal: the page title.", tokens_estimated: 100, left_out: {} },
    full: { text: "Person: Fix the page title\nCodex: Done", tokens_estimated: 900 }, masked: 0, hold: null, ...extra });
  const contextPath = (app = "copilot_cli", model = "gpt-6-luna", base = STATUS_PATH) =>
    base + "/context?executor_id=" + app + "&model=" + encodeURIComponent(model);
  const contextReads = () => calls.filter((call) => call.path.includes("/context?"));
  const onContext = (answer, app, model, base) => { api.routes["GET " + contextPath(app, model, base)] = answer; };
  const gated = (answer) => { const held = []; const route = () => new Promise((resolve) => held.push(() => resolve(answer())));
    route.release = () => held.splice(0).forEach((open) => open()); route.held = held; return route; };
  const refuseWith = (code, status = 409) => () => reply({ detail: { code, message: "Server refusal", details: {} } }, status);
  const linkPosts = () => calls.filter((call) => call.method === "POST" && call.path.endsWith("/continue-link"));
  const waits = () => calls.filter((call) => call.method === "POST" && call.path.endsWith("/stop-waiting"));
  api.routes["POST " + STATUS_PATH + "/continue-link"] = () => reply({ linked: true });
  api.routes["POST " + STATUS_PATH + "/stop-waiting"] = () => reply({ state: "cancelled" });
  const newTask = (state) => (body) => reply({ task_id: "gui-executor-" + body.launch_ref, status: { task: { state } } }, 202);
  api.routes["POST /gui/api/executors/launch"] = newTask("running");
  onContext(() => reply(contextOf()));
  const sw = (root) => byClass(root, "ns-switch-card");
  const appRow = (root, id) => allElements(root).find((node) => node.getAttribute?.("data-executor") === id);
  const option = (root, kind, value) => allElements(root).find((node) => node.localName === "input"
    && node.getAttribute("data-kind") === kind && node.getAttribute("data-value") === value);
  const menuOpen = (root) => { const menu = byId(root, "ns-executor-popover"); return Boolean(menu) && !menu.hidden; };
  const openMenuOf = async (root) => { if (!menuOpen(root)) click(executorPill(root));
    await waitUntil(() => menuOpen(root), 5000, "the menu of apps"); };
  const pickModel = async (root, app = "copilot_cli", model = "gpt-6-luna", effort = null) => {
    await openMenuOf(root);
    await waitUntil(() => appRow(root, app) && appRow(root, app).getAttribute("aria-disabled") !== "true", 5000, app + " in the menu");
    if (appRow(root, app).getAttribute("aria-expanded") !== "true") click(appRow(root, app));   // the chat's own app is already open: a click folds it
    await waitUntil(() => Boolean(option(root, "model", model)), 5000, app + "'s model " + model);
    click(option(root, "model", model));
    if (effort !== null) {                             // UX-T33: the model closed the menu and opened the card, which has the levels
      await waitUntil(() => !menuOpen(root) && cardRead(root) && Boolean(cardLevel(root, effort)), 5000, "the levels of the card");
      click(cardLevel(root, effort));
      await waitUntil(() => cardLevel(root, effort).checked && cardLevels(root).filter((node) => node.checked).length === 1, 5000, "the level " + effort);
    }
    await pause(60);
  };
  const cardLevels = (root) => (byId(root, "ns-switch-effort") ? allElements(byId(root, "ns-switch-effort")) : []).filter((node) => node.localName === "input"
    && node.getAttribute("data-kind") === "effort");
  const cardLevel = (root, level) => cardLevels(root).find((node) => node.getAttribute("data-value") === level);
  const cardRead = (root) => Boolean(sw(root)) && allElements(sw(root)).some((node) => node.getAttribute?.("name") === "ns-switch-context")
    && sw(root).getAttribute("aria-busy") === "false";
  const openCard = async (root, ...choice) => { await pickModel(root, ...choice); await waitUntil(() => cardRead(root), 5000, "the read card"); };
  const put = async (root, id, text) => { const field = byId(root, id); field.value = text;
    field.emit("input", { target: field, currentTarget: field }); await pause(60); };
  const message = (root) => byId(root, "ns-switch-message")?.value ?? null;
  const preview = (root) => byId(root, "ns-switch-preview")?.value ?? null;
  const contextRadio = (root, id) => allElements(sw(root)).find((node) => node.localName === "input" && node.getAttribute("name") === "ns-switch-context"
    && (node.value || node.getAttribute("value")) === id);
  const chosenContext = (root) => ["summary", "full", "none"].find((id) => contextRadio(root, id)?.checked) ?? null;
  const pickContext = async (root, id) => { contextRadio(root, id).emit("change", { target: contextRadio(root, id) }); await pause(60); };
  const sendCard = (root) => allElements(sw(root)).find((node) => node.localName === "button" && /^(Send to|Enviar a|Launching|Lanzando)/.test(node.textContent.trim()));
  const problems = (root) => allElements(sw(root)).filter((node) => node.getAttribute?.("role") === "alert").map((node) => node.textContent.trim());
  const escape = async (root) => { sw(root).emit("keydown", { key: "Escape" }); await pause(80); };
  const again = (root) => buttonNamed(root, "Read the chat again");
  const card3 = (root) => sw(root) && { message: message(root), preview: preview(root), mode: chosenContext(root), send: sendCard(root).disabled,
    problems: problems(root), again: Boolean(again(root)) };
  const plainOf = (node) => (node ? plain(node).replace(/\s+/g, " ").trim() : null);
  const note = null;
""".replace("  const note = null;\n", "")


def switch_scene(steps: str, before: str = "") -> dict:
    out = scene(before + SWITCH + r"""
      twoApps();
    """ + steps)
    assert out.pop("errors", []) == []
    return out


def show(expression: str) -> str:
    return "\n      console.log(JSON.stringify({ ...(" + expression + "), errors: consoleProblems }));\n      render(null, root);\n"


@pytest.mark.parametrize("how", ["button", "escape"])
def test_a_card_closed_while_the_chat_is_read_does_not_come_back(how):
    out = switch_scene(r"""
      const late = gated(() => reply(contextOf()));
      onContext(late);
      const root = await open({ lang: "en", mode: "simple" });
      await pickModel(root);
      await waitUntil(() => Boolean(sw(root)), 5000, "the card");
      if (__HOW__ === "escape") await escape(root); else click(buttonNamed(root, "Stay with Codex"));
      await pause(80);
      const closed = !sw(root);
      late.release();
      await pause(150);
    """.replace("__HOW__", json.dumps(how)) + show("{ closed, after: Boolean(sw(root)), box: Boolean(box(root)), posts: writes().length }"))
    assert out == {"closed": True, "after": False, "box": True, "posts": 0}


def test_an_old_read_never_covers_the_app_chosen_after_it():
    out = switch_scene(r"""
      const late = gated(() => reply(contextOf({ summary: { text: "OLD READ", tokens_estimated: 5, left_out: {} } })));
      onContext(late);
      onContext(() => reply(contextOf({ summary: { text: "NEW READ", tokens_estimated: 5, left_out: {} } })), "codex_cli", "gpt-other");
      const root = await open({ lang: "en", mode: "simple" });
      await pickModel(root);
      await escape(root);
      await openCard(root, "codex_cli", "gpt-other");
      late.release();
      await pause(150);
    """ + show("{ title: byClass(root, 'ns-switch-title').textContent, text: plainOf(sw(root)) }"))
    assert out["title"] == "Continue with another Codex model"
    assert "NEW READ" in out["text"] and "OLD READ" not in out["text"]


def test_what_is_written_while_the_chat_is_read_stays_and_the_first_read_claims_nothing():
    out = switch_scene(r"""
      const late = gated(() => reply(contextOf()));
      onContext(late);
      const root = await open({ lang: "en", mode: "simple" });
      await pickModel(root);
      await waitUntil(() => Boolean(sw(root)), 5000, "the card");
      const reading = plainOf(sw(root));
      await put(root, "ns-switch-message", "Finish the footer");
      const early = sendCard(root).disabled;
      late.release();
      await waitUntil(() => cardRead(root), 5000, "the read card");
    """ + show("{ reading, early, card: card3(root) }"))
    assert "Reading the session…" in out["reading"]
    for claim in ("None: a new folder", "Not available", "could not be read", "tokens"):      # A14: no fact before it is read
        assert claim not in out["reading"], claim
    assert out["early"] is True
    assert out["card"]["message"] == "Finish the footer" and out["card"]["mode"] == "summary" and out["card"]["send"] is False


def test_reading_again_keeps_what_was_written_before_and_meanwhile_and_sends_with_the_new_revision():
    out = switch_scene(r"""
      const root = await open({ lang: "en", mode: "simple" });
      await openCard(root);
      await put(root, "ns-switch-message", "Finish the footer");
      await put(root, "ns-switch-preview", "My own summary");
      api.routes["POST " + STATUS_PATH + "/continue-link"] = refuseWith("chat_changed");
      click(sendCard(root));
      await waitUntil(() => Boolean(again(root)), 5000, "read again");
      const refused = { card: card3(root), launches: launches().length };
      const late = gated(() => reply(contextOf({ revision: 9, summary: { text: "Another summary", tokens_estimated: 80, left_out: {} } })));
      onContext(late);
      click(again(root));
      await waitUntil(() => late.held.length === 1, 5000, "the second read");
      const during = sendCard(root).disabled;
      await put(root, "ns-switch-message", "Finish the footer and the menu");
      late.release();
      await waitUntil(() => cardRead(root), 5000, "the card read again");
      const read = card3(root);
      api.routes["POST " + STATUS_PATH + "/continue-link"] = () => reply({ linked: true });
      click(sendCard(root));
      await waitUntil(() => launches().length === 1, 5000, "the launch");
      await pause(80);
    """ + show("{ refused, during, read, link: linkPosts().at(-1).body, launch: launches()[0].body, refs: linkPosts().map((call) => call.body.launch_ref) }"))
    assert out["refused"]["launches"] == 0 and out["refused"]["card"]["problems"] == ["The chat changed in the meantime."]
    assert out["during"] is True
    assert out["read"]["message"] == "Finish the footer and the menu" and out["read"]["preview"] == "My own summary"
    assert out["read"]["mode"] == "summary" and out["read"]["problems"] == []
    assert out["link"]["expected_revision"] == 9
    assert out["link"]["task"] == out["launch"]["task"] == "Finish the footer and the menu" + CONTEXT_SEPARATOR + "My own summary"
    assert len(set(out["refs"])) == 2


def test_the_option_the_person_chose_stays_when_the_chat_is_read_again():
    out = switch_scene(r"""
      const root = await open({ lang: "en", mode: "simple" });
      await openCard(root);
      await pickContext(root, "none");
      await put(root, "ns-switch-message", "Finish the footer");
      api.routes["POST " + STATUS_PATH + "/continue-link"] = refuseWith("chat_changed");
      click(sendCard(root));
      await waitUntil(() => Boolean(again(root)), 5000, "read again");
      click(again(root));
      await waitUntil(() => contextReads().length === 2 && cardRead(root), 5000, "the card read again");
    """ + show("card3(root)"))
    assert out["mode"] == "none" and out["preview"] is None


def test_escape_while_it_is_being_sent_keeps_the_card_whole():
    out = switch_scene(r"""
      const late = gated(refuseWith("internal", 500));
      const root = await open({ lang: "en", mode: "simple" });
      await openCard(root);
      await put(root, "ns-switch-message", "Finish the footer");
      api.routes["POST " + STATUS_PATH + "/continue-link"] = late;
      click(sendCard(root));
      await waitUntil(() => late.held.length === 1, 5000, "the open link POST");
      await escape(root);
      const during = Boolean(sw(root));
      late.release();
      await waitUntil(() => problems(root).length > 0, 5000, "the error");
    """ + show("{ during, title: byClass(root, 'ns-switch-title').textContent, card: card3(root), launches: launches().length }"))
    assert out["during"] is True and out["title"] == "Continue with Copilot" and out["launches"] == 0
    assert out["card"]["message"] == "Finish the footer" and out["card"]["send"] is False
    assert out["card"]["problems"] == ["The link to this chat could not be saved. Nothing was sent."]


# A chat just launched on this page, not one opened from its address. Its app and folder come from the task, not from the page.
LIVE = r"""
  const live = async ({ request = {}, limit = null, status = {} } = {}) => {
    twoApps();
    const root = await mount("en", "simple");
    await openExecutor(root, "codex_cli", "gpt-test");
    await ready(root, "Fix the page title");
    let id = "";
    let state = "submitted";
    const now = () => ({ task: { task_id: id, state, status: state, attempt: 1, sessions: [], routings: [{ created_at: iso(T0) }],
        attempts: [{ outcome: "submitted", created_at: iso(T0 + 60000) }], continuity: null },
      request: { executor_id: "codex_cli", model: "gpt-test", effort: null, folder_id: null, objective: "Fix the page title", ...request },
      latest_result: { summary: "Fixed.", attempt: 1, ref: "result://live/1" }, ...status });
    api.routes["POST /gui/api/executors/launch"] = (body) => {
      id = "gui-executor-" + body.launch_ref;
      const base = "/gui/api/executors/launch/" + id;
      api.routes["GET " + base] = () => reply(now());
      api.routes["GET /gui/api/tasks/" + id] = () => reply({ id, state, revision: 7, label: { key: "review" } });
      api.routes["POST " + base + "/continue-link"] = () => reply({ linked: true });
      api.routes["POST " + base + "/stop-waiting"] = () => reply({ state: "cancelled" });
      return reply({ task_id: id, launch: { outcome: "submitted" }, status: now(), limit });
    };
    submit(root);
    await waitUntil(() => Boolean(byClass(root, "ns-executor-tracking")), 5000, "the finished chat");
    await pause(120);
    api.routes["POST /gui/api/executors/launch"] = newTask("running");
    onContext(() => reply(contextOf()), "copilot_cli", "gpt-6-luna", "/gui/api/executors/launch/" + id);
    return { root, id, base: "/gui/api/executors/launch/" + id };
  };
"""


def live_scene(steps: str) -> dict:
    return switch_scene(LIVE + steps)


def test_a_chat_without_a_folder_does_not_take_the_folder_chosen_on_the_page_now():
    out = live_scene(r"""
      api.folders = [folder("f1", "Clinic", { permission: "write" })];
      const { root } = await live();
      await chooseRow(root, 1, "Clinic");
      await openCard(root);
      const facts = plainOf(byClass(root, "ns-switch-folder"));
      await put(root, "ns-switch-message", "Finish the footer");
      click(sendCard(root));
      await waitUntil(() => launches().length === 2, 5000, "the linked launch");
    """ + show("{ facts, body: launches()[1].body }"))
    assert "None: a new folder for this task" in out["facts"] and "Clinic" not in out["facts"]
    assert "folder_id" not in out["body"]


def test_a_chat_that_works_again_keeps_the_card_and_what_was_written():
    out = switch_scene(r"""
      const root = await open({ lang: "en", mode: "simple" });
      await openCard(root);
      await put(root, "ns-switch-message", "Finish the footer");
      await put(root, "ns-switch-preview", "My own summary");
      api.routes["POST " + STATUS_PATH + "/continue-link"] = refuseWith("chat_busy");
      onContext(() => reply(contextOf({ can_switch: { ok: false, reason: "running" } })));
      author.state = "running";
      click(sendCard(root));
      await waitUntil(() => Boolean(again(root)), 5000, "read again");
      const blocked = { card: card3(root), launches: launches().length };
      author.state = "submitted";
      onContext(() => reply(contextOf({ revision: 11 })));
      api.routes["POST " + STATUS_PATH + "/continue-link"] = () => reply({ linked: true });
      click(again(root));
      await waitUntil(() => cardRead(root) && !sendCard(root).disabled, 5000, "the free chat");
      const free = card3(root);
      click(sendCard(root));
      await waitUntil(() => launches().length === 1, 5000, "the launch");
    """ + show("{ blocked, free, link: linkPosts().at(-1).body }"))
    card = out["blocked"]["card"]
    assert card["problems"] == ["The app is working. Wait for it or stop it before switching."]
    assert card["message"] == "Finish the footer" and card["preview"] == "My own summary" and card["send"] is True
    assert out["blocked"]["launches"] == 0
    assert out["free"]["message"] == "Finish the footer" and out["free"]["preview"] == "My own summary" and out["free"]["problems"] == []
    assert out["link"]["expected_revision"] == 11


def test_a_chat_found_busy_when_the_card_opens_with_nothing_written_explains_it_next_to_the_pill():
    out = switch_scene(r"""
      const root = await open({ lang: "en", mode: "simple" });
      onContext(() => { author.state = "running"; return reply(contextOf({ can_switch: { ok: false, reason: "running" } })); });
      await pickModel(root);
      await waitUntil(() => Boolean(byClass(root, "ns-chat-choice-note")), 5000, "the note");
      await pause(80);
    """ + show("{ card: Boolean(sw(root)), note: plainOf(byClass(root, 'ns-chat-choice-note')) }"))
    assert out["card"] is False
    assert out["note"].startswith("The app is working. Wait for it or stop it before switching.")


def test_a_review_found_when_the_text_is_written_can_be_stopped_from_the_card_and_then_sent():
    out = switch_scene(r"""
      const root = await open({ lang: "en", mode: "simple" });
      await openCard(root);
      await put(root, "ns-switch-message", "Finish the footer");
      api.routes["POST " + STATUS_PATH + "/continue-link"] = refuseWith("chat_busy");
      onContext(() => reply(chain?.stop ? contextOf() : contextOf({ can_switch: { ok: false, reason: "chain_active" } })));
      chain = chainOf({ rounds: 1 });
      review = { task_id: REVIEWER, state: "running", executor_id: "copilot_cli", verdict: null };
      click(sendCard(root));
      await waitUntil(() => Boolean(sw(root) && allElements(sw(root)).find((node) => node.textContent.trim() === "Stop")), 5000, "stop in the card");
      const blocked = card3(root);
      click(allElements(sw(root)).find((node) => node.localName === "button" && node.textContent.trim() === "Stop"));
      await waitUntil(() => Boolean(buttonNamed(root, "Yes, stop")), 5000, "the question");
      click(buttonNamed(root, "Yes, stop"));
      await waitUntil(() => cardRead(root) && !sendCard(root).disabled, 5000, "the free chat");
    """ + show("{ blocked, free: card3(root), stops: stopPosts().length }"))
    assert out["blocked"]["problems"] == ["A review is in progress. Wait for it or stop it before switching."]
    assert out["blocked"]["message"] == out["free"]["message"] == "Finish the footer"
    assert out["free"]["problems"] == [] and out["stops"] == 1


@pytest.mark.parametrize("size", ["short", "long"])
def test_closing_the_card_gives_its_message_back_to_the_box_or_keeps_it_for_the_next_card(size):
    text = "Finish the footer" if size == "short" else "Finish the footer. " * 40
    out = switch_scene(r"""
      const root = await open({ lang: "en", mode: "simple" });
      await write(root, "the box");
      await openCard(root);
      const first = message(root);
      await put(root, "ns-switch-message", __TEXT__);
      await escape(root);
      const boxText = box(root).value;
      await openCard(root);
    """.replace("__TEXT__", json.dumps(text)) + show("{ first, boxText, second: message(root), posts: writes().length }"))
    assert out["first"] == "the box" and out["second"] == text and out["posts"] == 0
    assert out["boxText"] == (text if size == "short" else "the box")       # 500 characters at most in that box: never cut


def test_a_better_summary_writes_the_request_in_the_box_posts_nothing_and_loses_no_text():
    out = switch_scene(r"""
      const root = await open({ lang: "en", mode: "advanced" });
      author.sessions = true;
      await write(root, "from the box");
      await openCard(root);
      await put(root, "ns-switch-message", "Finish the footer");
      const button = buttonNamed(root, "Ask Codex for a better summary (uses one Codex turn)");
      click(button);
      await waitUntil(() => !sw(root) && Boolean(box(root)), 5000, "the box");
      const asked = box(root).value;
      await openCard(root);
      const back = message(root);
      await escape(root);
    """ + show("{ asked, back, after: box(root).value, posts: writes().length }"),
        before=r"""
      const readable = statusNow;
      api.routes["GET " + STATUS_PATH] = () => { const status = readable(); status.task.sessions = [{ session_id: "s1", executor_id: "codex_cli", readable: true }];
        return reply(status); };
    """)
    assert out["asked"].startswith("Summarize this chat for another app") and out["posts"] == 0
    assert out["back"] == "Finish the footer"
    assert out["after"] == out["asked"]


def test_the_card_opened_over_a_confirmation_takes_its_text_and_leaves_one_card():
    out = switch_scene(r"""
      workFolder = "f1";
      api.folders = [folder("f1", "Clinic", { permission: "write" })];
      const root = await open({ lang: "en", mode: "simple" });
      await say(root, "Fix the footer too");
      await waitUntil(() => Boolean(card(root)), 5000, "the confirmation");
      await openCard(root);
      const opened = { message: message(root), confirm: Boolean(card(root)), posts: writes().length };
      await escape(root);
    """ + show("{ opened, box: box(root).value, confirm: Boolean(card(root)) }"))
    assert out["opened"] == {"message": "Fix the footer too", "confirm": False, "posts": 0}
    assert out["box"] == "Fix the footer too" and out["confirm"] is False


def test_an_unreadable_chat_can_still_be_left_with_nothing_and_the_task_gives_the_revision():
    out = switch_scene(r"""
      onContext(() => reply({ detail: { code: "internal", message: "x", details: {} } }, 500));
      const root = await open({ lang: "en", mode: "simple" });
      await openCard(root);
      await put(root, "ns-switch-message", "Finish the footer");
      const read = { ...card3(root), summary: contextRadio(root, "summary").disabled, full: contextRadio(root, "full").disabled };
      click(sendCard(root));
      await waitUntil(() => launches().length === 1, 5000, "the launch");
    """ + show("{ read, link: linkPosts()[0].body, launch: launches()[0].body, waits: waits().length }"))
    assert out["read"]["mode"] == "none" and out["read"]["summary"] is True and out["read"]["full"] is True
    assert out["read"]["send"] is False and out["read"]["again"] is True
    assert "The previous chat could not be read." in out["read"]["problems"]
    assert out["link"]["mode"] == "none" and out["link"]["expected_revision"] == 7
    assert out["link"]["task"] == out["launch"]["task"] == "Finish the footer" and out["waits"] == 0


SEND_AND_HOLD = r"""
      onContext(() => reply(contextOf({ state: "paused", hold: { reason: "quota" } })));
      let newId = "";
      let state = "open";
      let release = null;
      const newReads = () => calls.filter((call) => call.method === "GET" && newId && call.path.endsWith(newId)).length;
      api.routes["POST /gui/api/executors/launch"] = (body) => {
        newId = "gui-executor-" + body.launch_ref;
        api.routes["GET /gui/api/executors/launch/" + newId] = () => (state === "none" ? refuse(404, "not_found") : reply({ task: { state } }));
        return new Promise((resolve) => { release = resolve; });
      };
      const root = await open({ lang: "en", mode: "simple" });
      await openCard(root);
      await put(root, "ns-switch-message", "Finish the footer");
      click(sendCard(root));
      await waitUntil(() => Boolean(release), 5000, "the open POST");
"""


@pytest.mark.parametrize("ending", ["works", "refused", "failed"])
def test_leaving_with_the_launch_open_closes_the_old_wait_only_if_the_new_app_works(ending):
    out = switch_scene(SEND_AND_HOLD + r"""
      render(null, root);
      location._hash = "#runs";
      await advance(4000);
      const early = { waits: waits().length, reads: newReads() };
      if (__ENDING__ === "works") state = "running";
      if (__ENDING__ === "failed") state = "failed";
      if (__ENDING__ === "refused") release(refuse(409, "executor_paused"));
      await pause(60);
      await advance(8000);
      const seen = { waits: waits().length, reads: newReads(), hash: location.hash };
      state = "running";
      await advance(12000);
      if (__ENDING__ !== "refused") release(reply({ task_id: newId, status: { task: { state: __ENDING__ === "failed" ? "failed" : "submitted" } } }));
      await pause(80);
    """.replace("__ENDING__", json.dumps(ending)) + show("{ early, seen, end: { waits: waits().length, reads: newReads(), hash: location.hash }, stop: waits()[0]?.body ?? null }"))
    assert out["early"] == {"waits": 0, "reads": 1}
    assert out["seen"]["waits"] == (1 if ending == "works" else 0)
    assert out["end"] == out["seen"]                                      # it stopped by itself, and the screen is the person's
    assert out["end"]["hash"] == "#runs"
    assert out["stop"] == ({"expected_revision": 7} if ending == "works" else None)


# A connection that is lost refuses nothing: the work may have begun, and a retry would be a second one.
@pytest.mark.parametrize("made", ["running", "open", "none"])
def test_a_connection_lost_while_it_is_sent_opens_the_new_chat_when_the_work_exists(made):
    out = switch_scene(SEND_AND_HOLD.replace("release = resolve; });", "release = () => reject(new TypeError('Failed to fetch')); });")
                       .replace("new Promise((resolve) =>", "new Promise((_, reject) =>") + r"""
      state = __MADE__;
      const from = location.hash;
      release();
      await waitUntil(() => location.hash !== from || problems(root).length > 0, 5000, "the new chat or the error");
      await pause(80);
    """.replace("__MADE__", json.dumps(made)) + show("{ moved: location.hash === '#new/exec/' + newId, card: card3(root), launches: launches().length, waits: waits().length }"))
    assert out["launches"] == 1 and out["moved"] is (made != "none") and out["waits"] == (1 if made == "running" else 0)
    if made == "none":
        assert out["card"]["message"] == "Finish the footer" and out["card"]["send"] is False and len(out["card"]["problems"]) == 1


# The first launch of a chat, with its POST open: the pill is on as before this card and, once the app works, it says why
# nothing changes there.
def test_the_first_launch_keeps_its_pill_on_and_says_why_the_app_does_not_change():
    out = switch_scene(r"""
      const root = await mount("en", "simple");
      await openExecutor(root, "codex_cli", "gpt-test");
      await ready(root, "Fix the page title");
      let id = "";
      let release = null;
      api.routes["POST /gui/api/executors/launch"] = (body) => {
        id = "gui-executor-" + body.launch_ref;
        api.routes["GET /gui/api/executors/launch/" + id] = () => reply({ task: { task_id: id, state: "running", sessions: [], attempts: [], routings: [] } });
        return new Promise((resolve) => { release = resolve; });
      };
      submit(root);
      await waitUntil(() => Boolean(release), 5000, "the open POST");
      await pause(60);
      const sent = executorPill(root).disabled;
      await advance(5000);
      await pause(60);
      const working = executorPill(root).disabled;
      click(executorPill(root));
      await pause(60);
      const said = plainOf(byClass(root, "ns-chat-choice-note"));
      const menu = menuOpen(root);
      release(reply({ task_id: id, launch: { outcome: "submitted" }, status: { task: { task_id: id, state: "submitted", sessions: [], attempts: [], routings: [] } } }));
      await waitUntil(() => Boolean(byClass(root, "ns-executor-tracking")), 5000, "the finished chat");
      await pause(120);
    """ + show("{ sent, working, said, menu, after: plainOf(byClass(root, 'ns-chat-choice-note')), reads: contextReads().length }"))
    assert not out["sent"] and not out["working"] and out["menu"] is False
    assert (out["said"] or "").startswith("The app is working.") and out["after"] is None and out["reads"] == 0


def test_the_read_of_the_chat_names_no_model_when_the_app_uses_its_own():
    out = switch_scene(r"""
      const root = document.createElement("div");
      const { switchContextPath } = await import(new URL("../js/chat-switch.js", __PREACT__));
    """ + show("{ own: switchContextPath('/x', { id: 'claude_cli', model: '' }), named: switchContextPath('/x', { id: 'copilot_cli', model: 'a b' }) }"))
    assert out == {"own": "/x/context?executor_id=claude_cli", "named": "/x/context?executor_id=copilot_cli&model=a%20b"}


@pytest.mark.parametrize("kind", ["reopened", "live"])
def test_a_late_refusal_after_the_app_works_changes_no_screen(kind):
    steps = r"""
      let newId = "";
      let release = null;
      const hold = (body) => { newId = "gui-executor-" + body.launch_ref;
        api.routes["GET /gui/api/executors/launch/" + newId] = () => reply({ task: { task_id: newId, state: "running", sessions: [], attempts: [], routings: [] },
          request: { executor_id: "copilot_cli", model: "gpt-6-luna" } });
        return new Promise((resolve) => { release = resolve; }); };
      const root = __KIND__ === "live" ? (await live()).root : await open({ lang: "en", mode: "simple" });
      const from = location.hash;
      api.routes["POST /gui/api/executors/launch"] = hold;
      await openCard(root);
      await put(root, "ns-switch-message", "Finish the footer");
      click(sendCard(root));
      await waitUntil(() => Boolean(release), 5000, "the open POST");
      await advance(4000);
      await waitUntil(() => location.hash === "#new/exec/" + newId, 5000, "the new chat");
      await pause(120);
      release(refuse(409, "executor_paused"));
      await pause(150);
    """.replace("__KIND__", json.dumps(kind))
    out = live_scene(steps + show("{ moved: from !== location.hash && location.hash.endsWith(newId), card: Boolean(sw(root)),"
                                  " alerts: alerts(root), links: linkPosts().length, waits: waits().length }"))
    assert out == {"moved": True, "card": False, "alerts": [], "links": 1, "waits": 0}


def test_the_same_app_and_model_is_said_and_the_note_leaves_with_the_menu_and_the_card():
    out = switch_scene(r"""
      const root = await open({ lang: "en", mode: "simple" });
      const noteText = () => plainOf(byClass(root, "ns-chat-choice-note"));
      await pickModel(root, "codex_cli", "gpt-test");
      await waitUntil(() => Boolean(noteText()), 5000, "the note");
      const said = noteText();
      const cards = Boolean(sw(root));
      await openMenuOf(root);
      await pause(60);
      const withMenu = noteText();
      await openCard(root);
    """ + show("{ said, cards, withMenu, withCard: noteText(), reads: contextReads().length }"))
    assert out["said"].startswith("This chat already uses that app and model.") and out["cards"] is False
    assert out["withMenu"] is None and out["withCard"] is None and out["reads"] == 1


def test_the_default_model_is_one_choice_however_it_is_written():
    out = switch_scene(r"""
      const { sameSwitchChoice } = await import(new URL("../js/chat-switch.js", __PREACT__));
      const root = document.createElement("div");
      const same = (one, other) => sameSwitchChoice({ executorId: "codex_cli", model: one }, { executorId: "codex_cli", model: other });
    """ + show("""{ default: [same("", null), same(null, undefined), same(undefined, "")], other: same("", "gpt-test"),
        app: sameSwitchChoice({ executorId: "a" }, { executorId: "b" }) }"""))
    assert out == {"default": [True, True, True], "other": False, "app": False}


@pytest.mark.parametrize("blocked", [True, False])
def test_the_buttons_of_the_limit_notice_open_the_switch_or_say_why_not(blocked):
    out = live_scene(r"""
      const blockedNow = __BLOCKED__;
      const { root } = await live({ limit: { code: "limit_reached", target: "codex_cli", resets_at: null, suggestions: ["copilot_cli"] },
        status: blockedNow ? { chain: chainOf({ rounds: 1 }), review: { task_id: REVIEWER, state: "running", executor_id: "copilot_cli", verdict: null } } : {} });
      await waitUntil(() => Boolean(buttonNamed(root, "Copilot")), 5000, "the suggestion");
      click(buttonNamed(root, "Copilot"));
      await pause(120);
      const first = { menu: menuOpen(root), note: plainOf(byClass(root, "ns-chat-choice-note")), pill: executorPill(root).textContent.trim(),
        where: whereFacts(root).text };
      let overCard = null;
      if (!blockedNow) {                       // with a card open the same button closes it, keeps its text and opens the menu
        await openCard(root);
        await put(root, "ns-switch-message", "Finish the footer");
        click(buttonNamed(root, "Copilot"));
        await waitUntil(() => menuOpen(root), 5000, "the menu over the card");
        overCard = { card: Boolean(sw(root)), box: box(root).value };
      }
    """.replace("__BLOCKED__", json.dumps(blocked)) + show("{ first, again: overCard, posts: writes().length }"))
    assert out["first"]["pill"] == "gpt-test" and out["first"]["where"].startswith("Where: Codex · gpt-test")     # still the chat's own app
    assert out["posts"] == 1                                                 # the first launch only
    if blocked:
        assert out["first"]["menu"] is False
        assert out["first"]["note"].startswith("A review is in progress. Wait for it or stop it before switching.")
    else:
        assert out["first"]["menu"] is True and out["first"]["note"] is None
        assert out["again"] == {"card": False, "box": "Finish the footer"}


@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_a_model_is_named_only_when_it_is_what_changes_or_in_advanced_mode(mode):
    out = switch_scene(r"""
      onContext(() => reply(contextOf()), "codex_cli", "gpt-other");
      const root = await open({ lang: "en", mode: __MODE__ });
      await openCard(root);
      const other = plainOf(byClass(root, "ns-switch-model"));
      await escape(root);
      await openCard(root, "codex_cli", "gpt-other");
    """.replace("__MODE__", json.dumps(mode)) + show("{ other, same: plainOf(byClass(root, 'ns-switch-model')) }"))
    assert out["same"] == "Model gpt-other"
    assert out["other"] == (None if mode == "simple" else "Model gpt-6-luna")


# The card alone, with the state a test gives it.
CARD = r"""
  const { ChatSwitchCard, openSwitchCard, joinSwitchRead } = await import(new URL("../js/chat-switch.js", __PREACT__));
  setLanguage("en");
  const drawCard = (card, props = {}) => { const root = document.createElement("div");
    render(html`<${ChatSwitchCard} card=${card} source="Codex" target="Claude" sameApp=${false} simple=${false} busy=${false}
      onChange=${() => {}} onSend=${() => {}} onClose=${() => {}} onReread=${() => {}} ...${props} />`, root);
    return root; };
  const stateOf = (target, message, read = {}) => joinSwitchRead(openSwitchCard(target, message),
    { context: contextOf(), folder: null, connection: null, ...read });
"""


def test_the_apps_default_model_is_said_in_words_and_copilot_without_a_model_is_not_sent():
    out = switch_scene(CARD + r"""
      const root = drawCard(stateOf({ id: "claude_cli", model: "", effort: "" }, "Finish the footer"));
      const copilot = drawCard(stateOf({ id: "copilot_cli", model: "", effort: "" }, "Finish the footer"));
      const button = (node) => allElements(node).find((item) => item.localName === "button" && item.textContent.trim() === "Send to Claude");
    """ + show("{ model: plainOf(byClass(root, 'ns-switch-model')), claude: button(root).disabled, copilot: button(copilot).disabled }"))
    assert out == {"model": "Model the app's default model", "claude": False, "copilot": True}


def test_the_menu_keeps_the_open_app_and_the_focus_when_the_apps_finish_loading():
    out = switch_scene(FOCUS + r"""
      const lateApps = gated(() => reply({ executors: api.executors }));
      const root = shownRoot = await open({ lang: "en", mode: "simple" });
      const connections = gated(() => reply({ connections: api.connections }));
      api.routes["GET /gui/api/connections"] = connections;
      api.routes["GET /gui/api/composer/executors"] = lateApps;
      click(executorPill(root));
      await waitUntil(() => connections.held.length === 1 && lateApps.held.length === 1, 5000, "both reads at once");
      const reading = plainOf(byId(root, "ns-executor-popover"));
      lateApps.release();
      await pause(80);
      connections.release();
      await waitUntil(() => appRow(root, "copilot_cli")?.getAttribute("aria-disabled") !== "true" && Boolean(appRow(root, "copilot_cli")), 5000, "the rows");
      click(appRow(root, "copilot_cli"));
      await waitUntil(() => Boolean(option(root, "model", "gpt-6-luna")), 5000, "the models");
      const kept = appRow(root, "copilot_cli");
      await pause(100);
    """ + show("{ reading, sameRow: kept === appRow(root, 'copilot_cli'), panel: Boolean(option(root, 'model', 'gpt-6-luna')) }"))
    assert "Checking app connections…" in out["reading"] and "No apps are connected." not in out["reading"]
    assert out["sameRow"] is True and out["panel"] is True


def test_a_menu_open_before_the_apps_are_read_is_never_drawn_again():
    out = switch_scene(FOCUS + r"""
      const root = shownRoot = await open({ lang: "en", mode: "simple" });
      const lateApps = gated(() => reply({ executors: api.executors }));
      api.routes["GET /gui/api/composer/executors"] = lateApps;
      click(executorPill(root));
      await waitUntil(() => Boolean(appRow(root, "copilot_cli")), 5000, "the rows without models");
      await waitUntil(() => document.activeElement === appRow(root, "codex_cli"), 5000, "the menu's own focus");
      const before = appRow(root, "copilot_cli");
      before.focus();
      lateApps.release();
      await waitUntil(() => appRow(root, "copilot_cli").getAttribute("aria-disabled") !== "true", 5000, "the models");
      await pause(80);
    """ + show("{ sameRow: before === appRow(root, 'copilot_cli'), focus: document.activeElement === before }"))
    assert out == {"sameRow": True, "focus": True}


def test_connections_that_cannot_be_read_are_told_and_read_again_the_next_time():
    out = switch_scene(r"""
      const root = await open({ lang: "en", mode: "simple" });
      api.routes["GET /gui/api/connections"] = () => reply({ detail: { code: "internal", message: "The apps could not be checked", details: {} } }, 500);
      await openMenuOf(root);
      await waitUntil(() => allElements(byId(root, "ns-executor-popover")).some((node) => node.getAttribute?.("role") === "alert"), 5000, "the failure");
      const failed = plainOf(byId(root, "ns-executor-popover"));
      delete api.routes["GET /gui/api/connections"];
      click(executorPill(root));
      await pause(60);
      await openMenuOf(root);
      await waitUntil(() => Boolean(appRow(root, "copilot_cli")), 5000, "the apps");
    """ + show("{ failed, later: plainOf(byId(root, 'ns-executor-popover')), alerts: alerts(root) }"))
    assert "No apps are connected." not in out["failed"]
    assert "Copilot" in out["later"] and out["alerts"] == []


@pytest.mark.parametrize("retired", [False, True])      # MOD-T11: the same when the model of the chat is gone from its app
def test_the_model_opens_the_card_with_the_nearest_level_and_the_one_picked_there_is_the_one_sent(retired):
    out = switch_scene(r"""
      api.executors = options("codex_cli", "copilot_cli").map((item) => ({ ...item, efforts: ["low", "high"],
        ...(__RETIRED__ && item.executor_id === "codex_cli" ? { models: item.models.filter((name) => name !== "gpt-test"), model_retired: ["gpt-test"] } : {}) }));
      onContext(() => reply(contextOf()), "copilot_cli", "gpt-6-mini");
      const root = await open({ lang: "en", mode: "advanced" });
      const { readEffort } = await import(new URL("../js/shell-state.js", __PREACT__));
      const now = () => ({ levels: cardLevels(root).map((node) => [node.getAttribute("data-value"), Boolean(node.checked)]),
        note: byClass(sw(root), "ns-effort-note").textContent, model: plainOf(byClass(root, "ns-switch-model")), message: message(root),
        kept: readEffort(), menu: menuOpen(root), reads: contextReads().length, posts: writes().length });
      await openCard(root, "copilot_cli", "gpt-6-mini");
      await put(root, "ns-switch-message", "Finish the footer");
      const first = now();
      click(cardLevel(root, "high"));
      await waitUntil(() => cardLevel(root, "high").checked, 5000, "the other level");
      await pause(60);
      const second = now();
      click(sendCard(root));
      await waitUntil(() => launches().length === 1, 5000, "the launch");
    """.replace("__RETIRED__", json.dumps(retired)) + show("{ first, second, link: linkPosts()[0].body.model, body: launches()[0].body }"))
    same = {"message": "Finish the footer", "menu": False, "reads": 1, "posts": 0}          # a level reads and sends nothing
    assert out["first"] == {"levels": [["low", True], ["high", False]], "note": "This model does not have Normal. It uses Low.",
                            "model": "Model gpt-6-mini · Low", "kept": "medium", **same}
    assert out["second"] == {"levels": [["low", False], ["high", True]], "note": "", "model": "Model gpt-6-mini · High", "kept": "high", **same}
    assert out["link"] == "gpt-6-mini" and out["body"]["model"] == "gpt-6-mini" and out["body"]["effort"] == "high"


AGY = r"""
  const agyRow = (warning) => ({ id: "antigravity_cli", enabled: true, available: true, ...(warning ? { warning } : {}),
    quota: { observed_at: iso(Date.now() - 3600000), windows: [{ window: "gemini_weekly", used_percent: 41 }, { window: "claude_gpt_weekly", used_percent: 12 }] } });
  const agyChoice = { executor_id: "antigravity_cli", available: true, efforts: [], models: ["gemini-3-pro-low", "gemini-3-pro-high", "claude-opus-5-low"] };
"""


@pytest.mark.parametrize("warning", [True, False])
def test_agy_can_be_chosen_with_its_quota_window_marked_and_its_warning_accepted_only_when_seen(warning):
    out = switch_scene(AGY + r"""
      api.connections = [codexRow, agyRow(__WARNING__ ? "Its quota may run out." : "")];
      api.executors = [...options("codex_cli"), agyChoice];
      onContext(() => reply(contextOf()), "antigravity_cli", "gemini-3-pro-low");       // the nearest level to Normal; the other is picked in the card
      const root = await open({ lang: "en", mode: "advanced" });
      await openCard(root, "antigravity_cli", "gemini-3-pro", "high");
      const quota = allElements(byClass(root, "ns-switch-quota")).filter((node) => node.localName === "dd").map((node) => node.textContent);
      const seen = reasons2(root);
      const opened = { model: plainOf(byClass(root, "ns-switch-model")), context: chosenContext(root), reads: contextReads().map((call) => call.path) };
      await put(root, "ns-switch-message", "Finish the footer");
      click(sendCard(root));
      await waitUntil(() => launches().length === 1, 5000, "the launch");
    """.replace("__WARNING__", json.dumps(warning)) + show("{ quota, seen, opened, own: contextPath('antigravity_cli', 'gemini-3-pro-low'), body: launches()[0].body }"),
        before="const reasons2 = (root) => allElements(byClass(root, 'ns-switch-card')).filter((node) => node.localName === 'li').map((node) => node.textContent);\n")
    marked = [line for line in out["quota"] if "41" in line]
    other = [line for line in out["quota"] if "12" in line]
    assert len(marked) == 1 and len(other) == 1 and "this chat" not in other[0]
    assert marked[0] != other[0] and out["quota"][-1].startswith("Measured")
    assert out["opened"] == {"model": "Model gemini-3-pro · High", "context": "summary", "reads": [out["own"]]}
    assert out["body"]["model"] == "gemini-3-pro-high" and out["body"]["effort"] is None
    assert out["body"].get("accept_quota_warning") is (True if warning else None)
    assert any("Antigravity" in line for line in out["seen"]) is warning


# --- the criteria of the card that the first round left without a test

def test_a_refused_launch_gives_everything_back_and_a_retry_has_its_own_reference():
    out = switch_scene(r"""
      onContext(() => reply(contextOf({ state: "paused", hold: { reason: "quota" } })));
      api.routes["POST /gui/api/executors/launch"] = () => refuse(409, "executor_paused");
      const root = await open({ lang: "en", mode: "simple" });
      await openCard(root);
      await put(root, "ns-switch-message", "Finish the footer");
      await put(root, "ns-switch-preview", "My own summary");
      const from = location.hash;
      click(sendCard(root));
      await waitUntil(() => problems(root).length > 0, 5000, "the refusal");
      await pause(60);
      const refused = { ...card3(root), stayed: location.hash === from, waits: waits().length };
      await advance(8000);
      api.routes["POST /gui/api/executors/launch"] = newTask("running");
      click(sendCard(root));
      await waitUntil(() => waits().length === 1, 5000, "the old wait");
      await pause(60);
    """ + show("{ refused, refs: launches().map((call) => call.body.launch_ref), linked: linkPosts().map((call) => call.body.launch_ref), waits: waits().length }"))
    refused = out["refused"]
    assert refused["message"] == "Finish the footer" and refused["preview"] == "My own summary" and refused["mode"] == "summary"
    assert refused["stayed"] is True and refused["waits"] == 0 and refused["send"] is False and len(refused["problems"]) == 1
    assert len(out["refs"]) == 2 and out["refs"][0] != out["refs"][1] and out["refs"] == out["linked"]


@pytest.mark.parametrize("case", ["working", "chain", "warning"])
def test_a_working_app_or_an_open_review_does_not_switch_and_says_why(case):
    out = switch_scene(r"""
      if (__CASE__ === "working") author.state = "running";
      if (__CASE__ !== "working") {
        chain = chainOf(__CASE__ === "warning" ? { step: "waiting_person", stop: "quota_warning", rounds: 1 } : { rounds: 1 });
        review = { task_id: REVIEWER, state: "running", executor_id: "copilot_cli", verdict: null };
      }
      const root = await open({ lang: "en", mode: "simple" });
      click(executorPill(root));
      await waitUntil(() => Boolean(byClass(root, "ns-chat-choice-note")), 5000, "the reason");
      const noteNode = () => byClass(root, "ns-chat-choice-note");
      const first = { note: plainOf(noteNode()), menu: Boolean(byId(root, "ns-executor-popover")),
        stop: allElements(noteNode()).some((node) => node.localName === "button" && node.textContent.trim() === "Stop") };
      let after = null;
      if (__CASE__ !== "working") {
        click(allElements(noteNode()).find((node) => node.localName === "button" && node.textContent.trim() === "Stop"));
        await waitUntil(() => Boolean(buttonNamed(root, "Yes, stop")), 5000, "the question");
        click(buttonNamed(root, "Yes, stop"));
        await waitUntil(() => Boolean(byId(root, "ns-executor-popover")), 5000, "the menu is back");
        await pause(60);
        const left = plainOf(noteNode());
        await openCard(root);                            // the stopped chain's reviewer still reads as working
        after = { left, reviewer: review.state, card: Boolean(sw(root)) };
      }
    """.replace("__CASE__", json.dumps(case)) + show("{ first, after, reads: contextReads().length }"))
    assert out["first"]["menu"] is False
    if case == "working":
        assert out["first"]["note"].startswith("The app is working.") and out["first"]["stop"] is False and out["reads"] == 0
    else:
        assert out["first"]["note"].startswith("A review is in progress.") and out["first"]["stop"] is True
        assert out["after"] == {"left": None, "reviewer": "running", "card": True}


@pytest.mark.parametrize("answer", ["keep", "stop_fails"])
def test_the_old_wait_is_the_persons_choice_and_a_failure_is_said_once_in_the_new_chat(answer):
    out = switch_scene(r"""
      onContext(() => reply(contextOf({ state: "paused", hold: { reason: "quota" } })));
      let newId = "";
      api.routes["POST /gui/api/executors/launch"] = (body) => { newId = "gui-executor-" + body.launch_ref;
        api.routes["GET /gui/api/executors/launch/" + newId] = () => reply({ task: { task_id: newId, state: "running", sessions: [], attempts: [], routings: [] },
          request: { executor_id: "copilot_cli", model: "gpt-6-luna" } });
        return reply({ task_id: newId, status: { task: { state: "running" } } }, 202); };
      api.routes["POST " + STATUS_PATH + "/stop-waiting"] = refuseWith("not_waiting_for_quota");
      let root = await open({ lang: "en", mode: "simple" });
      await openCard(root);
      const wait = (id) => allElements(sw(root)).find((node) => node.localName === "input" && (node.value || node.getAttribute("value")) === id);
      const asked = { text: sw(root).textContent.includes("Codex was waiting for its quota. What should it do?"), stop: wait("wait_stop").checked };
      if (__ANSWER__ === "keep") { wait("wait_keep").emit("change", { target: wait("wait_keep") }); await pause(60); }
      await put(root, "ns-switch-message", "Finish the footer");
      click(sendCard(root));
      await waitUntil(() => Boolean(newId) && location.hash.endsWith(newId), 5000, "the new chat");
      await pause(150);
      const first = alerts(root);                        // the screen that is now the new chat
      render(null, root);
      root = await reopen("#new/exec/" + newId, { lang: "en", mode: "simple" });
      await pause(150);
      const second = alerts(root);
    """.replace("__ANSWER__", json.dumps(answer)) + show("{ asked, first, second, waits: waits().length }"))
    assert out["asked"] == {"text": True, "stop": True} and out["second"] == []
    if answer == "keep":
        assert out["waits"] == 0 and out["first"] == []
    else:
        assert out["waits"] == 1
        assert out["first"] == ["The new chat started, but the previous one is still waiting for its quota."]


@pytest.mark.parametrize("case", ["write", "removed", "unread", "missing"])
def test_the_folder_of_the_card_is_the_one_of_now_and_without_it_nothing_is_sent(case):
    out = switch_scene(r"""
      workFolder = "f1";
      api.folders = [folder("f1", "Clinic", { permission: "read" })];
      const root = await open({ lang: "en", mode: "simple" });
      if (__CASE__ === "write") api.folders = [folder("f1", "Clinic", { permission: "write" })];
      if (__CASE__ === "removed") api.folders = [];
      if (__CASE__ === "missing") api.folders = [folder("f1", "Clinic", { available: false, unavailable_reason: "folder_missing" })];
      if (__CASE__ === "unread") api.routes["GET /gui/api/project-folders"] = () => reply({ detail: { code: "internal", message: "x", details: {} } }, 500);
      await openCard(root);
      await put(root, "ns-switch-message", "Finish the footer");
      const seen = { folder: plainOf(byClass(root, "ns-switch-folder")), text: plainOf(sw(root)), ...card3(root) };
      if (!sendCard(root).disabled) { click(sendCard(root)); await waitUntil(() => launches().length === 1, 5000, "the launch"); }
    """.replace("__CASE__", json.dumps(case)) + show("{ seen, body: launches()[0]?.body ?? null }"))
    seen = out["seen"]
    if case == "write":
        assert "The task can edit files in Clinic." in seen["text"] and out["body"]["folder_id"] == "f1"
        return
    assert out["body"] is None and seen["send"] is True and seen["again"] is True
    assert {"removed": "This folder is no longer in the list.", "unread": "The folder could not be read",
            "missing": "Clinic cannot be reached now"}[case] in seen["folder"]
    assert "can edit files" not in seen["text"]


def test_a_low_quota_of_the_new_app_is_a_reason_of_the_card():
    out = switch_scene(r"""
      api.connections = [codexRow, { ...copilotRow, quota: { windows: [{ window: "monthly", used_percent: 95 }] } }];
      const root = await open({ lang: "en", mode: "simple" });
      await openCard(root);
    """ + show("{ reasons: allElements(sw(root)).filter((node) => node.localName === 'li').map((node) => node.textContent) }"))
    assert len(out["reasons"]) == 1 and "95 % used" in out["reasons"][0]


def test_a_secret_that_waits_for_approval_opens_the_new_chat_and_leaves_the_old_wait():
    out = switch_scene(r"""
      onContext(() => reply(contextOf({ state: "paused", hold: { reason: "quota" } })));
      api.routes["POST /gui/api/executors/launch"] = (body) => reply({ task_id: "gui-executor-" + body.launch_ref,
        launch: { outcome: "secret_review_required" }, status: { task: { state: "paused" } } });
      const root = await open({ lang: "en", mode: "simple" });
      await openCard(root);
      await put(root, "ns-switch-message", "Finish the footer");
      click(sendCard(root));
      await waitUntil(() => launches().length === 1 && location.hash.endsWith(launches()[0].body.launch_ref), 5000, "the new chat");
      await advance(8000);
    """ + show("{ waits: waits().length, launches: launches().length }"))
    assert out == {"waits": 0, "launches": 1}


def test_a_message_and_a_summary_too_long_together_are_not_sent_until_one_is_shorter():
    out = switch_scene(r"""
      onContext(() => reply(contextOf({ summary: { text: "s".repeat(2500), tokens_estimated: 780, left_out: {} }, full: { text: "f".repeat(9000), tokens_estimated: 2800 } })));
      const root = await open({ lang: "en", mode: "simple" });
      await openCard(root);
      await put(root, "ns-switch-message", "m".repeat(2000));
      const long = card3(root);
      await put(root, "ns-switch-preview", "s".repeat(1000));
    """ + show("{ long: { ...long, preview: long.preview.length }, short: { ...card3(root), preview: 0, message: 0 }, full: contextRadio(root, 'full').disabled }"))
    used = 2000 + len(CONTEXT_SEPARATOR) + 2500
    assert out["long"]["send"] is True and out["long"]["mode"] == "summary" and out["long"]["preview"] == 2500
    assert out["long"]["problems"] == [f"Your message and the context are too long together ({used} of 4000)."]
    assert out["short"]["send"] is False and out["short"]["problems"] == [] and out["full"] is True


def test_the_text_of_the_chat_is_shown_as_text_and_the_covered_keys_are_told():
    out = switch_scene(r"""
      const nasty = "<img src=x onerror=alert(1)> <b>bold</b> [secret covered]";
      onContext(() => reply(contextOf({ masked: 2, summary: { text: nasty, tokens_estimated: 20, left_out: { files: 3 } } })));
      const root = await open({ lang: "en", mode: "simple" });
      await openCard(root);
      await put(root, "ns-switch-message", "<script>x</script>");
      const tags = allElements(sw(root)).map((node) => node.localName);
    """ + show("{ exact: byClass(root, 'ns-switch-exact').textContent, preview: preview(root), tags, text: sw(root).textContent }"))
    assert out["exact"] == "<script>x</script>" + CONTEXT_SEPARATOR + out["preview"]
    assert out["preview"].startswith("<img src=x") and not {"img", "b", "script"} & set(out["tags"])
    assert "I found 2 possible keys and covered them." in out["text"] and "Some parts were left out of the summary." in out["text"]


def test_the_honest_sentence_stays_with_the_three_options_and_the_card_says_what_is_sent():
    out = switch_scene(r"""
      const root = await open({ lang: "en", mode: "simple" });
      await openCard(root);
      await put(root, "ns-switch-message", "Finish the footer");
      const seen = {};
      for (const id of ["summary", "full", "none"]) { await pickContext(root, id);
        seen[id] = { honest: sw(root).textContent.includes("Copilot does not remember what Codex did."), exact: byClass(root, "ns-switch-exact").textContent }; }
      const more = sw(root).textContent.includes("About 9 times more");
      click(sendCard(root));
      await waitUntil(() => launches().length === 1, 5000, "the launch");
    """ + show("{ seen, more, link: linkPosts()[0].body, launch: launches()[0].body.task }"))
    assert all(item["honest"] for item in out["seen"].values()) and out["more"] is True
    assert out["seen"]["summary"]["exact"] == "Finish the footer" + CONTEXT_SEPARATOR + "Goal: the page title."
    assert out["seen"]["full"]["exact"].endswith("Codex: Done")
    assert out["seen"]["none"]["exact"] == out["link"]["task"] == out["launch"] == "Finish the footer"
    assert out["link"]["message_chars"] == len("Finish the footer") and out["link"]["mode"] == "none"


def test_data_that_cannot_leave_ends_with_nothing_as_the_only_option():
    out = switch_scene(r"""
      const root = await open({ lang: "en", mode: "simple" });
      await openCard(root);
      await put(root, "ns-switch-message", "Finish the footer");
      api.routes["POST " + STATUS_PATH + "/continue-link"] = refuseWith("data_not_allowed");
      onContext(() => reply(contextOf({ can_switch: { ok: false, reason: "data_not_allowed" }, summary: null, full: null })));
      click(sendCard(root));
      await waitUntil(() => contextReads().length === 2 && cardRead(root), 5000, "the second read");
    """ + show("{ ...card3(root), summary: contextRadio(root, 'summary').disabled, launches: launches().length }"))
    assert out["mode"] == "none" and out["summary"] is True and out["send"] is False and out["launches"] == 0
    assert out["message"] == "Finish the footer"
    assert out["problems"] == ["The data in this chat cannot be sent to that model."]


def test_starting_over_with_the_card_open_leaves_no_card_and_no_old_text():
    out = live_scene(r"""
      const { root } = await live();
      await openCard(root);
      await put(root, "ns-switch-message", "Finish the footer");
      click(buttonNamed(root, t("chat_switch.plus_clear")));
      await pause(150);
    """ + show("{ card: Boolean(sw(root)), box: box(root)?.value ?? null, chat: Boolean(byClass(root, 'ns-executor-tracking')) }"))
    assert out == {"card": False, "box": "", "chat": False}


def test_the_radios_of_the_card_are_plain_radios_with_their_own_help():
    source = (JS / "chat-switch.js").read_text(encoding="utf-8")
    assert "type=${" not in source
    radios = re.findall(r'<input type="radio"[^`]*?/>', source)
    assert len(radios) == 2 and all("helpFor(" in radio for radio in radios)


# --- the real server: the page's own bodies, over the network ---------------------------------------------------------

def quota_wait(world):
    """The author's finished chat (tests/test_gui5_t68.py) as one that waits for its quota."""
    store = world.services.tasks.store
    with store.transaction() as conn:
        store.update_task(conn, AUTHOR, expected_revision=store.get_task(AUTHOR, conn=conn)["revision"], state="paused",
                          execution={"continuity": {"hold": {"reason": "plan_limit", "executor_id": "codex_cli",
                                                            "reset_at": None, "open_ended": True}}})


@pytest.mark.parametrize("mode", ["summary", "full", "none"])
def test_the_real_server_takes_every_body_of_the_page_and_ends_the_old_wait(agy, live, tmp_path, mode):  # noqa: F811
    message, summary = "\n  \U0001f600 Finish the footer \U0001f469\u200d\U0001f4bb \n ", " My own summary \U0001f600 \n\ufeff"
    server = live()
    quota_wait(agy)
    # Without `previous_chat_max` the page sends one text, as with an older server; the context apart is in test_chat_switch_full.py.
    out = live_chat(server, "{" + SWITCH + r"""
      const wholeFetch = globalThis.fetch;
      globalThis.fetch = async (path, options) => { const answer = await wholeFetch(path, options);
        if (!path.includes("/context?")) return answer;
        const { previous_chat_max: _, ...data } = await answer.json();
        return { ok: answer.ok, status: answer.status, json: async () => data }; };
      const root = await open({ lang: "en", mode: "simple" });
      await openCard(root, "antigravity_cli", "gemini-4-hydrogen", "high");
      await put(root, "ns-switch-message", __MESSAGE__);
      await pickContext(root, __MODE__);
      if (__MODE__ === "summary") await put(root, "ns-switch-preview", __SUMMARY__);
      const shown = byClass(root, "ns-switch-exact").textContent;
      const read = calls.find((call) => call.path.includes("/context?"));
      click(sendCard(root));
      await waitPage(() => location.hash.includes("gui-executor-") && !location.hash.endsWith(TASK_ID), "the new chat");
      const posts = calls.filter((call) => call.method === "POST" && !call.path.includes("/approvals/"));
    """.replace("__MESSAGE__", json.dumps(message)).replace("__MODE__", json.dumps(mode))
                    .replace("__SUMMARY__", json.dumps(summary)) + show("{ shown, read: read.status, hash: location.hash, posts, alerts: alerts(root) }") + "}", tmp_path)
    assert out["errors"] == [] and out["alerts"] == [] and out["read"] == 200
    link, asked, launch, stop = out["posts"]                       # the launch is posted again after its one-use click
    assert [link["status"], asked["status"], launch["status"], stop["status"]] == [200, 409, 200, 200], out["posts"]
    assert launch["body"] == {**asked["body"], "approval_id": launch["body"]["approval_id"]}
    assert link["body"]["task"] == launch["body"]["task"] and link["body"]["mode"] == mode
    assert link["body"]["model"] == launch["body"]["model"] == "gemini-4-hydrogen-high" and launch["body"]["effort"] is None
    new_id = "gui-executor-" + link["body"]["launch_ref"]
    assert out["hash"].endswith(new_id)
    saved = agy.services.tasks.get_task(new_id)["objective"]
    assert saved == link["body"]["task"] and saved == out["shown"].strip().rstrip("\ufeff").strip()
    rows = agy.client.get("/gui/api/executors/launch-links", headers=agy.auth).json()["links"]
    assert [(row["old_task_id"], row["new_task_id"], row["mode"], row["old_wait"]) for row in rows] == [(AUTHOR, new_id, mode, "stopped")]
    sent = saved.encode("utf-16-le")[:rows[0]["message_chars"] * 2].decode("utf-16-le")
    assert sent == message.strip() and saved[len(sent):].startswith(CONTEXT_SEPARATOR) is (mode != "none")


# The real card with everything it can show at once, in the real style sheets.
EDGE_PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>t64</title><link rel="stylesheet" href="/app.css"><link rel="stylesheet" href="/new-session.css"></head>
<body><div class="app"><main class="content"><div class="ns ns-single" id="root"></div></main></div><script type="module">
  import { render, html } from "/vendor/htm-preact-standalone.module.js";
  import { setLanguage } from "/js/i18n.js";
  import { ChatSwitchCard, joinSwitchRead, openSwitchCard } from "/js/chat-switch.js";
  import { effortLabel, effortNote } from "/js/new-session-model.js";
  const long = ("Goal: the page of https://example.test/" + "a".repeat(160) + "\nDone: the title and D:\\Projects\\" + "b".repeat(90) + ".\n").repeat(9).slice(0, 2500);
  const context = { revision: 7, can_switch: { ok: true }, summary: { text: long, tokens_estimated: 780, left_out: { files: 2 } },
    full: { text: long.repeat(4), tokens_estimated: 3100 }, masked: 2, hold: { reason: "quota" } };
  const connection = { id: "copilot_cli", warning: "", quota: { observed_at: new Date(Date.now() - 7200000).toISOString(), windows: [{ window: "monthly", used_percent: 95 }] } };
  const folder = { id: "f1", name: "Clinic-" + "c".repeat(60), path: "D:\\Clinic", permission: "write", available: true };
  const base = openSwitchCard({ id: "copilot_cli", model: "gpt-6-luna", effort: "high" }, "Finish the footer");
  const whole = joinSwitchRead(base, { context, folder, connection });
  const levels = { efforts: ["low", "medium", "high", "xhigh", "max", "ultra"].map((value) => ({ value, label: effortLabel(value), checked: value === "ultra" })),
    note: effortNote({ levels: ["low", "ultra"], used: "ultra", wanted: "ultra" }) };
  const cards = { whole, problem: { ...whole, message: "m".repeat(2000), blocked: "chain_active" }, reading: base,
    unread: joinSwitchRead(base, { context: { revision: 7, unread: true, summary: null, full: null }, folder: { id: "f1", removed: true, available: false }, connection: null }) };
  window.draw = (lang, name) => { setLanguage(lang); const root = document.getElementById("root"); render(null, root);
    render(html`<${ChatSwitchCard} card=${cards[name]} source="Antigravity (agy)" target="Copilot" sameApp=${false} simple=${false} busy=${false} levels=${levels}
      onChange=${() => {}} onEffort=${() => {}} onSend=${() => {}} onClose=${() => {}} onReread=${() => {}} onBetterSummary=${() => {}} />`, root); };
  const rgb = (text) => { const found = /rgba?\(([^)]+)\)/.exec(text); const [r, g, b, a = 1] = found[1].split(/[ ,/]+/).filter(Boolean).map(Number); return [r, g, b, a]; };
  const behind = (node) => { for (let at = node; at; at = at.parentElement) { const color = rgb(getComputedStyle(at).backgroundColor); if (color[3] === 1) return color; } return [255, 255, 255, 1]; };
  const light = ([r, g, b]) => { const [x, y, z] = [r, g, b].map((v) => { const c = v / 255; return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; }); return 0.2126 * x + 0.7152 * y + 0.0722 * z; };
  const ratio = (one, other) => { const [a, b] = [light(one), light(other)]; return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05); };
  window.measure = () => {
    const card = document.querySelector(".ns-switch-card");
    const shown = (node) => node.getClientRects().length > 0 && getComputedStyle(node).visibility !== "hidden";
    const words = [...card.querySelectorAll("*"), card].filter((node) => shown(node) && !node.closest(":disabled")
      && (node.localName === "textarea" || [...node.childNodes].some((item) => item.nodeType === 3 && item.data.trim())));
    const box = (node) => node.getBoundingClientRect();
    return { scroll: document.documentElement.scrollWidth - innerWidth, inner: card.scrollWidth - card.clientWidth, viewport: innerWidth,
      dark: matchMedia("(prefers-color-scheme: dark)").matches, words: words.length,
      text: words.map((node) => [node.localName + "." + node.className, ratio(rgb(getComputedStyle(node).color), behind(node))]).filter((item) => item[1] < 4.5),
      borders: [card, ...card.querySelectorAll("fieldset:not(.ns-effort), textarea")].map((node) => [node.localName, ratio(rgb(getComputedStyle(node).borderTopColor), behind(node === card ? card.parentElement : node.parentElement)), parseFloat(getComputedStyle(node).borderTopWidth)]),
      targets: [...card.querySelectorAll("label.ns-switch-option, .ns-effort label, button.btn, textarea")].map((node) => [node.localName, box(node).height]),
      radios: [...card.querySelectorAll('input[type="radio"]')].map((node) => box(node).width),
      beside: [...card.querySelectorAll(".ns-switch-option")].map((row) => { const dot = box(row.querySelector("input")); const line = document.createRange();
        line.selectNodeContents(row.querySelector("strong") || row.querySelector("span")); const first = line.getClientRects()[0];
        return { left: first.left - dot.right, down: Math.abs((first.top + first.bottom) / 2 - (dot.top + dot.bottom) / 2), wide: box(row).right - first.left }; }),
      levels: [...card.querySelectorAll(".ns-effort input")].map((node) => [node.dataset.value, node.checked]), note: card.querySelector(".ns-effort-note")?.textContent,
      preview: document.querySelector("#ns-switch-preview")?.value.length ?? 0,
      heights: [...card.querySelectorAll("textarea, .ns-switch-exact")].map((node) => box(node).height) };
  };
  window.ready = true;
</script></body></html>"""


@needs_edge
def test_the_real_card_fits_a_phone_and_keeps_its_contrast_in_light_and_dark(tmp_path):
    class Handler(http.server.SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"   # one connection for many files, as in CI-T16: with one per file Edge can lose one

        def guess_type(self, path):
            return {".js": "text/javascript", ".css": "text/css"}.get(Path(str(path)).suffix.lower()) or super().guess_type(path)

        def do_GET(self):
            if self.path.split("?")[0] != "/t64.html":
                return super().do_GET()
            body = EDGE_PAGE.encode("utf-8")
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
        cases = run_edge(r"""
          await resize(390, 844);
          for (const width of [390, 1280]) for (const scheme of ["light", "dark"]) {
            await resize(width, 844);
            await send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-color-scheme", value: scheme }] });
            await send("Page.navigate", { url: "__URL__?" + width + scheme });
            for (let i = 0; !(await evaluate(`window.ready === true && document.readyState === "complete" && __STYLES_IN__ && location.search === "?${width}${scheme}"`)); i++) {
              if (i > 1200) throw new Error("the page did not load");
              await new Promise((resolve) => setTimeout(resolve, 25));
            }
            for (const lang of ["en", "es"]) for (const name of ["whole", "problem", "reading", "unread"]) {
              await evaluate(`draw("${lang}", "${name}")`);
              cases.push({ width, scheme, lang, name, ...(await evaluate("measure()")) });
            }
          }
        """.replace("__URL__", f"http://127.0.0.1:{server.server_port}/t64.html").replace("__STYLES_IN__", STYLES_IN_JS), tmp_path)
    finally:
        server.shutdown()
        server.server_close()
    assert len(cases) == 32
    for case in cases:
        where = (case["width"], case["scheme"], case["lang"], case["name"])
        assert case["dark"] is (case["scheme"] == "dark") and case["viewport"] == case["width"], where
        assert case["scroll"] <= 0 and case["inner"] <= 0 and case["words"] >= 6, where
        assert case["text"] == [], where
        assert all(ratio >= 3 and width >= 1 for _, ratio, width in case["borders"]), (where, case["borders"])
        assert all(height >= 44 for _, height in case["targets"]), (where, case["targets"])
        assert all(height <= 220 for height in case["heights"]), (where, case["heights"])   # long texts scroll inside
        assert all(0 <= row["left"] <= 24 and row["down"] <= 8 and row["wide"] >= 150 for row in case["beside"]), (where, case["beside"])
        if case["name"] == "whole":
            assert case["preview"] == 2500 and len(case["radios"]) == 5 + 6 and min(case["radios"]) >= 13, where
        assert case["levels"] == [[level, level == "ultra"] for level in ("low", "medium", "high", "xhigh", "max", "ultra")] and case["note"], where
