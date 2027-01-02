# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""OFA-T19A: a job of an office that an app writes reads as a chat on its own screen (simple mode).

The page (``js/thread.js`` with ``js/office-step.js``) is drawn in Node with a small DOM against a double of the server whose
answers have the shape of the real ones; one test draws it in Edge at 1280 and 375 px. No app and no model is called."""
from __future__ import annotations

import functools
import http.server
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

from edge_gate import EDGE, EDGE_CLOSE_JS, STYLES_IN_JS, EdgeServer, needs_edge
from multiagent.gui import STATIC_DIR
from test_ofa_t15 import approved, waiting, world  # noqa: F401
from tests.test_gui9_launch import DOM_PRELUDE

JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
PATHS = {"__PREACT__": STATIC_DIR / "vendor" / "htm-preact-standalone.module.js", "__I18N__": JS / "i18n.js",
         "__MODE__": JS / "gui-mode.js", "__THREAD__": JS / "thread.js", "__STEP__": JS / "office-step.js",
         "__MODEL__": JS / "office-step-model.js", "__THREAD_MODEL__": JS / "thread-model.js", "__CARDS__": JS / "thread-cards.js",
         "__TEXT__": JS / "text.js", "__DETAIL__": JS / "run-detail.js"}
REASONS = ["area_protected", "level_required", "permission_required", "step_not_supported", "area_too_long", "request_too_long",
           "secret_in_text", "app_running", "app_unavailable", "limit_reached", "app_folder_configured", "app_needs_git",
           "waiting_turn", "timeout", "invalid_output", "answer_too_long", "run_changed", "user_click_required", "bundle_scan_pending", "bundle_scan_running",
           "bundle_scan_blocked", "low_quota"]

# The double of the server, used by Node and by Edge: one run of one office area, with the answers of the real routes
# (threads_api.build_thread, runs.run_view and the app-step routes).
SERVER_JS = r"""
  const makeServer = (cfg) => {
    const s = { office: true, status: "waiting_human", reason: "execute_step", step: "write_draft", attempt: 1, texts: [], changes: [], app: { state: "idle" },
      past: [], next: null, pause: true, slow: null, slowChange: null, gate: null, policy: false, refuse: null, provider: null, broken: 0, posts: [], reads: [], asked: [],
      options: ["codex_cli", "antigravity_cli"].map((id) => ({ id, kind: "app", enabled: true, available: true, selectable: true, models: ["one"] })), level: "non_sensitive", allowed: true, support: {}, area: "Redacción clara", request: "Explica en dos frases qué es un punto de acceso Wi-Fi", ...cfg };
    const reply = (payload, status = 200) => ({ ok: status < 300, status, json: async () => JSON.parse(JSON.stringify(payload)) });
    const fail = (status, code, details = {}) => reply({ detail: { code, message: "raw server text", details } }, status);
    const waiting = () => (s.status === "waiting_human" ? { reason: s.reason, step_id: s.step, attempt: s.attempt } : null);
    const dataOf = (text) => text.data || { title: text.title, content: text.content };
    const ended = () => ["completed", "cancelled", "failed", "rejected"].includes(s.status);
    const steps = () => [...s.past.map((item) => ({ id: item.step_id, state: "done", attempts: 1 })),
      { id: s.step, state: s.status === "completed" ? "done" : s.status === "running" ? "running" : s.reason === "review" ? "waiting_review" : "waiting_human", attempts: s.attempt },
      ...(s.next ? [{ id: s.next, state: "pending", attempts: 0 }] : [])];
    const thread = () => {
      const entries = [{ seq: 1, kind: "user_message", message_id: "initial:run-1:1", message_kind: "initial", text: s.request },
        { seq: 1, kind: "launched", text: "Started draft", workflow_id: "draft", project_name: "Pilot", has_request: true,
          conversation_title: s.office ? "Equipo web · " + s.area : "Pilot", workflow_title: "Write a draft",
          office_title: s.office ? "Equipo web" : null, area_title: s.office ? s.area : null, project_id: null, project_title: null }];
      const wait = (seq, reason, attempt, step) => {
        const now = waiting(); const live = now && now.reason === reason && now.step_id === step && now.attempt === attempt;
        entries.push({ seq, kind: "waiting", text: "Waiting: " + reason, reason, step_id: step, step_title: "A draft", attempt,
          decision: live ? { type: reason, step_id: step, attempt, actions: reason === "review" ? ["approve", "changes", "reject"] : ["human-submit", "reject"] } : null }); };
      const part = (at, step, n, text) => {
        const now = waiting();
        if (text || (now?.reason === "execute_step" && now.step_id === step && now.attempt === n)) wait(at, "execute_step", n, step);
        if (!text) return;
        entries.push({ seq: at + 2, kind: "step", text: step + " completed", step_id: step, step_title: "A draft",
          area_title: s.office ? s.area : null, actor_label: text.model, attempt: n, status: "completed", executor: { kind: text.kind || "human", provider: text.provider, model: text.model },
          ...(text.app_notes ? { app_notes: text.app_notes, app_notes_raw: text.app_notes_raw } : {}) });
        if (s.pause) wait(at + 3, "review", n, step);
      };
      s.past.forEach((item, at) => part((at + 1) * 10, item.step_id, 1, item));
      for (let n = 1; n <= s.attempt; n += 1) part((s.past.length + n) * 10, s.step, n, s.texts[n - 1]);
      if (ended()) {
        const last = s.texts.at(-1);
        entries.push({ seq: 900, kind: "final", text: "Run " + s.status, status: s.status, error: "",
          output: s.status !== "completed" || !last ? null : last.data || { title: last.title, content: last.content.slice(0, 2000) } }); }
      const cursor = entries.at(-1).seq;
      return { run_id: "run-1", status: s.status, cursor, stream_cursor: cursor, entries, steps: steps() };
    };
    const view = () => ({ id: "run-1", workflow_id: "draft", bundle: s.office ? "equipo-web__redaccion-clara" : null, project_name: "Pilot", status: s.status,
      terminal: ended(), cancel_requested: false, waiting: waiting(), limit: null,
      steps: steps(), counters: { model_calls: 0, max_model_calls: 3 }, inputs: {},
      pending_human: waiting()?.reason === "execute_step" ? { step_id: s.step, attempt: s.attempt, expected_contract: "Draft" } : null,
      history: s.changes.map((feedback, n) => ({ seq: (s.past.length + n + 1) * 10 + 5, step_id: s.step, attempt: n + 1, actor: "operator", kind: "changes_requested", feedback })),
      artifacts: [...s.past.map((item) => [item, item.step_id, 1, true]), ...s.texts.map((text, n) => [text, s.step, n + 1, s.status === "completed" && n === s.texts.length - 1])]
        .map(([text, step_id, attempt, approved]) => ({ step_id, attempt, kind: "Draft", approved, created_at: "2026-12-28T17:00:00+00:00", data: dataOf(text) })) });
    // This step is approved and the run goes on with the next one: its attempts start at 1 again.
    s.move = (step) => { s.past.push({ ...s.texts.at(-1), step_id: s.step }); Object.assign(s, { step, next: null, attempt: 1, texts: [], changes: [], reason: "execute_step" }); };
    // As the server says it: working and failed only while the run waits for that text, delivered also when the run ended; of a run that was cancelled, which app it stopped.
    const status = () => { const now = waiting(), step = s.app.step_id || s.step, here = now?.step_id === step && now.attempt === s.app.attempt;
      const same = s.app.state === "delivered" ? s.status === "completed" || here : s.status === "cancelled" ? Boolean(s.app.stopped) : now?.reason === "execute_step" && here;
      return same ? { needs_info: false, reason: "", ...s.app, step_id: step } : { state: "idle", executor_id: null, model: null, step_id: null, attempt: null, started_at: null, reason: "", needs_info: false }; };
    s.deliver = (title, content, more = {}) => { s.texts[s.attempt - 1] = { title, content, provider: "app:codex_cli", model: "gpt-6-luna" };
      if (s.pause) s.reason = "review"; else s.status = "completed";
      s.app = { ...s.app, state: "delivered", ...more };
      const open = s.gate; s.gate = null; open?.({ reason: "", executor_id: "codex_cli", model: "gpt-6-luna", needs_info: Boolean(more.needs_info), run: view() }); };
    s.fail = (reason, more = {}) => { s.app = { ...s.app, state: "failed", reason, ...more };
      const open = s.gate; s.gate = null; open?.({ reason, executor_id: "codex_cli", model: "gpt-6-luna", ...more }); };
    s.fetch = async (path, options = {}) => {
      const url = String(path).split("?")[0], method = options.method || "GET", body = options.body ? JSON.parse(options.body) : null;
      if (s.down) throw new TypeError("down");
      if (method === "GET") s.reads.push(url); else s.posts.push([url.replace("/gui/api/", ""), body]);
      if (url.startsWith("/gui/api/stream")) return reply({}, 400);
      if (url === "/gui/api/inbox/policy") return reply({ enabled: s.policy, reason: "" });
      if (url === "/gui/api/threads/runs/run-1") return reply(thread());
      if (url === "/gui/api/runs/run-1") return reply(view());
      if (url === "/gui/api/runs/run-1/document") return s.status === "completed" ? reply({ markdown: "# " + s.texts.at(-1).title + "\n\n" + s.texts.at(-1).content, filename: "texto.md" }) : fail(409, "invalid_state", { reason: "run_not_completed" });
      if (url === "/gui/api/runs/run-1/human-next") return reply({ step_id: s.step, attempt: s.attempt, prompt: "Write it", prompt_id: "draft", prompt_version: "1", expected_schema: {}, prompt_sha256: "x" });
      if (url === "/gui/api/approvals/ap-1/challenge") return s.noSession ? fail(409, "invalid_state", { reason: "user_click_required", cause: "missing_or_invalid_session" }) : reply({ code: "once", sha256: "f1" });
      if (url === "/gui/api/approvals/ap-1/decision") return reply({});
      if (url === "/gui/api/runs/run-1/app-step") {
        if (method === "GET" && s.slow) await s.slow;
        if (method === "GET" && s.broken) return fail(s.broken, "internal");
        if (method === "GET") return s.noStatus ? fail(404, "not_found") : reply(status());
        if (s.hold) return fail(409, s.hold, { location: "/gui/" });
        if (s.refuse && !body.accept_quota_warning) return reply({ reason: s.refuse, executor_id: body.executor_id, model: body.model, ...(s.refuseMore || {}) });
        if (!body.approval_id && s.checking) return new Promise((resolve, reject) => { s.cut = () => reject(new TypeError("cut")); });
        if (!body.approval_id) return fail(409, "invalid_state", { reason: "user_click_required", cause: "executor_launch_click", approval_id: "ap-1", sha256: "f1" });
        s.begin = () => { s.app = { state: "working", executor_id: body.executor_id, model: body.model, step_id: s.step, attempt: s.attempt, started_at: new Date(Date.now() - 45000).toISOString() }; };
        if (!s.measuring) s.begin();                 // else it still checks the installed apps: nothing to tell yet
        return new Promise((resolve, reject) => { s.gate = (answer) => resolve(reply(answer)); s.cut = () => reject(new TypeError("cut")); });
      }
      if (url === "/gui/api/runs/run-1/changes") { if (s.slowChange) await s.slowChange; s.changes.push(body.feedback); s.status = "queued"; const answer = view();
        setTimeout(() => { s.status = "waiting_human"; s.reason = "execute_step"; s.attempt += 1; }, 30); return reply(answer); }
      if (url === "/gui/api/composer/options") return s.noOptions ? fail(500, "internal") : reply({ options: s.options });
      if (url === "/gui/api/offices/equipo-web/privacy") return reply({ office: "equipo-web", areas: [{ id: "redaccion-clara", data_class: s.level, cloud: { allowed: s.allowed, source: "person" }, cloud_effective: s.level === "non_sensitive" && s.allowed }] });
      if (url === "/gui/api/app-step/support") { const query = Object.fromEntries(new URLSearchParams(String(path).split("?")[1])); s.asked.push(query);
        const reason = s.support[query.executor_id] || s.support.any || ""; return reply({ supported: !reason, step_id: s.step, reason }); }
      if (url === "/gui/api/runs/run-1/human-submit") { const data = JSON.parse(body.raw_response); s.texts[s.attempt - 1] = { ...data, provider: body.provider, model: body.model };
        if (s.pause) s.reason = "review"; else s.status = "completed"; return reply(view()); }
      if (url === "/gui/api/runs/run-1/approve") { if (s.next) { s.move(s.next); s.status = "running"; } else s.status = "completed"; return reply(view()); }
      if (url === "/gui/api/runs/run-1/cancel") { s.status = "cancelled"; if (s.app.state === "working") s.app = { ...s.app, state: "failed", reason: "run_changed", stopped: true }; return reply(view()); }
      if (url === "/gui/api/runs/run-1/reject") { s.status = "rejected"; return reply(view()); }
      throw new Error("Unexpected fetch: " + method + " " + url);
    };
    return s;
  };
"""

SETUP = DOM_PRELUDE + SERVER_JS + r"""
  const cfg = __CFG__;
  // Long waits (polls) run at once here; the short ones stay as they are.
  const realTimeout = globalThis.setTimeout, realInterval = globalThis.setInterval;
  const delays = new Set();
  const quick = (ms) => { delays.add(ms); return ms >= 400 ? 25 : ms; };
  globalThis.setTimeout = (run, ms = 0, ...rest) => realTimeout(run, quick(ms), ...rest);
  globalThis.setInterval = (run, ms = 0, ...rest) => realInterval(run, quick(ms), ...rest);
  let focused = null;
  FakeNode.prototype.focus = function focus() {
    if (this.disabled) return;
    focused = this;
    let off = false;                              // a control that is disabled loses the focus, as in a browser
    Object.defineProperty(this, "disabled", { configurable: true, get: () => off, set: (value) => { off = Boolean(value); if (off && focused === this) focused = null; } });
  };
  FakeNode.prototype.contains = function contains(node) { for (let at = node; at; at = at.parentNode) if (at === this) return true; return false; };
  const root = document.createElement("div");
  Object.defineProperty(document, "activeElement", { configurable: true, get: () => (focused && root.contains(focused) ? focused : document.body) });
  const seenBy = new Map();
  document.addEventListener = (type, run) => { if (!seenBy.has(type)) seenBy.set(type, new Set()); seenBy.get(type).add(run); };
  document.removeEventListener = (type, run) => { seenBy.get(type)?.delete(run); };
  document.hidden = false;
  document.scrollingElement = { scrollTop: 0, clientHeight: 100, scrollHeight: 100 };
  document.getElementById = (id) => allElements(root).find((node) => node.id === id) || null;
  globalThis.getComputedStyle = () => ({ overflowY: "visible" });
  const kept = new Map(Object.entries(cfg.storage || {}));   // what this browser keeps when the tab is closed
  const storageOf = (map) => ({ getItem: (key) => map.get(key) ?? null, setItem: (key, value) => { map.set(key, String(value)); }, removeItem: (key) => { map.delete(key); } });
  window.localStorage = storageOf(kept);
  globalThis.sessionStorage = window.sessionStorage = storageOf(new Map());   // the one of a tab that was opened now
  const copied = [];
  Object.defineProperty(globalThis, "navigator", { configurable: true, value: { language: "es", clipboard: { writeText: async (text) => { if (cfg.noClipboard) throw new Error("no"); copied.push(text); } } } });
  const ofThePage = new Map();   // what the page hears when it goes away
  globalThis.addEventListener = (type, run) => { ofThePage.set(type, run); };
  const { setLanguage, t } = await import(__I18N__);
  const { setCurrentMode } = await import(__MODE__);
  const { render, html } = await import(__PREACT__);
  const { RunThread } = await import(__THREAD__);
  const step = await import(__STEP__);
  setLanguage(cfg.language); setCurrentMode(cfg.mode);
  const server = makeServer(cfg.server);
  globalThis.fetch = server.fetch;
  const byClass = (name, scope = root) => allElements(scope).filter((node) => hasClass(node, name));
  const flat = (text) => text.replace(/\s+/g, " ").replace(/ ([:,.])/g, "$1").trim();
  // What a person sees: everything but the help blocks, what is folded and the line only a screen reader gets.
  const folded = (node) => node.localName === "details" && !node.open && node.getAttribute("open") === null;
  const seen = (node) => node.nodeType === 3 ? node.data : folded(node) ? node.childNodes.filter((n) => n.localName === "summary").map(seen).join(" ") : node.hidden || hasClass(node, "help-block") || hasClass(node, "sr-only") ? "" : node.childNodes.map(seen).join(" ");
  const read = (node = root) => node ? flat(seen(node)) : null;
  const buttons = () => allElements(root).filter((n) => ["button", "a"].includes(n.localName) && (hasClass(n, "btn") || hasClass(n, "office-step-link")) && !hasClass(n, "ns-send") && !hasClass(n, "shortcuts-menu-button")
    && !n.closestClass("shortcuts-list")).map(read);
  FakeNode.prototype.closestClass = function closestClass(name) { for (let at = this; at; at = at.parentNode) if (hasClass(at, name)) return true; return false; };
  const primary = () => allElements(root).filter((n) => n.localName === "button" && hasClass(n, "btn") && !hasClass(n, "secondary") && !hasClass(n, "text") && !hasClass(n, "ns-send")).map(read);
  const press = (text) => { const node = allElements(root).find((n) => n.localName === "button" && read(n) === text); if (!node) throw new Error("no button: " + text + " | " + read()); node.focus(); if (!node.disabled) node.emit("click", { target: node, currentTarget: node }); };
  const box = () => document.getElementById("thread-inbox-text");
  const write = async (text) => { box().value = text; box().emit("input", { target: box(), currentTarget: box() }); await settle(); };
  const sendButton = () => byClass("ns-send")[0];
  const enter = () => box().emit("keydown", { key: "Enter", target: box() });
  const settle = (ms = 40) => new Promise((resolve) => realTimeout(resolve, ms));
  const has = (text) => waitUntil(() => read().includes(text), 4000, text + " | " + read());
  const bubbles = () => byClass("thread-list").flatMap((list) => list.childNodes).filter((n) => hasClass(n, "thread-card")).map(read);
  const count = (text) => read().split(text).length - 1;
  const said = () => byClass("office-step-status").map((n) => [n.getAttribute("role"), n.textContent]);
  const show = async () => { render(html`<${RunThread} token="t" runId="run-1" />`, root); await waitUntil(() => byClass("thread-inbox").length > 0 && !read().includes(t("thread.loading_simple")), 4000, "the thread"); await settle(); };
  const start = () => step.startAppStep({ runId: "run-1", executorId: "codex_cli", model: "gpt-6-luna", token: "t" });
  const urls = () => server.posts.map(([url]) => url);
  const done = (value) => process.stdout.write(JSON.stringify({ ...value, storage: Object.fromEntries([...kept].filter(([key]) => key === "multiagent.gui.office_step")), left: [seenBy.get("visibilitychange")?.size || 0] }) + "\n", () => process.exit(0));
"""


def run_node(script: str) -> dict:
    for name, path in PATHS.items():
        script = script.replace(name, json.dumps(path.as_uri()))
    done = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8",
                          timeout=90, cwd=STATIC_DIR)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


def page(body: str, *, language="es", mode="simple", storage=None, server=None, **more) -> dict:
    config = {"language": language, "mode": mode, "storage": storage or {}, "server": server or {}, **more}
    return run_node(SETUP.replace("__CFG__", json.dumps(config)) + body)


TEXT = {"title": "Punto de acceso", "content": "Es un aparato que reparte internet sin cables.", "provider": "app:codex_cli", "model": "gpt-6-luna"}
WORKING = {"state": "working", "executor_id": "codex_cli", "model": "gpt-6-luna", "attempt": 1, "started_at": "2026-12-28T17:00:00+00:00"}


# The wait that the page was showing goes with each decision (ORQ-T83): in another window the run may have gone on.
SHOWN = {"waiting_reason": "review", "step_id": "write_draft", "attempt": 1}
# What is said of an answer that another window made late.
NOT_SAVED = {"es": "Esta respuesta no se guardó", "en": "This answer was not saved"}


# --- working, a reload and the text -------------------------------------------------------------------------------------

@needs_node
def test_the_app_works_a_reload_still_says_so_and_the_text_comes_once():
    before = page(r"""
      const call = start(); await show(); await has("Lleva 4");
      const working = { bubbles: bubbles(), buttons: buttons(), box: read(byClass("thread-inbox")[0]), placeholder: box().getAttribute("placeholder"), said: said() };
      await write("Hazlo más corto"); enter(); const held = [urls().filter((url) => url.endsWith("changes")).length, sendButton().disabled, box().value, box().disabled];
      done({ working, held, posts: server.posts, manual: read().includes(t("runs.human.step.title")) });
    """)
    working = before["working"]
    assert working["bubbles"][0] == "Tú Explica en dos frases qué es un punto de acceso Wi-Fi"
    assert working["bubbles"][1] == "La oficina Se lo paso a Redacción clara."
    assert working["bubbles"][2].startswith("Redacción clara · Codex Codex está preparando tu texto. Lleva 4")
    assert "Puedes salir y volver" in working["bubbles"][2] and working["buttons"] == ["Cancelar"]
    assert working["placeholder"] == "Responde o pide otra cosa"
    assert "podrás mandarlo cuando Codex termine" in working["box"] and "servidor" not in working["box"]
    assert before["held"] == [0, True, "Hazlo más corto", False]
    assert [url for url, _ in before["posts"]] == ["runs/run-1/app-step", "approvals/ap-1/challenge", "approvals/ap-1/decision", "runs/run-1/app-step"]
    assert before["posts"][3][1] == {"executor_id": "codex_cli", "model": "gpt-6-luna", "approval_id": "ap-1"}

    after = page(r"""
      await show(); await has("Codex está preparando tu texto");
      const again = read(), posts = server.posts.length;
      await settle(150); const polls = server.reads.filter((url) => url.endsWith("app-step")).length;
      server.deliver("Punto de acceso", "Es un aparato que reparte internet sin cables."); await has("Es un aparato");
      await settle(200);
      const text = { count: count("Es un aparato que reparte"), bubbles: bubbles(), buttons: buttons(), primary: primary(), said: said() };
      const quiet = server.reads.filter((url) => url.endsWith("app-step")).length; await settle(200);
      done({ again, posts, polls, text, stopped: server.reads.filter((url) => url.endsWith("app-step")).length - quiet, note: read(byClass("thread-inbox")[0]) });
    """, storage=before["storage"], server={"app": WORKING})
    assert "Codex está preparando tu texto" in after["again"] and after["posts"] == 0 and after["polls"] >= 3
    text = after["text"]
    assert text["count"] == 1 and text["bubbles"][-1] == "Redacción clara · Codex Punto de acceso Es un aparato que reparte internet sin cables."
    assert text["buttons"] == ["Usar este texto", "Pedir un cambio", "Descartar"] and text["primary"] == ["Usar este texto"]
    assert text["said"] == [["status", "El texto de Codex está listo."]] and after["stopped"] == 0
    assert "otra versión" in after["note"]


@needs_node
def test_while_the_server_checks_the_apps_it_says_preparing_and_can_be_cancelled():
    out = page(r"""
      start(); await show(); await has("Preparando a Codex"); await settle(100);
      const before = { bubble: bubbles().at(-1), buttons: buttons(), said: said()[0][1], box: read(byClass("thread-inbox")[0]) };
      await waitUntil(() => server.begin, 4000, "the launch"); server.begin(); await has("Lleva 4");
      done({ before, after: bubbles().at(-1), said: said()[0][1] });
    """, server={"measuring": True})
    assert out["before"]["bubble"] == "Redacción clara · Codex Preparando a Codex… Cancelar" and out["before"]["buttons"] == ["Cancelar"]
    assert out["before"]["said"] == "Preparando a Codex…" and "podrás mandarlo cuando Codex termine" in out["before"]["box"]
    assert "Codex está preparando tu texto. Lleva 4" in out["after"] and out["said"] == "Codex está preparando tu texto."

    out = page(r"""
      start(); await show(); await waitUntil(() => server.begin, 4000, "the launch"); await has("Preparando a Codex");
      press("Cancelar"); await settle(); press("Sí, cancelar"); await has("se canceló");
      server.gate({ reason: "run_changed", executor_id: "codex_cli", model: "gpt-6-luna" }); await settle(150);
      done({ posts: urls(), text: read() });
    """, server={"measuring": True})
    assert out["posts"][-1] == "runs/run-1/cancel" and "misma oficina" in out["text"]
    assert "Intentar otra vez" not in out["text"] and "Preparando" not in out["text"]


@needs_node
def test_a_reload_while_the_server_checks_the_apps_does_not_offer_to_start_again():
    sent = page(r"""start(); await show(); await waitUntil(() => server.begin, 4000, "the launch"); await settle(); done({});""", server={"measuring": True})
    body = r"""await show(); await has("Preparando a Codex"); const buttonsNow = buttons();
      server.app = { state: "working", executor_id: "codex_cli", model: "gpt-6-luna", attempt: 1, started_at: new Date().toISOString() };
      await has("está preparando tu texto"); done({ buttonsNow, posts: server.posts.length });"""
    older = {**WORKING, "state": "failed", "reason": "timeout"}                              # the try before this one
    for server in ({}, {"app": older}):
        again = page(body, storage=sent["storage"], server=server)
        assert again["buttonsNow"] == ["Cancelar"] and again["posts"] == 0
    # A click that never got to the server started nothing; of one from long ago nobody knows. Both have a way out.
    key, value = next(iter(sent["storage"].items()))
    records = json.loads(value)
    for change, words, button in (({"phase": "sending"}, "todavía no empezó", "Empezar"),
                                  ({"at": records[0][1]["at"] - 120_000}, "no hay noticias de Codex", "Intentar otra vez")):
        stored = {key: json.dumps([[records[0][0], {**records[0][1], **change}]])}
        for server in ({}, {"app": older}):
            if server and button == "Empezar":                                               # there the older failure is still the news
                continue
            lost = page(r"""await show(); await has(__WORDS__); done({ buttons: buttons() });""".replace("__WORDS__", json.dumps(words)), storage=stored, server=server)
            assert lost["buttons"] == [button, "Hacerlo a mano", "Cancelar"], change
    # The wait for news ends by itself.
    stored = {key: json.dumps([[records[0][0], {**records[0][1], "at": "__AT__"}]])}
    ends = page(r"""await show(); await has("Preparando a Codex"); await has("no hay noticias de Codex"); done({ reads: server.reads.length });""",
                storage={key: stored[key].replace('"__AT__"', str(int(time.time() * 1000) - 28_500))})
    assert ends["reads"] > 0


@needs_node
def test_a_page_that_goes_away_before_the_click_leaves_no_failure_behind():
    body = r"""const call = start(); await show(); await waitUntil(() => server.cut, 4000, "the first request"); if (__LEAVES__) ofThePage.get("pagehide")();
      server.cut(); await call; await settle(); done({ text: read() });"""
    left = page(body.replace("__LEAVES__", "true"), server={"checking": True})
    again = page(r"""await show(); await has("todavía no empezó"); done({ buttons: buttons() });""", storage=left["storage"])
    assert again["buttons"] == ["Empezar", "Hacerlo a mano", "Cancelar"]
    lost = page(body.replace("__LEAVES__", "false"), server={"checking": True})       # the program really stopped answering
    assert "Se perdió la conexión" in lost["text"]


@needs_node
@pytest.mark.parametrize("code,words,link", [("bundle_scan_pending", "necesita tu permiso", ["Abrir Pendientes", "#pending"]),
                                             ("bundle_scan_running", "Se está revisando", None),
                                             ("bundle_scan_blocked", "necesita tu permiso", ["Abrir Pendientes", "#pending"])])
def test_a_security_check_of_the_office_is_said_as_what_it_is(code, words, link):
    out = page(r"""
      const answer = await start(); await show(); await has("Intentar otra vez");
      done({ answer, text: read(), links: allElements(root).filter((n) => n.localName === "a" && hasClass(n, "office-step-link")).map((n) => [read(n), n.getAttribute("href")]) });
    """, server={"hold": code})
    assert out["answer"]["reason"] == code and words in out["text"] and "No se envió nada a Codex" in out["text"] and code not in out["text"]
    assert out["links"] == ([link] if link else [])


@needs_node
def test_it_reads_only_while_it_works_and_the_page_is_in_view():
    out = page(r"""
      await show(); await has("Codex está preparando tu texto"); await settle(100);
      const reads = () => server.reads.filter((url) => url.endsWith("app-step")).length;
      document.hidden = true; await settle(60); const hidden = reads(); await settle(200); const still = reads();
      document.hidden = false; for (const run of seenBy.get("visibilitychange")) run(); await settle(60); const back = reads();
      render(null, root); await settle(60); const left = reads(); await settle(150);
      done({ still: still - hidden, back: back > still, after: reads() - left });
    """, server={"app": WORKING})
    assert out["still"] == 0 and out["back"] is True and out["after"] == 0 and out["left"] == [0]


# --- failures -----------------------------------------------------------------------------------------------------------

@needs_node
def test_a_failure_and_a_refusal_keep_their_reason_and_the_retry_over_a_reload():
    failed = page(r"""
      start(); await show(); await waitUntil(() => server.gate, 4000, "the launch"); server.fail("timeout"); await has("se detuvo"); await settle();
      done({ text: bubbles().at(-1), buttons: buttons(), alert: byClass("office-step-reason")[0].getAttribute("role") });
    """)
    assert "Codex tardó demasiado y se detuvo. Prueba otra vez o hazlo a mano." in failed["text"] and failed["alert"] == "alert"
    assert failed["buttons"] == ["Intentar otra vez", "Hacerlo a mano", "Cancelar"]
    # The server remembers what the app did; what it refused before starting is only in this tab.
    for storage, server in ((failed["storage"], {"app": {**WORKING, "state": "failed", "reason": "timeout"}}),
                            ({}, {"app": {**WORKING, "state": "failed", "reason": "timeout"}})):
        again = page(r"""
          await show(); await has("se detuvo"); const buttonsNow = buttons();
          press("Intentar otra vez"); await waitUntil(() => server.gate, 4000, "the second launch"); await has("está preparando tu texto");
          done({ buttonsNow, posts: server.posts });
        """, storage=storage, server=server)
        assert again["buttonsNow"][:2] == ["Intentar otra vez", "Hacerlo a mano"]
        assert [url for url, _ in again["posts"]] == ["runs/run-1/app-step", "approvals/ap-1/challenge", "approvals/ap-1/decision", "runs/run-1/app-step"]
        assert again["posts"][0][1] == {"executor_id": "codex_cli", "model": "gpt-6-luna"}

    refused = page(r"""
      await start(); await show(); await has("Falta tu permiso"); done({ text: read(), link: allElements(root).filter((n) => n.localName === "a" && hasClass(n, "office-step-link")).map((n) => [read(n), n.getAttribute("href")]) });
    """, server={"refuse": "permission_required"})
    assert refused["link"] == [["Abrir Privacidad", "#offices/equipo-web"]] and "permission_required" not in refused["text"]
    reloaded = page(r"""await show(); await has("Falta tu permiso"); done({ buttons: buttons() });""", storage=refused["storage"])
    assert "Intentar otra vez" in reloaded["buttons"]
    # The same refusal says nothing about the next attempt.
    later = page(r"""await show(); await has("todavía no empezó"); done({ text: read(), buttons: buttons() });""",
                 storage=refused["storage"], server={"attempt": 2, "texts": [TEXT], "changes": ["Más corto"]})
    assert "Falta tu permiso" not in later["text"] and later["buttons"] == ["Empezar", "Hacerlo a mano", "Usar la versión anterior", "Copiar texto", "Cancelar"]


@needs_node
def test_a_lost_connection_or_a_lost_click_says_what_to_do():
    click = page(r"""await start(); await show(); await has("Intentar otra vez"); done({ text: bubbles().at(-1), posts: urls() });""", server={"noSession": True})
    assert "enlace de inicio" in click["text"] and "approval" not in click["text"] and click["posts"][-1] == "approvals/ap-1/challenge"
    # The connection is cut with the app at work: only the server knows how it goes, so the page keeps asking and says no failure.
    # A page that is loaded again cuts it too, just before it goes away.
    lost = page(r"""
      const call = start(); await show(); await has("Lleva 4"); server.cut(); const answer = await call; await settle(150);
      const during = bubbles().at(-1), stored = kept.get("multiagent.gui.office_step");
      server.deliver("Punto de acceso", "Es un aparato que reparte internet."); await has("Usar este texto");
      done({ answer, during, record: JSON.parse(stored)[0][1], text: count("Es un aparato que reparte") });
    """)
    assert lost["answer"]["reason"] == "connection_lost" and "Lleva 4" in lost["during"] and "conexión" not in lost["during"]
    assert lost["record"]["phase"] == "asked" and lost["text"] == 1


@needs_node
def test_doing_it_by_hand_shows_the_usual_form_and_can_go_back():
    out = page(r"""
      await show(); await has("Intentar otra vez"); const before = byClass("office-step-form").length;
      press("Hacerlo a mano"); await waitUntil(() => byClass("office-step-form").length > 0, 4000, "the form"); await settle();
      const form = { fields: allElements(byClass("office-step-form")[0]).filter((n) => n.localName === "textarea").length, buttons: buttons() };
      press("Volver a Codex"); await settle();
      done({ before, form, back: byClass("office-step-form").length, buttons: buttons() });
    """, server={"app": {**WORKING, "state": "failed", "reason": "app_unavailable"}})
    assert out["before"] == 0 and out["form"]["fields"] >= 1 and "Volver a Codex" in out["form"]["buttons"]
    assert out["back"] == 0 and out["buttons"][0] == "Abrir Apps y modelos" and "Intentar otra vez" in out["buttons"]


@needs_node
def test_every_reason_is_a_sentence_with_a_way_out_and_no_code():
    out = run_node(r"""
      const { setLanguage } = await import(__I18N__); const m = await import(__MODEL__);
      const read = (language) => { setLanguage(language); return __REASONS__.concat(["not_ready", "connection_lost", "a_new_code", ""]).map((reason) => [reason, m.reasonView(reason, { app: "Codex", area: "Redacción clara", officeId: "equipo-web",
        limit: { resets_at: "2026-12-28T20:30:00" } })]); };
      const none = () => m.reasonView("limit_reached", { app: "Codex", area: "", officeId: "", limit: null });
      console.log(JSON.stringify({ en: read("en"), es: read("es"), none: none() }));
    """.replace("__REASONS__", json.dumps(REASONS)))
    office, privacy = "#new/office/equipo-web", "#offices/equipo-web"
    links = {"area_protected": privacy, "level_required": privacy, "permission_required": privacy, "request_too_long": office,
             "secret_in_text": office, "answer_too_long": office, "limit_reached": office, "low_quota": office, "app_folder_configured": office, "app_needs_git": office,
             "app_unavailable": "#apps", "bundle_scan_pending": "#pending", "bundle_scan_blocked": "#pending"}
    for language in ("en", "es"):
        texts = [row["text"] for _, row in out[language]]
        assert len(set(texts)) == len(REASONS) + 3                                     # the unknown code and the empty one share the general sentence
        for reason, row in out[language]:
            assert (row["link"] or {}).get("href") == links.get(reason), reason
            assert row["text"].endswith(".") and "thread.office" not in row["text"], row
            for code in REASONS + ["not_ready", "connection_lost", "a_new_code", "executor", "ejecutor", "JSON"]:
                assert code not in row["text"], (reason, row)
    es = dict((reason, row["text"]) for reason, row in out["es"])
    # The words of Privacy, and no word that agrees with the name of the area («Avisos está protegida»).
    assert "apps en Redacción clara" in es["permission_required"] and "«Permitir modelos de la nube»" in es["permission_required"]
    assert '"Allow cloud models"' in dict((reason, row["text"]) for reason, row in out["en"])["permission_required"]
    # The area may be a normal one: the person can also mark only this request.
    assert es["area_protected"].startswith("Este pedido está protegido, por el nivel de Redacción clara o porque se marcó «Solo en este equipo»")
    assert 'or because "Only on this device" was marked' in dict((reason, row["text"]) for reason, row in out["en"])["area_protected"]
    assert "20:30" in es["limit_reached"] and "no quedó en espera" in es["waiting_turn"] and "git" in es["app_needs_git"]
    assert out["none"]["text"].endswith(".") and out["none"]["link"] is None                    # no office known, no link to it


# --- the text in review ---------------------------------------------------------------------------------------------------

@needs_node
def test_two_changes_go_through_the_box_and_every_version_stays():
    out = page(r"""
      await show(); await has("Pedir un cambio"); const first = bubbles();
      press("Pedir un cambio"); await settle(); const focus = document.activeElement === box(), quiet = server.posts.length;
      await write("Hazlo más corto"); enter(); await waitUntil(() => server.gate, 4000, "the second try"); await has("está preparando tu texto"); await settle();
      const during = bubbles(), value = box().value;
      server.deliver("Punto de acceso", "Reparte internet sin cables."); await has("Reparte internet"); await settle();
      await write("Más amable"); sendButton().emit("click"); await waitUntil(() => server.gate, 4000, "the third try");
      server.deliver("Punto de acceso", "¡Con gusto! Reparte internet."); await has("¡Con gusto!"); await settle(120);
      done({ first, focus, quiet, during, value, all: bubbles(), posts: server.posts, buttons: buttons() });
    """, server={"reason": "review", "texts": [TEXT], "app": {**WORKING, "state": "delivered"}})
    assert out["focus"] is True and out["quiet"] == 0 and out["value"] == ""
    assert out["during"][3] == "Tú Hazlo más corto" and out["during"][4].startswith("Redacción clara · Codex Codex está preparando")
    texts = [row for row in out["all"]]
    assert texts[2:] == ["Redacción clara · Codex Versión 1 Punto de acceso Es un aparato que reparte internet sin cables.", "Tú Hazlo más corto",
                         "Redacción clara · Codex Versión 2 Punto de acceso Reparte internet sin cables.", "Tú Más amable",
                         "Redacción clara · Codex Versión 3 Punto de acceso ¡Con gusto! Reparte internet."]
    sent = [(url, body) for url, body in out["posts"] if "approvals" not in url]
    assert [url for url, _ in sent] == ["runs/run-1/changes", "runs/run-1/app-step", "runs/run-1/app-step"] * 2
    assert sent[0][1] == {"feedback": "Hazlo más corto", **SHOWN} and sent[3][1] == {"feedback": "Más amable", **SHOWN, "attempt": 2}
    assert sent[4][1] == {"executor_id": "codex_cli", "model": "gpt-6-luna"}             # another click for every try
    assert out["buttons"] == ["Usar este texto", "Pedir un cambio", "Descartar"]


@needs_node
def test_using_the_text_approves_offers_copy_and_the_box_asks_the_same_office_again():
    out = page(r"""
      await show(); await has("Usar este texto"); press("Usar este texto"); await has("Copiar texto"); await settle(120);
      const text = count("Es un aparato que reparte"), posts = server.posts, focus = read(document.activeElement), placeholder = box().getAttribute("placeholder");
      press("Copiar texto"); await has("Copiado"); const note = read(byClass("thread-inbox")[0]);
      await write("  Ahora uno sobre la contraseña "); enter(); await settle();
      const { consumeFollowUpDraft } = await import(__THREAD_MODEL__);
      done({ text, posts, focus, placeholder, copied, note, hash: location.hash, draft: consumeFollowUpDraft(), again: consumeFollowUpDraft(), launched: urls().filter((url) => url.endsWith("app-step")).length });
    """, server={"reason": "review", "texts": [TEXT], "app": {**WORKING, "state": "delivered"}})
    assert out["posts"] == [["runs/run-1/approve", SHOWN]] and out["text"] == 1 and out["focus"] == "Copiar texto"
    assert out["copied"] == ["Es un aparato que reparte internet sin cables."]
    assert out["placeholder"] == "Responde o pide otra cosa" and "misma oficina" in out["note"] and out["hash"] == "#new/office/equipo-web"
    assert out["draft"] == {"fromRunId": "run-1", "projectName": "Pilot", "followUpText": "Ahora uno sobre la contraseña",
                            "officeId": "equipo-web", "officeArea": "redaccion-clara"} and out["again"] is None
    assert out["launched"] == 0


@needs_node
def test_a_long_text_is_whole_and_a_failed_copy_says_so():
    long = "Palabra " * 700
    out = page(r"""
      await show(); await has("Copiar texto"); press("Copiar texto"); await settle();
      done({ size: byClass("office-step-content")[0].textContent.length, text: read(), title: read(byClass("thread-head")[0]) });
    """, server={"status": "completed", "texts": [{**TEXT, "content": long}]}, noClipboard=True)
    assert out["size"] == len(long) and "Selecciona el texto" in out["text"] and "Equipo web · Redacción clara" in out["title"]


@needs_node
@pytest.mark.parametrize("language,missing,change", [("es", "A Codex le falta un dato", "Pedir un cambio"), ("en", "Codex needs one more detail", "Ask for a change")])
def test_when_something_is_missing_asking_for_a_change_is_the_main_button(language, missing, change):
    out = page(r"""await show(); await waitUntil(() => primary().length > 0, 4000, "the buttons"); done({ text: read(), primary: primary(), buttons: buttons() });""",
               language=language, server={"reason": "review", "texts": [TEXT], "app": {**WORKING, "state": "delivered", "needs_info": True}})
    assert missing in out["text"] and out["primary"] == [change] and out["buttons"][0] == change and len(out["buttons"]) == 3


@needs_node
def test_cancel_and_discard_ask_first_and_use_the_usual_routes():
    out = page(r"""
      await show(); await has("Cancelar"); press("Cancelar"); await settle(); const asked = [server.posts.length, read(byClass("confirm")[0])];
      press("Seguir esperando"); await settle(); const open = byClass("confirm").length;
      press("Cancelar"); await settle(); press("Sí, cancelar"); await has("se canceló"); await settle(120);
      done({ asked, open, posts: server.posts, note: read(byClass("thread-inbox")[0]), text: read() });
    """, server={"app": WORKING})
    assert out["asked"][0] == 0 and "No se puede deshacer" in out["asked"][1] and out["open"] == 0
    assert out["posts"] == [["runs/run-1/cancel", {}]] and "misma oficina" in out["note"] and "Intentar otra vez" not in out["text"]
    out = page(r"""
      await show(); await has("Descartar"); press("Descartar"); await settle(); press("Sí, descartar"); await has("se rechazó"); done({ posts: server.posts });
    """, server={"reason": "review", "texts": [TEXT], "app": {**WORKING, "state": "delivered"}})
    assert out["posts"] == [["runs/run-1/reject", {"feedback": "", **SHOWN}]]


@needs_node
@pytest.mark.parametrize("office", [False, True], ids=["chat", "office"])
def test_an_answer_written_by_hand_is_still_there_when_another_window_answered_first(office):
    out = page(r"""
      await show(); if (cfg.office) { await has("Hacerlo a mano"); press("Hacerlo a mano"); }
      const form = () => document.getElementById("human-response");
      await waitUntil(form, 4000, "the form"); form().value = "Lo que escribí"; form().emit("input", { target: form(), currentTarget: form() }); await settle();
      let broken = 0; const plain = globalThis.fetch;              // the run could not be read: nobody knows yet that it moved on
      globalThis.fetch = (path, options) => { if (String(path).split("?")[0] !== "/gui/api/runs/run-1") return plain(path, options); broken += 1; throw new TypeError("down"); };
      await waitUntil(() => broken > 0, 8000, "a read that fails"); await settle(80); const writing = read(); globalThis.fetch = plain;
      await waitUntil(form, 8000, "the form again");
      Object.assign(server, { reason: "review", texts: [{ title: "Otro", content: "De la otra ventana.", ...(cfg.office ? { provider: "app:codex_cli", model: "gpt-6-luna" } : { provider: "me", model: "" }) }] });
      await waitUntil(() => !form(), 8000, "the run moved on"); await settle(80); const after = read();
      const late = byClass("late-answer").map(read);
      server.move("polish");                                       // the next step has a form of its own: empty, and the text beside it, once
      if (cfg.office) { await has("Hacerlo a mano"); press("Hacerlo a mano"); }
      await waitUntil(form, 8000, "the next form"); await settle(80); const next = [form().value, byClass("late-answer").length];
      press("Descartar esta respuesta"); await settle();
      done({ writing, after, kept: late, next, discarded: byClass("late-answer").length === 0 });
    """, server={"office": office, "app": {"state": "idle"}}, office=office)
    assert NOT_SAVED["es"] not in out["writing"]
    assert len(out["kept"]) == 1 and NOT_SAVED["es"] in out["kept"][0] and "Lo que escribí" in out["kept"][0], out["after"]
    assert out["next"] == ["", 1] and out["discarded"] is True


# --- what stays as it was ---------------------------------------------------------------------------------------------------

@needs_node
def test_advanced_mode_keeps_everything_and_signs_the_step():
    out = page(r"""
      await show(); await has("Aprobar"); await settle(100);
      done({ text: read(), office: byClass("office-step-now").length, buttons: buttons(), reads: server.reads.filter((url) => url.endsWith("app-step")).length, disabled: box().disabled });
    """, mode="advanced", server={"reason": "review", "texts": [TEXT], "app": {**WORKING, "state": "delivered"}})
    assert "write_draft · Redacción clara · Codex · gpt-6-luna" in out["text"] and "app:codex_cli" not in out["text"]
    assert {"Aprobar", "Pedir cambios", "Rechazar"} <= set(out["buttons"]) and out["office"] == 0 and out["reads"] == 0 and out["disabled"] is True


@needs_node
def test_a_run_without_an_app_or_without_an_office_looks_as_before():
    body = r"""
      await show(); await waitUntil(() => byClass("human-next").length + allElements(root).filter((n) => n.localName === "textarea").length > 1, 4000, "the form"); await settle(120);
      done({ text: read(), office: byClass("office-step-now").length, form: byClass("office-step-form").length, disabled: box().disabled, box: byClass("thread-inbox-disabled").length,
        asked: server.reads.filter((url) => url.endsWith("app-step")).length, focus: document.activeElement === document.body });
    """
    plain = page(body, server={"office": False})
    office = page(body, storage=kept(executorId="", phase="hand"))                    # the person said «by hand» when they started it
    old = page(body, server={"noStatus": True})                                       # a server without the route
    for out in (plain, office, old):
        assert out["office"] == out["form"] == 0 and out["disabled"] is True and out["box"] == 1
        assert "Se lo paso" not in out["text"] and "Codex" not in out["text"]
    assert plain["asked"] == 0 and office["asked"] >= 1
    assert plain["text"].replace("Pilot", "") == office["text"].replace("Equipo web · Redacción clara", "")


@needs_node
def test_who_wrote_the_text_is_always_clear():
    out = page(r"""
      const { ThreadCard } = await import(__CARDS__);
      const draw = (executor, mode) => { const card = document.createElement("div");
        render(html`<ol><${ThreadCard} entry=${{ kind: "step", seq: 2, step_id: "write_draft", text: "write_draft completed", area_title: "Redacción clara", executor }} status="running" runId="r" token="t" mode=${mode} /></ol>`, card);
        return read(card); };
      const app = { kind: "human", provider: "app:claude_cli", model: "opus" };
      done({ app: draw(app, "simple"), advanced: draw(app, "advanced"), hand: draw({ kind: "human", provider: "ChatGPT", model: "x" }, "simple"), handAdvanced: draw({ kind: "human", provider: "ChatGPT", model: "" }, "advanced") });
    """)
    assert out["app"].startswith("Redacción clara · Claude") and "Redacción clara · Claude" in out["advanced"]
    assert out["hand"].startswith("Tú") and "Claude" not in out["hand"] and "ChatGPT" in out["handAdvanced"]
    example = {"title": "Ejemplo", "content": "Texto de muestra.", "provider": "fake", "model": "fixture", "kind": "model"}
    body = r"""await show(); await has("Texto de muestra"); await settle(80); done({ text: read(), marks: byClass("office-step-example").map(read), final: byClass("office-step-example").length });"""
    for server in ({"status": "completed", "texts": [example]}, {"reason": "review", "texts": [example]}):
        marked = page(body, server=server)
        assert len(marked["marks"]) == 1 and "Texto de ejemplo" in marked["marks"][0]
        assert page(body, server={**server, "office": False})["marks"] == []
    real = page(r"""await show(); await has("Es un aparato"); done({ marks: byClass("office-step-example").length });""", server={"status": "completed", "texts": [TEXT]})
    assert real["marks"] == 0


# --- another step, another window, another page -----------------------------------------------------------------------------

FAILED = {**WORKING, "state": "failed", "reason": "timeout"}
STORE = "multiagent.gui.office_step"


def kept(**record):
    return {STORE: json.dumps([["run-1", {"executorId": "codex_cli", "model": "gpt-6-luna", "attempt": 1, "minAttempt": 1, "at": int(time.time() * 1000), **record}]])}


@needs_node
def test_what_happened_in_one_step_says_nothing_about_the_next_one():
    out = page(r"""
      start(); await show(); await waitUntil(() => server.gate, 4000, "the launch"); server.fail("timeout"); await has("se detuvo");
      const record = JSON.parse(kept.get("multiagent.gui.office_step"))[0][1];
      press("Hacerlo a mano"); await waitUntil(() => byClass("office-step-form").length > 0, 4000, "the form");
      server.texts = [{ title: "A mano", content: "Lo escribí yo.", provider: "me", model: "" }]; server.move("publish");
      await has("todavía no empezó"); await settle(100);
      done({ record, buttons: buttons(), form: byClass("office-step-form").length, text: read() });
    """)
    assert out["record"]["stepId"] == "write_draft" and out["record"]["attempt"] == 1
    assert out["buttons"] == ["Empezar", "Hacerlo a mano", "Cancelar"] and out["form"] == 0 and "se detuvo" not in out["text"]
    body = r"""await show(); await waitUntil(() => primary().length > 0 && !read().includes("Un momento"), 4000, "the buttons"); await settle(80); done({ text: read(), buttons: buttons() });"""
    second = {"past": [{**TEXT, "step_id": "write_draft"}], "step": "publish"}
    for record in ({"phase": "asked"}, {"phase": "asked", "at": 1}, {"phase": "failed", "reason": "timeout"}):
        again = page(body, storage=kept(stepId="write_draft", **record), server=second)
        assert again["buttons"] == ["Empezar", "Hacerlo a mano", "Cancelar"] and "todavía no empezó" in again["text"], record
    # What a tab kept before this knew no step: it still counts, and so does a failure that came before any step was known.
    for record in ({"phase": "failed", "reason": "timeout"}, {"phase": "failed", "reason": "not_ready", "attempt": None}):
        assert page(body, storage=kept(**record), server=second)["buttons"][0] == "Intentar otra vez"
    # That one belongs to the moment where the person reads it first: it is not said again in the next try.
    once = page(r"""
      await show(); await has("Intentar otra vez"); const first = read(byClass("office-step-reason")[0]);
      Object.assign(server, { texts: [{ title: "A mano", content: "Lo escribí yo.", provider: "me", model: "" }], changes: ["Más corto"], attempt: 2 });
      await has("todavía no empezó"); await settle(80); done({ first, buttons: buttons(), reasons: byClass("office-step-reason").length });
    """, storage=kept(phase="failed", reason="not_ready", attempt=None))
    assert once["first"] and once["buttons"] == ["Empezar", "Hacerlo a mano", "Usar la versión anterior", "Copiar texto", "Cancelar"] and once["reasons"] == 0


@needs_node
def test_a_second_window_learns_that_the_app_started_and_why_it_stopped():
    out = page(r"""
      await show(); await has("todavía no empezó"); await settle(100);
      server.app = { state: "working", executor_id: "codex_cli", model: "gpt-6-luna", attempt: 1, started_at: new Date(Date.now() - 45000).toISOString() };
      await has("Lleva 4"); const told = buttons();
      document.hidden = true; await settle(80); const reads = () => server.reads.filter((url) => url.endsWith("app-step")).length, before = reads(); await settle(150);
      done({ told, hidden: reads() - before, delays: [...delays] });
    """, storage=kept(phase="known", stepId="write_draft"))
    assert out["told"] == ["Cancelar"] and out["hidden"] == 0 and 10_000 in out["delays"]
    # The same in a window that knows no app (it asks who does it) and in one that still says why the last try failed.
    for app, before in (({"state": "idle"}, "Elige quién lo hace"), (FAILED, "se detuvo")):
        told = page(r"""
          await show(); await has(__BEFORE__); await settle(100); const first = read();
          server.app = { state: "working", executor_id: "codex_cli", model: "gpt-6-luna", attempt: 1, started_at: new Date(Date.now() - 45000).toISOString() };
          await has("Lleva 4"); done({ first, buttons: buttons(), delays: [...delays] });
        """.replace("__BEFORE__", json.dumps(before)), server={"app": app})
        assert "Lleva" not in told["first"] and told["buttons"] == ["Cancelar"] and 10_000 in told["delays"], before
    # This window asked too, when the other one had already started it: the end of that work is the news, not «it is already working».
    body = r"""
      await show(); await has("se detuvo"); server.refuse = "app_running";
      server.app = { state: "working", executor_id: "codex_cli", model: "gpt-6-luna", attempt: 1, started_at: new Date(Date.now() - 45000).toISOString() };
      press("Intentar otra vez"); await has("Lleva 4"); await settle(80);
      server.app = { ...server.app, state: "failed", reason: "limit_reached", limit: { resets_at: "2026-12-28T20:30:00" } };
      await has("Intentar otra vez"); await settle(80); done({ text: read() });"""
    stopped = page(body, server={"app": FAILED})
    assert "20:30" in stopped["text"] and "ya está trabajando" not in stopped["text"]
    again = page(r"""await show(); await has("Intentar otra vez"); done({ text: read() });""", storage=stopped["storage"],
                 server={"app": {**FAILED, "reason": "limit_reached", "limit": {"resets_at": "2026-12-28T20:30:00"}}})
    assert "20:30" in again["text"] and "ya está trabajando" not in again["text"]
    # Any other refusal of this window is old news too once the app was seen at work.
    older = page(r"""
      await show(); await has("Lleva"); await settle(80); server.app = { ...server.app, state: "failed", reason: "limit_reached", limit: { resets_at: "2026-12-28T20:30:00" } };
      await has("Intentar otra vez"); await settle(80); done({ text: read() });""", storage=kept(phase="failed", reason="waiting_turn", stepId="write_draft"), server={"app": WORKING})
    assert "20:30" in older["text"] and "no quedó en espera" not in older["text"]
    # The same when this window never saw it working.
    unseen = page(r"""await show(); await has("Intentar otra vez"); done({ text: read() });""",
                  storage=kept(phase="failed", reason="app_running", stepId="write_draft"), server={"app": FAILED})
    assert "se detuvo" in unseen["text"] and "ya está trabajando" not in unseen["text"]


@needs_node
def test_what_was_written_in_the_box_waits_for_the_person_to_come_back():
    out = page(r"""
      await show(); await has("está preparando tu texto"); await write("Hazlo más corto"); render(null, root); await settle();
      await show(); await has("está preparando tu texto"); const back = box().value;
      server.deliver("Punto de acceso", "Es un aparato que reparte internet."); await has("Usar este texto"); enter();
      await waitUntil(() => urls().includes("runs/run-1/changes"), 4000, "the change"); await settle(80);
      const sent = box().value; render(null, root); await settle(); await show(); await settle(80);
      done({ back, sent, later: box().value });
    """, server={"app": WORKING})
    assert out["back"] == "Hazlo más corto" and out["sent"] == out["later"] == ""
    assert "Hazlo" not in json.dumps(out["storage"])                                       # in the memory of the page only
    # What is written while the change goes was not sent: it stays.
    out = page(r"""
      await show(); await has("Usar este texto"); await write("Más corto"); let open; server.slowChange = new Promise((resolve) => { open = resolve; });
      enter(); await settle(); await write("Más corto, y otra cosa: agrega el horario"); open(); await has("está preparando tu texto"); await settle(80);
      done({ box: box().value, changes: server.changes });
    """, server={"reason": "review", "texts": [TEXT], "app": {**WORKING, "state": "delivered"}})
    assert out["box"] == "Más corto, y otra cosa: agrega el horario" and out["changes"] == ["Más corto"]


@needs_node
def test_the_usual_box_stays_with_its_text_and_the_focus_while_it_asks_about_the_app():
    out = page(r"""
      await show(); await waitUntil(() => box() && !box().disabled, 4000, "the box"); await write("Una nota"); box().focus(); const same = box();
      let open; server.slow = new Promise((resolve) => { open = resolve; });
      Object.assign(server, { changes: ["Más corto"], attempt: 2, reason: "execute_step" });
      const asked = () => server.reads.filter((url) => url.endsWith("app-step")).length; await waitUntil(() => asked() > 0, 4000, "the question"); await settle(60);
      const during = { text: read(), note: box()?.value, focus: document.activeElement === same };
      open(); server.slow = null; await has("Enviar respuesta"); await settle(80);
      done({ during, note: box().value, focus: document.activeElement === same, policies: server.reads.filter((url) => url.endsWith("inbox/policy")).length, tied: byClass("thread-view")[0].childNodes.some((n) => hasClass(n, "thread-composer")) });
    """, server={"reason": "review", "policy": True, "texts": [{**TEXT, "provider": "me", "model": ""}]})
    assert "Codex" not in out["during"]["text"] and out["note"] == out["during"]["note"] == "Una nota" and out["during"]["focus"] is out["focus"] is True
    assert out["policies"] == 1 and out["tied"] is True
    # A run that is opened now shows no box until it is known whether an app does it: the box of the chat may take its place.
    first = page(r"""
      let open; server.slow = new Promise((resolve) => { open = resolve; });
      render(html`<${RunThread} token="t" runId="run-1" />`, root); await waitUntil(() => server.reads.some((url) => url.endsWith("app-step")), 4000, "the question"); await settle(80); const boxes = byClass("thread-inbox").length;
      open(); server.slow = null; await has("Lleva"); done({ boxes });
    """, server={"policy": True, "app": WORKING})
    assert first["boxes"] == 0


# --- a result that is not exactly a title and a text ------------------------------------------------------------------------

MORE = {"data": {"title": "Punto de acceso", "content": "Es un aparato.", "hashtags": "#wifi #casa"}, "provider": "me", "model": ""}
POSTS = {"data": {"posts": "Primera publicación lista"}, "provider": "me", "model": ""}


@needs_node
def test_a_result_with_other_fields_is_reviewed_with_all_of_them_in_the_usual_card():
    out = page(r"""await show(); await has("Aprobar"); await has("#wifi #casa"); done({ buttons: buttons(), office: byClass("office-step-now").length, text: read() });""",
               storage=kept(phase="failed", reason="step_not_supported", stepId="write_draft"), server={"reason": "review", "texts": [MORE]})
    assert {"Aprobar", "Pedir cambios", "Rechazar"} <= set(out["buttons"]) and "Usar este texto" not in out["buttons"]
    assert "Punto de acceso" in out["text"] and out["office"] == 0


@needs_node
def test_the_end_of_a_run_is_its_last_step_and_no_earlier_text():
    body = r"""await show(); await has("La ejecución terminó"); await settle(80); done({ text: read(), buttons: buttons(), said: said()[0][1] });"""
    past = [{**TEXT, "step_id": "write_draft"}]
    other = page(body, server={"past": past, "step": "publish", "status": "completed", "texts": [POSTS]})
    assert "Primera publicación lista" in other["text"] and "Es un aparato que reparte" in other["text"]
    assert "Copiar texto" not in other["buttons"] and "Ya puedes copiar" not in other["text"] and other["said"] == ""
    assert "Esperando tu" not in other["text"]                                              # a review that was decided is not a card any more
    same = page(r"""await show(); await has("Copiar texto"); press("Copiar texto"); await has("Copiado"); done({ copied, text: read() });""",
                server={"past": past, "step": "publish", "status": "completed", "texts": [{**TEXT, "title": "Otro", "content": "El segundo."}]})
    assert same["copied"] == ["El segundo."] and "Es un aparato que reparte" in same["text"]


@needs_node
def test_a_text_of_a_model_is_not_signed_by_the_person():
    body = r"""await show(); await has("El segundo"); await settle(80);
      const card = byClass("office-step-text").at(-1); done({ head: read(byClass("thread-card-head", card)[0]), marks: byClass("office-step-example").length });"""
    for provider, model, head, marks in (("fake", "fixture", "Modelo de prueba Texto de ejemplo", 1), ("ollama", "gemma4", "Modelo local (gemma4)", 0), ("me", "", "Tú", 0)):
        text = {"title": "Otro", "content": "El segundo.", "provider": provider, "model": model, "kind": "human" if provider == "me" else "model"}
        out = page(body, server={"past": [{**TEXT, "step_id": "write_draft"}], "step": "publish", "reason": "review", "texts": [text]})
        assert out["head"] == head and out["marks"] == marks, provider


@needs_node
def test_without_a_review_a_missing_detail_is_not_said_as_done():
    out = page(r"""
      start(); await show(); await waitUntil(() => server.gate, 4000, "the launch");
      server.deliver("Falta la página", "¿Para qué página es?", { needs_info: true }); await has("Copiar texto"); await settle(80);
      done({ text: read(byClass("office-step-now")[0]), said: said()[0][1] });
    """, server={"pause": False})
    assert "A Codex le falta un dato" in out["text"] and "Listo" not in out["text"] and out["said"] == "A Codex le falta un dato."
    assert "Lee el texto y pídelo otra vez abajo, con lo que falta." in out["text"]          # the box starts another request there
    # With a review the person read it and chose to use it.
    used = page(r"""
      start(); await show(); await waitUntil(() => server.gate, 4000, "the launch");
      server.deliver("Falta la página", "¿Para qué página es?", { needs_info: true }); await has("Usar este texto"); press("Usar este texto"); await has("Copiar texto"); await settle(80);
      done({ text: read(byClass("office-step-now")[0]), said: said()[0][1] });
    """)
    assert "Listo. Ya puedes copiar el texto." in used["text"] and "falta un dato" not in used["text"] and used["said"].startswith("Listo.")
    assert "pídelo otra vez" not in used["text"]


@needs_node
def test_a_run_that_ended_out_of_sight_asks_once_how_it_went():
    body = r"""await show(); __THEN__ await has("Copiar texto"); await settle(200);
      done({ text: read(byClass("office-step-now")[0]), said: said()[0][1], asked: server.reads.filter((url) => url.endsWith("app-step")).length });"""
    missing = {"state": "delivered", "needs_info": True}
    # Loaded again while the app worked.
    then = r"""await has("Lleva"); server.deliver("Falta la página", "¿Para qué página es?", { needs_info: true });"""
    again = page(body.replace("__THEN__", then), storage=kept(phase="asked", stepId="write_draft"), server={"pause": False, "app": WORKING})
    # Opened in another window when it had ended.
    late = page(body.replace("__THEN__", ""), server={"pause": False, "status": "completed", "texts": [TEXT], "app": {**WORKING, **missing}})
    for out in (again, late):
        assert "A Codex le falta un dato" in out["text"] and "Listo" not in out["text"] and out["said"] == "A Codex le falta un dato."
    assert late["asked"] == 1
    # The person read it in the review and used it; and a program that was started again does not remember.
    for app in ({**WORKING, **missing}, {"state": "idle"}):
        used = page(body.replace("__THEN__", ""), server={"status": "completed", "texts": [TEXT], "app": app})
        assert "Listo. Ya puedes copiar el texto." in used["text"] and used["asked"] == 1


@needs_node
def test_a_run_cancelled_in_another_tab_reads_the_same_and_asks_the_same_office():
    out = page(r"""
      await show(); await has("Se lo paso"); await settle(200); await write("Otro pedido"); enter(); await settle();
      done({ text: read(), hash: location.hash, asked: server.reads.filter((url) => url.endsWith("app-step")).length });
    """, server={"status": "cancelled", "app": {**FAILED, "reason": "run_changed", "stopped": True}})
    assert "se canceló" in out["text"] and "Esperando un paso manual" not in out["text"] and "misma oficina" in out["text"]
    assert out["hash"] == "#new/office/equipo-web" and out["asked"] == 1


# --- what stays known, who does it, and the text of before -------------------------------------------------------------------

ONE_CHANGE = {"attempt": 2, "texts": [TEXT], "changes": ["Más corto"]}
LINKS_JS = r"""allElements(root).filter((n) => n.localName === "a" && hasClass(n, "office-step-link")).map((n) => [read(n), n.getAttribute("href")])"""


@needs_node
def test_what_this_browser_knows_of_a_job_is_ids_only_bounded_and_forgotten_when_it_ends():
    refused = page(r"""await start(); await show(); await has("Falta tu permiso"); done({});""", server={"refuse": "permission_required"})
    assert list(refused["storage"]) == [STORE] and "Explica" not in refused["storage"][STORE]
    now = int(time.time() * 1000)
    old = [["old", {"executorId": "codex_cli", "phase": "failed", "at": now - 40 * 86_400_000}]]
    many = [[f"run-x{n}", {"executorId": "codex_cli", "phase": "failed", "at": now - 1000 + n}] for n in range(20)]
    # Another tab wrote after this one had read: neither takes away what the other knows.
    out = page(r"""
      step.appStepRecord("run-1"); const other = JSON.parse(kept.get("multiagent.gui.office_step")); other.push(["other-tab", { executorId: "claude_cli", phase: "asked", at: Date.now() }]);
      kept.set("multiagent.gui.office_step", JSON.stringify(other)); start(); await show(); await has("Lleva 4"); done({});
    """, storage={STORE: json.dumps(old + many)})
    ids = [run_id for run_id, _ in json.loads(out["storage"][STORE])]
    assert len(ids) == 20 and ids[-2:] == ["other-tab", "run-1"] and "old" not in ids
    # An ended job needs it no more, unless it says that something is missing: the program forgets that when it starts again.
    ended = {"status": "completed", "texts": [TEXT]}
    gone = page(r"""await show(); await has("Copiar texto"); await settle(120); done({ text: read() });""", storage=kept(phase="done", stepId="write_draft"), server=ended)
    assert json.loads(gone["storage"][STORE]) == [] and "Listo." in gone["text"]
    missing = page(r"""await show(); await has("Copiar texto"); await settle(120); done({ text: read() });""",
                   storage=kept(phase="done", stepId="write_draft", needsInfo=True), server={**ended, "pause": False})
    assert json.loads(missing["storage"][STORE])[0][0] == "run-1" and "le falta un dato" in missing["text"]
    # What is kept there is not to be trusted: anything else in its place is as if there was nothing.
    for junk in ("{", "7", '[["run-1"]]', '[["run-1", {"executorId": 5}], null]'):
        assert page(r"""await show(); await has("Elige quién lo hace"); done({ asked: true });""", storage={STORE: junk})["asked"]


@needs_node
@pytest.mark.parametrize("status", [500, 503, 408, 429])
def test_a_passing_error_of_the_program_is_not_news_about_the_app(status):
    out = page(r"""
      await show(); await has("Lleva"); await settle(80); server.broken = __STATUS__; await settle(300); const during = read(), buttonsNow = buttons();
      server.broken = 0; server.deliver("Punto de acceso", "Es un aparato que reparte internet."); await has("Usar este texto"); done({ during, buttonsNow });
    """.replace("__STATUS__", str(status)), server={"app": WORKING})
    assert "está preparando tu texto" in out["during"] and "todavía no empezó" not in out["during"] and out["buttonsNow"] == ["Cancelar"]
    # A page that is opened in that moment does not stay with an old idea either.
    late = page(r"""await show(); await has("todavía no empezó"); server.broken = 0; await has("Lleva"); done({ buttons: buttons() });""",
                storage=kept(phase="known", stepId="write_draft"), server={"app": WORKING, "broken": status})
    assert late["buttons"] == ["Cancelar"]


@needs_node
def test_nobody_known_asks_who_does_it_instead_of_the_bare_form():
    out = page(r"""
      await show(); await has("Elige quién lo hace"); await waitUntil(() => buttons().includes("Codex"), 4000, "the apps: " + read()); await settle(80);
      const card = { buttons: buttons(), text: bubbles().at(-1), fields: allElements(root).filter((n) => n.localName === "textarea").length, note: read(byClass("thread-inbox")[0]), asked: server.asked, posts: server.posts.length };
      press("Antigravity · one"); await has("Lleva 4"); const at = document.activeElement;
      done({ card, posts: server.posts.filter(([url]) => url.endsWith("app-step")), focus: hasClass(at, "office-step-now"), now: bubbles().at(-1) });
    """)
    card = out["card"]
    assert card["buttons"] == ["Codex", "Antigravity · one", "Hacerlo a mano", "Cancelar"] and card["fields"] == 1 and card["posts"] == 0   # only the box
    assert "fuera de este equipo" in card["text"] and "Se lo paso" not in card["text"] and "Primero elige arriba" in card["note"]
    assert card["asked"] == [{"bundle": "equipo-web__redaccion-clara", "workflow_id": "draft", "executor_id": app} for app in ("codex_cli", "antigravity_cli")]
    assert [body for _, body in out["posts"]] == [{"executor_id": "antigravity_cli", "model": "one"}, {"executor_id": "antigravity_cli", "model": "one", "approval_id": "ap-1"}]
    assert out["focus"] is True and out["now"].startswith("Redacción clara · Antigravity Antigravity está preparando")
    english = page(r"""await show(); await waitUntil(() => buttons().includes("Codex"), 4000, "the apps"); done({ text: bubbles().at(-1), buttons: buttons() });""", language="en")
    assert english["buttons"] == ["Codex", "Antigravity · one", "Do it by hand", "Cancel"] and "outside this computer" in english["text"]


@needs_node
@pytest.mark.parametrize("language,storage,levels,sent", [
    ("es", {}, ("Normal", "Normal"), ("medium", "gemini-4-argon-medium")),
    ("es", {"multiagent.gui.effort": "max"}, ("Extra", "Alto"), ("xhigh", "gemini-4-argon-high")),
    ("en", {"multiagent.gui.effort": "low"}, ("Low", "Low"), ("low", "gemini-4-argon-low"))])
def test_each_app_is_offered_with_its_model_and_its_level_and_that_is_what_goes(language, storage, levels, sent):
    ready = {"kind": "app", "enabled": True, "available": True, "selectable": True}
    options = [{**ready, "id": "codex_cli", "models": ["gpt-6"], "efforts": ["low", "medium", "high", "xhigh"]},
               {**ready, "id": "antigravity_cli", "models": ["gemini-4-argon-high", "gemini-4-argon-low", "gemini-4-argon-medium"]}]
    names = [f"Codex · {levels[0]}", f"Antigravity · gemini-4-argon · {levels[1]}"]
    bodies = [{"executor_id": "codex_cli", "model": None, "effort": sent[0]}, {"executor_id": "antigravity_cli", "model": sent[1]}]
    for name, body in zip(names, bodies):
        out = page(r"""
          await show(); await waitUntil(() => buttons().includes(__NAME__), 4000, "the apps: " + read()); const offered = buttons().slice(0, 2);
          press(__NAME__); await waitUntil(() => server.gate, 4000, "the launch");
          done({ offered, posts: server.posts.filter(([url]) => url.endsWith("app-step")).map(([, body]) => body) });
        """.replace("__NAME__", json.dumps(name)), language=language, storage=storage, server={"options": options})
        assert out["offered"] == names and out["posts"] == [body, {**body, "approval_id": "ap-1"}]


@needs_node
def test_by_hand_opens_the_usual_form_and_can_go_back_to_choosing():
    out = page(r"""
      await show(); await waitUntil(() => buttons().includes("Codex"), 4000, "the apps"); press("Hacerlo a mano");
      await waitUntil(() => byClass("office-step-form").length > 0, 4000, "the form"); await settle(80); const form = { buttons: buttons(), focus: hasClass(document.activeElement, "office-step-now") };
      press("Cambiar quién lo hace"); await waitUntil(() => buttons().includes("Codex"), 4000, "the apps again"); await settle();
      done({ form, back: byClass("office-step-form").length, focus: hasClass(document.activeElement, "office-step-now"), posts: server.posts.length });
    """)
    assert out["form"]["buttons"][0] == "Cambiar quién lo hace" and "Enviar respuesta" in out["form"]["buttons"] and out["form"]["focus"] is True
    assert out["back"] == 0 and out["focus"] is True and out["posts"] == 0


@needs_node
@pytest.mark.parametrize("server,words,names,links", [
    ({"level": "sensitive"}, "tus datos no salen a una app", [], [["Abrir Privacidad", "#offices/equipo-web"]]),
    ({"level": None}, "todavía no tiene nivel de privacidad", [], [["Abrir Privacidad", "#offices/equipo-web"]]),
    ({"allowed": False, "support": {"any": "permission_required"}}, "Falta tu permiso", [], [["Abrir Privacidad", "#offices/equipo-web"]]),
    ({"support": {"any": "step_not_supported"}}, "Una app no puede hacer este trabajo", [], []),
    ({"support": {"codex_cli": "app_needs_git"}}, "fuera de este equipo", ["Antigravity · one"], []),
    ({"options": []}, "No hay ninguna app", [], [["Abrir Apps y modelos", "#apps"]]),
])
def test_only_the_apps_that_can_do_it_are_offered_and_by_hand_always(server, words, names, links):
    out = page(r"""await show(); await has(__WORDS__); await settle(80); done({ buttons: buttons(), links: __LINKS__, text: bubbles().at(-1) });"""
               .replace("__WORDS__", json.dumps(words)).replace("__LINKS__", LINKS_JS), server=server)
    assert out["links"] == links and [name for name in out["buttons"] if not name.startswith("Abrir")] == [*names, "Hacerlo a mano", "Cancelar"]
    assert "undefined" not in out["text"] and "_" not in out["text"]


@needs_node
def test_who_can_do_it_could_not_be_read_says_so_and_can_be_checked_again():
    out = page(r"""
      await show(); await has("No se pudieron comprobar"); const failed = buttons(); server.noOptions = false; press("Comprobar otra vez");
      await waitUntil(() => buttons().includes("Codex"), 4000, "the apps"); await settle(); done({ failed, focus: hasClass(document.activeElement, "office-step-now"), buttons: buttons() });
    """, server={"noOptions": True})
    assert out["failed"] == ["Comprobar otra vez", "Hacerlo a mano", "Cancelar"] and out["buttons"][0] == "Codex" and out["focus"] is True


@needs_node
def test_advanced_mode_and_a_job_done_by_hand_keep_the_form():
    body = r"""await show(); await waitUntil(() => allElements(root).filter((n) => n.localName === "textarea").length > 1 || read().includes("Esperando"), 4000, "the form"); await settle(120); done({ text: read(), reads: server.reads });"""
    advanced = page(body, mode="advanced")
    assert "Elige quién lo hace" not in advanced["text"] and not [url for url in advanced["reads"] if "composer" in url]
    # The person wrote the text of before: the change they asked for is theirs too.
    again = page(body, server={**ONE_CHANGE, "texts": [{**TEXT, "provider": "me", "model": ""}]})
    assert "Elige quién lo hace" not in again["text"]


@needs_node
@pytest.mark.parametrize("language,use,copy,words", [("es", "Usar la versión anterior", "Copiar texto", "versión 1"), ("en", "Use the earlier version", "Copy text", "version 1")])
def test_the_text_of_before_can_be_used_when_the_app_cannot_change_it(language, use, copy, words):
    out = page(r"""
      await show(); await waitUntil(() => buttons().includes(__USE__), 4000, "the way out: " + read()); const before = buttons(), first = primary();
      press(__COPY__); await settle(); press(__USE__); await waitUntil(() => server.reason === "review", 4000, "the review"); await waitUntil(() => primary().length > 0 && buttons().length === 3, 4000, "the text"); await settle(80);
      done({ before, first, copied, posts: server.posts, bubbles: bubbles(), buttons: buttons(), focus: hasClass(document.activeElement, "office-step-now") });
    """.replace("__USE__", json.dumps(use)).replace("__COPY__", json.dumps(copy)), language=language,
        server={**ONE_CHANGE, "app": {**FAILED, "attempt": 2, "reason": "limit_reached"}})
    assert out["first"] == [out["before"][1]] and out["before"][3:5] == [use, copy] and len(out["before"]) == 6         # trying again is still the main one
    assert out["copied"] == ["Es un aparato que reparte internet sin cables."]
    assert [url for url, _ in out["posts"]] == ["runs/run-1/human-submit"]
    sent = out["posts"][0][1]
    assert json.loads(sent["raw_response"]) == {"title": TEXT["title"], "content": TEXT["content"]}
    assert (sent["step_id"], sent["attempt"]) == ("write_draft", 2)       # the step that waits now: the text is of its attempt 1
    assert sent["provider"] == "app:codex_cli" and sent["model"] == "gpt-6-luna" and words in sent["notes"] and "Codex" in sent["notes"]
    assert len([row for row in out["bubbles"] if "Codex" in row and "Es un aparato que reparte" in row]) == 2      # signed by who wrote it
    assert len(out["buttons"]) == 3 and out["focus"] is True                                              # it is in review again, for the person to decide


@needs_node
def test_the_text_of_before_is_offered_only_when_there_is_one_of_this_step():
    names = r"""await show(); await waitUntil(() => primary().length > 0 && !read().includes("Viendo"), 4000, "the buttons"); await settle(60); done({ buttons: buttons() });"""
    ready = page(names, storage=kept(phase="known", stepId="write_draft"), server=ONE_CHANGE)
    assert ready["buttons"] == ["Empezar", "Hacerlo a mano", "Usar la versión anterior", "Copiar texto", "Cancelar"]
    assert "Usar la versión anterior" not in page(names, server={"app": FAILED})["buttons"]
    other = {"past": [{**TEXT, "step_id": "write_draft"}], "step": "publish", "app": {**FAILED, "step_id": "publish"}}
    assert "Usar la versión anterior" not in page(names, server=other)["buttons"]
    # A text that the person pasted has no app to name.
    pasted = page(r"""await show(); await has("Intentar otra vez"); press("Usar la versión anterior"); await waitUntil(() => server.posts.length > 0, 4000, "it is sent"); await settle(); done({ posts: server.posts });""",
                  server={**ONE_CHANGE, "texts": [{**TEXT, "provider": "external_output", "model": ""}], "app": {**FAILED, "attempt": 2}})
    assert pasted["posts"][0][1]["provider"] == "human" and "Codex" not in pasted["posts"][0][1]["notes"]


@needs_node
@pytest.mark.parametrize("language,floor,words,first", [
    ("es", "quota_below_launch_floor", ["más del 85 % usado (queda menos del 15 %)", "No se envió nada"], "Empezar de todos modos"),
    ("en", "quota_below_launch_floor", ["more than 85 % used (less than 15 % left)", "Nothing was sent"], "Start anyway"),
    ("es", "quota_below_pause_floor", ["más del 90 % usado (queda menos del 10 %)", "otra app"], "Intentar otra vez"),
    ("en", "quota_below_pause_floor", ["more than 90 % used (less than 10 % left)", "another app"], "Try again"),
])
def test_little_quota_says_so_and_only_the_person_goes_on_with_it(language, floor, words, first):
    out = page(r"""
      await start(); await show(); await waitUntil(() => primary().includes(__FIRST__), 4000, "the button: " + read()); const text = bubbles().at(-1), names = primary();
      press(__FIRST__); await settle(200); done({ text, names, links: __LINKS__, posts: server.posts.filter(([url]) => url.endsWith("app-step")).map(([, body]) => body), storage: kept.get("multiagent.gui.office_step") });
    """.replace("__FIRST__", json.dumps(first)).replace("__LINKS__", LINKS_JS), language=language,
        server={"refuse": "low_quota", "refuseMore": {"limit": {"code": "low_quota", "reason": floor}}})
    assert all(word in out["text"] for word in words) and out["names"] == [first] and "Codex" in out["text"]
    accepted = [bool(body.get("accept_quota_warning")) for body in out["posts"]]
    if floor == "quota_below_launch_floor":
        assert accepted == [False, True, True] and out["posts"][1]["accept_quota_warning"] is True        # with its own click
    else:
        assert accepted == [False, False] and out["links"] == [["Pedirlo de nuevo" if language == "es" else "Ask for it again", "#new/office/equipo-web"]]


@needs_node
def test_accepting_little_quota_once_is_not_accepting_it_for_ever():
    out = page(r"""
      await start(); await show(); await has("Empezar de todos modos"); press("Empezar de todos modos"); await waitUntil(() => server.gate, 4000, "the launch"); server.fail("timeout"); await has("Intentar otra vez");
      press("Intentar otra vez"); await has("Empezar de todos modos"); done({ posts: server.posts.filter(([url]) => url.endsWith("app-step")).map(([, body]) => Boolean(body.accept_quota_warning)) });
    """, server={"refuse": "low_quota", "refuseMore": {"limit": {"code": "low_quota", "reason": "quota_below_launch_floor"}}})
    assert out["posts"] == [False, True, True, False]


@needs_node
def test_asking_again_opens_the_office_with_what_was_asked():
    body = r"""
      const { consumeFollowUpDraft } = await import(__THREAD_MODEL__); await show(); await has("Intentar otra vez");
      const link = allElements(root).find((n) => n.localName === "a" && hasClass(n, "office-step-link")); link.emit("click", { target: link, currentTarget: link, button: 0, __KEYS__ });
      done({ name: read(link), draft: consumeFollowUpDraft() });"""
    failed = {"app": {**FAILED, "reason": "limit_reached"}}
    out = page(body.replace("__KEYS__", ""), server=failed)
    assert out["name"] == "Pedirlo de nuevo" and out["draft"] == {"fromRunId": "run-1", "projectName": "Pilot", "followUpText": "Explica en dos frases qué es un punto de acceso Wi-Fi",
                                                                  "officeId": "equipo-web", "officeArea": "redaccion-clara"}
    assert page(body.replace("__KEYS__", "ctrlKey: true"), server=failed)["draft"] is None                    # a new tab does not take it
    assert page(body.replace("__KEYS__", ""), server={"app": {**FAILED, "reason": "app_unavailable"}})["draft"] is None   # that link goes elsewhere


# --- what the buttons leave behind ------------------------------------------------------------------------------------------

@needs_node
def test_cancelling_a_change_says_that_the_earlier_versions_go_too():
    body = r"""await show(); await has("Cancelar"); press("Cancelar"); await settle(); done({ asked: read(byClass("confirm")[0]) });"""
    second = page(body, server={"attempt": 2, "texts": [TEXT], "changes": ["Más corto"], "app": {**WORKING, "attempt": 2}})
    assert "ya no podrás usar las versiones anteriores" in second["asked"] and "No se puede deshacer" in second["asked"]
    assert "ya no escribirá este texto" in page(body, server={"app": WORKING})["asked"]


@needs_node
def test_the_focus_stays_with_the_person_after_sending_and_after_an_error():
    out = page(r"""
      await show(); await has("Usar este texto"); await settle(); const at = () => document.activeElement === document.body ? "nowhere" : document.activeElement.id || read(document.activeElement);
      server.down = true; press("Usar este texto"); await waitUntil(() => allElements(byClass("office-step-now")[0]).some((n) => hasClass(n, "error")), 4000, "the error"); await settle(60); const failed = at();
      await write("Hazlo más corto"); sendButton().focus(); sendButton().emit("click"); await settle(100); const unsent = [at(), box().value];
      press("Descartar"); await settle(); press("Sí, descartar"); await settle(100); const refused = at(); press("No, volver"); server.down = false; await settle(60);
      await write("Hazlo más corto"); sendButton().focus(); sendButton().emit("click"); await waitUntil(() => server.gate, 4000, "the second try"); await settle(80);
      done({ failed, unsent, refused, sent: at() });
    """, server={"reason": "review", "texts": [TEXT], "app": {**WORKING, "state": "delivered"}})
    assert out["failed"] == "Usar este texto" and out["refused"] == "Sí, descartar" and out["sent"] == "thread-inbox-text"
    assert out["unsent"] == ["thread-inbox-text", "Hazlo más corto"]


@needs_node
def test_the_focus_goes_to_the_new_card_only_when_it_was_in_the_one_that_goes():
    body = r"""
      await show(); await has("Lleva"); await settle(); __FOCUS__ await settle();
      const before = document.activeElement; server.deliver("Punto de acceso", "Es un aparato que reparte internet."); await has("Usar este texto"); await settle(80);
      const now = document.activeElement; done({ had: before !== document.body, card: hasClass(now, "office-step-now"), same: now === before, nobody: now === document.body });"""
    button = r"""allElements(root).find((n) => n.localName === "button" && read(n) === __NAME__).focus();"""
    for focus in (button.replace("__NAME__", '"Cancelar"'), 'press("Cancelar"); await settle(); ' + button.replace("__NAME__", '"Sí, cancelar"')):
        out = page(body.replace("__FOCUS__", focus), server={"app": WORKING})
        assert out == {**out, "had": True, "card": True}, focus
    writing = page(body.replace("__FOCUS__", "box().focus();"), server={"app": WORKING})
    reading = page(body.replace("__FOCUS__", ""), server={"app": WORKING})
    assert writing["had"] and writing["same"] and not writing["card"] and reading["nobody"] and not reading["card"]


@needs_node
def test_the_steps_bar_stays_after_a_decision_of_the_chat():
    out = page(r"""
      await show(); await has("Usar este texto"); const before = read(byClass("thread-progress")[0]);
      press("Usar este texto"); await waitUntil(() => server.status === "running", 4000, "the approval"); await settle(120);
      done({ before, after: read(byClass("thread-progress")[0]) });
    """, server={"reason": "review", "next": "publish", "texts": [TEXT], "app": {**WORKING, "state": "delivered"}})
    assert "Paso 1 de 2" in out["before"] and out["after"] and "Paso 2 de 2" in out["after"]


@needs_node
def test_runs_signs_a_step_of_an_app_with_its_name():
    out = page(r"""
      const { executorText } = await import(__TEXT__); const { producerLabel } = await import(__DETAIL__);
      const app = { kind: "human", provider: "app:codex_cli", model: "gpt-6-luna" }, hand = { kind: "human", provider: "ChatGPT", model: "x" };
      done({ app: executorText(app), bare: executorText({ ...app, model: "" }), hand: executorText(hand), model: executorText({ kind: "model", provider: "ollama", model: "gemma4" }),
        producer: producerLabel(app), other: producerLabel(hand), none: producerLabel(null) });
    """)
    assert out["app"] == out["producer"] == "Codex · gpt-6-luna" and out["bare"] == "Codex"
    lines = r"""
      const { actorText, historyText } = await import(__TEXT__); const draw = (entry) => [actorText(entry), historyText(entry)];
      const entry = { kind: "response_submitted", actor: "declared", step_id: "write_draft", attempt: 1, model: "gpt-6-luna" };
      done({ app: draw({ ...entry, provider: "app:codex_cli" }), hand: draw({ ...entry, provider: "ChatGPT" }) });"""
    es, en = page(lines), page(lines, language="en")
    assert es["app"] == ["Codex", "Codex entregó el texto del paso «write_draft» (intento 1)."]
    assert en["app"] == ["Codex", "Codex delivered the text for step “write_draft” (attempt 1)."]
    assert "Persona" in es["hand"][0] and "ChatGPT" in es["hand"][1] and "ChatGPT" in en["hand"][1]
    assert "persona" in out["hand"] and "ChatGPT" in out["hand"] and "Persona" in out["other"] and "gemma4" in out["model"] and out["none"] == "—"


# --- the real server ----------------------------------------------------------------------------------------------------------

def test_a_long_change_comes_back_whole_and_a_pasted_text_is_not_signed_by_the_app(world):  # noqa: F811
    request = ("Explica qué es un punto de acceso. " * 200)[:3999] + "."
    run_id = waiting(world, request=request)
    assert approved(world, run_id, {"executor_id": "codex_cli", "model": "gpt-6-luna"})[0].json()["reason"] == ""
    before = world.client.get(f"/gui/api/runs/{run_id}", headers=world.headers).json()
    assert [item["provider"] for item in before["history"] if item["kind"] == "response_submitted"] == ["app:codex_cli"]
    assert before["counters"]["human_steps"] == 0                                             # an app wrote it, not a person
    preview = world.services.runs.external_output_preview(run_id, {"title": "Mine", "content": "I wrote this one."})
    world.services.runs.external_output_confirm(run_id, preview["id"], actor="user:local")
    thread = world.client.get(f"/gui/api/threads/runs/{run_id}", headers=world.headers).json()
    assert thread["entries"][0]["message_kind"] == "initial" and thread["entries"][0]["text"] == request
    signed = [(entry["attempt"], entry["executor"]["provider"]) for entry in thread["entries"] if entry["kind"] == "step"]
    assert signed == [(1, "app:codex_cli"), (2, "external_output")]
    steps = world.client.get(f"/gui/api/runs/{run_id}", headers=world.headers).json()["steps"]
    assert steps[0]["executor"]["provider"] == "external_output"   # Runs says the same
    feedback = ("Hazlo más corto, por favor. " * 200)[:3999] + "."
    assert world.client.post(f"/gui/api/runs/{run_id}/changes", headers=world.headers, json={"feedback": feedback}).status_code == 200
    history = world.client.get(f"/gui/api/runs/{run_id}", headers=world.headers).json()["history"]
    assert [item["feedback"] for item in history if item["kind"] == "changes_requested"] == [feedback] and len(feedback) == 4000


# --- the store and the pieces it shares ---------------------------------------------------------------------------------------

@needs_node
def test_a_double_press_launches_once_and_the_launch_waits_for_its_turn():
    out = page(r"""
      server.status = "queued"; const heard = []; const stop = step.subscribeAppStep((id) => heard.push(id));
      const first = start(), second = start(); await settle(120); const early = server.posts.length, live = step.appStepRecord("run-1");
      server.status = "waiting_human"; await waitUntil(() => server.gate, 4000, "the launch");
      server.deliver("T", "C"); const answers = await Promise.all([first, second]); stop();
      const bad = await step.startAppStep({ runId: "run-1", executorId: "codex_cli", model: null, token: "t", minAttempt: 1 });
      done({ early, live, answers, posts: urls().length, heard: heard.length > 1, same: first === second, bad });
    """)
    assert out["early"] == 0 and out["live"]["executorId"] == "codex_cli" and out["same"] is True and out["posts"] == 4 and out["heard"]
    assert out["answers"][0]["reason"] == "" and out["bad"]["reason"] == "run_changed"      # the run already has its text
    stored = json.loads(next(iter(out["storage"].values())))
    assert "codex_cli" in json.dumps(stored) and "Punto" not in json.dumps(stored) and "Explica" not in json.dumps(stored)


@needs_node
def test_the_follow_up_draft_names_the_office_only_when_there_is_one():
    out = run_node(r"""
      const m = await import(__THREAD_MODEL__); const o = await import(__MODEL__);
      const plain = m.saveFollowUpDraft({ fromRunId: "r", projectName: "P", followUpText: "x" }); m.consumeFollowUpDraft();
      const office = m.saveFollowUpDraft({ fromRunId: "r", projectName: "P", followUpText: "x", officeId: "cafe", officeArea: "menu" });
      console.log(JSON.stringify({ plain, office, read: m.consumeFollowUpDraft(), none: m.saveFollowUpDraft({ followUpText: " ", officeId: "cafe" }),
        ids: [o.officeOf("mi-cafe__menu_semanal"), o.officeOf("menu"), o.officeOf(null)] }));
    """)
    assert out["plain"] == {"fromRunId": "r", "projectName": "P", "followUpText": "x"}
    assert out["office"] == out["read"] == {**out["plain"], "officeId": "cafe", "officeArea": "menu"} and out["none"] is None
    assert out["ids"] == [{"officeId": "mi-cafe", "areaId": "menu_semanal"}, {"officeId": "", "areaId": ""}, {"officeId": "", "areaId": ""}]


def test_the_help_of_a_change_does_not_promise_an_app_for_a_text_of_the_person():
    english = (JS / "help-text-runs.js").read_text(encoding="utf-8").split('"thread.office_change": {')[1].split("}")[0]
    spanish = (STATIC_DIR / "i18n" / "es" / "runs.js").read_text(encoding="utf-8").split('"help.thread.office_change": {')[1].split("}")[0]
    assert "If an app wrote the text, it prepares another version when you send it and uses its usage limit again." in english
    assert "Si el texto lo hizo una app, ella prepara otra versión cuando lo mandas y usa su cupo otra vez." in spanish
    assert english.count("usage limit") == spanish.count("cupo") == 1          # said only of a text that an app wrote


def test_the_new_files_are_text_only_and_loaded_by_the_page():
    css = (STATIC_DIR / "office-step.css").read_text(encoding="utf-8")
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgb\(|!important|@import", css)
    assert '<link rel="stylesheet" href="/gui/static/office-step.css">' in (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    for name in ("office-step.js", "office-step-model.js"):
        source = (JS / name).read_text(encoding="utf-8")
        for bad in ("innerHTML", "__html", "style=", "eval(", "localStorage"):
            assert bad not in source, (name, bad)


# --- a real browser ---------------------------------------------------------------------------------------------------------

EDGE_PAGE = """<!doctype html><html lang="es"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>t19a</title>
<link rel="icon" href="data:,">__SHEETS__<body><div class="app"><main class="content" id="root"></main></div>
<script type="module">
  import { setLanguage } from "/gui/static/js/i18n.js";
  import { setCurrentMode } from "/gui/static/js/gui-mode.js";
  import { RunThread } from "/gui/static/js/thread.js";
  import { render, html } from "/gui/static/vendor/htm-preact-standalone.module.js";
  __SERVER__
  const root = document.getElementById("root");
  setCurrentMode("simple");
  window.show = (config, language, help) => { render(null, root); sessionStorage.clear(); localStorage.clear(); setLanguage(language); document.documentElement.dataset.help = help;
    if (config.app) config.app.started_at = new Date(Date.now() - 83000).toISOString();
    window.server = makeServer(config); window.fetch = window.server.fetch; window.copied = [];
    navigator.clipboard.writeText = async (text) => { window.copied.push(text); };
    render(html`<${RunThread} key=${Math.random()} token="t" runId="run-1" />`, root); };
  window.ready = true;
</script>"""

EDGE_WALK = r"""
import { spawn } from "node:child_process";
import { writeFileSync } from "node:fs";
import net from "node:net";
const [url, edge, profile, shots] = process.argv.slice(1);
""" + EDGE_CLOSE_JS + r"""
const port = await new Promise((resolve) => { const s = net.createServer(); s.listen(0, "127.0.0.1", () => { const { port } = s.address(); s.close(() => resolve(port)); }); });
const browser = spawn(edge, ["--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check", `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`, "about:blank"], { stdio: "ignore" });
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
let ws;
try {
  let target; for (let n = 0; n < 150 && !target; n += 1) { try { target = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find((item) => item.type === "page"); } catch { /* not yet */ } if (!target) await pause(100); }
  ws = new WebSocket(target.webSocketDebuggerUrl); await new Promise((resolve) => { ws.onopen = resolve; });
  let id = 0; const open = new Map(), problems = [];
  ws.onmessage = ({ data }) => { const message = JSON.parse(data);
    if (message.method === "Runtime.exceptionThrown") problems.push(message.params.exceptionDetails.exception?.description || message.params.exceptionDetails.text);
    if (message.method === "Log.entryAdded" && message.params.entry.level === "error") problems.push(message.params.entry.text);
    if (message.id) { open.get(message.id)?.(message); open.delete(message.id); } };
  const send = (method, params = {}) => new Promise((resolve, reject) => { id += 1; open.set(id, (m) => (m.error ? reject(new Error(method + ": " + m.error.message)) : resolve(m.result))); ws.send(JSON.stringify({ id, method, params })); });
  const evaluate = async (expression) => { const { result, exceptionDetails } = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    if (exceptionDetails) throw new Error(exceptionDetails.exception?.description || exceptionDetails.text); return result.value; };
  const until = async (expression, label) => { for (const end = performance.now() + 30000; performance.now() < end; await pause(50)) if (await evaluate(`Boolean(${expression})`)) return; throw new Error("timeout: " + label + " | " + await evaluate("document.body.innerText")); };
  await send("Runtime.enable"); await send("Log.enable"); await send("Page.enable"); await send("Accessibility.enable");
  await send("Page.navigate", { url }); await until(`window.ready && __STYLES__`, "the page");
  const said = (text) => until(`document.body.innerText.includes(${JSON.stringify(text)})`, text);
  const measure = `(() => {
    const seen = (el) => el.getClientRects().length > 0;
    const targets = [...document.querySelectorAll("#root .btn, #root textarea, #root .office-step-link")].filter(seen);
    const composer = document.querySelector(".thread-composer").getBoundingClientRect();
    return { overflow: document.documentElement.scrollWidth - innerWidth, targets: targets.length,
      small: targets.map((el) => { const r = el.getBoundingClientRect(); return { text: el.textContent.trim().slice(0, 30), h: r.height, w: r.width }; }).filter((r) => r.h < 43.9 || r.w < 43.9),
      wide: [...document.querySelectorAll("#root *")].filter(seen).filter((el) => !el.closest(".sr-only") && el.getBoundingClientRect().right > innerWidth + 0.5).map((el) => el.className || el.localName),
      box: Math.abs(innerHeight - composer.bottom) < 40, text: document.getElementById("root").innerText }; })()`;
  const cases = [], out = {}, cfg = __CFG__;
  for (const [width, scheme] of [[1280, "light"], [390, "light"], [375, "light"], [375, "dark"]]) for (const help of ["off", "on"]) for (const [name, item] of Object.entries(cfg)) {
    await send("Emulation.setDeviceMetricsOverride", { width, height: 812, deviceScaleFactor: 1, mobile: width < 600 });
    await send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-color-scheme", value: scheme }] });
    await evaluate(`window.show(${JSON.stringify(item.server)}, "es", "${help}")`); await said(item.until);
    if (item.press) { await evaluate(`[...document.querySelectorAll("#root .btn")].find((el) => el.innerText.trim() === ${JSON.stringify(item.press)}).click()`); await said(item.then); }
    await pause(150); await evaluate("scrollTo(0, document.documentElement.scrollHeight)"); await pause(50);
    cases.push({ width, scheme, help, name, ...await evaluate(measure) });
    if (shots) writeFileSync(`${shots}/${name}-${width}-${scheme}-${help}.png`, Buffer.from((await send("Page.captureScreenshot")).data, "base64"));
  }
  // With the keyboard alone, at the width of a phone, from the text to the change.
  const key = async (name, code, text) => { for (const type of [text ? "keyDown" : "rawKeyDown", "keyUp"]) await send("Input.dispatchKeyEvent", { type, key: name, code: name, windowsVirtualKeyCode: code, ...(text && type === "keyDown" ? { text } : {}) }); };
  const active = () => evaluate(`document.activeElement.id || document.activeElement.getAttribute("aria-label") || document.activeElement.innerText.trim()`);
  await evaluate(`window.show(${JSON.stringify(cfg.review.server)}, "es", "off")`); await said(cfg.review.until);
  await evaluate(`[...document.querySelectorAll("#root .btn")].find((el) => el.innerText.trim() === "Usar este texto").focus()`);
  await key("Tab", 9); out.next = await active(); await key("Enter", 13, "\r"); await pause(80); out.box = await active();
  await send("Input.insertText", { text: "Hazlo más corto" }); await key("Enter", 13, "\r"); await until("window.server.gate", "the second try"); await said("está preparando tu texto");
  out.live = await evaluate(`[...document.querySelectorAll(".office-step-status")].map((el) => [el.getAttribute("role"), el.textContent])`);
  await evaluate(`window.server.deliver("Más corto", "Reparte internet.")`); await said("Reparte internet.");
  out.ready = await evaluate(`document.querySelector(".office-step-status").textContent`);
  await evaluate(`document.getElementById("thread-inbox-text").focus()`); await send("Input.insertText", { text: "Más amable" }); await key("Tab", 9); out.arrow = await active();
  await key("Enter", 13, "\r"); await until("window.server.gate", "the third try"); await pause(150); out.after = await active();
  await evaluate(`window.server.deliver("Con gusto", "Reparte internet, con gusto.")`); await said("con gusto.");
  const { nodes } = await send("Accessibility.getFullAXTree"); out.names = nodes.filter((n) => !n.ignored && ["button", "textbox"].includes(n.role?.value)).map((n) => n.name?.value);
  console.log(JSON.stringify({ problems, cases, ...out }));
} finally { ws?.close(); await closeEdge(browser, port); }
""".replace("__STYLES__", STYLES_IN_JS)

LONG = {"title": "Punto de acceso Wi-Fi", "provider": "app:codex_cli", "model": "gpt-6-luna",
        "content": "Un punto de acceso Wi-Fi es un aparato que reparte internet sin cables por tu casa o tu negocio.\n\n"
                   "- Se conecta al módem con un cable.\n- Tus teléfonos y computadoras se conectan a él.\n\n" + "Palabramuylarga" * 12}
CASES = {
    "working": {"server": {"app": WORKING}, "until": "está preparando tu texto"},
    "review": {"server": {"reason": "review", "texts": [LONG], "app": {**WORKING, "state": "delivered"}}, "until": "Usar este texto"},
    "needs": {"server": {"reason": "review", "texts": [{**LONG, "title": "Falta la página", "content": "Escribe aquí el texto de la página: [página]."}],
                         "app": {**WORKING, "state": "delivered", "needs_info": True}}, "until": "le falta un dato"},
    "failed": {"server": {"app": {**WORKING, "state": "failed", "reason": "limit_reached", "limit": {"resets_at": "2026-12-28T20:30:00"}}}, "until": "Intentar otra vez"},
    "protected": {"server": {"app": {**WORKING, "state": "failed", "reason": "level_required"}}, "until": "Intentar otra vez"},
    "versions": {"server": {"reason": "review", "attempt": 2, "texts": [LONG, {**LONG, "content": "Reparte internet sin cables."}], "changes": ["Hazlo más corto, en una sola frase"],
                            "app": {**WORKING, "attempt": 2, "state": "delivered"}}, "until": "Usar este texto"},
    "done": {"server": {"status": "completed", "texts": [LONG]}, "until": "Copiar texto"},
    "notes": {"server": {"status": "completed", "texts": [{**LONG, "app_notes": {"items": ["Check the date. " * 15, "https://example.org/" + "a" * 120], "omitted": 1, "withheld": 2}}]},
              "until": "Notas de Codex", "press": "Notas de Codex", "then": "Check the date."},
    "cancel": {"server": {"app": WORKING}, "until": "está preparando tu texto", "press": "Cancelar", "then": "Seguir esperando"},
    "cancel_change": {"server": {"attempt": 2, "texts": [LONG], "changes": ["Hazlo más corto"], "app": {**WORKING, "attempt": 2}}, "until": "está preparando tu texto",
                      "press": "Cancelar", "then": "ya no podrás usar las versiones anteriores"},
    "fields": {"server": {"reason": "review", "past": [{**LONG, "step_id": "write_draft"}], "step": "publish", "texts": [MORE]}, "until": "#wifi #casa"},
    "hand": {"server": {"app": {**WORKING, "state": "failed", "reason": "app_unavailable"}}, "until": "Hacerlo a mano", "press": "Hacerlo a mano", "then": "Volver a Codex"},
}


@needs_node
@needs_edge
def test_in_edge_it_fits_works_with_the_keyboard_and_says_when_it_ends(tmp_path):
    sheets = "".join(re.findall(r'<link rel="stylesheet"[^>]*>', (STATIC_DIR / "index.html").read_text(encoding="utf-8")))
    body = EDGE_PAGE.replace("__SHEETS__", sheets).replace("__SERVER__", SERVER_JS).encode("utf-8")

    class Handler(http.server.SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def guess_type(self, path):
            return {".js": "text/javascript", ".css": "text/css"}.get(Path(str(path)).suffix.lower()) or super().guess_type(path)

        def translate_path(self, path):
            return super().translate_path(path.removeprefix("/gui/static"))

        def do_GET(self):
            if self.path.split("?")[0] != "/t19a.html":
                return super().do_GET()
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
        done = subprocess.run([NODE, "--input-type=module", "-e", EDGE_WALK.replace("__CFG__", json.dumps(CASES)),
                               f"http://127.0.0.1:{server.server_address[1]}/t19a.html", str(EDGE), str(tmp_path / "edge-profile"),
                               os.environ.get("MAF_EDGE_SHOTS", "")], capture_output=True, text=True, encoding="utf-8", timeout=300)
    finally:
        server.shutdown()
        server.server_close()
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    assert out["problems"] == [] and len(out["cases"]) == 8 * len(CASES)
    for case in out["cases"]:
        where = (case["name"], case["width"], case["scheme"], case["help"])
        assert case["overflow"] <= 0 and case["wide"] == [] and case["small"] == [] and case["targets"] >= 2 and case["box"], (where, case)
        if case["name"] == "notes" and case["width"] == 390:
            assert "Check the date." in case["text"] and "1 nota no cabe aquí." in case["text"] and "2 notas no se muestran" in case["text"]
        if case["name"] == "hand":                                                    # the usual form keeps its own words
            continue
        for code in ("write_draft", "app:codex", "codex_cli", "execute_step", "limit_reached", "undefined", "null", "thread.office"):
            assert code not in case["text"], (where, code)
    assert out["next"] == "Pedir un cambio" and out["box"] == "thread-inbox-text"
    assert out["arrow"] == "Enviar el cambio" and out["after"] == "thread-inbox-text"
    assert out["live"] == [["status", "Codex está preparando tu texto."]] and out["ready"] == "El texto de Codex está listo."
    assert {"Usar este texto", "Pedir un cambio", "Enviar el cambio"} <= set(out["names"])
