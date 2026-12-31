# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T36: the executor pill opens a list of apps (the chosen one first, with a mark), each with its models under its row.
UX-T33: the effort is one for every app and model, so it is apart: a column beside the list (a strip at the foot on a phone)
with the levels of the chosen model. The level a model does not have becomes its nearest one. All of it works by keyboard."""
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
from tests.test_gui9_launch import DOM_PRELUDE

JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

AGY_MODELS = ["claude-opus-5-5-high", "claude-opus-5-5-low", "claude-opus-5-5-medium", "gemini-4-hydrogen-high",
              "gemini-4-hydrogen-low", "gemini-4-hydrogen-medium", "gemini-4-hydrogen-xhigh",
              "gemini-pro-orchestrator-g1-pro"]
URIS = {
    "__MODEL__": JS / "new-session-model.js", "__PICKER__": JS / "model-picker-model.js", "__I18N__": JS / "i18n.js",
    "__SHELL__": JS / "shell-state.js", "__MODE__": JS / "gui-mode.js", "__NS__": JS / "new-session.js",
    "__PREACT__": STATIC_DIR / "vendor" / "htm-preact-standalone.module.js",
}


def _script(body: str) -> str:
    for name, path in URIS.items():
        body = body.replace(name, json.dumps(path.as_uri()))
    return body.replace("__AGY__", json.dumps(AGY_MODELS))


def run_node(body: str) -> dict:
    result = subprocess.run([NODE, "--input-type=module", "-e", _script(body)], capture_output=True, text=True,
                            encoding="utf-8", timeout=90, cwd=STATIC_DIR)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


# --- pure model ------------------------------------------------------------------------------------------------------

@needs_node
def test_efforts_go_by_level_and_unknown_values_go_last_in_alphabetical_order():
    out = run_node(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      setLanguage("en");
      const order = m.orderEfforts(["xhigh", "low", "zeta", "max", "high", "alpha", "medium", "none", "ultra", "minimal"]);
      const labels = ["low", "medium", "high", "xhigh", "max", "none", "minimal", "ultra"].map(m.effortLabel);
      setLanguage("es");
      const spanish = ["low", "medium", "high", "xhigh", "max", "ultra"].map(m.effortLabel);
      console.log(JSON.stringify({ order, labels, spanish, empty: m.orderEfforts(undefined) }));
    """)
    assert out["order"] == ["none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "alpha", "zeta"]
    assert out["labels"] == ["Low", "Normal", "High", "Extra", "Max", "none", "minimal", "Ultra"]
    assert out["spanish"] == ["Bajo", "Normal", "Alto", "Extra", "Máximo", "Ultra"]
    assert out["empty"] == []


@needs_node
def test_the_chosen_app_comes_first_and_the_others_keep_their_order():
    out = run_node(r"""
      const m = await import(__MODEL__);
      const apps = [{ id: "claude_cli" }, { id: "codex_cli" }, { id: "copilot_cli" }, { id: "antigravity_cli" }];
      console.log(JSON.stringify({
        chosen: m.orderExecutorChoices(apps, "copilot_cli").map((item) => item.id),
        none: m.orderExecutorChoices(apps, "").map((item) => item.id),
        unknown: m.orderExecutorChoices(apps, "gone").map((item) => item.id) }));
    """)
    assert out["chosen"] == ["copilot_cli", "claude_cli", "codex_cli", "antigravity_cli"]
    assert out["none"] == out["unknown"] == ["claude_cli", "codex_cli", "copilot_cli", "antigravity_cli"]


@needs_node
def test_a_level_a_model_does_not_have_becomes_the_nearest_one_below_or_its_lowest():
    out = run_node(r"""
      const m = await import(__MODEL__);
      const fit = (levels, wanted) => m.fitEffort(levels, wanted);
      console.log(JSON.stringify({ start: m.DEFAULT_EFFORT, same: fit(["low", "high"], "high"), below: fit(["max", "low", "high"], "xhigh"),
        top: fit(["low", "medium"], "ultra"), lowest: fit(["max", "high"], "low"), unknownWanted: fit(["low", "medium", "high"], "nope"),
        unknownLevels: fit(["turbo"], "high"), none: fit([], "high") }));
    """)
    assert out == {"start": "medium", "same": "high", "below": "high", "top": "medium", "lowest": "high", "unknownWanted": "medium",
                   "unknownLevels": "", "none": ""}


@needs_node
def test_the_panel_lists_the_models_and_only_the_levels_of_the_chosen_one_with_the_reason():
    out = run_node(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      const codex = { executorId: "codex_cli", models: ["gpt-a", "gpt-b", "gpt-c"], efforts: ["xhigh", "low", "high", "medium"],
        modelEfforts: { "gpt-a": ["xhigh", "low", "high", "medium"], "gpt-b": ["high", "low"], "gpt-c": ["high"] } };
      const at = (model, wanted) => m.executorPanel({ ...codex, wanted, selected: { executorId: "codex_cli", model } });
      const result = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        result[lang] = {
          other: m.executorPanel({ ...codex, wanted: "medium", selected: { executorId: "claude_cli", model: "claude-m" } }),
          chosen: at("gpt-a", "high"), missing: at("gpt-b", "medium"), upTo: at("gpt-b", "xhigh"), single: at("gpt-c", "medium"),
          none: m.executorPanel({ executorId: "claude_cli", models: ["claude-m"], efforts: [], wanted: "high", selected: {} }) };
      }
      console.log(JSON.stringify(result));
    """)
    en, es = out["en"], out["es"]
    assert [(c["value"], c["checked"]) for c in en["other"]["models"]] == [("gpt-a", False), ("gpt-b", False), ("gpt-c", False)]
    assert [(c["value"], c["label"], c["checked"]) for c in en["other"]["efforts"]] == [
        ("low", "Low", False), ("medium", "Normal", False), ("high", "High", False), ("xhigh", "Extra", False)]
    assert [c["value"] for c in en["chosen"]["models"] if c["checked"]] == ["gpt-a"]
    assert [c["value"] for c in en["chosen"]["efforts"] if c["checked"]] == ["high"]
    assert (en["chosen"]["used"], en["chosen"]["note"], es["chosen"]["note"]) == ("high", "", "")
    assert [(c["value"], c["checked"]) for c in en["missing"]["efforts"]] == [("low", True), ("high", False)]
    assert en["missing"]["note"] == "This model does not have Normal. It uses Low."
    assert es["missing"]["note"] == "Este modelo no tiene Normal. Se usa Bajo."
    assert [(c["value"], c["checked"]) for c in en["upTo"]["efforts"]] == [("low", False), ("high", True)]
    assert (en["upTo"]["note"], es["upTo"]["note"]) == ("This model goes up to High.", "Este modelo llega hasta Alto.")
    assert [(c["value"], c["checked"]) for c in en["single"]["efforts"]] == [("high", True)]
    assert (en["single"]["note"], es["single"]["note"]) == ("This model only has this level.", "Este modelo solo tiene este nivel.")
    assert en["none"]["efforts"] == [] and en["none"]["used"] == "" and [c["value"] for c in en["none"]["models"]] == ["claude-m"]
    assert en["none"]["note"] == "This model does not let you choose the level: it uses its own."
    assert es["none"]["note"] == "Este modelo no deja elegir el nivel: usa el suyo."


@needs_node
def test_a_model_keeps_the_wanted_level_in_any_app_and_only_a_picked_level_is_remembered():
    out = run_node(r"""
      const m = await import(__MODEL__);
      const codex = { executorId: "codex_cli", models: ["gpt-a", "gpt-b"], efforts: ["low", "high"], wanted: "high" };
      const mine = { ...codex, selected: { executorId: "codex_cli", model: "gpt-a" } };
      const fresh = { ...codex, selected: { executorId: "claude_cli", model: "claude-m" } };
      const claude = { executorId: "claude_cli", models: ["m1", "m2"], efforts: [], wanted: "high", selected: {} };
      const sent = m.settleChoice(claude, "m2");
      console.log(JSON.stringify({
        sameModel: m.pickExecutorChoice(mine, "model", "gpt-b"),
        otherModel: m.pickExecutorChoice(fresh, "model", "gpt-b"),
        nearest: m.pickExecutorChoice({ ...fresh, wanted: "medium" }, "model", "gpt-b"),
        noWanted: m.pickExecutorChoice({ ...fresh, wanted: "" }, "model", "gpt-b"),
        otherEffort: m.pickExecutorChoice(fresh, "effort", "high"),
        myEffort: m.pickExecutorChoice({ ...mine, selected: { executorId: "codex_cli", model: "gpt-b" } }, "effort", "low"),
        noEfforts: m.pickExecutorChoice(claude, "model", "m2"),
        unknownModel: m.pickExecutorChoice(mine, "model", "nope"),
        unknownEffort: m.pickExecutorChoice(mine, "effort", "ultra"),
        noDefault: m.pickExecutorChoice(mine, "effort", ""),
        sent, body: m.executorLaunchBody("Fix it", "claude_cli", sent.model, sent.effort),
      }));
    """)
    assert out["sameModel"] == {"model": "gpt-b", "effort": "high", "level": "", "done": False}
    assert out["otherModel"] == {"model": "gpt-b", "effort": "high", "level": "", "done": False}
    assert out["nearest"] == out["noWanted"] == {"model": "gpt-b", "effort": "low", "level": "", "done": False}
    assert out["otherEffort"] == {"model": "gpt-a", "effort": "high", "level": "high", "done": True}
    assert out["myEffort"] == {"model": "gpt-b", "effort": "low", "level": "low", "done": True}
    assert out["noEfforts"] == {"model": "m2", "effort": "", "level": "", "done": True}
    assert out["unknownModel"] is None and out["unknownEffort"] is None
    assert out["noDefault"] is None                                    # «App default» is not a level any more
    assert out["sent"] == {"model": "m2", "effort": "", "base": "m2", "level": ""}
    assert out["body"]["effort"] is None and out["body"]["model"] == "m2"   # a model without levels sends none


@needs_node
def test_antigravity_shows_each_base_model_once_with_its_levels_and_sends_the_full_id():
    out = run_node(r"""
      const m = await import(__MODEL__);
      const { groupAgyModels } = await import(__PICKER__);
      const { setLanguage } = await import(__I18N__);
      setLanguage("en");
      const agy = { executorId: "antigravity_cli", models: __AGY__, efforts: [], variants: groupAgyModels(__AGY__) };
      const at = (model, wanted) => ({ ...agy, wanted, selected: { executorId: "antigravity_cli", model } });
      const plain = "gemini-pro-orchestrator-g1-pro";
      console.log(JSON.stringify({
        panel: m.executorPanel(at("gemini-4-hydrogen-high", "high")),
        fresh: m.executorPanel({ ...agy, wanted: "medium", selected: { executorId: "codex_cli", model: "gpt-a" } }),
        keepLevel: m.pickExecutorChoice(at("gemini-4-hydrogen-high", "high"), "model", "claude-opus-5-5"),
        nearestLevel: m.pickExecutorChoice(at("gemini-4-hydrogen-xhigh", "xhigh"), "model", "claude-opus-5-5"),
        noLevel: m.pickExecutorChoice(at("gemini-4-hydrogen-high", "high"), "model", plain),
        unknown: m.pickExecutorChoice(at("gemini-4-hydrogen-high", "high"), "model", "gemini-4-hydrogen-high"),
        level: m.pickExecutorChoice(at("gemini-4-hydrogen-high", "high"), "effort", "xhigh"),
        badLevel: m.pickExecutorChoice(at("claude-opus-5-5-high", "high"), "effort", "xhigh"),
        sent: m.settleChoice(at("gemini-4-hydrogen-low", "xhigh"), "gemini-4-hydrogen-low"),
        sentPlain: m.settleChoice(at(plain, "xhigh"), plain),
        parts: m.executorChoiceParts(at("gemini-4-hydrogen-xhigh", "xhigh")),
        plain: m.executorChoiceParts(at(plain, "xhigh")),
      }));
    """)
    panel = out["panel"]
    assert [(c["value"], c["checked"]) for c in panel["models"]] == [
        ("claude-opus-5-5", False), ("gemini-4-hydrogen", True), ("gemini-pro-orchestrator-g1-pro", False)]
    assert [(c["value"], c["checked"]) for c in panel["efforts"]] == [
        ("low", False), ("medium", False), ("high", True), ("xhigh", False)]
    fresh = out["fresh"]                      # another app is chosen: nothing is checked, and the levels are its first model's
    assert [c["value"] for c in fresh["efforts"]] == ["low", "medium", "high"]
    assert not any(c["checked"] for c in fresh["models"] + fresh["efforts"])
    assert out["keepLevel"] == {"model": "claude-opus-5-5-high", "effort": "", "level": "", "done": False}
    assert out["nearestLevel"] == {"model": "claude-opus-5-5-high", "effort": "", "level": "", "done": False}
    assert out["noLevel"] == {"model": "gemini-pro-orchestrator-g1-pro", "effort": "", "level": "", "done": True}
    assert out["level"] == {"model": "gemini-4-hydrogen-xhigh", "effort": "", "level": "xhigh", "done": True}
    assert out["badLevel"] is None and out["unknown"] is None
    assert out["sent"] == {"model": "gemini-4-hydrogen-xhigh", "effort": "", "base": "gemini-4-hydrogen", "level": "xhigh"}
    assert out["sentPlain"] == {"model": "gemini-pro-orchestrator-g1-pro", "effort": "", "base": "gemini-pro-orchestrator-g1-pro", "level": ""}
    assert out["parts"] == ["gemini-4-hydrogen", "Extra"] and out["plain"] == ["gemini-pro-orchestrator-g1-pro"]


@needs_node
def test_the_row_and_pill_words_say_the_model_and_the_level_it_uses():
    out = run_node(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      const codex = { executorId: "codex_cli", models: ["gpt-a", "gpt-b"], efforts: ["low", "medium", "xhigh"] };
      const at = (wanted, model = "gpt-b") => m.executorChoiceParts({ ...codex, wanted, selected: { executorId: "codex_cli", model } });
      const result = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        result[lang] = {
          chosen: at("medium"), effort: at("xhigh"), nearest: at("high"),
          other: m.executorChoiceParts({ ...codex, wanted: "medium", selected: { executorId: "claude_cli", model: "m" } }),
          running: m.executorChoiceParts({ ...codex, selected: { executorId: "codex_cli", model: "gpt-b", effort: "low" } }),
          noEfforts: m.executorChoiceParts({ executorId: "claude_cli", models: ["m1"], efforts: [], wanted: "high", selected: {} }),
          noModels: m.executorChoiceParts({ executorId: "claude_cli", models: [], efforts: [], wanted: "high", selected: {} }),
          ownModel: m.executorChoiceParts({ executorId: "claude_cli", models: ["m1"], efforts: ["low", "medium"], ownDefault: true, available: true,
            wanted: "medium", selected: { executorId: "claude_cli", model: "" } }),
        };
      }
      console.log(JSON.stringify(result));
    """)
    assert out["en"] == {"chosen": ["gpt-b", "Normal"], "effort": ["gpt-b", "Extra"], "nearest": ["gpt-b", "Normal"],
                         "other": ["gpt-a", "Normal"], "running": ["gpt-b", "Low"], "noEfforts": ["m1"], "noModels": [],
                         "ownModel": ["App's default", "Normal"]}
    assert out["es"] == {"chosen": ["gpt-b", "Normal"], "effort": ["gpt-b", "Extra"], "nearest": ["gpt-b", "Normal"],
                         "other": ["gpt-a", "Normal"], "running": ["gpt-b", "Bajo"], "noEfforts": ["m1"], "noModels": [],
                         "ownModel": ["Modelo de la app", "Normal"]}


@needs_node
def test_the_short_quota_line_uses_the_fixed_format_and_says_nothing_without_data():
    # Orchestrator addition (12-09): each app row shows «X % used (Y % left)» for its window closest to the limit; without
    # a percentage it shows nothing (never «0 %»); at the limit the row keeps its existing text instead.
    out = run_node(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      const conn = (windows, extra = {}) => ({ id: "codex_cli", enabled: true, available: true, quota: { windows }, ...extra });
      const two = conn([{ window: "five_hour", used_percent: 72 }, { window: "weekly", used_percent: 30 }]);
      setLanguage("en");
      const en = m.executorQuotaShort(two);
      setLanguage("es");
      const es = m.executorQuotaShort(two);
      const decimal = m.executorQuotaShort(conn([{ window: "monthly", used_percent: 12.5 }]));
      console.log(JSON.stringify({ en, es, decimal,
        noQuota: m.executorQuotaShort({ id: "codex_cli", quota: null }),
        noWindows: m.executorQuotaShort(conn([])),
        noPercent: m.executorQuotaShort(conn([{ window: "weekly" }])),
        full: m.executorQuotaShort(conn([{ window: "weekly", used_percent: 100 }])),
        limited: m.executorQuotaShort(conn([{ window: "weekly", used_percent: 40 }], { limit: { resets_at: null } })),
        missing: m.executorQuotaShort(undefined),
        model: m.executorQuotaShort({ id: "gemini", quota: { windows: [{ window: "weekly", used_percent: 5 }] } }) }));
    """)
    assert out["en"] == {"used": 72, "text": "72 % used (28 % left)"}
    assert out["es"] == {"used": 72, "text": "72 % usado (queda 28 %)"}
    assert out["decimal"]["text"] == "12,5 % usado (queda 87,5 %)"
    assert out["full"] == {"used": 100, "text": "100 % usado (queda 0 %)"}       # (Spanish at this point) real data is shown, also at the limit
    assert out["limited"]["used"] == 40
    for key in ("noQuota", "noWindows", "noPercent", "missing", "model"):
        assert out[key] is None, key


# --- the menu in a fake DOM ------------------------------------------------------------------------------------------

SCENE = DOM_PRELUDE + r"""
  FakeNode.prototype.focus = function () { document.activeElement = this; };
  let narrow = __NARROW__;
  window.matchMedia = (query) => ({ matches: query.includes("max-width") ? narrow : query.includes("pointer: fine") ? true : !narrow,
    addEventListener() {}, removeEventListener() {} });
  const saved = new Map();
  storage.getItem = (key) => saved.get(key) || null;
  storage.setItem = (key, value) => saved.set(key, value);
  const shell = await import(__SHELL__);
  shell.writeNewSessionMode("single");
  const { setCurrentMode } = await import(__MODE__);
  setCurrentMode("simple");
  const { setLanguage, t } = await import(__I18N__);
  setLanguage("en");
  const { render, html } = await import(__PREACT__);
  const { NewSession } = await import(__NS__);
  const calls = [];
  const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
  const connections = __CONNECTIONS__;
  const executors = __EXECUTORS__;
  globalThis.fetch = async (path, options = {}) => {
    const method = options.method || "GET";
    const body = options.body ? JSON.parse(options.body) : null;
    calls.push({ method, path: String(path), body });
    if (path === "/gui/api/offices") return reply({ offices: [] });
    if (path === "/gui/api/bundles") return reply([]);
    if (path.startsWith("/gui/api/workflows")) return reply([]);
    if (path === "/gui/api/connections") return reply({ connections });
    if (path.startsWith("/gui/api/composer/options")) return reply({ options: [] });
    if (path === "/gui/api/composer/executors") return reply({ executors });
    if (path === "/gui/api/runs/preview") return reply({ routing: { steps: [] } });
    if (path === "/gui/api/executors/launch" && method === "POST") return reply({ task_id: "task-1",
      launch: { outcome: "started" }, status: { task: { state: "running", status: "running", sessions: [], attempts: [] } } });
    if (path === "/gui/api/executors/launch/task-1") return reply({ task: { state: "running", status: "running", sessions: [], attempts: [] } });
    if (path.startsWith("/gui/api/runs")) return reply([]);
    throw new Error("Unexpected fake API request: " + method + " " + path);
  };
  location._hash = "#new";
  const root = document.createElement("div");
  const byId = (id) => allElements(root).find((node) => node.id === id);
  const byClass = (name, scope = root) => allElements(scope).find((node) => hasClass(node, name));
  const click = (node) => node.emit("click", { target: node, currentTarget: node });
  const press = (node, key) => node.emit("keydown", { key, bubbles: true, target: node, stopPropagation() { this.bubbles = false; } });
  const buttonNamed = (text) => allElements(root).find((node) => node.localName === "button" && node.textContent.trim() === text);
  const trigger = () => byId("ns-executor-trigger");
  const popover = () => byId("ns-executor-popover");
  const menu = () => byClass("ns-executor-menu");
  const rows = () => allElements(root).filter((node) => node.localName === "button" && node.getAttribute("data-executor"));
  const rowOf = (id) => rows().find((node) => node.getAttribute("data-executor") === id);
  const panel = () => byId("ns-executor-panel");
  const effortCol = () => byClass("ns-effort-col");
  const radios = (kind, scope = kind === "effort" ? effortCol() : panel()) => scope
    ? allElements(scope).filter((node) => node.localName === "input" && node.getAttribute("data-kind") === kind) : [];
  const radio = (kind, value) => radios(kind).find((node) => node.getAttribute("data-value") === value);
  const chosenRows = () => rows().filter((node) => node.getAttribute("aria-current") === "true").map((node) => node.getAttribute("data-executor"));
  const levels = () => radios("effort").map((node) => [node.getAttribute("data-value"), node.checked]);
  const note = () => byClass("ns-effort-note")?.textContent ?? null;
  const pill = () => ({ text: trigger().textContent.trim(), title: trigger().getAttribute("title") });
  const describe = (node) => !node ? null : node.getAttribute?.("data-executor") || (node.getAttribute?.("data-kind")
    ? node.getAttribute("data-kind") + ":" + node.getAttribute("data-value") : node.id || node.getAttribute?.("class"));
  const focused = () => describe(document.activeElement);
  const pause = (ms = 40) => new Promise((resolve) => setTimeout(resolve, ms));
  const inMenu = () => { for (let node = document.activeElement; node; node = node.parentNode) if (node === popover()) return true;
    return false; };
  const open = async () => { click(trigger()); await waitUntil(() => !popover().hidden && inMenu(), 5000, "open, focus in the menu"); };
  render(html`<${NewSession} token="fake" mock=${true} />`, root);
  // UX-T07: simple mode opens on the first active app, so the pill is already there (Claude, the first of the list).
  await waitUntil(() => Boolean(trigger()), 5000, "executor pill");
  await waitUntil(() => rows().length === executors.length && !rows().some((node) => byClass("ns-picker-reason", node)
    && node.getAttribute("aria-disabled") !== "true"), 5000, "apps and their options");
  await waitUntil(() => !allElements(root).some((node) => node.getAttribute?.("role") === "status"
    && /Loading|Checking/.test(node.textContent)), 5000, "loaded");
"""

FOUR_APPS = """[
  { id: "ollama", enabled: true, available: true },
  { id: "claude_cli", enabled: true, available: true },
  { id: "codex_cli", enabled: true, available: true,
    quota: { windows: [{ window: "five_hour", used_percent: 72 }, { window: "weekly", used_percent: 30 }] } },
  { id: "copilot_cli", enabled: true, available: true, quota: { windows: [{ window: "monthly", used_percent: 40 }] } },
  { id: "antigravity_cli", enabled: true, available: true }]"""
FOUR_OPTIONS = """[
  { executor_id: "antigravity_cli", available: true, models: __AGY__, efforts: [] },
  { executor_id: "claude_cli", available: true, models: ["claude-m"], efforts: [] },
  { executor_id: "codex_cli", available: true, models: ["gpt-a", "gpt-b"], efforts: ["xhigh", "low", "high", "medium"] },
  { executor_id: "copilot_cli", available: true, models: ["gemini-x", "gpt-6-luna"], efforts: ["low", "high", "medium"] }]"""


def run_scene(steps: str, *, narrow: bool = False, connections: str = FOUR_APPS, executors: str = FOUR_OPTIONS) -> dict:
    body = (SCENE.replace("__NARROW__", "true" if narrow else "false").replace("__CONNECTIONS__", connections)
            .replace("__EXECUTORS__", executors) + steps + "\n  render(null, root);\n")
    return run_node(body)


@needs_node
def test_mouse_the_chosen_app_is_first_with_a_mark_and_another_model_costs_two_clicks():
    out = run_scene(r"""
      const seen = {};
      await open();
      seen.firstOpen = { order: rows().map((node) => node.getAttribute("data-executor")), panelFor: panel()?.getAttribute("aria-label"),
        focus: focused(), chosen: chosenRows(), levels: levels(), note: note(), pill: pill() };
      const facts = (id) => ({ line: byClass("ns-app-line", rowOf(id))?.textContent || "",
        quota: byClass("ns-app-quota", rowOf(id))?.textContent || "",
        bar: (() => { const bar = allElements(rowOf(id)).find((node) => node.localName === "progress");
          return bar ? { value: bar.value, hidden: bar.getAttribute("aria-hidden"), cls: bar.getAttribute("class") } : null; })(),
        title: rowOf(id).getAttribute("title") });
      seen.codex = facts("codex_cli");
      seen.claude = facts("claude_cli");
      click(rowOf("copilot_cli"));
      await waitUntil(() => panel()?.getAttribute("aria-label") === "Models of Copilot", 5000, "Copilot's models");
      await waitUntil(() => focused() === "copilot_cli", 5000, "the focus stays on the row");
      seen.panel = { panels: allElements(root).filter((node) => node.id === "ns-executor-panel").length,
        underItsRow: panel().parentNode === rowOf("copilot_cli").parentNode && hasClass(panel().parentNode, "ns-app-item"),
        models: radios("model").map((node) => [node.getAttribute("data-value"), node.checked]),
        effortInside: radios("effort", panel()).length, modelGroup: byId("ns-executor-model")?.localName,
        expanded: rows().map((node) => node.getAttribute("aria-expanded")), controls: rowOf("copilot_cli").getAttribute("aria-controls"),
        inside: (() => { for (let item = panel(); item; item = item.parentNode) if (item === popover()) return true; return false; })(),
        chosen: chosenRows(), levels: levels(), note: note(), pill: pill() };          // looking at an app chooses nothing
      click(rowOf("copilot_cli"));
      await waitUntil(() => !panel(), 5000, "the same row folds its models");
      seen.folded = { open: !popover().hidden, expanded: rowOf("copilot_cli").getAttribute("aria-expanded") };
      click(rowOf("copilot_cli"));
      await waitUntil(() => Boolean(panel()), 5000, "Copilot's models again");
      click(radio("model", "gemini-x"));
      await waitUntil(() => levels().length > 0, 5000, "the levels of the chosen model");
      seen.afterModel = { pill: pill(), open: !popover().hidden, chosen: chosenRows(), effortGroup: byId("ns-executor-effort")?.localName,
        legend: allElements(byId("ns-executor-effort")).find((node) => node.localName === "legend").textContent,
        beside: effortCol().parentNode === menu() && hasClass(menu(), "has-effort"), stored: shell.readEffort(),
        help: byClass("ns-effort-help")?.textContent, note: note(),
        levels: radios("effort").map((node) => [node.getAttribute("data-value"), node.checked,
          ...node.parentNode.childNodes.filter((item) => ["span", "small"].includes(item.localName)).map((item) => item.textContent)]) };
      click(radio("effort", "high"));
      await waitUntil(() => popover().hidden, 5000, "a level closes the menu");
      seen.afterEffort = { pill: pill(), focus: focused(), stored: saved.get("multiagent.gui.effort") };
      await open();
      seen.reopen = { order: rows().map((node) => node.getAttribute("data-executor")), chosen: chosenRows(),
        mark: byClass("ns-app-mark", rows()[0]).textContent, otherMark: byClass("ns-app-mark", rows()[1]).textContent,
        panelFor: panel()?.getAttribute("aria-label"), focus: focused(),
        models: radios("model").map((node) => [node.getAttribute("data-value"), node.checked]), levels: levels(),
        tags: allElements(effortCol()).filter((node) => node.localName === "small").map((node) => node.parentNode.textContent.trim()),
        line: byClass("ns-app-line", rows()[0]).textContent, codexLine: byClass("ns-app-line", rowOf("codex_cli")).textContent };
      click(radio("model", "gpt-6-luna"));                               // the second action
      await waitUntil(() => trigger().textContent.includes("gpt-6-luna"), 5000, "the other model");
      seen.twoActions = { pill: pill(), stillOpen: !popover().hidden };
      click(rowOf("codex_cli"));
      await waitUntil(() => panel()?.getAttribute("aria-label") === "Models of Codex", 5000, "Codex's models");
      click(radio("model", "gpt-b"));                                    // another app keeps the level the person chose
      await waitUntil(() => trigger().textContent.includes("gpt-b"), 5000, "a model of another app");
      seen.otherApp = { pill: pill(), levels: levels(), stillOpen: !popover().hidden };
      click(trigger());
      await waitUntil(() => popover().hidden, 5000, "the pill closes its menu");
      const input = byId("ns-composer-input");
      input.value = "Fix the page title";
      input.emit("input", { target: input, currentTarget: input });
      await waitUntil(() => !byClass("ns-send").disabled, 5000, "the arrow is ready");
      seen.where = byClass("ns-where-line")?.getAttribute("title") || "";
      byClass("ns-composer").emit("submit", { target: byClass("ns-composer") });   // GUI5-T38: nothing asks, «↑» launches
      await waitUntil(() => calls.some((call) => call.path === "/gui/api/executors/launch"), 5000, "launch");
      seen.body = calls.find((call) => call.path === "/gui/api/executors/launch").body;
      console.log(JSON.stringify(seen));
    """)
    own = "This model does not let you choose the level: it uses its own."
    # UX-T07: simple mode opens on the first active app, so the menu opens like a reopened one: its row marked, its models open.
    assert out["firstOpen"] == {"order": ["claude_cli", "codex_cli", "copilot_cli", "antigravity_cli"], "panelFor": "Models of Claude",
                                "focus": "claude_cli", "chosen": ["claude_cli"], "levels": [], "note": own,
                                "pill": {"text": "claude-m", "title": "Claude · claude-m"}}
    assert out["codex"]["line"] == "gpt-a · Normal" and out["codex"]["quota"] == "72 % used (28 % left)"
    assert out["codex"]["bar"] == {"value": 72, "hidden": "true", "cls": "limit-bar mini"}
    assert out["codex"]["title"] == "Models of Codex"
    assert out["claude"]["line"] == "claude-m" and out["claude"]["quota"] == "" and out["claude"]["bar"] is None
    assert out["panel"] == {"panels": 1, "underItsRow": True, "models": [["gemini-x", False], ["gpt-6-luna", False]],
                            "effortInside": 0, "modelGroup": "fieldset", "expanded": ["false", "false", "true", "false"],
                            "controls": "ns-executor-panel", "inside": True, "chosen": ["claude_cli"], "levels": [], "note": own,
                            "pill": {"text": "claude-m", "title": "Claude · claude-m"}}
    assert out["folded"] == {"open": True, "expanded": "false"}
    assert out["afterModel"] == {
        "pill": {"text": "gemini-x · Normal", "title": "Copilot · gemini-x · Normal"}, "open": True, "chosen": ["copilot_cli"],
        "effortGroup": "fieldset", "legend": "Effort", "beside": True, "stored": "medium", "note": "",
        "help": "The app is the program; the model is the engine it uses to answer. If in doubt, keep the one already chosen. "
                "More effort uses more of your limit.",
        "levels": [["low", False, "Low"], ["medium", True, "Normal"], ["high", False, "High"]]}
    assert out["afterEffort"] == {"pill": {"text": "gemini-x · High", "title": "Copilot · gemini-x · High"},
                                  "focus": "ns-executor-trigger", "stored": "high"}
    reopen = out["reopen"]
    assert reopen["order"] == ["copilot_cli", "claude_cli", "codex_cli", "antigravity_cli"]
    assert reopen["chosen"] == ["copilot_cli"]
    assert reopen["mark"] == "✓" and reopen["otherMark"] == ""
    assert reopen["panelFor"] == "Models of Copilot" and reopen["focus"] == "copilot_cli"
    assert reopen["models"] == [["gemini-x", True], ["gpt-6-luna", False]]
    assert reopen["levels"] == [["low", False], ["medium", False], ["high", True]] and reopen["tags"] == ["Normalrecommended"]
    assert reopen["line"] == "gemini-x · High" and reopen["codexLine"] == "gpt-a · High"
    assert out["twoActions"] == {"pill": {"text": "gpt-6-luna · High", "title": "Copilot · gpt-6-luna · High"}, "stillOpen": True}
    assert out["otherApp"] == {"pill": {"text": "gpt-b · High", "title": "Codex · gpt-b · High"}, "stillOpen": True,
                               "levels": [["low", False], ["medium", False], ["high", True], ["xhigh", False]]}
    assert out["where"].startswith("Codex · gpt-b · High · 72 % used (28 % left)")
    body = out["body"]
    assert body["executor_id"] == "codex_cli" and body["model"] == "gpt-b" and body["effort"] == "high"
    assert body["confirmed"] is True


@needs_node
def test_keyboard_alone_opens_reaches_the_third_app_chooses_model_and_effort_and_returns_to_the_pill():
    out = run_scene(r"""
      const seen = {};
      const label = () => panel()?.getAttribute("aria-label") || null;
      await open();
      seen.start = focused();
      press(document.activeElement, "ArrowDown");
      press(document.activeElement, "ArrowDown");
      seen.third = { focus: focused(), panel: label() };
      press(document.activeElement, "ArrowRight");
      await waitUntil(() => focused() === "model:gemini-x", 5000, "into Copilot's models");
      seen.inPanel = label();
      press(document.activeElement, "ArrowDown");
      seen.moved = { focus: focused(), checked: radios("model").filter((node) => node.checked).length };
      press(document.activeElement, "ArrowDown");
      seen.modelWrap = focused();
      press(document.activeElement, "End");
      press(document.activeElement, "Enter");
      await waitUntil(() => focused() === "effort:medium", 5000, "on to the level in use");
      seen.afterModel = { pill: pill().text, open: !popover().hidden };
      press(document.activeElement, "ArrowRight");
      press(document.activeElement, "ArrowLeft");
      seen.sideways = focused();                       // the levels have no row to go back to
      press(document.activeElement, "ArrowDown");
      seen.effort = { focus: focused(), checked: levels().filter(([, checked]) => checked).map(([value]) => value) };
      press(document.activeElement, "Enter");
      await waitUntil(() => popover().hidden, 5000, "closed");
      seen.done = { pill: pill().text, focus: focused() };
      await open();
      seen.reopen = { focus: focused(), panel: label() };
      press(document.activeElement, "ArrowRight");
      await waitUntil(() => focused() === "model:gpt-6-luna", 5000, "the checked model");
      press(document.activeElement, "ArrowLeft");
      await waitUntil(() => focused() === "copilot_cli", 5000, "back on the row");
      seen.left = { panel: label(), open: !popover().hidden };
      press(document.activeElement, "ArrowLeft");
      await waitUntil(() => !panel(), 5000, "← on the row folds its models");
      seen.leftAgain = { focus: focused(), open: !popover().hidden };
      press(document.activeElement, "Enter");
      await waitUntil(() => focused() === "model:gpt-6-luna", 5000, "the models again");
      press(document.activeElement, "Escape");
      await waitUntil(() => focused() === "copilot_cli", 5000, "Esc in the models goes back to the row");
      await pause();
      seen.escPanel = { panel: label(), open: !popover().hidden };
      press(document.activeElement, "ArrowDown");
      await pause();
      seen.arrowKeepsPanel = { focus: focused(), panel: label() };
      press(document.activeElement, "End");
      seen.end = focused();
      press(document.activeElement, "ArrowDown");
      seen.wrap = focused();
      press(document.activeElement, "Escape");
      await waitUntil(() => popover().hidden, 5000, "Esc on the list closes");
      seen.escList = focused();
      await open();
      radio("effort", "high").focus();
      press(document.activeElement, "Escape");
      await waitUntil(() => popover().hidden, 5000, "Esc on the levels closes");
      seen.escEffort = { focus: focused(), pill: pill().text };
      await open();
      rowOf("codex_cli").emit("pointerenter", { target: rowOf("codex_cli") });
      await pause(350);
      seen.hover = { focus: focused(), panel: label() };
      rowOf("claude_cli").focus();
      press(document.activeElement, "Enter");
      await waitUntil(() => focused() === "model:claude-m", 5000, "Claude's models");
      seen.stillCopilot = levels().map(([value]) => value);
      press(document.activeElement, " ");
      await waitUntil(() => popover().hidden, 5000, "a model without levels closes the menu");
      seen.claude = { pill: pill(), focus: focused() };
      console.log(JSON.stringify(seen));
    """)
    assert out["start"] == "claude_cli"
    assert out["third"] == {"focus": "copilot_cli", "panel": "Models of Claude"}      # arrows only move
    assert out["inPanel"] == "Models of Copilot"
    assert out["moved"] == {"focus": "model:gpt-6-luna", "checked": 0}      # arrows move; Enter chooses
    assert out["modelWrap"] == "model:gemini-x"
    assert out["afterModel"] == {"pill": "gpt-6-luna · Normal", "open": True}
    assert out["sideways"] == "effort:medium"
    assert out["effort"] == {"focus": "effort:high", "checked": ["medium"]}
    assert out["done"] == {"pill": "gpt-6-luna · High", "focus": "ns-executor-trigger"}
    assert out["reopen"] == {"focus": "copilot_cli", "panel": "Models of Copilot"}
    assert out["left"] == {"panel": "Models of Copilot", "open": True}
    assert out["leftAgain"] == {"focus": "copilot_cli", "open": True}
    assert out["escPanel"] == {"panel": "Models of Copilot", "open": True}
    assert out["arrowKeepsPanel"] == {"focus": "claude_cli", "panel": "Models of Copilot"}
    assert out["end"] == "antigravity_cli" and out["wrap"] == "copilot_cli"
    assert out["escList"] == "ns-executor-trigger"
    assert out["escEffort"] == {"focus": "ns-executor-trigger", "pill": "gpt-6-luna · High"}
    assert out["hover"] == {"focus": "copilot_cli", "panel": "Models of Copilot"}      # a pointer that passes opens nothing
    assert out["stillCopilot"] == ["low", "medium", "high"]      # the levels are of the chosen app, not of the one in view
    assert out["claude"] == {"pill": {"text": "claude-m", "title": "Claude · claude-m"}, "focus": "ns-executor-trigger"}


@needs_node
def test_on_a_phone_the_list_stays_with_the_models_under_the_row_and_a_limited_app_keeps_its_text():
    connections = """[
      { id: "ollama", enabled: true, available: true },
      { id: "claude_cli", enabled: true, available: true },
      { id: "codex_cli", enabled: true, available: true, quota: { windows: [{ window: "weekly", used_percent: 10 }] } },
      { id: "copilot_cli", enabled: true, available: true },
      { id: "antigravity_cli", enabled: true, available: false, reason: "limit_reached", limit: { resets_at: null },
        quota: { windows: [{ window: "weekly", used_percent: 100 }] } }]"""
    out = run_scene(r"""
      const seen = {};
      await open();
      seen.list = { panel: Boolean(panel()), focus: focused() };
      const agy = rowOf("antigravity_cli");
      seen.limited = { disabled: agy.getAttribute("aria-disabled"), text: agy.textContent,
        quota: Boolean(byClass("ns-app-quota", agy)), bar: allElements(agy).some((node) => node.localName === "progress"),
        expanded: agy.getAttribute("aria-expanded") };
      click(agy);
      await pause();
      seen.limitedPanel = panel()?.getAttribute("aria-label");      // UX-T07: Claude's models were already open
      const listed = () => rows().map((node) => node.getAttribute("data-executor"));
      click(rowOf("codex_cli"));
      await waitUntil(() => panel()?.getAttribute("aria-label") === "Models of Codex", 5000, "Codex's models");
      await waitUntil(() => focused() === "codex_cli", 5000, "the focus stays on the row");
      seen.phone = { rows: listed(), underItsRow: panel().parentNode === rowOf("codex_cli").parentNode,
        back: Boolean(byClass("ns-executor-back") || buttonNamed("‹ Back") || buttonNamed("Back")),
        quota: allElements(panel()).filter((node) => hasClass(node, "muted")).map((node) => node.textContent.trim()) };
      click(rowOf("codex_cli"));
      await waitUntil(() => !panel(), 5000, "the row folds its models");
      seen.folded = { focus: focused(), rows: listed().length };
      click(rowOf("codex_cli"));
      await waitUntil(() => Boolean(panel()), 5000, "Codex's models again");
      click(radio("model", "gpt-b"));
      await waitUntil(() => trigger().textContent.includes("gpt-b") && levels().length > 0, 5000, "model");
      seen.strip = { beside: effortCol().parentNode === menu(), levels: levels(), open: !popover().hidden };
      click(radio("effort", "low"));
      await waitUntil(() => popover().hidden, 5000, "closed");
      await open();
      seen.reopen = { panel: panel()?.getAttribute("aria-label"), rows: listed(), focus: focused() };
      click(radio("model", "gpt-a"));                                     // the second action
      await waitUntil(() => trigger().textContent.includes("gpt-a"), 5000, "the other model");
      seen.twoActions = pill();
      radio("model", "gpt-a").focus();
      press(document.activeElement, "ArrowLeft");
      await waitUntil(() => focused() === "codex_cli", 5000, "← goes back to Codex's row");
      seen.left = panel()?.getAttribute("aria-label");
      console.log(JSON.stringify(seen));
    """, narrow=True, connections=connections)
    assert out["list"] == {"panel": True, "focus": "claude_cli"}      # UX-T07: Claude is already chosen
    limited = out["limited"]
    assert limited["disabled"] == "true" and limited["expanded"] is None
    assert "limit reached" in limited["text"].lower() and "100 % used (0 % left)" in limited["text"]    # the limit text and the real figure
    assert limited["quota"] is True and limited["bar"] is True and out["limitedPanel"] == "Models of Claude"
    phone = out["phone"]
    assert phone["rows"] == ["claude_cli", "codex_cli", "copilot_cli", "antigravity_cli"]
    assert phone["underItsRow"] is True and phone["back"] is False
    assert any("10 % used (90 % left)" in line for line in phone["quota"]), phone["quota"]
    assert out["folded"] == {"focus": "codex_cli", "rows": 4}
    assert out["strip"] == {"beside": True, "open": True, "levels": [["low", False], ["medium", True], ["high", False], ["xhigh", False]]}
    assert out["reopen"] == {"panel": "Models of Codex", "rows": ["codex_cli", "claude_cli", "copilot_cli", "antigravity_cli"],
                             "focus": "codex_cli"}
    assert out["twoActions"] == {"text": "gpt-a · Low", "title": "Codex · gpt-a · Low"}
    assert out["left"] == "Models of Codex"


@needs_node
def test_antigravity_panel_groups_its_models_and_launches_the_full_model_id():
    out = run_scene(r"""
      const seen = {};
      await open();
      click(rowOf("antigravity_cli"));
      await waitUntil(() => /Antigravity/.test(panel()?.getAttribute("aria-label") || ""), 5000, "agy's models");
      seen.fresh = { models: radios("model").map((node) => node.getAttribute("data-value")), levels: levels(),
        notice: allElements(panel()).filter((node) => hasClass(node, "ns-picker-notice")).map((node) => node.textContent.trim()),
        expected: t("model_picker.agy_notice") };
      click(radio("model", "gemini-4-hydrogen"));
      await waitUntil(() => radios("effort").length > 0, 5000, "its levels");
      seen.levels = { values: levels(), pill: pill(), open: !popover().hidden };
      click(radio("effort", "xhigh"));
      await waitUntil(() => popover().hidden, 5000, "closed");
      seen.pill = pill();
      await open();
      click(radio("model", "claude-opus-5-5"));                 // it has no «Extra»: its nearest level, and why
      await waitUntil(() => trigger().textContent.includes("claude-opus-5-5"), 5000, "a model with fewer levels");
      seen.nearest = { values: levels(), pill: pill().text, note: note(), stored: shell.readEffort() };
      click(radio("model", "gemini-4-hydrogen"));               // the level the person chose comes back
      await waitUntil(() => trigger().textContent.includes("gemini-4-hydrogen"), 5000, "the first model again");
      seen.back = { pill: pill().text, note: note() };
      click(trigger());
      await waitUntil(() => popover().hidden, 5000, "the pill closes its menu");
      const input = byId("ns-composer-input");
      input.value = "Summarize the report";
      input.emit("input", { target: input, currentTarget: input });
      await waitUntil(() => !byClass("ns-send").disabled, 5000, "the arrow is ready");
      byClass("ns-composer").emit("submit", { target: byClass("ns-composer") });
      // GUI5-T38: the fixed agy notice is information, not a reason: «↑» launches at once.
      await waitUntil(() => calls.some((call) => call.path === "/gui/api/executors/launch"), 5000, "launch");
      seen.body = calls.find((call) => call.path === "/gui/api/executors/launch").body;
      console.log(JSON.stringify(seen));
    """)
    assert out["fresh"]["models"] == ["claude-opus-5-5", "gemini-4-hydrogen", "gemini-pro-orchestrator-g1-pro"]
    assert out["fresh"]["levels"] == [] and out["fresh"]["expected"] in out["fresh"]["notice"]      # Claude is still the chosen app
    assert out["levels"] == {"values": [["low", False], ["medium", True], ["high", False], ["xhigh", False]], "open": True,
                             "pill": {"text": "gemini-4-hydrogen · Normal", "title": "Antigravity · gemini-4-hydrogen · Normal"}}
    assert out["pill"] == {"text": "gemini-4-hydrogen · Extra", "title": "Antigravity · gemini-4-hydrogen · Extra"}
    assert out["nearest"] == {"values": [["low", False], ["medium", False], ["high", True]], "pill": "claude-opus-5-5 · High",
                              "note": "This model goes up to High.", "stored": "xhigh"}
    assert out["back"] == {"pill": "gemini-4-hydrogen · Extra", "note": ""}
    assert out["body"]["model"] == "gemini-4-hydrogen-xhigh" and out["body"]["effort"] is None


# --- static rules ----------------------------------------------------------------------------------------------------

def _keys(lang: str, name: str = "new-session") -> set[str]:
    source = (STATIC_DIR / "i18n" / lang / f"{name}.js").read_text(encoding="utf-8")
    return set(re.findall(r'^\s*"([^"]+)":', source, flags=re.M))


def test_new_texts_exist_in_english_and_spanish_with_the_same_keys():
    en, es = _keys("en"), _keys("es")
    assert en == es
    for key in ("effort_help", "effort_recommended", "effort_single", "effort_up_to", "effort_missing", "effort_own",
                "effort_ultra_note", "view_usage", "models_of"):
        assert "new_session." + key in en, key
    assert "new_session.app_default_effort" not in en          # UX-T33: the app's default is not a level
    levels = {"model_picker.effort_" + level for level in ("low", "medium", "high", "xhigh", "max", "ultra")}
    assert levels <= _keys("en", "model-picker") and _keys("en", "model-picker") == _keys("es", "model-picker")


def test_the_menu_markup_has_no_inner_html_or_style_attribute_and_keeps_the_ids():
    source = (JS / "new-session.js").read_text(encoding="utf-8")
    menu = source[source.index("function ExecutorMenu("):source.index("// SES-T04:")]
    control = (JS / "effort-control.js").read_text(encoding="utf-8")
    for bad in ("innerHTML", "dangerouslySetInnerHTML", "style="):
        assert bad not in menu and bad not in control, bad
    assert 'id="ns-executor-model"' in menu and '<${EffortControl} id="ns-executor-effort"' in menu
    assert "ns-executor-back" not in menu and "new_session.back" not in menu          # UX-T33: the list never goes away
    assert 'id=${PANEL_ID}' in menu and 'const PANEL_ID = "ns-executor-panel"' in source
    executor = source[source.index("function SingleExecutorSession("):source.index("export function NewSession(")]
    assert "efforts?.[0]" not in executor          # the effort starts at the level the person chose, not at the first in the list
    assert "const [wantedEffort, setWantedEffort] = useState(readEffort);" in executor


# --- real geometry in Edge (MAF_EDGE=1) ------------------------------------------------------------------------------

# The fake DOM draws the real component; this turns it into markup for Edge, with the properties Preact set as properties.
SERIALIZE = r"""
  const VOID = new Set(["input", "br", "img", "meta", "hr"]);
  const escText = (value) => String(value).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  const escAttr = (value) => escText(value).replace(/"/g, "&quot;");
  const toHtml = (node) => {
    if (node.nodeType === 3) return escText(node.data);
    if (node.nodeType !== 1) return "";
    const attrs = new Map(node._attributes);
    if (node.id) attrs.set("id", node.id);
    if (node.type) attrs.set("type", node.type);
    if (node.hidden) attrs.set("hidden", "");
    if (node.disabled) attrs.set("disabled", "");
    if (node.checked) attrs.set("checked", "");
    if (["input", "progress", "option"].includes(node.localName) && node.value !== "" && node.value != null) attrs.set("value", node.value);
    const open = "<" + node.localName + [...attrs].map(([name, value]) => " " + name + '="' + escAttr(value) + '"').join("") + ">";
    if (VOID.has(node.localName)) return open;
    const inner = node.localName === "textarea" ? escText(node.value || "") : node.childNodes.map(toHtml).join("");
    return open + inner + "</" + node.localName + ">";
  };
"""


def _markup(narrow: bool) -> str:
    out = run_scene(SERIALIZE + r"""
      await open();
      click(rowOf("codex_cli"));
      await waitUntil(() => Boolean(radio("model", "gpt-a")), 5000, "Codex's models");
      click(radio("model", "gpt-a"));
      await waitUntil(() => Boolean(radio("effort", "high")), 5000, "its levels");
      click(radio("effort", "high"));
      await waitUntil(() => popover().hidden, 5000, "closed");
      await open();
      await waitUntil(() => Boolean(panel()), 5000, "the chosen app's panel");
      console.log(JSON.stringify({ html: root.childNodes.map(toHtml).join("") }));
    """, narrow=narrow)
    return out["html"]


def _coordinator_markup() -> str:
    # Capture 23 of the UX audit: nothing connected, the Coordinator's model menu open at 1280 x 800.
    body = DOM_PRELUDE + SERIALIZE + r"""
      FakeNode.prototype.contains = () => false;
      FakeNode.prototype.querySelector = () => null;
      document.addEventListener = () => {};
      document.removeEventListener = () => {};
      const { setCurrentMode } = await import(__MODE__);
      setCurrentMode("advanced");   // UX-T07: the Coordinator's menu; simple mode opens on an app or, with none, on a model
      const { setLanguage } = await import(__I18N__);
      setLanguage("en");
      const { render, html } = await import(__PREACT__);
      const { NewSession } = await import(__NS__);
      const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
      const off = (id, reason) => ({ id, enabled: true, available: false, reason });
      globalThis.fetch = async (path) => {
        if (path === "/gui/api/offices") return reply({ offices: [] });
        if (path === "/gui/api/bundles") return reply([]);
        if (path.startsWith("/gui/api/workflows")) return reply([]);
        if (path === "/gui/api/connections") return reply({ connections: [off("ollama", "unreachable"),
          off("gemini", "key_missing"), off("openai", "key_missing"), off("claude_cli", "not_installed"),
          off("codex_cli", "not_installed"), off("copilot_cli", "not_installed"), off("antigravity_cli", "not_installed")] });
        if (path.startsWith("/gui/api/composer/options")) return reply({ options: [] });
        if (path === "/gui/api/composer/executors") return reply({ executors: [] });
        if (path.startsWith("/gui/api/runs")) return reply([]);
        return reply({});
      };
      location._hash = "#new";
      const root = document.createElement("div");
      render(html`<${NewSession} token="fake" mock=${true} />`, root);
      const trigger = () => allElements(root).find((node) => hasClass(node, "ns-auto-trigger"));
      await waitUntil(() => Boolean(trigger()) && /connect/i.test(trigger().textContent), 5000, "the no-model chip");
      trigger().emit("click", { target: trigger(), currentTarget: trigger() });
      await waitUntil(() => allElements(root).some((node) => node.id === "ns-auto-popover"), 5000, "the model menu");
      console.log(JSON.stringify({ html: root.childNodes.map(toHtml).join("") }));
      render(null, root);
    """
    return run_node(body)["html"]


def _run_edge(body: str, tmp_path) -> list:
    # test_gui5_t16's harness with panels.css too, so the thin quota bar has its real height.
    styles = tmp_path / "app-and-panels.css"
    styles.write_text((STATIC_DIR / "app.css").read_text(encoding="utf-8") + "\n"
                      + (STATIC_DIR / "panels.css").read_text(encoding="utf-8"), encoding="utf-8")
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END, str(styles), str(STATIC_DIR / "new-session.css"),
         str(EDGE), str(tmp_path / "edge-profile")],
        capture_output=True, text=True, encoding="utf-8", timeout=120, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


MEASURE = r"""(() => {
  const box = (el) => el.getBoundingClientRect();
  const shown = (el) => Boolean(el) && el.getClientRects().length > 0;
  const pop = document.getElementById("ns-executor-popover");
  const panel = document.getElementById("ns-executor-panel");
  const list = pop.querySelector(".ns-executor-list-col");
  const effort = pop.querySelector(".ns-effort-col");
  const row = panel.closest(".ns-app-item").querySelector("[data-executor]");
  const p = box(pop), q = box(panel), l = box(list), e = box(effort), r = box(row);
  const beside = e.left >= l.right - 0.5 && e.top < l.bottom;
  const other = [...panel.querySelectorAll('input[data-kind="model"]')].find((node) => !node.checked).closest("label");
  const o = box(other);
  const levels = [...effort.querySelectorAll('input[data-kind="effort"]')].map((node) => box(node.closest("label")));
  const targets = [...pop.querySelectorAll("[data-executor], .ns-executor-choice")].filter(shown);
  return {
    popInside: p.top >= -0.5 && p.left >= -0.5 && p.right <= innerWidth + 0.5 && p.bottom <= innerHeight + 0.5,
    panelInside: q.left >= -0.5 && q.right <= innerWidth + 0.5 && q.top >= -0.5 && q.bottom <= innerHeight + 0.5,
    rowsShown: [...list.querySelectorAll("[data-executor]")].filter(shown).length,
    underRow: q.top >= r.bottom - 0.5 && q.left >= r.left - 0.5 && q.right <= l.right + 0.5,
    beside, atFoot: e.left <= l.left + 0.5 && e.right >= l.right - 0.5 && e.bottom <= p.bottom + 0.5 && p.bottom - e.bottom <= 16,
    levels: levels.length,
    levelsInView: levels.every((box) => box.top >= p.top - 0.5 && box.bottom <= p.bottom + 0.5 && box.left >= p.left && box.right <= p.right),
    otherInView: o.top >= p.top - 0.5 && o.bottom <= (beside ? p.bottom : e.top) + 0.5 && o.top >= 0 && o.bottom <= innerHeight,
    scroll: document.documentElement.scrollWidth - innerWidth, popScroll: pop.scrollWidth - pop.clientWidth,
    firstChosen: pop.querySelector("[data-executor]").getAttribute("aria-current"),
    targetMin: Math.min(...targets.map((el) => Math.min(box(el).width, box(el).height))),
  };
})()"""


@needs_node
@needs_edge
def test_the_models_open_under_their_row_and_the_effort_sits_beside_the_list_or_at_the_foot_on_a_phone_in_edge(tmp_path):
    wide, phone = _markup(False), _markup(True)
    coordinator = _coordinator_markup()
    pages = tmp_path / "pages.json"          # the markup is too long for a command line: Edge's script reads it from a file
    pages.write_text(json.dumps({"wide": wide, "phone": phone, "coordinator": coordinator}), encoding="utf-8")
    body = f"""
      const pages = JSON.parse(readFileSync({json.dumps(str(pages))}, "utf8"));
      for (const [width, height, page] of [[1280, 800, "wide"], [390, 844, "phone"]]) {{
        await resize(width, height);
        await load(`<main class="content">${{pages[page]}}</main>`, "#ns-executor-panel");
        cases.push({{ width, ...(await evaluate({json.dumps(MEASURE)})) }});
      }}
      await resize(1280, 800);
      await load(`<main class="content">${{pages.coordinator}}</main>`, "#ns-auto-popover");
      cases.push({{ width: 1280, coordinator: await evaluate(`(() => {{
        const pop = document.getElementById("ns-auto-popover").getBoundingClientRect();
        return {{ top: pop.top, bottom: pop.bottom, inside: pop.top >= -0.5 && pop.bottom <= innerHeight + 0.5 }};
      }})()`) }});
    """
    cases = _run_edge(body, tmp_path)
    wide_case, phone_case, coordinator_case = cases
    for case in (wide_case, phone_case):
        assert case["popInside"] and case["panelInside"], case
        assert case["scroll"] <= 0 and case["popScroll"] <= 0, case
        assert case["otherInView"] is True, case            # another model of the chosen app: open, then one click
        assert case["firstChosen"] == "true", case
        assert case["rowsShown"] == 4 and case["underRow"] is True, case      # the list stays, with the models under the chosen app
        assert case["levels"] == 4 and case["levelsInView"] is True, case
        assert case["targetMin"] >= 44, case
    assert wide_case["beside"] is True, wide_case
    assert phone_case["beside"] is False and phone_case["atFoot"] is True, phone_case
    assert coordinator_case["coordinator"]["inside"] is True, coordinator_case
