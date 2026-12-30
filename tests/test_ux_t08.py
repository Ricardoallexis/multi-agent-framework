# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T08: one picker for apps, models and effort. The Coordinator, the single session with a model and the app screen open
the same kind of dialog (a list column, and for an app its models under the row and the effort apart). The list goes ready apps, models on the PC, cloud
services and, last, the apps that are not connected (a link to Apps and models; nothing is activated). The Coordinator's
quota reads «X % used (Y % left)» and shows nothing without data. A model with a single effort says so."""
from __future__ import annotations

import json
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
URIS = {
    "__SHELL__": JS / "shell-state.js", "__MODE__": JS / "gui-mode.js", "__NS__": JS / "new-session.js",
    "__I18N__": JS / "i18n.js", "__PICKER__": JS / "model-picker-model.js", "__NSM__": JS / "new-session-model.js", "__MP__": JS / "model-picker.js",
    "__PREACT__": STATIC_DIR / "vendor" / "htm-preact-standalone.module.js",
}


def run_node(body: str) -> dict:
    for name, path in URIS.items():
        body = body.replace(name, json.dumps(path.as_uri()))
    result = subprocess.run([NODE, "--input-type=module", "-e", body], capture_output=True, text=True,
                            encoding="utf-8", timeout=90, cwd=STATIC_DIR)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


# Connections: two apps ready (one with a quota), Ollama and Gemini ready, an app and a cloud model not connected.
MIXED = """[
  { id: "ollama", enabled: true, available: true },
  { id: "gemini", enabled: true, available: true, verification: "verified" },
  { id: "openai", enabled: true, available: false, reason: "key_missing" },
  { id: "claude_cli", enabled: true, available: true },
  { id: "codex_cli", enabled: true, available: true,
    quota: { windows: [{ window: "weekly", used_percent: 72 }] } },
  { id: "copilot_cli", enabled: true, available: false, reason: "not_installed" }]"""
OPTIONS = """[
  { executor_id: "claude_cli", available: true, models: ["claude-m"], efforts: [] },
  { executor_id: "codex_cli", available: true, models: ["gpt-a"], efforts: ["low"] }]"""
FRESH = DOM_PRELUDE + r"""
  FakeNode.prototype.focus = function () { document.activeElement = this; };
  FakeNode.prototype.contains = function (node) { for (let n = node; n; n = n.parentNode) if (n === this) return true; return false; };
  FakeNode.prototype.querySelector = function (selector) {   // the first enabled element of any selector's tag or class
    const wanted = selector.split(",").map((part) => /^\s*(\.[\w-]+|[a-z]+)/.exec(part)?.[1]).filter(Boolean);
    return allElements(this).find((node) => !node.disabled && wanted.some((item) => item.startsWith(".")
      ? hasClass(node, item.slice(1)) : node.localName === item)) || null;
  };
  document.addEventListener = () => {};
  document.removeEventListener = () => {};
  window.matchMedia = (query) => ({ matches: !query.includes("max-width"), addEventListener() {}, removeEventListener() {} });   // wide, fine pointer
  const saved = new Map(__SAVED__);
  storage.getItem = (key) => saved.get(key) || null;
  storage.setItem = (key, value) => saved.set(key, value);
  const shell = await import(__SHELL__);
  const { setCurrentMode } = await import(__MODE__);
  setCurrentMode(__MODE_NAME__);
  const { setLanguage, t } = await import(__I18N__);
  setLanguage(__LANG__);
  const { render, html } = await import(__PREACT__);
  const { NewSession } = await import(__NS__);
  const connections = __CONNECTIONS__;
  const executors = __EXECUTORS__;
  const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
  globalThis.fetch = async (path, options = {}) => {
    const method = options.method || "GET";
    if (path === "/gui/api/offices") return reply({ offices: __OFFICES__ });
    if (path === "/gui/api/offices/bakery") return reply({ id: "bakery", name: "Bakery", areas: [{ id: "front", name: "Front" }] });
    if (path === "/gui/api/offices/bakery/scene") return reply({ office: { id: "bakery" }, areas: [{ data_class: "non_sensitive" }] });
    if (path === "/gui/api/offices/bakery/privacy") return reply({ areas: [{ id: "front", data_class: "non_sensitive", cloud_effective: true }] });
    if (path === "/gui/api/bundles") return reply([]);
    if (path.startsWith("/gui/api/workflows")) return reply([]);
    if (path === "/gui/api/connections") return reply({ connections });
    if (path.startsWith("/gui/api/composer/options")) return reply({ options: [] });
    if (path === "/gui/api/composer/executors") return reply({ executors });
    if (path === "/gui/api/runs/preview") return reply({ routing: { steps: [{ step_id: "answer", model_options: ["m-ollama", "m-gemini"] }],
      catalog_models: [{ provider: "ollama", id: "m-ollama" }, { provider: "gemini", id: "m-gemini" }] } });
    if (path.startsWith("/gui/api/runs")) return reply([]);
    if (path.startsWith("/gui/api/sessions")) return reply({ sessions: [] });
    if (path.startsWith("/gui/api/project-folders")) return reply({ folders: [] });
    throw new Error("Unexpected fake API request: " + method + " " + path);
  };
  location._hash = "#new";
  let root = document.createElement("div");
  const byId = (id) => allElements(root).find((node) => node.id === id);
  const byClass = (name, scope = root) => allElements(scope).find((node) => hasClass(node, name));
  const allByClass = (name, scope = root) => allElements(scope).filter((node) => hasClass(node, name));
  const click = (node) => node.emit("click", { target: node, currentTarget: node });
  const press = (node, key) => node.emit("keydown", { key, bubbles: true, target: node, stopPropagation() { this.bubbles = false; } });
  const pause = (ms = 60) => new Promise((resolve) => setTimeout(resolve, ms));
  const mount = () => { render(null, root); root = document.createElement("div"); render(html`<${NewSession} token="fake" mock=${true} />`, root); };
  // One reading of any of the three dialogs: its role, its structure and its list, in order.
  const readDialog = (pop) => ({
    role: pop.getAttribute("role"), shell: hasClass(pop, "ns-auto-popover"),
    menu: Boolean(byClass("ns-picker-menu", pop)), list: Boolean(byClass("ns-picker-list-col", pop)),
    side: Boolean(byClass("ns-picker-side", pop)),
    headings: allElements(pop).filter((node) => node.localName === "h3").map((node) => node.textContent.trim()),
    options: allElements(pop).filter((node) => node.localName === "button" && (hasClass(node, "ns-auto-option") || hasClass(node, "ns-auto-connect")
      || hasClass(node, "ns-app-row"))).map((node) => node.textContent.trim().replace(/\s+/g, " ")),
  });
  // UX-T33: the models are under the row of their app; the levels are one control apart, always of the chosen model.
  const choice = (kind, value) => allElements(root).find((n) => n.localName === "input" && n.getAttribute("data-kind") === kind
    && n.getAttribute("data-value") === value);
  const levels = () => allElements(byId("ns-executor-effort")).filter((n) => n.localName === "input");
  const effortNote = () => byClass("ns-effort-note", byId("ns-executor-effort")).textContent.trim();
  const effortHelp = () => Boolean(byClass("ns-effort-help", byId("ns-executor-effort")));
  const coordinatorTrigger = () => allByClass("ns-auto-trigger").find((node) => node.id === "");
  mount();
"""

APPS_ONLY = """[
  { id: "claude_cli", enabled: true, available: true },
  { id: "codex_cli", enabled: true, available: true }]"""


def run_scene(steps: str, *, mode: str = "simple", saved: dict | None = None, connections: str = MIXED,
              executors: str = OPTIONS, offices: str = "[]", lang: str = "en") -> dict:
    body = (FRESH.replace("__SAVED__", json.dumps(list((saved or {}).items()))).replace("__MODE_NAME__", json.dumps(mode))
            .replace("__LANG__", json.dumps(lang)).replace("__CONNECTIONS__", connections)
            .replace("__EXECUTORS__", executors).replace("__OFFICES__", offices) + steps + "\n  render(null, root);\n")
    return run_node(body)


# --- the Coordinator, mounted by itself (criteria 3, 4 and 8) ----------------------------------------------------------

COORDINATOR = DOM_PRELUDE + r"""
  FakeNode.prototype.focus = function () { document.activeElement = this; };
  FakeNode.prototype.contains = function (node) { for (let n = node; n; n = n.parentNode) if (n === this) return true; return false; };
  FakeNode.prototype.querySelector = () => null;
  document.addEventListener = () => {};
  document.removeEventListener = () => {};
  const { setCurrentMode } = await import(__MODE__);
  setCurrentMode(__MODE_NAME__);
  const { setLanguage } = await import(__I18N__);
  setLanguage("en");
  const { render, html } = await import(__PREACT__);
  const { ModelPicker } = await import(__MP__);
  const calls = [];
  const connections = { connections: __CONNECTIONS__ };
  const root = document.createElement("div");
  const byId = (id) => allElements(root).find((node) => node.id === id);
  const byClass = (name, scope = root) => allElements(scope).find((node) => hasClass(node, name));
  const click = (node) => node.emit("click", { target: node, currentTarget: node });
  const trigger = () => byClass("ns-auto-trigger");
  const mountPicker = () => render(html`<${ModelPicker} connections=${connections} selectedId=${null} onSelect=${(id) => calls.push(["select", id])}
    loading=${false} error=${null} onRetry=${() => {}} onConnect=${() => calls.push(["connect"])} composerOptions=${null}
    onAutoChange=${(on) => calls.push(["auto", on])} onEffortChange=${(value) => calls.push(["effort", value])}
    onSelectExecutor=${(id) => calls.push(["executor", id])} />`, root);
  const settle = () => new Promise((resolve) => setTimeout(resolve, 30));
  mountPicker();
  click(trigger());
  await settle();
  const sw = () => allElements(root).find((node) => node.getAttribute?.("role") === "switch");
"""


def run_coordinator(steps: str, *, mode: str = "advanced", connections: str = MIXED) -> dict:
    body = COORDINATOR.replace("__MODE_NAME__", json.dumps(mode)).replace("__CONNECTIONS__", connections) + steps + "\n  render(null, root);\n"
    return run_node(body)


@needs_node
def test_the_repeated_dropdown_is_only_in_advanced_mode():
    advanced = run_coordinator(r"""
      click(sw());                                   // Auto off: the list opens
      await settle();
      console.log(JSON.stringify({ select: Boolean(byId("ns-model-select")), search: Boolean(allElements(root).find((n) => n.type === "search")) }));
    """, mode="advanced")
    simple = run_coordinator(r"""
      click(sw());
      await settle();
      console.log(JSON.stringify({ select: Boolean(byId("ns-model-select")), search: Boolean(allElements(root).find((n) => n.type === "search")) }));
    """, mode="simple")
    assert advanced == {"select": True, "search": True}
    assert simple == {"select": False, "search": True}


@needs_node
def test_the_coordinator_row_reads_used_and_left_and_nothing_without_data():
    with_data = run_coordinator(r"""
      click(sw());
      await settle();
      const row = allElements(root).find((n) => hasClass(n, "ns-auto-option") && /Codex/.test(n.textContent));
      console.log(JSON.stringify({ text: row.textContent.replace(/\s+/g, " ").trim(), quota: byClass("ns-auto-quota", row).textContent.trim() }));
    """)
    assert with_data["quota"].endswith("72 % used (28 % left)"), with_data
    bare = run_coordinator(r"""
      click(sw());
      await settle();
      const rows = allElements(root).filter((n) => hasClass(n, "ns-auto-option") && !n.disabled);
      console.log(JSON.stringify(rows.map((n) => n.textContent.replace(/\s+/g, " ").trim())));
    """, connections="""[
      { id: "ollama", enabled: true, available: true },
      { id: "claude_cli", enabled: true, available: true },
      { id: "codex_cli", enabled: true, available: true, quota: { windows: [] } },
      { id: "copilot_cli", enabled: true, available: true, quota: null }]""")
    assert len(bare) == 4
    for text in bare:
        assert "%" not in text and "no data" not in text.lower(), text


@needs_node
def test_the_pure_quota_lines_use_the_user_format_and_are_empty_without_windows():
    out = run_node(r"""
      const m = await import(__PICKER__);
      const { setLanguage } = await import(__I18N__);
      setLanguage("en");
      const en = m.quotaLines({ windows: [{ window: "weekly", used_percent: 72 }] });
      setLanguage("es");
      const es = m.quotaLines({ windows: [{ window: "weekly", used_percent: 72 }] });
      console.log(JSON.stringify({ en, es, none: m.quotaLines(null), empty: m.quotaLines({ windows: [] }), blank: m.quotaLines({}) }));
    """)
    assert len(out["en"]) == 1 and out["en"][0].endswith(": 72 % used (28 % left)"), out["en"]
    assert out["es"][0].endswith("72 % usado (queda 28 %)")
    assert out["none"] == [] and out["empty"] == [] and out["blank"] == []


@needs_node
def test_auto_keeps_saving_the_same_values():
    out = run_coordinator(r"""
      click(sw());                                   // Auto off
      await settle();
      click(sw());                                   // Auto on again
      await settle();
      const high = allElements(root).find((n) => n.localName === "button" && n.textContent.trim() === "High");
      click(high);
      await settle();
      console.log(JSON.stringify({ calls, hasSwitchRow: Boolean(byClass("ns-auto-switch-row")), effortButtons: allElements(root)
        .filter((n) => n.localName === "button" && n.getAttribute?.("aria-pressed") !== null).map((n) => n.textContent.trim()) }));
    """)
    assert out["calls"] == [["auto", False], ["auto", True], ["effort", "high"]]
    assert out["hasSwitchRow"] is True and out["effortButtons"] == ["Normal", "High", "Max"]


# --- the three paths open the same dialog (criteria 1, 2 and 6) -------------------------------------------------------

EXPECTED_APPS = ["Claude", "Codex"]


@needs_node
def test_the_three_paths_open_a_dialog_with_the_same_structure_and_the_same_order():
    app = run_scene(r"""
      await waitUntil(() => Boolean(byId("ns-executor-trigger")) && allByClass("ns-app-row").length === 2, 5000, "the app screen");
      click(byId("ns-executor-trigger"));
      await waitUntil(() => !byId("ns-executor-popover").hidden, 5000, "open");
      console.log(JSON.stringify(readDialog(byId("ns-executor-popover"))));
    """)
    single = run_scene(r"""
      await waitUntil(() => Boolean(byId("ns-single-model-trigger")), 5000, "the model screen");
      await waitUntil(() => allElements(byId("ns-single-popover")).some((n) => hasClass(n, "ns-auto-option")), 5000, "the list");
      click(byId("ns-single-model-trigger"));
      console.log(JSON.stringify(readDialog(byId("ns-single-popover"))));
    """, mode="advanced", saved={"multiagent.gui.new-session-mode": "single"})
    coordinator = run_scene(r"""
      await waitUntil(() => Boolean(coordinatorTrigger()), 5000, "the Coordinator");
      await pause(120);
      click(coordinatorTrigger());
      await waitUntil(() => Boolean(byId("ns-auto-popover")), 5000, "open");
      click(allElements(byId("ns-auto-popover")).find((n) => n.getAttribute?.("role") === "switch"));   // Auto off: the list
      await pause();
      console.log(JSON.stringify(readDialog(byId("ns-auto-popover"))));
    """, mode="advanced")
    for name, dialog in (("app", app), ("single", single), ("coordinator", coordinator)):
        assert dialog["role"] == "dialog" and dialog["shell"] is True, name
        assert dialog["menu"] is True and dialog["list"] is True, name
    # The ready apps, then the models on the PC, then the cloud, then (last) the apps that are not connected.
    for name, dialog in (("app", app), ("single", single), ("coordinator", coordinator)):
        assert dialog["headings"] == ["Apps on your PC", "On your PC (local)", "Cloud services", "Not connected (1)"], (name, dialog["headings"])
    for name, dialog in (("app", app), ("single", single), ("coordinator", coordinator)):
        flat = dialog["options"]
        at = {key: next(i for i, text in enumerate(flat) if key in text) for key in ("Claude", "Codex", "Ollama", "Gemini", "Copilot")}
        assert max(at["Claude"], at["Codex"]) < at["Ollama"] < at["Gemini"] < at["Copilot"], (name, flat)
        assert not any(key in text for text in flat[at["Copilot"] + 1:] for key in ("Claude", "Codex", "Ollama", "Gemini")), (name, flat)


@needs_node
def test_the_unconnected_app_only_links_to_apps_and_models_and_activates_nothing():
    out = run_scene(r"""
      await waitUntil(() => Boolean(byId("ns-single-model-trigger")), 5000, "the model screen");
      await waitUntil(() => allElements(byId("ns-single-popover")).some((n) => hasClass(n, "ns-auto-option")), 5000, "the list");
      click(byId("ns-single-model-trigger"));
      const connect = allElements(byId("ns-single-popover")).filter((n) => n.localName === "button" && hasClass(n, "ns-auto-connect")
        && /Copilot/.test(n.textContent));
      const texts = connect.map((n) => n.textContent.replace(/\s+/g, " ").trim());
      click(connect[0]);
      console.log(JSON.stringify({ texts, hash: location._hash }));
    """, mode="advanced", saved={"multiagent.gui.new-session-mode": "single"})
    assert out["hash"] == "#apps"
    assert len(out["texts"]) == 1 and "Connect in Apps & models" in out["texts"][0]


@needs_node
def test_the_coordinator_lists_an_unconnected_app_as_a_link_that_activates_nothing():
    out = run_coordinator(r"""
      click(sw());
      await settle();
      const row = allElements(root).find((n) => n.localName === "button" && /Copilot/.test(n.textContent));
      const before = calls.length;
      click(row);
      console.log(JSON.stringify({ cls: row.getAttribute("class"), disabled: Boolean(row.disabled),
        text: row.textContent.replace(/\s+/g, " ").trim(), calls: calls.slice(before) }));
    """)
    assert "ns-auto-connect" in out["cls"] and out["disabled"] is False, out
    assert "Connect in Apps & models" in out["text"], out
    assert out["calls"] == [["connect"]], out   # it only goes to Apps & models: no executor was selected


@needs_node
def test_a_model_from_the_app_screen_goes_to_the_model_session_and_an_app_from_there_goes_back():
    out = run_scene(r"""
      await waitUntil(() => Boolean(byId("ns-executor-trigger")) && allByClass("ns-app-row").length === 2, 5000, "the app screen");
      click(byId("ns-executor-trigger"));
      const seen = {};
      const modelRow = allElements(byId("ns-executor-popover")).find((n) => n.localName === "button" && hasClass(n, "ns-auto-option")
        && /^Ollama/.test(n.textContent.trim()));
      click(modelRow);
      await waitUntil(() => Boolean(byId("ns-single-model-trigger")), 5000, "the model session");
      await waitUntil(() => /Ollama/.test(byId("ns-single-model-trigger").textContent), 5000, "the model in the pill");
      seen.model = byId("ns-single-model-trigger").textContent.trim();
      await waitUntil(() => allElements(byId("ns-single-popover")).some((n) => hasClass(n, "ns-auto-option") && /^Codex/.test(n.textContent.trim())), 5000, "apps in the list");
      click(byId("ns-single-model-trigger"));
      const appRow = allElements(byId("ns-single-popover")).find((n) => n.localName === "button" && hasClass(n, "ns-auto-option")
        && /^Codex/.test(n.textContent.trim()));
      click(appRow);
      await waitUntil(() => Boolean(byId("ns-executor-trigger")), 5000, "the app screen again");
      console.log(JSON.stringify(seen));
    """)
    assert "Ollama" in out["model"]


@needs_node
def test_keys_work_in_the_three_paths():
    out = run_scene(r"""
      const seen = {};
      const focused = () => document.activeElement && (document.activeElement.textContent || "").replace(/\s+/g, " ").trim();
      // single session with a model
      await waitUntil(() => Boolean(byId("ns-single-model-trigger")) && allElements(byId("ns-single-popover")).some((n) => hasClass(n, "ns-auto-option")), 5000, "single");
      click(byId("ns-single-model-trigger"));
      const pop = byId("ns-single-popover");
      const items = () => allElements(pop).filter((n) => n.localName === "button" && (hasClass(n, "ns-auto-option") || hasClass(n, "ns-auto-connect")) && !n.disabled);
      await waitUntil(() => Boolean(document.activeElement) && items().includes(document.activeElement), 5000, "focus in the list");
      const first = items()[0];
      seen.first = focused();
      press(document.activeElement, "ArrowDown");
      seen.down = document.activeElement === items()[1];
      press(document.activeElement, "ArrowUp");
      seen.up = document.activeElement === first;
      press(document.activeElement, "End");
      seen.end = document.activeElement === items()[items().length - 1];
      press(document.activeElement, "Home");
      seen.home = document.activeElement === first;
      press(document.activeElement, "Escape");
      await pause();
      seen.closed = pop.hidden === true;
      seen.back = document.activeElement === byId("ns-single-model-trigger");
      console.log(JSON.stringify(seen));
    """, mode="advanced", saved={"multiagent.gui.new-session-mode": "single"})
    assert out["down"] and out["up"] and out["end"] and out["home"] and out["closed"] and out["back"], out
    coordinator = run_scene(r"""
      const seen = {};
      await waitUntil(() => Boolean(coordinatorTrigger()), 5000, "the Coordinator");
      await pause(120);
      click(coordinatorTrigger());
      await waitUntil(() => Boolean(byId("ns-auto-popover")), 5000, "open");
      const pop = byId("ns-auto-popover");
      click(allElements(pop).find((n) => n.getAttribute?.("role") === "switch"));
      await pause();
      const items = () => allElements(pop).filter((n) => n.localName === "button" && (hasClass(n, "ns-auto-option") || hasClass(n, "ns-auto-connect")) && !n.disabled);
      items()[0].focus();
      press(document.activeElement, "ArrowDown");
      seen.down = document.activeElement === items()[1];
      press(document.activeElement, "ArrowUp");
      seen.up = document.activeElement === items()[0];
      press(document.activeElement, "Escape");
      await pause();
      seen.closed = !byId("ns-auto-popover");
      seen.back = document.activeElement === coordinatorTrigger();
      console.log(JSON.stringify(seen));
    """, mode="advanced")
    assert coordinator == {"down": True, "up": True, "closed": True, "back": True}, coordinator
    app = run_scene(r"""
      const seen = {};
      await waitUntil(() => Boolean(byId("ns-executor-trigger")) && allByClass("ns-app-row").length === 2, 5000, "the app screen");
      click(byId("ns-executor-trigger"));
      await waitUntil(() => document.activeElement && hasClass(document.activeElement, "ns-app-row"), 5000, "focus on a row");
      const rows = () => allByClass("ns-app-row");
      await waitUntil(() => rows().every((n) => n.getAttribute("aria-disabled") !== "true"), 5000, "the options");
      press(document.activeElement, "ArrowDown");
      seen.down = document.activeElement === rows()[1];
      const codex = () => rows().find((n) => n.getAttribute("data-executor") === "codex_cli");
      seen.folded = codex().getAttribute("aria-expanded");
      press(document.activeElement, "Enter");
      await waitUntil(() => document.activeElement === choice("model", "gpt-a"), 5000, "focus in the models of Codex");
      seen.opened = codex().getAttribute("aria-expanded");
      press(document.activeElement, "Escape");
      await waitUntil(() => document.activeElement === codex(), 5000, "back to the row of Codex");
      // UX-T33: Esc in the models only goes back to the row: they stay open under it, and so does the menu.
      seen.back = [Boolean(byId("ns-executor-panel")), byId("ns-executor-popover").hidden];
      press(document.activeElement, "ArrowLeft");
      await waitUntil(() => !byId("ns-executor-panel"), 5000, "folded models");
      seen.left = [codex().getAttribute("aria-expanded"), document.activeElement === codex(), byId("ns-executor-popover").hidden];
      // Enter on a model chooses it and goes to the levels; Enter on a level chooses it and closes the menu.
      press(document.activeElement, "ArrowRight");
      await waitUntil(() => document.activeElement === choice("model", "gpt-a"), 5000, "the models again");
      press(document.activeElement, "Enter");
      await waitUntil(() => document.activeElement === choice("effort", "low"), 5000, "focus in the levels");
      seen.model = [byId("ns-executor-trigger").getAttribute("title"), byId("ns-executor-popover").hidden];
      press(document.activeElement, "Enter");
      await waitUntil(() => byId("ns-executor-popover").hidden === true, 5000, "closed by the level");
      seen.level = document.activeElement === byId("ns-executor-trigger");
      click(byId("ns-executor-trigger"));
      await waitUntil(() => !byId("ns-executor-popover").hidden && hasClass(document.activeElement, "ns-app-row"), 5000, "open again");
      press(document.activeElement, "Escape");
      await pause(200);
      seen.closed = byId("ns-executor-popover").hidden === true && document.activeElement === byId("ns-executor-trigger");
      console.log(JSON.stringify(seen));
    """)
    assert app == {"down": True, "folded": "false", "opened": "true", "back": [True, False], "left": ["false", True, False],
                   "model": ["Codex · gpt-a · Low", False], "level": True, "closed": True}, app


# --- one effort (criterion 5) --------------------------------------------------------------------------------------

@needs_node
def test_a_model_with_one_effort_says_so_and_shows_one_button():
    en = run_scene(r"""
      await waitUntil(() => Boolean(byId("ns-executor-trigger")) && allByClass("ns-app-row").length === 2, 5000, "the app screen");
      click(byId("ns-executor-trigger"));
      await waitUntil(() => !byId("ns-executor-popover").hidden, 5000, "open");
      const codexRow = () => allByClass("ns-app-row").find((n) => n.getAttribute("data-executor") === "codex_cli");
      await waitUntil(() => codexRow().getAttribute("aria-disabled") !== "true", 5000, "Codex's options");
      click(codexRow());
      await waitUntil(() => Boolean(choice("model", "gpt-a")), 5000, "Codex's models");
      const before = { note: effortNote(), radios: levels().length };      // still of Claude, the chosen app: it gives no levels
      click(choice("model", "gpt-a"));
      await waitUntil(() => levels().length > 0, 5000, "the levels of the chosen model");
      console.log(JSON.stringify({ before, note: effortNote(), help: effortHelp(), checked: levels().map((n) => n.checked),
        value: levels().map((n) => n.getAttribute("data-value")), pill: byId("ns-executor-trigger").textContent.trim() }));
    """)
    assert en == {"before": {"note": "This model does not let you choose the level: it uses its own.", "radios": 0},
                  "note": "This model only has this level.", "help": False, "checked": [True], "value": ["low"], "pill": "gpt-a · Low"}
    es = run_scene(r"""
      await waitUntil(() => Boolean(byId("ns-executor-trigger")) && allByClass("ns-app-row").length === 2, 5000, "the app screen");
      click(byId("ns-executor-trigger"));
      const codexRow = () => allByClass("ns-app-row").find((n) => n.getAttribute("data-executor") === "codex_cli");
      await waitUntil(() => codexRow().getAttribute("aria-disabled") !== "true", 5000, "Codex's options");
      click(codexRow());
      await waitUntil(() => Boolean(choice("model", "gpt-a")), 5000, "Codex's models");
      click(choice("model", "gpt-a"));
      await waitUntil(() => levels().length > 0, 5000, "the levels of the chosen model");
      console.log(JSON.stringify({ note: effortNote(), pill: byId("ns-executor-trigger").textContent.trim() }));
    """, lang="es")
    assert es == {"note": "Este modelo solo tiene este nivel.", "pill": "gpt-a · Bajo"}
    several = run_scene(r"""
      await waitUntil(() => Boolean(byId("ns-executor-trigger")) && allByClass("ns-app-row").length === 2, 5000, "the app screen");
      click(byId("ns-executor-trigger"));
      const codexRow = () => allByClass("ns-app-row").find((n) => n.getAttribute("data-executor") === "codex_cli");
      await waitUntil(() => codexRow().getAttribute("aria-disabled") !== "true", 5000, "Codex's options");
      click(codexRow());
      await waitUntil(() => Boolean(choice("model", "gpt-a")), 5000, "Codex's models");
      click(choice("model", "gpt-a"));
      await waitUntil(() => levels().length > 0, 5000, "the levels of the chosen model");
      console.log(JSON.stringify({ note: effortNote(), help: effortHelp(), checked: levels().map((n) => n.checked),
        value: levels().map((n) => n.getAttribute("data-value")) }));
    """, executors="""[
      { executor_id: "claude_cli", available: true, models: ["claude-m"], efforts: [] },
      { executor_id: "codex_cli", available: true, models: ["gpt-a"], efforts: ["low", "high"] }]""")
    # Low and High and no «App default»; without «Normal», the one the person starts with, the nearest one below is used.
    assert several == {"note": "This model does not have Normal. It uses Low.", "help": True, "checked": [True, False], "value": ["low", "high"]}


@needs_node
def test_the_effort_list_is_built_in_one_place():
    out = run_node(r"""
      const m = await import(__PICKER__);
      const { setLanguage } = await import(__I18N__);
      setLanguage("en");
      const { executorPanel } = await import(__NSM__);
      // What the control draws for the chosen model of an app: its levels (value, name, small text, chosen), the one in use and the note.
      const read = (ctx) => { const panel = executorPanel({ available: true, wanted: "medium", ...ctx });
        return { rows: m.effortRows(panel.efforts).map((row) => [row.value, row.label, row.tag, row.checked]), used: panel.used, note: panel.note }; };
      const codex = (efforts, more = {}) => read({ executorId: "codex_cli", models: ["gpt-a"], efforts, selected: { executorId: "codex_cli", model: "gpt-a" }, ...more });
      const agy = (efforts) => read({ executorId: "antigravity_cli", models: efforts.map((level) => "gemini-x-" + level),
        variants: [{ base: "gemini-x", efforts }], selected: { executorId: "antigravity_cli", model: "gemini-x-" + efforts[0] } });
      console.log(JSON.stringify({ one: codex(["low"]), two: codex(["high", "low"]), normal: codex(["high", "low", "medium"], { wanted: "high" }),
        refused: codex(["low", "medium", "high"], { wanted: "high", effortRefused: { "gpt-a": ["high"] }, effortStates: { low: "unverified" } }),
        agy: agy(["high"]), agyTwo: agy(["high", "low"]), none: codex([]), empty: m.effortRows(undefined) }));
    """)
    single = "This model only has this level."
    assert out["one"] == {"rows": [["low", "Low", "", True]], "used": "low", "note": single}
    assert out["two"] == {"rows": [["low", "Low", "", True], ["high", "High", "", False]], "used": "low",
                          "note": "This model does not have Normal. It uses Low."}
    assert out["normal"] == {"rows": [["low", "Low", "", False], ["medium", "Normal", "recommended", False], ["high", "High", "", True]],
                             "used": "high", "note": ""}
    assert out["refused"] == {"rows": [["low", "Low", "", False], ["medium", "Normal", "", True]], "used": "medium",
                              "note": "This model goes up to Normal."}
    assert out["agy"] == {"rows": [["high", "High", "", True]], "used": "high", "note": single}
    assert out["agyTwo"]["rows"] == [["low", "Low", "", True], ["high", "High", "", False]] and out["agyTwo"]["used"] == "low"
    assert out["none"] == {"rows": [], "used": "", "note": "This model does not let you choose the level: it uses its own."}
    assert out["empty"] == []


@needs_node
def test_the_new_texts_exist_in_english_and_spanish():
    out = run_node(r"""
      const { setLanguage, t } = await import(__I18N__);
      const result = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        result[lang] = [t("new_session.effort_single"), t("new_session.effort_own"), t("new_session.effort_up_to", { level: "X" }),
          t("new_session.effort_missing", { level: "X", used: "Y" }), t("new_session.effort_help"), t("model_picker.connect_in_apps")];
      }
      console.log(JSON.stringify(result));
    """)
    assert out == {"en": ["This model only has this level.", "This model does not let you choose the level: it uses its own.",
                          "This model goes up to X.", "This model does not have X. It uses Y.",
                          "The model is who answers; the effort is how much it thinks first. More effort is slower and uses more of your limit.", "Connect in Apps & models"],
                   "es": ["Este modelo solo tiene este nivel.", "Este modelo no deja elegir el nivel: usa el suyo.",
                          "Este modelo llega hasta X.", "Este modelo no tiene X. Se usa Y.",
                          "El modelo es quién responde; el esfuerzo, cuánto piensa antes. Más esfuerzo es más lento y gasta más de tu límite.", "Conectar en Apps y modelos"]}


# --- geometry in Edge (criterion 7, MAF_EDGE=1) ----------------------------------------------------------------------

def _coordinator_markup() -> str:
    from tests.test_gui5_t36 import SERIALIZE
    body = DOM_PRELUDE + SERIALIZE + r"""
      FakeNode.prototype.contains = () => false;
      FakeNode.prototype.querySelector = () => null;
      document.addEventListener = () => {};
      document.removeEventListener = () => {};
      const { setCurrentMode } = await import(__MODE__);
      setCurrentMode("advanced");
      const { setLanguage } = await import(__I18N__);
      setLanguage("en");
      const { render, html } = await import(__PREACT__);
      const { NewSession } = await import(__NS__);
      const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
      globalThis.fetch = async (path) => {
        if (path === "/gui/api/offices") return reply({ offices: [] });
        if (path === "/gui/api/bundles") return reply([]);
        if (path.startsWith("/gui/api/workflows")) return reply([]);
        if (path === "/gui/api/connections") return reply({ connections: __CONNECTIONS__ });
        if (path.startsWith("/gui/api/composer/options")) return reply({ options: [] });
        if (path === "/gui/api/composer/executors") return reply({ executors: [] });
        if (path.startsWith("/gui/api/runs")) return reply([]);
        return reply({});
      };
      location._hash = "#new";
      const root = document.createElement("div");
      render(html`<${NewSession} token="fake" mock=${true} />`, root);
      const trigger = () => allElements(root).find((node) => hasClass(node, "ns-auto-trigger"));
      await waitUntil(() => Boolean(trigger()) && /Auto|Choose/.test(trigger().textContent), 5000, "the picker chip");
      await new Promise((resolve) => setTimeout(resolve, 100));
      trigger().emit("click", { target: trigger(), currentTarget: trigger() });
      await waitUntil(() => allElements(root).some((node) => node.id === "ns-auto-popover"), 5000, "the menu");
      const sw = allElements(root).find((node) => node.getAttribute?.("role") === "switch");
      sw.emit("click", { target: sw, currentTarget: sw });          // Auto off: the list and its search
      await new Promise((resolve) => setTimeout(resolve, 100));
      console.log(JSON.stringify({ html: root.childNodes.map(toHtml).join("") }));
      render(null, root);
    """.replace("__CONNECTIONS__", MIXED)
    return run_node(body)["html"]


@needs_node
@needs_edge
def test_the_coordinator_dialog_stays_inside_the_window_and_shows_its_search_in_edge(tmp_path):
    from tests.test_gui5_t36 import _run_edge
    markup = _coordinator_markup()
    pages = tmp_path / "pages.json"
    pages.write_text(json.dumps({"coordinator": markup}), encoding="utf-8")
    body = f"""
      const pages = JSON.parse(readFileSync({json.dumps(str(pages))}, "utf8"));
      for (const [width, height] of [[1280, 600], [390, 700]]) {{
        await resize(width, height);
        await load(`<main class="content">${{pages.coordinator}}</main>`, "#ns-auto-popover");
        cases.push({{ width, height, ...(await evaluate(`(() => {{
          const pop = document.getElementById("ns-auto-popover");
          const search = pop.querySelector('input[type="search"]');
          const p = pop.getBoundingClientRect();
          const s = search ? search.getBoundingClientRect() : null;
          return {{ top: p.top, bottom: p.bottom, left: p.left, right: p.right, role: pop.getAttribute("role"),
            searchShown: Boolean(s) && search.getClientRects().length > 0 && s.top >= p.top - 0.5 && s.bottom <= p.bottom + 0.5 && s.top >= 0,
            scroll: document.documentElement.scrollWidth - innerWidth }};
        }})()`)) }});
      }}
    """
    cases = _run_edge(body, tmp_path)
    for case in cases:
        assert case["role"] == "dialog", case
        assert case["top"] >= 0, case
        assert case["left"] >= -0.5 and case["right"] <= case["width"] + 0.5, case
        assert case["searchShown"] is True, case
        assert case["scroll"] <= 0, case
