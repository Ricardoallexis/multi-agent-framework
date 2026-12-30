# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T23: «Apps» paints each card with its own data, counts the checks it waits for and offers «Activate» only when it can.

The component and the pure models run in Node (skipped without it); the page runs there too with a small DOM and a double of the
server; one test measures the page in Edge at 390 px. Nothing here opens a real program or a real console."""
from __future__ import annotations

import functools
import http.server
import json
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

from edge_gate import EDGE, EDGE_CLOSE_JS, STYLES_IN_JS, EdgeServer, needs_edge
from multiagent.gui import STATIC_DIR
from tests.test_gui9_launch import DOM_PRELUDE

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
APPS = STATIC_DIR / "extensions" / "apps"
JS = STATIC_DIR / "js"
UI = JS / "ui"
VENDOR = STATIC_DIR / "vendor" / "htm-preact-standalone.module.js"


def run_node(script: str):
    done = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8",
                          timeout=60, env={**os.environ, "TZ": "UTC"})
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def model(body: str, language: str = "en"):
    return run_node(f"""
      Object.defineProperty(globalThis, "navigator", {{ value: {{ language: "en-US" }}, configurable: true }});
      const m = await import({json.dumps((APPS / 'model.js').as_uri())});
      const d = await import({json.dumps((APPS / 'discovery-model.js').as_uri())});
      const {{ setLanguage }} = await import({json.dumps((JS / 'i18n.js').as_uri())});
      setLanguage({json.dumps(language)});
      {body}
    """)


# A clock for the 10 s notices: long timers wait until the test fires them, short ones stay real.
CLOCK = r"""
const longTimers = new Map(); let longId = 1e9;
const realSet = globalThis.setTimeout, realClear = globalThis.clearTimeout;
globalThis.setTimeout = (run, delay = 0, ...rest) => {
  if (delay < 6000 || delay > 11000) return realSet(run, delay, ...rest);
  longTimers.set(++longId, { run, delay }); return longId;
};
globalThis.clearTimeout = (id) => { if (!longTimers.delete(id)) realClear(id); };
const fireLong = () => { const due = [...longTimers.values()]; longTimers.clear(); due.forEach((timer) => timer.run()); };
"""

# A page with a server the test answers by hand: `held` keeps the requests that wait, `calls` keeps their order.
PAGE = DOM_PRELUDE + CLOCK + f"""
Object.defineProperty(globalThis, "navigator", {{ value: {{ language: "en-US" }}, configurable: true }});
globalThis.setInterval = () => 0;
const {{ setCurrentMode }} = await import({json.dumps((JS / 'gui-mode.js').as_uri())});
const {{ setLanguage }} = await import({json.dumps((JS / 'i18n.js').as_uri())});
const {{ AppsView }} = await import({json.dumps((APPS / 'index.js').as_uri())});
const {{ render, html }} = await import({json.dumps(VENDOR.as_uri())});
""" + r"""
const calls = [];
const held = [];          // {key, answer(payload), fail()}
const hold = new Set();   // the keys that wait
const server = {};        // key -> payload or function
const keyOf = (path) => {
  const check = /connections\/([a-z_]+)\/check/.exec(path);
  if (check) return "check:" + check[1];
  if (path.includes("/connections?cached=1")) return "snapshot";
  if (path.includes("/connections/discovery")) return "discovery";
  if (path.includes("/executors/activations")) return "activations";
  if (path.includes("/setup/status")) return "setup";
  if (path.includes("/composer/options")) return "options";
  return path;
};
const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
globalThis.fetch = (path, options = {}) => {
  const key = keyOf(String(path));
  calls.push((options.method || "GET") + " " + key);
  if (hold.has(key)) return new Promise((resolve, reject) => held.push({
    key, answer: (payload) => resolve(reply(payload)), fail: () => reject(new Error("no answer")) }));
  const value = server[key];
  return Promise.resolve(reply(typeof value === "function" ? value() : value ?? {}));
};
const take = async (key) => {
  await waitUntil(() => held.some((item) => item.key === key), 5000, "request " + key);
  return held.splice(held.findIndex((item) => item.key === key), 1)[0];
};
const settle = () => new Promise((resolve) => realSet(resolve, 150));   // longer than the 100 ms Preact may take to run an effect here
const root = document.createElement("div");
const cards = () => allElements(root).filter((node) => hasClass(node, "apps-card"));
const card = (name) => cards().find((node) => allElements(node).some((part) => hasClass(part, "apps-card-name") && part.textContent === name));
const buttons = (scope) => allElements(scope).filter((node) => node.localName === "button");
const button = (scope, label) => buttons(scope).find((node) => node.textContent.trim() === label);
const wait = () => allElements(root).find((node) => hasClass(node, "wait")) || null;
const words = (node) => node ? node.textContent.replace(/\s+/g, " ").trim() : null;
const open = (mode, language = "en") => { setCurrentMode(mode); setLanguage(language); render(html`<${AppsView} token="fake" />`, root); };
const now = new Date().toISOString();
const old = new Date(Date.now() - 2 * 3600 * 1000).toISOString();
const codex = { id: "codex_cli", kind: "executor", measured: true, installed: true, session: "signed_in", available: false,
  reason: "disabled", missing_step: "enable", checked_at: now };
const claude = { ...codex, id: "claude_cli" };
const blank = (id) => ({ id, kind: "executor", measured: false });
const activation = (id, state) => ({ id, state });
"""


# --- the shared component ---------------------------------------------------------------------------------------------------

WAIT_PAGE = DOM_PRELUDE + CLOCK + f"""
Object.defineProperty(globalThis, "navigator", {{ value: {{ language: "en-US" }}, configurable: true }});
const {{ setLanguage }} = await import({json.dumps((JS / 'i18n.js').as_uri())});
const {{ Wait }} = await import({json.dumps((UI / 'index.js').as_uri())});
const {{ render, html }} = await import({json.dumps(VENDOR.as_uri())});
""" + r"""
const root = document.createElement("div");
const settle = () => new Promise((resolve) => realSet(resolve, 150));
const box = () => allElements(root).find((node) => hasClass(node, "wait")) || null;
const words = () => box() ? box().textContent.replace(/\s+/g, " ").trim() : null;
const bars = () => allElements(root).filter((node) => node.getAttribute("role") === "progressbar");
"""


@needs_node
def test_wait_says_what_it_waits_for_and_counts_only_with_a_total():
    out = run_node(WAIT_PAGE + r"""
      setLanguage("en");
      render(html`<${Wait} label="Reading" />`, root); await settle();
      const plain = { words: words(), role: box().getAttribute("role"), bars: bars().length };
      render(html`<${Wait} label="Checking" detail="Now: Codex" done=${3} total=${5} hint="Go on" className="mine" />`, root); await settle();
      const bar = bars()[0];
      const counted = { words: words(), bars: bars().length, now: bar.getAttribute("aria-valuenow"), max: bar.getAttribute("aria-valuemax"),
        text: bar.getAttribute("aria-valuetext"), mine: hasClass(box(), "mine"), style: allElements(root).some((node) => node.hasAttribute("style")) };
      render(html`<${Wait} label="Checking" done=${40} total=${100} />`, root); await settle();
      console.log(JSON.stringify({ plain, counted, hundred: words() }));
    """)
    assert out["plain"] == {"words": "Reading", "role": "status", "bars": 0}
    assert out["counted"]["bars"] == 1 and out["counted"]["text"] == "3 of 5"
    assert (out["counted"]["now"], out["counted"]["max"]) == ("3", "5")
    assert "Now: Codex" in out["counted"]["words"] and "Go on" in out["counted"]["words"]
    assert out["counted"]["mine"] is True and out["counted"]["style"] is False
    assert "40 of 100" in out["hundred"] and "%" not in out["hundred"]            # a count, never an invented percentage


@needs_node
def test_wait_says_it_is_slow_after_ten_seconds_and_clears_its_timer():
    out = run_node(WAIT_PAGE + r"""
      setLanguage("es");
      render(html`<${Wait} label="Leyendo" />`, root); await settle();
      const delays = [...longTimers.values()].map((timer) => timer.delay), before = words();
      fireLong(); await settle();
      const after = words();
      render(null, root);
      render(html`<${Wait} label="Leyendo" slowText="Codex tarda" since=${Date.now() - 3000} />`, root); await settle();
      const started = [...longTimers.values()].map((timer) => timer.delay);
      fireLong(); await settle();
      const named = words();
      // Another app becomes the oldest one: the notice goes away until that one is slow too.
      render(html`<${Wait} label="Leyendo" slowText="Claude tarda" since=${Date.now()} />`, root);
      const next = words(); await settle();
      const nextLater = words(), waiting = longTimers.size;
      render(null, root); await settle();
      const left = longTimers.size;
      render(html`<${Wait} label="Leyendo" slowText="" />`, root); await settle(); fireLong(); await settle();
      console.log(JSON.stringify({ delays, before, after, started, named, next, nextLater, waiting, left, off: words() }));
    """)
    assert out["delays"] == [10000] and out["before"] == "Leyendo"
    assert out["after"].replace(" ", "") == "LeyendoEstátardandomásdelonormal."
    assert 6500 <= out["started"][0] <= 7000 and out["named"].endswith("Codex tarda")
    assert "tarda" not in out["next"] and "tarda" not in out["nextLater"]
    assert out["waiting"] == 1 and out["left"] == 0 and out["off"] == "Leyendo"


def test_wait_is_a_shared_component_with_its_texts_in_both_languages():
    source = (UI / "wait.js").read_text(encoding="utf-8")
    header = source.split("import ", 1)[0]
    for prop in ("label", "detail", "done", "total", "hint", "slowText"):
        assert re.search(rf"^//   {prop}\b", header, re.M) or re.search(rf"^//   \S*/{prop}\b", header, re.M), prop
    assert "style=" not in source.split("import ", 1)[1] and "innerHTML" not in source
    assert "clearTimeout(" in source and 'role="status"' in source
    assert 'from "./wait.js"' in (UI / "index.js").read_text(encoding="utf-8")
    keys = [set(re.findall(r'"(common\.wait\.[a-z_]+)":', (STATIC_DIR / "i18n" / lang / "common.js").read_text(encoding="utf-8")))
            for lang in ("en", "es")]
    assert keys[0] == keys[1] == {"common.wait.now", "common.wait.hint", "common.wait.slow", "common.wait.slow_named"}
    apps = (APPS / "i18n.js").read_text(encoding="utf-8")
    for key in ("ext.apps.wait.checking", "ext.apps.wait.activations", "ext.apps.catalog.title"):
        assert apps.count(f'"{key}":') == 2, key


# --- the models -------------------------------------------------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize("language,label,detail,hint,slow", [
    ("en", "Checking your apps", "Now: Codex, Copilot", "You can keep using the app.", "Codex is taking longer than usual."),
    ("es", "Comprobando tus apps", "Ahora: Codex, Copilot", "Puedes seguir usando la app.", "Codex está tardando más de lo normal."),
])
def test_the_counter_rises_with_every_answer_and_names_the_apps_of_now(language, label, detail, hint, slow):
    out = model("""
      let checks = m.newChecks(5);
      for (const [id, at] of [["codex_cli", 1], ["claude_cli", 2], ["copilot_cli", 3]]) checks = m.checkStarted(checks, id, at);
      checks = m.checkAnswered(checks, "claude_cli");
      const one = m.checksWait(checks);
      const two = m.checksWait(m.checkAnswered(checks, "codex_cli"));
      console.log(JSON.stringify({ one, two, none: [m.checkStarted(null, "x", 1), m.checkAnswered(null, "x")],
        reading: m.checksWait(m.newChecks(0)).total }));
    """, language)
    assert out["one"] == {"label": label, "detail": detail, "done": 1, "total": 5, "hint": hint, "slowText": slow, "since": 1}
    assert out["two"]["done"] == 2 and out["two"]["since"] == 3 and "Copilot" in out["two"]["slowText"]
    assert out["none"] == [None, None] and out["reading"] is None


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_a_measured_card_is_real_while_another_one_is_still_checked(mode):
    out = model(f"""
      const row = {{ kind: "executor", measured: true, installed: true, session: "signed_in", available: false, reason: "disabled", missing_step: "enable" }};
      const payload = {{ connections: [{{ ...row, id: "claude_cli" }}, {{ id: "codex_cli", kind: "executor", measured: false, ui_state: "checking" }},
        {{ ...row, id: "copilot_cli", available: true, missing_step: null, reason: null }}] }};
      const states = {{ executors: [{{ id: "claude_cli", state: "ready" }}, {{ id: "codex_cli", state: "ready" }}, {{ id: "copilot_cli", state: "active" }}] }};
      const pick = (view) => view.executors.map((item) => ({{ id: item.id, chip: item.chip.status, actions: item.activation?.actions || [], step: item.simpleStep }}));
      console.log(JSON.stringify({{ answered: pick(m.buildAppsView(payload, null, {json.dumps(mode)}, states, true)),
        pending: pick(m.buildAppsView(payload, null, {json.dumps(mode)}, null, false)) }}));
    """)
    by_id = {item["id"]: item for item in out["answered"]}
    assert by_id["claude_cli"] == {"id": "claude_cli", "chip": "ready", "actions": ["activate"], "step": "activate"}
    assert by_id["copilot_cli"]["chip"] == "active"
    assert by_id["codex_cli"]["chip"] == "checking" and by_id["codex_cli"]["actions"] == [] and by_id["codex_cli"]["step"] == ""
    assert all(item["actions"] == [] and item["chip"] == "checking" for item in out["pending"])


@needs_node
def test_a_saved_result_never_offers_activate_until_the_app_is_measured():
    out = model("""
      const row = { id: "codex_cli", kind: "executor", measured: true, saved: true, installed: true, session: "signed_in", available: false,
        reason: "disabled", missing_step: "enable", checked_at: new Date(Date.now() - 7200e3).toISOString() };
      const pick = (state, extra) => { const item = m.buildAppsView({ connections: [{ ...row, ...extra }] }, null, "simple",
        { executors: [{ id: "codex_cli", state }] }, true).executors[0];
        return { actions: item.activation.actions, step: item.simpleStep, action: item.action?.kind || null, state: item.simpleState }; };
      console.log(JSON.stringify({ checking: pick("ready", { ui_state: "checking" }), failed: pick("ready", { ui_state: "failed" }),
        paused: pick("paused", { ui_state: "failed" }), active: pick("active", { ui_state: "checking" }), measured: pick("ready", { saved: false }) }));
    """)
    assert out["checking"]["actions"] == [] and out["checking"]["step"] == "" and out["checking"]["action"] is None
    assert "2 h ago" in out["checking"]["state"]
    assert out["failed"]["actions"] == [] and out["failed"]["step"] == "check"      # Details has «Check again»
    assert out["paused"]["actions"] == [] and out["paused"]["step"] == "check"
    assert out["active"]["actions"] == ["deactivate"]
    assert out["measured"]["actions"] == ["activate"] and out["measured"]["step"] == "activate"


@needs_node
@pytest.mark.parametrize("language,title", [("en", "Apps you can install"), ("es", "Apps que puedes instalar")])
def test_the_catalog_title_has_no_number_and_a_card_says_each_fact_once(language, title):
    out = run_node(PAGE + f"""
      server.snapshot = {{ connections: [codex, {{ id: "ollama", kind: "model", measured: true, installed: false, reachable: false,
        available: false, reason: "unreachable", checked_at: now }}] }};
      server.activations = {{ executors: [] }}; server.discovery = {{ answer: "accepted" }};
      server.setup = {{ allow_launch: true, console_supported: true, plans: {{}}, help_links: {{ ollama: "https://docs.ollama.com/windows" }} }};
      open("simple", {json.dumps(language)});
      await waitUntil(() => allElements(root).some((node) => hasClass(node, "apps-catalog-card")), 5000, "catalog"); await settle();
      const entry = allElements(root).find((node) => hasClass(node, "apps-catalog-card") && node.textContent.includes("Ollama"));
      const {{ t }} = await import({json.dumps((JS / 'i18n.js').as_uri())});
      const count = (text) => entry.textContent.split(text).length - 1;
      console.log(JSON.stringify({{ title: words(allElements(root).find((node) => node.id === "apps-install-catalog")),
        counts: ["ext.apps.catalog.price.free_plan", "ext.apps.catalog.account.none", "ext.apps.catalog.desc.ollama"].map((key) => count(t(key))),
        emptyDetails: allElements(entry).filter((node) => node.localName === "details").length }}));
      render(null, root);
    """)
    assert out == {"title": title, "counts": [1, 1, 1], "emptyDetails": 0}


# --- the page ---------------------------------------------------------------------------------------------------------------

@needs_node
def test_activations_are_asked_with_the_snapshot_and_a_measured_card_does_not_wait_for_the_others():
    out = run_node(PAGE + r"""
      hold.add("snapshot"); hold.add("check:codex_cli"); hold.add("activations");
      open("simple");
      const snapshot = await take("snapshot"); await settle();
      const together = calls.filter((call) => call === "GET activations").length;
      snapshot.answer({ connections: [claude, blank("codex_cli")] });
      const check = await take("check:codex_cli"); await settle();
      const pending = { claude: words(card("Claude")), activate: Boolean(button(root, "Activate")) };
      (await take("activations")).answer({ executors: [activation("claude_cli", "ready"), activation("codex_cli", "ready")] });
      await waitUntil(() => Boolean(button(card("Claude"), "Activate")), 5000, "the measured card");
      const measured = { codex: Boolean(button(card("Codex"), "Activate")), codexText: words(card("Codex")), wait: words(wait()) };
      check.answer(codex);
      (await take("activations")).answer({ executors: [activation("claude_cli", "ready"), activation("codex_cli", "ready")] });
      await waitUntil(() => Boolean(button(card("Codex"), "Activate")), 5000, "the last card");
      await waitUntil(() => !wait(), 5000, "the wait to go");
      console.log(JSON.stringify({ together, pending, measured, reads: calls.filter((call) => call === "GET activations").length }));
      render(null, root);
    """)
    assert out["together"] == 1
    assert "Checking" in out["pending"]["claude"] and out["pending"]["activate"] is False
    assert out["measured"]["codex"] is False and "Checking" in out["measured"]["codexText"]
    assert "0 of 1" in out["measured"]["wait"] and "Now: Codex" in out["measured"]["wait"]
    assert out["reads"] == 2                                                  # again after the checks, because there was one


@needs_node
def test_without_checks_the_activations_are_read_once():
    out = run_node(PAGE + r"""
      server.snapshot = { connections: [codex] }; server.activations = { executors: [activation("codex_cli", "ready")] };
      open("simple");
      await waitUntil(() => Boolean(button(root, "Activate")), 5000, "Activate"); await settle();
      console.log(JSON.stringify({ reads: calls.filter((call) => call === "GET activations").length, wait: words(wait()),
        checks: calls.filter((call) => call.includes("check:")).length }));
      render(null, root);
    """)
    assert out == {"reads": 1, "wait": None, "checks": 0}


@needs_node
def test_the_counter_also_rises_with_a_failed_check_says_who_is_slow_and_goes_away():
    out = run_node(PAGE + r"""
      const ids = ["claude_cli", "codex_cli", "copilot_cli"];
      ids.forEach((id) => hold.add("check:" + id));
      server.snapshot = { connections: ids.map(blank) }; server.activations = { executors: [] };
      open("simple", "es");
      const first = await take("check:claude_cli"), second = await take("check:codex_cli"), third = await take("check:copilot_cli"); await settle();
      const seen = [words(wait())];
      first.fail(); await waitUntil(() => /1 de 3/.test(words(wait())), 5000, "one"); await settle(); seen.push(words(wait()));
      fireLong(); await settle(); seen.push(words(wait()));
      second.answer(codex); await waitUntil(() => /2 de 3/.test(words(wait())), 5000, "two");
      third.fail(); await waitUntil(() => !wait(), 5000, "the end");
      console.log(JSON.stringify({ seen, timers: longTimers.size, busy: allElements(root)[0].getAttribute("aria-busy") }));
      render(null, root);
    """)
    assert "Comprobando tus apps · 0 de 3" in out["seen"][0] and "Ahora: Claude, Codex, Copilot" in out["seen"][0]
    assert "Puedes seguir usando la app" in out["seen"][0] and "tardando" not in out["seen"][0]
    assert "Ahora: Codex, Copilot" in out["seen"][1]
    assert "Codex está tardando más de lo normal." in out["seen"][2]
    assert out["timers"] == 0 and out["busy"] == "false"


@needs_node
def test_an_old_load_never_overwrites_the_new_one():
    out = run_node(PAGE + r"""
      ["snapshot", "activations", "check:codex_cli", "setup"].forEach((key) => hold.add(key));
      open("advanced");
      const oldActivations = await take("activations"), oldSetup = await take("setup");
      (await take("snapshot")).answer({ connections: [blank("codex_cli")] });
      const oldCheck = await take("check:codex_cli"); await settle();
      render(html`<${AppsView} token="other" />`, root);                       // a new load while the old one is still waiting
      const newActivations = await take("activations"), newSetup = await take("setup");
      (await take("snapshot")).answer({ connections: [{ ...codex, version: "9.9.9" }] });
      newActivations.answer({ executors: [activation("codex_cli", "active")] });
      newSetup.answer({ allow_launch: true, console_supported: true });
      await waitUntil(() => /Active/.test(words(card("Codex CLI"))), 5000, "the new state"); await settle();
      const before = words(card("Codex CLI"));
      oldActivations.answer({ executors: [activation("codex_cli", "ready")] });
      oldCheck.answer({ ...codex, version: "1.1.1" });
      oldSetup.answer({ allow_launch: true, console_supported: true, permissions: { codex_cli: { mode: "per_run", guide: "OLD" } } });
      await settle();
      console.log(JSON.stringify({ same: words(card("Codex CLI")) === before, before, wait: words(wait()), activate: Boolean(button(root, "Activate")) }));
      render(null, root);
    """)
    assert out["same"] is True and "9.9.9" in out["before"] and out["activate"] is False and out["wait"] is None


@needs_node
def test_refresh_keeps_the_known_states_and_a_failed_read_behaves_as_before():
    out = run_node(PAGE + r"""
      server.snapshot = { connections: [codex] }; server.activations = { executors: [activation("codex_cli", "active")] };
      open("advanced");
      const chip = () => words(allElements(card("Codex CLI")).find((node) => hasClass(node, "apps-card-summary")));
      await waitUntil(() => cards().length === 1 && /Active/.test(chip()), 5000, "active"); await settle();
      hold.add("activations"); hold.add("check:codex_cli");
      button(root, "Refresh").emit("click");
      const first = await take("activations"), check = await take("check:codex_cli"); await settle();
      const during = { deactivate: Boolean(button(root, "Turn off")), activate: Boolean(button(root, "Activate")) };
      first.fail(); await settle();
      const kept = Boolean(button(root, "Turn off"));
      check.answer(codex); (await take("activations")).fail();
      await waitUntil(() => /Activation status could not be loaded/.test(root.textContent), 5000, "the notice"); await settle();
      console.log(JSON.stringify({ during, kept, wait: words(wait()), fallback: Boolean(button(root, "Activate")) }));
      render(null, root);
    """)
    assert out == {"during": {"deactivate": True, "activate": False}, "kept": True, "wait": None, "fallback": True}


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_the_search_question_is_first_and_whole_until_it_is_answered_and_then_it_folds(mode):
    out = run_node(PAGE + f"""
      const mode = {json.dumps(mode)};
      const presets = [{{ app: "codex", id: "codex_cli", install: {{ command: ["npm", "install", "-g", "@openai/codex"], source: "https://example.test", source_date: "2026-11-19" }} }}];
      const reads = {{ codex: [["--version"]] }};
      server.snapshot = {{ connections: [codex, {{ id: "claude_cli", kind: "executor", measured: true, installed: false, available: false,
        reason: "not_installed", missing_step: "install", checked_at: now }}] }};
      server.activations = {{ executors: [] }};
      const out = {{}};
      for (const [name, answer] of [["none", null], ["accepted", "accepted"], ["declined", "declined"]]) {{
        server.discovery = {{ answer, at: answer ? now : null, presets, reads }};
        open(mode);
        await waitUntil(() => allElements(root).some((node) => hasClass(node, "apps-discovery")) && cards().length === 2, 5000, "the page"); await settle();
        const all = allElements(root), at = (cls) => all.findIndex((node) => hasClass(node, cls));
        const box = all[at("apps-discovery")], fold = allElements(box).find((node) => node.localName === "details");
        const inside = fold ? words(fold) : "", whole = words(box);
        out[name] = {{ order: [["search", at("apps-discovery")], ["cards", at("apps-card")], ["catalog", at("apps-catalog")], ["rest", at("apps-agents")]]
            .sort((a, b) => a[1] - b[1]).map((item) => item[0]), folded: Boolean(fold),
          diskInView: /never across the whole disk/.test(whole) && !/never across the whole disk/.test(inside),
          diskSomewhere: /never across the whole disk/.test(whole), note: /does not install apps/.test(whole),
          command: whole.includes("npm install") ? (inside.includes("npm install") ? "folded" : "in view") : "none",
          withdraw: fold ? Boolean(button(fold, "Withdraw consent")) : false,
          search: Boolean(button(box, "Search once")) && !(fold && button(fold, "Search once")) }};
        render(null, root);
      }}
      console.log(JSON.stringify(out));
    """)
    assert out["none"]["order"] == ["search", "cards", "catalog", "rest"]
    assert out["none"]["folded"] is False and out["none"]["diskInView"] is True and out["none"]["note"] is True and out["none"]["search"] is True
    for name in ("accepted", "declined"):
        assert out[name]["order"] == ["cards", "search", "catalog", "rest"], name
        assert out[name]["folded"] is True and out[name]["diskInView"] is False and out[name]["diskSomewhere"] is True, name
    assert out["accepted"]["withdraw"] is True and out["accepted"]["command"] == ("folded" if mode == "advanced" else "none")
    assert out["declined"]["search"] is True


@needs_node
def test_the_undecided_help_question_stays_in_view_and_a_decided_one_folds():
    out = run_node(PAGE + r"""
      server.snapshot = { connections: [codex] }; server.activations = { executors: [] };
      const out = {};
      for (const [name, help] of [["none", null], ["accepted", "accepted"]]) {
        server.discovery = { answer: "accepted", at: now, presets: [], reads: {}, help_read: { answer: help, at: now } };
        open("simple");
        await waitUntil(() => allElements(root).some((node) => hasClass(node, "apps-discovery-help")) && cards().length === 1, 5000, "help"); await settle();
        const fold = allElements(root).find((node) => hasClass(node, "apps-discovery-more"));
        out[name] = { folded: allElements(fold).some((node) => hasClass(node, "apps-discovery-help")),
          note: /never saved, shown or sent/.test(root.textContent) };
        render(null, root);
      }
      console.log(JSON.stringify(out));
    """)
    assert out == {"none": {"folded": False, "note": True}, "accepted": {"folded": True, "note": True}}


@needs_node
def test_there_is_a_space_before_open_settings():
    out = run_node(PAGE + r"""
      server.snapshot = { connections: [codex] }; server.activations = { executors: [] }; server.discovery = { answer: "accepted" };
      open("simple");
      await waitUntil(() => allElements(root).some((node) => hasClass(node, "apps-agents-link")), 5000, "the link");
      console.log(JSON.stringify(allElements(root).find((node) => hasClass(node, "apps-agents-simple")).textContent));
      render(null, root);
    """)
    assert out.endswith("your own agent. Open Settings")


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
@pytest.mark.parametrize("console", [True, False])
def test_each_card_has_at_most_one_main_action(mode, console):
    out = run_node(PAGE + f"""
      const plan = {{ command: ["tool", "run"], source: "https://example.test", source_date: "2026-11-19" }};
      const steps = {{ install: plan, login: plan, notice: plan }};
      server.setup = {{ allow_launch: {json.dumps(console)}, console_supported: true, help_links: {{ ollama: "https://docs.ollama.com/windows" }},
        plans: Object.fromEntries(["claude_cli", "codex_cli", "copilot_cli", "antigravity_cli"].map((id) => [id, steps])) }};
      server.discovery = {{ answer: "accepted" }};
      server.snapshot = {{ connections: [
        {{ ...claude, installed: false, reason: "not_installed", missing_step: "install" }}, codex,
        {{ ...codex, id: "copilot_cli", session: "unknown", reason: "session_unverifiable", missing_step: null }},
        {{ ...codex, id: "antigravity_cli", reason: "notice_not_accepted", notice_accepted: false }},
        {{ id: "gemini", kind: "model", measured: true, available: false, reason: "tls_certificate", checked_at: now, tls_fix: {{ trust: "system", label: "Use the system store" }} }},
        {{ id: "openai", kind: "model", measured: true, available: false, reason: "key_missing", missing_step: "key", checked_at: now }},
        {{ id: "ollama", kind: "model", measured: true, installed: false, available: false, reason: "not_installed", missing_step: "install", checked_at: now }}] }};
      server.activations = {{ executors: [activation("claude_cli", "not_installed"), activation("codex_cli", "ready"), activation("copilot_cli", "ready"), activation("antigravity_cli", "ready")] }};
      open({json.dumps(mode)});
      await waitUntil(() => cards().length > 0 && !wait() && Boolean(button(root, "Activate")), 5000, "the cards"); await settle();
      const main = (scope) => allElements(scope).filter((node) => hasClass(node, "btn") && !hasClass(node, "secondary")).map((node) => words(node));
      const read = () => cards().forEach((node) => {{ out[words(allElements(node).find((part) => hasClass(part, "apps-card-name")))] = main(node); }});
      const out = {{}}; read();
      if ({json.dumps(mode)} === "advanced") for (const label of ["Local", "API"]) {{
        const tab = allElements(root).find((node) => node.getAttribute("role") === "tab" && node.textContent.trim() === label);
        tab.emit("click"); await settle(); read();
      }}
      const catalog = allElements(root).filter((node) => hasClass(node, "apps-catalog-card")).map(main);
      console.log(JSON.stringify({{ out, catalog }}));
      render(null, root);
    """)
    step = "Do it for me" if console else "Guide me"
    cards = out["out"]
    # USO-T19: simple mode calls each app by its short name; advanced, by the program that is installed.
    claude, codex, copilot, agy = (("Claude", "Codex", "Copilot", "Antigravity") if mode == "simple"
                                   else ("Claude Code", "Codex CLI", "GitHub Copilot CLI", "Antigravity (agy)"))
    assert cards[claude] == [step] and cards[codex] == ["Activate"]
    assert cards[copilot] == ["Activate"]                                     # an optional sign-in never competes with it
    assert cards[agy] == ["Activate"]                                         # UX-T32: activating it already accepts its notice
    assert cards["Gemini"] == ["Use the system store"] and cards["OpenAI"] == ["Save key"] and cards["Ollama"] == ["Guide me"]
    assert out["catalog"] and all(len(item) == 1 for item in out["catalog"])


@needs_node
def test_an_old_answer_neither_shows_its_error_nor_replaces_the_options_of_the_new_load():
    out = run_node(PAGE + r"""
      const model = (name) => ({ options: [{ id: "codex_cli", default_model: name }] });
      const problem = () => /Could not read/.test(root.textContent);
      server.activations = { executors: [] };
      server.setup = { allow_launch: true, console_supported: true };
      hold.add("snapshot"); hold.add("options");
      open("simple");
      const oldList = await take("snapshot"); await settle();
      render(html`<${AppsView} token="second" />`, root);                      // the list of the first load is still waiting
      const rows = { connections: [codex, { ...claude, installed: false, reason: "not_installed", missing_step: "install" }] };
      (await take("snapshot")).answer(rows);
      const secondOptions = await take("options"); await settle();
      const catalog = () => allElements(root).some((node) => hasClass(node, "apps-catalog"));
      const before = catalog();
      oldList.fail(); await settle();
      const list = { before, after: catalog(), problem: problem() };
      render(html`<${AppsView} token="third" />`, root);                       // and now the options of the second one
      (await take("snapshot")).answer(rows);
      const thirdOptions = await take("options");
      thirdOptions.answer(model("new-model"));
      await waitUntil(() => /new-model/.test(root.textContent), 5000, "the new options");
      secondOptions.answer(model("old-model")); await settle();
      const kept = /new-model/.test(root.textContent) && !/old-model/.test(root.textContent);
      render(html`<${AppsView} token="fourth" />`, root);
      (await take("snapshot")).answer(rows);
      const fourthOptions = await take("options"); await settle();
      render(html`<${AppsView} token="fifth" />`, root);
      (await take("snapshot")).answer(rows);
      (await take("options")).answer(model("last-model"));
      await waitUntil(() => /last-model/.test(root.textContent), 5000, "the last options");
      fourthOptions.fail(); await settle();
      console.log(JSON.stringify({ list, kept, last: /last-model/.test(root.textContent), problem: problem() }));
      render(null, root);
    """)
    assert out == {"list": {"before": True, "after": True, "problem": False}, "kept": True, "last": True, "problem": False}


@needs_node
def test_the_reads_after_an_answer_of_the_search_do_not_replace_those_of_a_newer_load():
    out = run_node(PAGE + r"""
      const model = (name) => ({ options: [{ id: "codex_cli", default_model: name }] });
      server.snapshot = { connections: [codex] }; server.activations = { executors: [] }; server.discovery = { answer: null };
      server.options = model("first-model");
      open("simple");
      await waitUntil(() => /first-model/.test(root.textContent) && Boolean(button(root, "Search once")), 5000, "the page"); await settle();
      server.discovery = { discovery: { answer: "accepted" }, connections: [codex] };
      hold.add("options");
      button(root, "Search once").emit("click");
      const afterAnswer = await take("options"); await settle();
      server.discovery = { answer: "accepted" };
      render(html`<${AppsView} token="second" />`, root);
      (await take("options")).answer(model("new-model"));
      await waitUntil(() => /new-model/.test(root.textContent), 5000, "the new options");
      afterAnswer.answer(model("old-model")); await settle();
      console.log(JSON.stringify(/new-model/.test(root.textContent) && !/old-model/.test(root.textContent)));
      render(null, root);
    """)
    assert out is True


# The small DOM has no focus of its own: an element that left the page leaves the focus on the body, as a browser does.
FOCUS = r"""
let focused = null;
FakeNode.prototype.focus = function () { focused = this; };
Object.defineProperty(document, "activeElement", { get: () => (focused && allElements(root).includes(focused) ? focused : document.body) });
const search = () => allElements(root).find((node) => hasClass(node, "apps-discovery"));
const place = () => { const active = document.activeElement;
  return active === document.body ? "body" : allElements(search()).includes(active) ? (hasClass(active, "apps-step-title") ? "title" : active.localName) : "elsewhere"; };
"""


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_after_an_answer_the_focus_goes_to_the_search_card_only_when_it_was_lost(mode):
    out = run_node(PAGE + FOCUS + f"""
      const mode = {json.dumps(mode)};""" + r"""
      const out = {};
      server.snapshot = { connections: [codex] }; server.activations = { executors: [] };
      const press = async (label, saved, move) => {
        const pressed = button(search(), label); pressed.focus();
        server.discovery = saved; hold.add("discovery"); pressed.emit("click");
        const put = await take("discovery"); hold.delete("discovery");
        if (move) allElements(card(mode === "simple" ? "Codex" : "Codex CLI")).find((node) => node.localName === "summary").focus();
        put.answer(saved); await settle();
      };
      const start = async (discovery) => { render(null, root); focused = null; server.discovery = discovery; open(mode);
        await waitUntil(() => Boolean(search()) && cards().length === 1, 5000, "the page"); await settle(); };
      await start({ answer: null }); out.opened = place();
      await press("Search once", { discovery: { answer: "accepted" }, connections: [codex] }); out.accepted = place();
      const title = allElements(search()).find((node) => hasClass(node, "apps-step-title")); out.tabindex = title.getAttribute("tabindex");
      await start({ answer: null }); await press("Not now", { discovery: { answer: "declined" }, connections: [codex] }); out.declined = place();
      await start({ answer: null }); await press("Search once", { discovery: { answer: "accepted" }, connections: [codex] }, true); out.moved = place();
      console.log(JSON.stringify(out));
      render(null, root);
    """)
    assert out == {"opened": "body", "accepted": "title", "tabindex": "-1", "declined": "title", "moved": "elsewhere"}


@needs_node
def test_search_once_shows_the_progress_and_no_card_still_says_not_searched():
    out = run_node(PAGE + FOCUS + r"""
      const unsearched = { id: "codex_cli", kind: "executor", measured: true, reason: "consent_required", discovery: "consent_required", checked_at: now };
      server.snapshot = { connections: [unsearched] }; server.activations = { executors: [] }; server.discovery = { answer: null };
      open("simple"); await waitUntil(() => Boolean(search()) && cards().length === 1, 5000, "the page"); await settle();
      const before = words(card("Codex"));
      server.snapshot = { connections: [blank("codex_cli")] }; server["check:codex_cli"] = codex;
      hold.add("discovery"); hold.add("check:codex_cli"); button(search(), "Search once").emit("click");
      const put = await take("discovery"); hold.delete("discovery"); server.discovery = { answer: "accepted" };
      put.answer({ discovery: { answer: "accepted" }, connections: [blank("codex_cli")] });
      const check = await take("check:codex_cli"); await settle();
      const during = { wait: words(wait()), card: words(card("Codex")) };
      check.answer(codex); await settle();
      console.log(JSON.stringify({ before, during, after: wait() === null, card: words(card("Codex")) }));
      render(null, root);
    """)
    assert "Not searched yet" in out["before"]
    assert "0 of 1" in out["during"]["wait"] and "Now: Codex" in out["during"]["wait"]
    assert "Not searched yet" not in out["during"]["card"] and "Checking" in out["during"]["card"]
    assert out["after"] is True and "Not searched yet" not in out["card"]


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_the_codex_acp_card_has_one_main_button_whatever_it_is_asking(mode):
    out = run_node(PAGE + f"""
      const mode = {json.dumps(mode)};""" + r"""
      const acp = { ...codex, id: "codex_acp", compatible: true, activated: true, available: true, reason: null, missing_step: null };
      const consent = "/gui/api/connections/codex_acp/consent", saved = { configured: true, allow_write: false, keep_history: true };
      Object.assign(server, { "/gui/api/offices": { offices: [{ id: "shop" }] }, [consent + "?bundle=shop-sales"]: saved, [consent]: saved,
        "/gui/api/offices/shop": { id: "shop", name: "Shop", areas: [{ id: "sales", name: "Sales", bundle: "shop-sales" }] },
        "/gui/api/connections/codex_acp/history": { ...saved, keep_history: false },
        "/gui/api/threads/acp": { conversations: [{ id: "c1", bundle: "shop-sales", started_at: now, message_count: 2 }] } });
      const box = () => card(mode === "simple" ? "Codex live" : "Codex ACP");
      const main = () => allElements(box()).filter((node) => hasClass(node, "btn") && !hasClass(node, "secondary")).map(words);
      const load = async (row, state) => { render(null, root); server.snapshot = { connections: [row] }; server.activations = { executors: [{ ...activation("codex_acp", state), probe_required: row.missing_step === "probe" }] };
        open(mode); await waitUntil(() => cards().length === 1 && !wait() && Boolean(button(box(), "Delete all conversations")), 5000, "the card"); await settle(); };
      const pick = async () => { const select = allElements(box()).find((node) => node.id === "apps-acp-area-select");
        await waitUntil(() => allElements(select).some((node) => node.localName === "option" && node.textContent.includes("Sales")), 5000, "the areas");
        select.value = "shop-sales"; select.emit("change"); await waitUntil(() => Boolean(button(box(), "Change area consent")), 5000, "the consent"); await settle(); };
      const press = async (label) => { button(box(), label).emit("click"); await settle(); return main(); };
      const start = () => { const link = allElements(box()).find((node) => node.localName === "a" && words(node).startsWith("Start conversation"));
        return Boolean(link) && link.getAttribute("href").includes("shop-sales"); };
      const out = {};
      await load(acp, "active"); await pick();
      out.start = main();
      out.edit = await press("Change area consent"); out.stillThere = start();
      out.editThenDeleteAll = await press("Delete all conversations");
      const cancels = buttons(box()).filter((node) => words(node) === "Cancel"); cancels[cancels.length - 1].emit("click"); await settle();
      out.backToEdit = main();
      out.saved = await press("Save consent");
      allElements(box()).filter((node) => node.getAttribute("role") === "switch").pop().emit("click"); await settle();
      out.offer = main(); out.kept = await press("Keep them");
      await press("Change area consent"); const select = allElements(box()).find((node) => node.id === "apps-acp-area-select");
      select.value = ""; select.emit("change"); await settle(); out.noArea = main();
      await load({ ...acp, compatible: false, available: false, reason: "acp_probe_required", missing_step: "probe" }, "active"); await pick();
      out.probe = main(); out.probeEdit = await press("Change area consent");
      await load({ ...acp, activated: false, available: false, reason: "disabled", missing_step: "enable" }, "ready");
      out.activate = main(); out.activateDeleteAll = await press("Delete all conversations");
      console.log(JSON.stringify(out));
      render(null, root);
    """)
    name = "Codex live" if mode == "simple" else "Codex ACP"                  # USO-T19: told apart from «Codex» in plain words
    start, save, delete_all = [f"Start conversation with {name}"], ["Save consent"], ["Yes, delete all"]
    assert out == {"start": start, "edit": save, "stillThere": True, "editThenDeleteAll": delete_all, "backToEdit": save, "saved": start,
                   "offer": ["Delete this area's saved conversations"], "kept": start, "noArea": [], "probe": ["Check"], "probeEdit": save,
                   "activate": ["Activate"], "activateDeleteAll": delete_all}


def test_the_help_of_the_catalog_uses_its_title_and_the_wait_has_its_style_in_the_common_sheet():
    spanish, english = (APPS / "i18n.js").read_text(encoding="utf-8"), (APPS / "help.js").read_text(encoding="utf-8")
    assert "Starter catalog" not in english and "Catálogo inicial" not in spanish
    assert '"title": "Apps you can install"' in english and '"title": "Apps que puedes instalar"' in spanish
    common, own = (STATIC_DIR / "app.css").read_text(encoding="utf-8"), (APPS / "style.css").read_text(encoding="utf-8")
    for rule in (".wait {", ".wait > p {", ".wait .progress-head {", ".wait .progress-text::before {", ".wait-label, .wait-slow {"):
        assert rule in common, rule
    assert re.findall(r"^\.apps-wait[^{]*", own, re.M) == [".apps-wait "]       # only its box is of Apps


# --- Edge at 390 px ---------------------------------------------------------------------------------------------------------

EDGE_PAGE = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>uxt23</title>
<link rel="icon" href="data:,"><link rel="stylesheet" href="/app.css"><link rel="stylesheet" href="/extensions/apps/style.css"><div id="root"></div>
<script type="module">
  import { setCurrentMode } from "/js/gui-mode.js";
  import { setLanguage } from "/js/i18n.js";
  import { AppsView } from "/extensions/apps/index.js";
  import { render, html } from "/vendor/htm-preact-standalone.module.js";
  const realSet = window.setTimeout.bind(window);
  window.setTimeout = (run, delay = 0, ...rest) => realSet(run, delay > 6000 && delay < 11000 ? 200 : delay, ...rest);
  const now = new Date().toISOString(), ids = ["claude_cli", "codex_cli", "copilot_cli", "antigravity_cli", "ollama"];
  const answer = (payload) => ({ ok: true, status: 200, json: async () => payload });
  window.release = {};
  window.fetch = async (path, options = {}) => {
    if (options.method === "PUT") return answer({ discovery: { answer: "accepted", at: now, presets: [], reads: {} },
      connections: [{ id: "codex_cli", kind: "executor", measured: true, installed: true, session: "signed_in", available: true, checked_at: now }] });
    const url = String(path), id = ids.find((name) => url.includes("/connections/" + name + "/check"));
    if (id) return new Promise((resolve) => { window.release[id] = (row) => resolve(answer(row)); });
    if (url.includes("cached=1")) return answer({ connections: ids.map((name) => name === "codex_cli" ? { id: name, kind: "executor", measured: true, installed: true,
      session: "signed_in", available: false, reason: "disabled", missing_step: "enable", checked_at: now } : { id: name, kind: name === "ollama" ? "model" : "executor", measured: false }) });
    if (url.includes("/activations")) return answer({ executors: ids.map((name) => ({ id: name, state: "ready" })) });
    if (url.includes("/discovery")) return answer({ answer: window.answered, at: now, presets: [], reads: { codex: [["--version"]] } });
    if (url.includes("/setup/status")) return answer({ allow_launch: true, console_supported: true, plans: { claude_cli: { install: { command: ["winget", "install", "Anthropic.ClaudeCode"] } } }, help_links: { ollama: "https://docs.ollama.com/windows" } });
    return answer(url.includes("/composer") ? { options: [] } : { agents: [] });
  };
  window.show = (mode, language, answered) => { window.answered = answered; window.release = {}; render(null, document.getElementById("root"));
    setCurrentMode(mode); setLanguage(language); render(html`<${AppsView} token="fake" />`, document.getElementById("root")); };
  window.finish = () => Object.entries(window.release).forEach(([id, go]) => go({ id, kind: id === "ollama" ? "model" : "executor", measured: true, installed: false,
    available: false, reason: "not_installed", missing_step: "install", checked_at: new Date().toISOString() }));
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
  const evaluate = async (expression) => (await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true })).result.value;
  const until = async (expression, label) => { const deadline = Date.now() + 20000;
    while (Date.now() < deadline) { if (await evaluate(expression)) return; await new Promise((resolve) => setTimeout(resolve, 50)); }
    throw new Error("timeout: " + label + " | " + problems.join("; ") + " | " + await evaluate("document.body.innerText.slice(0, 600)")); };
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
  await send("Page.navigate", { url });
  await until("Boolean(window.show) && document.readyState === 'complete' && __STYLES__", "the page and its two style sheets");
  const measure = `(() => { const seen = (el) => el.getClientRects().length > 0;
    const controls = [...document.querySelectorAll(".apps-view .btn, .apps-view summary, .apps-view .apps-agents-link")].filter(seen);
    const small = controls.map((el) => ({ text: el.textContent.trim().slice(0, 40), h: el.getBoundingClientRect().height, w: el.getBoundingClientRect().width })).filter((r) => r.h < 43.9 || r.w < 43.9);
    return { overflow: document.documentElement.scrollWidth - innerWidth, small, controls: controls.length }; })()`;
  const cases = [];
  for (const [mode, language, answered] of [["simple", "es", null], ["simple", "en", "accepted"], ["advanced", "es", "accepted"]]) {
    await evaluate(`window.show(${JSON.stringify(mode)}, ${JSON.stringify(language)}, ${JSON.stringify(answered)})`);
    await until(`Object.keys(window.release).length === 4 && /tardando|longer/.test(document.querySelector(".apps-wait")?.innerText || "")`, "the slow wait");
    const waiting = { wait: await evaluate(`document.querySelector(".apps-wait").innerText.replace(/\\s+/g, " ")`), head: await evaluate(`document.querySelector(".apps-wait .progress-head").getBoundingClientRect().height`),
      top: await evaluate(`document.querySelector(".apps-discovery").getBoundingClientRect().top < document.querySelector(".apps-card").getBoundingClientRect().top`), ...(await evaluate(measure)) };
    await evaluate("window.finish()");
    await until(`!document.querySelector(".apps-wait") && document.querySelectorAll(".apps-catalog-card").length > 0`, "the end");
    await evaluate(`document.querySelectorAll(".apps-view details").forEach((el) => { el.open = true; })`);
    cases.push({ mode, waiting, done: await evaluate(measure) });
  }
  const focus = [];
  for (const mode of ["simple", "advanced"]) {
    await evaluate(`window.show(${JSON.stringify(mode)}, "en", null)`);
    await until(`Object.keys(window.release).length === 4 && Boolean(document.querySelector(".apps-discovery .btn"))`, "the question");
    await evaluate(`(() => { const button = document.querySelector(".apps-discovery .btn"); button.focus(); button.click(); })()`);
    await until(`Boolean(document.querySelector(".apps-discovery-accepted")) && document.activeElement !== document.body`, "the focus");
    focus.push(await evaluate(`({ title: document.activeElement === document.querySelector(".apps-discovery-accepted > .apps-step-title"),
      after: document.activeElement.getBoundingClientRect().top > document.querySelector(".apps-card").getBoundingClientRect().top })`));
  }
  console.log(JSON.stringify({ problems, cases, focus }));
} finally { ws?.close(); await closeEdge(browser, port); }
""".replace("__STYLES__", STYLES_IN_JS.replace('"', '\\"'))


@needs_node
@needs_edge
def test_in_edge_the_wait_and_the_cards_fit_at_390_px(tmp_path):
    class Handler(http.server.SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"   # one connection for many files, as in CI-T16: with one per file Edge can lose a style sheet

        def guess_type(self, path):
            return {".js": "text/javascript", ".css": "text/css"}.get(Path(str(path)).suffix.lower()) or super().guess_type(path)

        def do_GET(self):
            if self.path != "/uxt23.html":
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
        done = subprocess.run([NODE, "--input-type=module", "-e", EDGE_RUN, f"http://127.0.0.1:{server.server_address[1]}/uxt23.html",
                               str(EDGE), str(tmp_path / "edge-profile")], capture_output=True, text=True, encoding="utf-8", timeout=150)
    finally:
        server.shutdown()
        server.server_close()
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    assert out["problems"] == [] and len(out["cases"]) == 3
    assert out["focus"] == [{"title": True, "after": True}] * 2                            # the moved card takes the focus
    assert "Comprobando tus apps · 0 de 4" in out["cases"][0]["waiting"]["wait"]
    assert "Claude está tardando más de lo normal." in out["cases"][0]["waiting"]["wait"]
    assert "Checking your apps · 0 of 4" in out["cases"][1]["waiting"]["wait"]
    assert [case["waiting"]["top"] for case in out["cases"]] == [True, False, False]       # the unanswered question is the first step
    for case in out["cases"]:
        assert case["waiting"]["head"] < 40, case                                         # the count stays beside its label
        for moment in ("waiting", "done"):
            assert case[moment]["overflow"] <= 0 and case[moment]["small"] == [] and case[moment]["controls"] > 5, (case["mode"], moment, case[moment])
