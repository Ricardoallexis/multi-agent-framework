# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T36: the executor pill opens a list of apps (the chosen one first, with a mark) and, beside the row, a panel with
that app's models and effort. On a phone the panel takes the list's place with «‹ Back». Both levels work by keyboard."""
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
      const spanish = ["low", "medium", "high", "xhigh", "max"].map(m.effortLabel);
      console.log(JSON.stringify({ order, labels, spanish, empty: m.orderEfforts(undefined) }));
    """)
    assert out["order"] == ["none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "alpha", "zeta"]
    assert out["labels"] == ["Low", "Standard", "High", "Extra high", "Max", "none", "minimal", "ultra"]
    assert out["spanish"] == ["Bajo", "Estándar", "Alto", "Muy alto", "Máximo"]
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
def test_the_panel_lists_models_then_app_default_and_the_efforts_by_level():
    out = run_node(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      setLanguage("en");
      const codex = { executorId: "codex_cli", models: ["gpt-a", "gpt-b"], efforts: ["xhigh", "low", "high", "medium"] };
      const other = m.executorPanel({ ...codex, selected: { executorId: "claude_cli", model: "claude-m", effort: "" } });
      const chosen = m.executorPanel({ ...codex, selected: { executorId: "codex_cli", model: "gpt-b", effort: "" } });
      const high = m.executorPanel({ ...codex, selected: { executorId: "codex_cli", model: "gpt-a", effort: "high" } });
      const none = m.executorPanel({ executorId: "claude_cli", models: ["claude-m"], efforts: [], selected: {} });
      console.log(JSON.stringify({ other, chosen, high, none }));
    """)
    assert [(c["value"], c["checked"]) for c in out["other"]["models"]] == [("gpt-a", False), ("gpt-b", False)]
    assert [c["value"] for c in out["other"]["efforts"]] == ["", "low", "medium", "high", "xhigh"]
    assert [c["label"] for c in out["other"]["efforts"]] == ["App default", "Low", "Standard", "High", "Extra high"]
    assert not any(c["checked"] for c in out["other"]["efforts"])
    assert [c["checked"] for c in out["chosen"]["models"]] == [False, True]
    assert [c["checked"] for c in out["chosen"]["efforts"]] == [True, False, False, False, False]
    assert [c["value"] for c in out["high"]["efforts"] if c["checked"]] == ["high"]
    assert [c["value"] for c in out["none"]["efforts"]] == [""] and [c["value"] for c in out["none"]["models"]] == ["claude-m"]


@needs_node
def test_a_pick_keeps_the_effort_of_the_same_app_and_app_default_sends_null():
    out = run_node(r"""
      const m = await import(__MODEL__);
      const codex = { executorId: "codex_cli", models: ["gpt-a", "gpt-b"], efforts: ["low", "high"] };
      const mine = { ...codex, selected: { executorId: "codex_cli", model: "gpt-a", effort: "high" } };
      const fresh = { ...codex, selected: { executorId: "claude_cli", model: "claude-m", effort: "" } };
      const claude = { executorId: "claude_cli", models: ["m1", "m2"], efforts: [], selected: {} };
      console.log(JSON.stringify({
        sameModel: m.pickExecutorChoice(mine, "model", "gpt-b"),
        otherModel: m.pickExecutorChoice(fresh, "model", "gpt-b"),
        otherEffort: m.pickExecutorChoice(fresh, "effort", "high"),
        appDefault: m.pickExecutorChoice(mine, "effort", ""),
        noEfforts: m.pickExecutorChoice(claude, "model", "m2"),
        unknownModel: m.pickExecutorChoice(mine, "model", "nope"),
        unknownEffort: m.pickExecutorChoice(mine, "effort", "ultra"),
        body: m.executorLaunchBody("Fix it", "codex_cli", "gpt-a", ""),
      }));
    """)
    assert out["sameModel"] == {"model": "gpt-b", "effort": "high", "done": False}
    assert out["otherModel"] == {"model": "gpt-b", "effort": "", "done": False}
    assert out["otherEffort"] == {"model": "gpt-a", "effort": "high", "done": True}
    assert out["appDefault"] == {"model": "gpt-a", "effort": "", "done": True}
    assert out["noEfforts"] == {"model": "m2", "effort": "", "done": True}
    assert out["unknownModel"] is None and out["unknownEffort"] is None
    assert out["body"]["effort"] is None and out["body"]["model"] == "gpt-a"


@needs_node
def test_antigravity_shows_each_base_model_once_with_its_levels_and_sends_the_full_id():
    out = run_node(r"""
      const m = await import(__MODEL__);
      const { groupAgyModels } = await import(__PICKER__);
      const { setLanguage } = await import(__I18N__);
      setLanguage("en");
      const agy = { executorId: "antigravity_cli", models: __AGY__, efforts: [], variants: groupAgyModels(__AGY__) };
      const at = (model) => ({ ...agy, selected: { executorId: "antigravity_cli", model, effort: "" } });
      console.log(JSON.stringify({
        panel: m.executorPanel(at("gemini-4-hydrogen-high")),
        fresh: m.executorPanel({ ...agy, selected: { executorId: "codex_cli", model: "gpt-a", effort: "" } }),
        keepLevel: m.pickExecutorChoice(at("gemini-4-hydrogen-high"), "model", "claude-opus-5-5"),
        lowestLevel: m.pickExecutorChoice(at("gemini-4-hydrogen-xhigh"), "model", "claude-opus-5-5"),
        noLevel: m.pickExecutorChoice(at("gemini-4-hydrogen-high"), "model", "gemini-pro-orchestrator-g1-pro"),
        level: m.pickExecutorChoice(at("gemini-4-hydrogen-high"), "effort", "xhigh"),
        badLevel: m.pickExecutorChoice(at("claude-opus-5-5-high"), "effort", "xhigh"),
        parts: m.executorChoiceParts(at("gemini-4-hydrogen-xhigh")),
        plain: m.executorChoiceParts(at("gemini-pro-orchestrator-g1-pro")),
      }));
    """)
    panel = out["panel"]
    assert [(c["value"], c["checked"]) for c in panel["models"]] == [
        ("claude-opus-5-5", False), ("gemini-4-hydrogen", True), ("gemini-pro-orchestrator-g1-pro", False)]
    assert [(c["value"], c["checked"]) for c in panel["efforts"]] == [
        ("low", False), ("medium", False), ("high", True), ("xhigh", False)]
    assert out["fresh"]["efforts"] == [] and not any(c["checked"] for c in out["fresh"]["models"])
    assert out["keepLevel"] == {"model": "claude-opus-5-5-high", "effort": "", "done": False}
    assert out["lowestLevel"] == {"model": "claude-opus-5-5-low", "effort": "", "done": False}
    assert out["noLevel"] == {"model": "gemini-pro-orchestrator-g1-pro", "effort": "", "done": True}
    assert out["level"] == {"model": "gemini-4-hydrogen-xhigh", "effort": "", "done": True}
    assert out["badLevel"] is None
    assert out["parts"] == ["gemini-4-hydrogen", "Extra high"] and out["plain"] == ["gemini-pro-orchestrator-g1-pro"]


@needs_node
def test_the_row_and_pill_words_say_model_and_effort_or_default():
    out = run_node(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      const codex = { executorId: "codex_cli", models: ["gpt-a", "gpt-b"], efforts: ["low", "xhigh"] };
      const result = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        result[lang] = {
          chosen: m.executorChoiceParts({ ...codex, selected: { executorId: "codex_cli", model: "gpt-b", effort: "" } }),
          effort: m.executorChoiceParts({ ...codex, selected: { executorId: "codex_cli", model: "gpt-b", effort: "xhigh" } }),
          other: m.executorChoiceParts({ ...codex, selected: { executorId: "claude_cli", model: "m", effort: "" } }),
          noEfforts: m.executorChoiceParts({ executorId: "claude_cli", models: ["m1"], efforts: [], selected: {} }),
          noModels: m.executorChoiceParts({ executorId: "claude_cli", models: [], efforts: [], selected: {} }),
        };
      }
      console.log(JSON.stringify(result));
    """)
    assert out["en"] == {"chosen": ["gpt-b", "Default"], "effort": ["gpt-b", "Extra high"], "other": ["gpt-a", "Default"],
                         "noEfforts": ["m1"], "noModels": []}
    assert out["es"]["chosen"] == ["gpt-b", "Predeterminado"] and out["es"]["effort"] == ["gpt-b", "Muy alto"]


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
  const press = (node, key) => node.emit("keydown", { key, bubbles: true, target: node });
  const buttonNamed = (text) => allElements(root).find((node) => node.localName === "button" && node.textContent.trim() === text);
  const trigger = () => byId("ns-executor-trigger");
  const popover = () => byId("ns-executor-popover");
  const menu = () => byClass("ns-executor-menu");
  const rows = () => allElements(root).filter((node) => node.getAttribute?.("role") === "menuitemradio");
  const rowOf = (id) => rows().find((node) => node.getAttribute("data-executor") === id);
  const panel = () => byId("ns-executor-panel");
  const radios = (kind) => panel() ? allElements(panel()).filter((node) => node.localName === "input" && node.getAttribute("data-kind") === kind) : [];
  const radio = (kind, value) => radios(kind).find((node) => node.getAttribute("data-value") === value);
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
      seen.firstOpen = { order: rows().map((node) => node.getAttribute("data-executor")), panel: Boolean(panel()),
        focus: focused(), checked: rows().map((node) => node.getAttribute("aria-checked")) };
      const facts = (id) => ({ line: byClass("ns-app-line", rowOf(id))?.textContent || "",
        quota: byClass("ns-app-quota", rowOf(id))?.textContent || "",
        bar: (() => { const bar = allElements(rowOf(id)).find((node) => node.localName === "progress");
          return bar ? { value: bar.value, hidden: bar.getAttribute("aria-hidden"), cls: bar.getAttribute("class") } : null; })(),
        title: rowOf(id).getAttribute("title") });
      seen.codex = facts("codex_cli");
      seen.claude = facts("claude_cli");
      click(rowOf("copilot_cli"));
      await waitUntil(() => Boolean(panel()), 5000, "Copilot's panel");
      seen.panel = { label: panel().getAttribute("aria-label"), wide: hasClass(menu(), "has-panel"),
        models: radios("model").map((node) => [node.getAttribute("data-value"), node.checked]),
        efforts: radios("effort").map((node) => [node.getAttribute("data-value"), node.checked, node.parentNode.textContent.trim()]),
        modelGroup: byId("ns-executor-model")?.localName, effortGroup: byId("ns-executor-effort")?.localName,
        expanded: rowOf("copilot_cli").getAttribute("aria-expanded"), controls: rowOf("copilot_cli").getAttribute("aria-controls"),
        inside: (() => { for (let item = panel(); item; item = item.parentNode) if (item === popover()) return true; return false; })() };
      click(radio("effort", "high"));
      await waitUntil(() => popover().hidden, 5000, "an effort closes the menu");
      seen.afterEffort = { pill: trigger().textContent.trim(), focus: focused() };
      await open();
      seen.reopen = { order: rows().map((node) => node.getAttribute("data-executor")),
        checked: rows().map((node) => node.getAttribute("aria-checked")),
        mark: byClass("ns-app-mark", rows()[0]).textContent, otherMark: byClass("ns-app-mark", rows()[1]).textContent,
        panelFor: panel()?.getAttribute("aria-label"), focus: focused(),
        models: radios("model").map((node) => [node.getAttribute("data-value"), node.checked]),
        efforts: radios("effort").filter((node) => node.checked).map((node) => node.getAttribute("data-value")),
        line: byClass("ns-app-line", rows()[0]).textContent };
      click(radio("model", "gpt-6-luna"));                               // the second action
      await waitUntil(() => trigger().textContent.includes("gpt-6-luna"), 5000, "the other model");
      seen.twoActions = { pill: trigger().textContent.trim(), stillOpen: !popover().hidden };
      click(radio("effort", ""));
      await waitUntil(() => popover().hidden, 5000, "app default closes the menu");
      seen.appDefault = trigger().textContent.trim();
      const input = byId("ns-composer-input");
      input.value = "Fix the page title";
      input.emit("input", { target: input, currentTarget: input });
      await waitUntil(() => !byClass("ns-send").disabled, 5000, "the arrow is ready");
      byClass("ns-composer").emit("submit", { target: byClass("ns-composer") });   // GUI5-T38: nothing asks, «↑» launches
      await waitUntil(() => calls.some((call) => call.path === "/gui/api/executors/launch"), 5000, "launch");
      seen.body = calls.find((call) => call.path === "/gui/api/executors/launch").body;
      console.log(JSON.stringify(seen));
    """)
    first = out["firstOpen"]
    assert first["order"] == ["claude_cli", "codex_cli", "copilot_cli", "antigravity_cli"]
    # UX-T07: simple mode opens on the first active app, so the menu opens like a reopened one: its row marked, its panel open.
    assert first["panel"] is True and first["focus"] == "claude_cli" and first["checked"] == ["true", "false", "false", "false"]
    assert out["codex"]["line"] == "gpt-a · Default" and out["codex"]["quota"] == "72 % used (28 % left)"
    assert out["codex"]["bar"] == {"value": 72, "hidden": "true", "cls": "limit-bar mini"}
    assert out["codex"]["title"] == "Models of Codex"
    assert out["claude"]["line"] == "claude-m" and out["claude"]["quota"] == "" and out["claude"]["bar"] is None
    panel = out["panel"]
    assert panel["label"] == "Models of Copilot" and panel["wide"] is True and panel["inside"] is True
    assert panel["modelGroup"] == panel["effortGroup"] == "fieldset"
    assert panel["models"] == [["gemini-x", False], ["gpt-6-luna", False]]
    assert panel["efforts"] == [["", False, "App default"], ["low", False, "Low"], ["medium", False, "Standard"],
                                ["high", False, "High"]]
    assert panel["expanded"] == "true" and panel["controls"] == "ns-executor-panel"
    assert out["afterEffort"] == {"pill": "Copilot · gemini-x · High", "focus": "ns-executor-trigger"}
    reopen = out["reopen"]
    assert reopen["order"] == ["copilot_cli", "claude_cli", "codex_cli", "antigravity_cli"]
    assert reopen["checked"] == ["true", "false", "false", "false"]
    assert reopen["mark"] == "✓" and reopen["otherMark"] == ""
    assert reopen["panelFor"] == "Models of Copilot" and reopen["focus"] == "copilot_cli"
    assert reopen["models"] == [["gemini-x", True], ["gpt-6-luna", False]] and reopen["efforts"] == ["high"]
    assert reopen["line"] == "gemini-x · High"
    assert out["twoActions"] == {"pill": "Copilot · gpt-6-luna · High", "stillOpen": True}
    assert out["appDefault"] == "Copilot · gpt-6-luna · Default"
    body = out["body"]
    assert body["executor_id"] == "copilot_cli" and body["model"] == "gpt-6-luna" and body["effort"] is None
    assert body["confirmed"] is True


@needs_node
def test_keyboard_alone_opens_reaches_the_third_app_chooses_model_and_effort_and_returns_to_the_pill():
    out = run_scene(r"""
      const seen = {};
      await open();
      seen.start = focused();
      press(document.activeElement, "ArrowDown");
      press(document.activeElement, "ArrowDown");
      seen.third = focused();
      press(document.activeElement, "ArrowRight");
      await waitUntil(() => Boolean(panel()) && focused() === "model:gemini-x", 5000, "into Copilot's panel");
      seen.inPanel = focused();
      press(document.activeElement, "ArrowDown");
      seen.moved = { focus: focused(), checked: radios("model").filter((node) => node.checked).length };
      press(document.activeElement, "Enter");
      await waitUntil(() => focused() === "effort:", 5000, "on to the effort");
      seen.afterModel = { pill: trigger().textContent.trim(), open: !popover().hidden };
      press(document.activeElement, "ArrowDown");
      press(document.activeElement, "ArrowDown");
      seen.effort = focused();
      press(document.activeElement, "Enter");
      await waitUntil(() => popover().hidden, 5000, "closed");
      seen.done = { pill: trigger().textContent.trim(), focus: focused() };
      await open();
      seen.reopen = { focus: focused(), panel: Boolean(panel()) };
      press(document.activeElement, "ArrowRight");
      await waitUntil(() => focused() === "model:gpt-6-luna", 5000, "the checked model");
      press(document.activeElement, "ArrowLeft");
      await waitUntil(() => focused() === "copilot_cli", 5000, "back on the row");
      seen.left = { panel: Boolean(panel()), open: !popover().hidden };
      press(document.activeElement, "ArrowRight");
      await waitUntil(() => focused() === "model:gpt-6-luna", 5000, "the panel again");
      press(document.activeElement, "Escape");
      await waitUntil(() => focused() === "copilot_cli", 5000, "Esc in the panel goes back to the list");
      seen.escPanel = { panel: Boolean(panel()), open: !popover().hidden };
      press(document.activeElement, "ArrowDown");
      seen.arrowClosesPanel = { focus: focused(), panel: Boolean(panel()) };
      press(document.activeElement, "End");
      seen.end = focused();
      press(document.activeElement, "ArrowDown");
      seen.wrap = focused();
      press(document.activeElement, "Escape");
      await waitUntil(() => popover().hidden, 5000, "Esc on the list closes");
      seen.escList = focused();
      await open();
      rowOf("codex_cli").emit("pointerenter", { target: rowOf("codex_cli") });
      await waitUntil(() => panel()?.getAttribute("aria-label") === "Models of Codex", 5000, "hover opens the row's panel");
      seen.hover = { focus: focused(), models: radios("model").map((node) => node.getAttribute("data-value")) };
      rowOf("copilot_cli").emit("pointerenter", { target: rowOf("copilot_cli") });     // a pass-by: gone before the hover delay
      rowOf("copilot_cli").emit("pointerleave", { target: rowOf("copilot_cli") });
      await pause(350);
      seen.flyBy = panel()?.getAttribute("aria-label");
      rowOf("claude_cli").emit("pointerenter", { target: rowOf("claude_cli") });
      await waitUntil(() => panel()?.getAttribute("aria-label") === "Models of Claude", 5000, "hover moves the panel");
      seen.noEfforts = { effortGroup: Boolean(byId("ns-executor-effort")) };
      click(radio("model", "claude-m"));
      await waitUntil(() => popover().hidden, 5000, "a model of an app without efforts closes the menu");
      seen.claude = { pill: trigger().textContent.trim(), focus: focused() };
      console.log(JSON.stringify(seen));
    """)
    assert out["start"] == "claude_cli" and out["third"] == "copilot_cli"
    assert out["inPanel"] == "model:gemini-x"
    assert out["moved"] == {"focus": "model:gpt-6-luna", "checked": 0}      # arrows move; Enter chooses
    assert out["afterModel"] == {"pill": "Copilot · gpt-6-luna · Default", "open": True}
    assert out["effort"] == "effort:medium"
    assert out["done"] == {"pill": "Copilot · gpt-6-luna · Standard", "focus": "ns-executor-trigger"}
    assert out["reopen"] == {"focus": "copilot_cli", "panel": True}
    assert out["left"] == {"panel": False, "open": True}
    assert out["escPanel"] == {"panel": False, "open": True}
    assert out["arrowClosesPanel"] == {"focus": "claude_cli", "panel": False}
    assert out["end"] == "antigravity_cli" and out["wrap"] == "copilot_cli"
    assert out["escList"] == "ns-executor-trigger"
    assert out["hover"] == {"focus": "copilot_cli", "models": ["gpt-a", "gpt-b"]}
    assert out["flyBy"] == "Models of Codex"      # hover intent: a pointer that left before ~140 ms opens nothing
    assert out["noEfforts"] == {"effortGroup": True}      # EXA-T20b: only «App default», also with no levels
    assert out["claude"] == {"pill": "Claude · claude-m", "focus": "ns-executor-trigger"}


@needs_node
def test_on_a_phone_the_panel_replaces_the_list_with_back_and_a_limited_app_keeps_its_text():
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
      seen.limitedPanel = Boolean(panel()) && /Antigravity/.test(panel().getAttribute("aria-label") || "");   // UX-T07: Claude's panel may already be open
      click(rowOf("codex_cli"));
      await waitUntil(() => Boolean(panel()), 5000, "Codex's panel");
      await waitUntil(() => focused() === "model:gpt-a", 5000, "focus in the panel");
      const back = byClass("ns-executor-back");
      seen.phone = { replaces: hasClass(menu(), "has-panel"), back: back ? back.textContent.trim() : null,
        quota: allElements(panel()).filter((node) => hasClass(node, "muted")).map((node) => node.textContent.trim()) };
      click(back);
      await waitUntil(() => !panel() && focused() === "codex_cli", 5000, "back to the list, on Codex's row");
      seen.back = { focus: focused(), replaces: hasClass(menu(), "has-panel") };
      click(rowOf("codex_cli"));
      await waitUntil(() => Boolean(panel()), 5000, "Codex's panel again");
      click(radio("model", "gpt-b"));
      await waitUntil(() => trigger().textContent.includes("gpt-b"), 5000, "model");
      click(radio("effort", "low"));
      await waitUntil(() => popover().hidden, 5000, "closed");
      await open();
      seen.reopen = { panel: panel()?.getAttribute("aria-label"), replaces: hasClass(menu(), "has-panel"), focus: focused() };
      click(radio("model", "gpt-a"));                                     // the second action
      await waitUntil(() => trigger().textContent.includes("gpt-a"), 5000, "the other model");
      seen.twoActions = trigger().textContent.trim();
      press(document.activeElement, "ArrowLeft");
      await waitUntil(() => !panel() && focused() === "codex_cli", 5000, "← goes back to Codex's row");
      seen.left = focused();
      console.log(JSON.stringify(seen));
    """, narrow=True, connections=connections)
    assert out["list"] == {"panel": True, "focus": "model:claude-m"}      # UX-T07: Claude is already chosen
    limited = out["limited"]
    assert limited["disabled"] == "true" and limited["expanded"] is None
    assert "limit reached" in limited["text"].lower() and "100 % used (0 % left)" in limited["text"]    # the limit text and the real figure
    assert limited["quota"] is True and limited["bar"] is True and out["limitedPanel"] is False
    phone = out["phone"]
    assert phone["replaces"] is True and phone["back"] == "‹ Back"
    assert any("10 % used (90 % left)" in line for line in phone["quota"]), phone["quota"]
    assert out["back"] == {"focus": "codex_cli", "replaces": False}
    assert out["reopen"] == {"panel": "Models of Codex", "replaces": True, "focus": "model:gpt-b"}
    assert out["twoActions"] == "Codex · gpt-a · Low"
    assert out["left"] == "codex_cli"


@needs_node
def test_antigravity_panel_groups_its_models_and_launches_the_full_model_id():
    out = run_scene(r"""
      const seen = {};
      await open();
      click(rowOf("antigravity_cli"));
      await waitUntil(() => Boolean(panel()), 5000, "agy's panel");
      seen.fresh = { models: radios("model").map((node) => node.getAttribute("data-value")),
        efforts: Boolean(byId("ns-executor-effort")),
        notice: allElements(panel()).filter((node) => hasClass(node, "ns-picker-notice")).map((node) => node.textContent.trim()),
        expected: t("model_picker.agy_notice") };
      click(radio("model", "gemini-4-hydrogen"));
      await waitUntil(() => radios("effort").length > 0, 5000, "its levels");
      seen.levels = { values: radios("effort").map((node) => [node.getAttribute("data-value"), node.checked]),
        pill: trigger().textContent.trim(), open: !popover().hidden };
      click(radio("effort", "xhigh"));
      await waitUntil(() => popover().hidden, 5000, "closed");
      seen.pill = trigger().textContent.trim();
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
    assert out["fresh"]["efforts"] is False and out["fresh"]["expected"] in out["fresh"]["notice"]
    assert out["levels"] == {"values": [["low", True], ["medium", False], ["high", False], ["xhigh", False]],
                             "pill": "Antigravity (agy) · gemini-4-hydrogen · Low", "open": True}
    assert out["pill"] == "Antigravity (agy) · gemini-4-hydrogen · Extra high"
    assert out["body"]["model"] == "gemini-4-hydrogen-xhigh" and out["body"]["effort"] is None


# --- static rules ----------------------------------------------------------------------------------------------------

def _keys(lang: str) -> set[str]:
    source = (STATIC_DIR / "i18n" / lang / "new-session.js").read_text(encoding="utf-8")
    return set(re.findall(r'^\s*"([^"]+)":', source, flags=re.M))


def test_new_texts_exist_in_english_and_spanish_with_the_same_keys():
    en, es = _keys("en"), _keys("es")
    assert en == es
    for key in ("new_session.app_default_effort", "new_session.view_usage", "new_session.back", "new_session.models_of"):
        assert key in en, key


def test_the_menu_markup_has_no_inner_html_or_style_attribute_and_keeps_the_ids():
    source = (JS / "new-session.js").read_text(encoding="utf-8")
    menu = source[source.index("function ExecutorMenu("):source.index("// SES-T04:")]
    for bad in ("innerHTML", "dangerouslySetInnerHTML", "style="):
        assert bad not in menu, bad
    assert 'role="menuitemradio"' in menu and 'id="ns-executor-model"' in menu and 'id="ns-executor-effort"' in menu
    assert 'id=${PANEL_ID}' in menu and 'const PANEL_ID = "ns-executor-panel"' in source
    executor = source[source.index("function SingleExecutorSession("):source.index("export function NewSession(")]
    assert "efforts?.[0]" not in executor          # the effort starts at the app's default, not at the first in the list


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
      await waitUntil(() => Boolean(panel()), 5000, "Codex's panel");
      click(radio("model", "gpt-a"));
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
  const p = box(pop), q = box(panel);
  const other = [...panel.querySelectorAll('input[data-kind="model"]')].find((node) => !node.checked).closest("label");
  const o = box(other);
  const targets = [...pop.querySelectorAll('[role="menuitemradio"], .ns-executor-choice, .ns-executor-back')].filter(shown);
  return {
    popInside: p.top >= -0.5 && p.left >= -0.5 && p.right <= innerWidth + 0.5 && p.bottom <= innerHeight + 0.5,
    panelInside: q.left >= -0.5 && q.right <= innerWidth + 0.5 && q.top >= -0.5 && q.bottom <= innerHeight + 0.5,
    listShown: shown(list), backShown: shown(panel.querySelector(".ns-executor-back")),
    beside: shown(list) && q.left >= box(list).right - 0.5 && q.top < box(list).bottom,
    otherInView: o.top >= p.top - 0.5 && o.bottom <= p.bottom + 0.5 && o.top >= 0 && o.bottom <= innerHeight,
    scroll: document.documentElement.scrollWidth - innerWidth, popScroll: pop.scrollWidth - pop.clientWidth,
    firstChecked: pop.querySelector('[role="menuitemradio"]').getAttribute("aria-checked"),
    targetMin: Math.min(...targets.map((el) => Math.min(box(el).width, box(el).height))),
  };
})()"""


@needs_node
@needs_edge
def test_the_panel_sits_beside_the_list_on_a_desktop_and_replaces_it_on_a_phone_in_edge(tmp_path):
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
        assert case["firstChecked"] == "true", case
        assert case["targetMin"] >= 44, case
    assert wide_case["beside"] is True and wide_case["backShown"] is False, wide_case
    assert phone_case["listShown"] is False and phone_case["backShown"] is True, phone_case
    assert coordinator_case["coordinator"]["inside"] is True, coordinator_case
