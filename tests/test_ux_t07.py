# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T07: one box. In simple mode there is no mode select: the office chip decides the mode («No office» = a single session
with an app already chosen, an office without an area = that office's Coordinator). The app is the one launched last in this
browser (only its id is kept; the effort is one for every app), or the first active one; without an active app the screen with a model says where to
activate one. The «＋» menu uses plain names, and the board project shows only with an office."""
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
    "__I18N__": JS / "i18n.js", "__PREACT__": STATIC_DIR / "vendor" / "htm-preact-standalone.module.js",
}
KEY = "multiagent.gui.new-session-executor"


def run_node(body: str) -> dict:
    for name, path in URIS.items():
        body = body.replace(name, json.dumps(path.as_uri()))
    result = subprocess.run([NODE, "--input-type=module", "-e", body], capture_output=True, text=True,
                            encoding="utf-8", timeout=90, cwd=STATIC_DIR)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


SCENE = DOM_PRELUDE + r"""
  FakeNode.prototype.focus = function () { document.activeElement = this; };
  const saved = new Map(__SAVED__);
  storage.getItem = (key) => saved.get(key) || null;
  storage.setItem = (key, value) => saved.set(key, value);
  const shell = await import(__SHELL__);
  const { setCurrentMode } = await import(__MODE__);
  setCurrentMode(__MODE_NAME__);
  const { setLanguage, t } = await import(__I18N__);
  setLanguage("en");
  const { render, html } = await import(__PREACT__);
  const { NewSession } = await import(__NS__);
  const calls = [];
  const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
  const connections = __CONNECTIONS__;
  const executors = __EXECUTORS__;
  const offices = __OFFICES__;
  globalThis.fetch = async (path, options = {}) => {
    const method = options.method || "GET";
    const body = options.body ? JSON.parse(options.body) : null;
    calls.push({ method, path: String(path), body });
    if (path === "/gui/api/offices") return reply({ offices });
    if (path === "/gui/api/offices/bakery") return reply({ id: "bakery", name: "Bakery", areas: [{ id: "front", name: "Front" }] });
    if (path === "/gui/api/offices/bakery/scene") return reply({ office: { id: "bakery" }, areas: [{ data_class: "non_sensitive" }] });
    if (path === "/gui/api/offices/bakery/privacy") return reply({ areas: [{ id: "front", data_class: "non_sensitive", cloud_effective: true }] });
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
    if (path.startsWith("/gui/api/sessions")) return reply({ sessions: [] });
    if (path.startsWith("/gui/api/project-folders")) return reply({ folders: [] });
    throw new Error("Unexpected fake API request: " + method + " " + path);
  };
  location._hash = "#new";
  let root = document.createElement("div");
  const byId = (id) => allElements(root).find((node) => node.id === id);
  const byClass = (name, scope = root) => allElements(scope).find((node) => hasClass(node, name));
  const click = (node) => node.emit("click", { target: node, currentTarget: node });
  const buttonNamed = (text) => allElements(root).find((node) => node.localName === "button" && node.textContent.trim() === text);
  const trigger = () => byId("ns-executor-trigger");
  // UX-T33: the pill says «model · level»; its title also has the app.
  const chosen = () => trigger()?.getAttribute("title") || "";
  const pause = (ms = 60) => new Promise((resolve) => setTimeout(resolve, ms));
  const mount = () => { render(null, root); root = document.createElement("div"); render(html`<${NewSession} token="fake" mock=${true} />`, root); };
  const options = (node) => allElements(node).filter((item) => item.localName === "option").map((item) => item.textContent.trim());
  const plusEntries = async () => { click(byClass("ns-plus")); await waitUntil(() => Boolean(byClass("ns-plus-menu")), 5000, "the plus menu");
    const menu = byClass("ns-plus-menu");
    return allElements(menu).filter((node) => node.localName === "button" && !hasClass(node, "help-toggle")).map((node) => node.textContent.trim()); };
  mount();
"""

TWO_APPS = """[
  { id: "claude_cli", enabled: true, available: true },
  { id: "codex_cli", enabled: true, available: true }]"""
TWO_OPTIONS = """[
  { executor_id: "claude_cli", available: true, models: ["claude-m"], efforts: [] },
  { executor_id: "codex_cli", available: true, models: ["gpt-a"], efforts: ["low", "high"] }]"""
NO_APPS = """[{ id: "ollama", enabled: true, available: true }, { id: "claude_cli", enabled: false, available: false }]"""
NO_OFFICES = "[]"
BAKERY = """[{ id: "bakery", name: "Bakery" }]"""


def run_scene(steps: str, *, mode: str = "simple", saved: dict | None = None, connections: str = TWO_APPS,
              executors: str = TWO_OPTIONS, offices: str = NO_OFFICES) -> dict:
    body = (SCENE.replace("__SAVED__", json.dumps(list((saved or {}).items()))).replace("__MODE_NAME__", json.dumps(mode))
            .replace("__CONNECTIONS__", connections).replace("__EXECUTORS__", executors).replace("__OFFICES__", offices)
            + steps + "\n  render(null, root);\n")
    return run_node(body)


@needs_node
def test_simple_has_no_mode_select_and_advanced_keeps_it():
    simple = run_scene(r"""
      await waitUntil(() => Boolean(trigger()), 5000, "the app chip");
      console.log(JSON.stringify({ mode: Boolean(byId("ns-mode-select")), box: Boolean(byClass("ns-composer")) }));
    """)
    assert simple == {"mode": False, "box": True}
    advanced = run_scene(r"""
      await waitUntil(() => Boolean(byClass("ns-composer")), 5000, "the box");
      console.log(JSON.stringify({ mode: Boolean(byId("ns-mode-select")) }));
    """, mode="advanced")
    assert advanced == {"mode": True}


@needs_node
def test_nothing_saved_starts_on_the_first_active_app_without_opening_plus():
    out = run_scene(r"""
      await waitUntil(() => /^Claude · /.test(chosen()), 5000, "the app chip");
      await pause();
      console.log(JSON.stringify({ pill: trigger().textContent.trim(), title: chosen(), plusOpen: Boolean(byClass("ns-plus-menu")),
        saved: saved.get("multiagent.gui.new-session-executor") || "" }));
    """)
    assert out["pill"] == "claude-m" and out["title"] == "Claude · claude-m"
    assert out["plusOpen"] is False and out["saved"] == ""      # opening the screen saves nothing


@needs_node
def test_after_launching_with_the_second_app_a_reload_shows_it_and_only_its_id_is_kept():
    out = run_scene(r"""
      await waitUntil(() => /^Claude · /.test(chosen()), 5000, "first app");
      click(trigger());
      const rows = () => allElements(root).filter((node) => hasClass(node, "ns-app-row"));
      const choice = (kind, value) => allElements(root).find((node) => node.localName === "input"
        && node.getAttribute("data-kind") === kind && node.getAttribute("data-value") === value);
      await waitUntil(() => rows().length === 2, 5000, "the rows");
      click(rows().find((node) => node.getAttribute("data-executor") === "codex_cli"));
      await waitUntil(() => Boolean(choice("model", "gpt-a")), 5000, "codex models");
      const levelsBefore = Boolean(choice("effort", "high"));      // the levels are of the chosen app, not of the one being looked at
      click(choice("model", "gpt-a"));
      await waitUntil(() => /^Codex · /.test(chosen()) && Boolean(choice("effort", "high")), 5000, "codex chosen");
      const nearest = trigger().textContent.trim();
      click(choice("effort", "high"));
      await waitUntil(() => trigger().textContent.trim() === "gpt-a · High", 5000, "the level on the pill");
      const beforeLaunch = saved.get("multiagent.gui.new-session-executor") || "";
      const input = byId("ns-composer-input");
      input.value = "Fix the page title";
      input.emit("input", { target: input, currentTarget: input });
      await waitUntil(() => !byClass("ns-send").disabled, 5000, "the arrow is ready");
      byClass("ns-composer").emit("submit", { target: byClass("ns-composer") });
      await waitUntil(() => calls.some((call) => call.path === "/gui/api/executors/launch"), 5000, "launch");
      await waitUntil(() => saved.get("multiagent.gui.new-session-executor") === "codex_cli", 5000, "the saved app");
      location._hash = "#new";
      mount();
      await waitUntil(() => /^Codex · /.test(chosen()), 5000, "reload on codex");
      const body = calls.find((call) => call.path === "/gui/api/executors/launch").body;
      console.log(JSON.stringify({ levelsBefore, nearest, beforeLaunch, sent: [body.executor_id, body.model, body.effort],
        after: saved.get("multiagent.gui.new-session-executor"), effort: saved.get("multiagent.gui.effort"),
        modelSaved: [...saved.values()].some((value) => String(value).includes("gpt-a")),
        pill: trigger().textContent.trim(), title: chosen() }));
    """)
    assert out["beforeLaunch"] == ""                 # choosing is not using: only a launch remembers the app
    assert out["after"] == "codex_cli"
    assert out["levelsBefore"] is False and out["nearest"] == "gpt-a · Low"   # «Normal» is not one of its levels: the nearest one below
    assert out["sent"] == ["codex_cli", "gpt-a", "high"]
    assert out["modelSaved"] is False and out["effort"] == "high"   # the model is the app's, never a saved one; the level is the person's
    assert out["pill"] == "gpt-a · High" and out["title"] == "Codex · gpt-a · High"


@needs_node
def test_a_saved_app_that_is_no_longer_active_gives_way_to_the_first_active_one_and_is_forgotten():
    out = run_scene(r"""
      await waitUntil(() => /^Claude · /.test(chosen()), 5000, "first app");
      await waitUntil(() => saved.get("multiagent.gui.new-session-executor") === "", 5000, "forgotten");
      console.log(JSON.stringify({ pill: trigger().textContent.trim(), title: chosen(), saved: saved.get("multiagent.gui.new-session-executor") }));
    """, saved={KEY: "antigravity_cli"})
    assert out == {"pill": "claude-m", "title": "Claude · claude-m", "saved": ""}
    inactive = run_scene(r"""
      await waitUntil(() => /^Claude · /.test(chosen()), 5000, "first app");
      console.log(JSON.stringify({ pill: trigger().textContent.trim(), title: chosen() }));
    """, saved={KEY: "codex_cli"}, connections="""[{ id: "claude_cli", enabled: true, available: true },
      { id: "codex_cli", enabled: false, available: false }]""")
    assert inactive == {"pill": "claude-m", "title": "Claude · claude-m"}       # an app that is switched off is never chosen


@needs_node
def test_saved_app_still_active_is_the_one_shown():
    out = run_scene(r"""
      await waitUntil(() => /^Codex · /.test(chosen()), 5000, "saved app");
      console.log(JSON.stringify({ pill: trigger().textContent.trim(), title: chosen(), saved: saved.get("multiagent.gui.new-session-executor") }));
    """, saved={KEY: "codex_cli"})
    assert out == {"pill": "gpt-a · Low", "title": "Codex · gpt-a · Low", "saved": "codex_cli"}


@needs_node
def test_without_active_apps_the_box_has_the_model_selector_and_a_line_to_apps_and_models():
    out = run_scene(r"""
      await waitUntil(() => Boolean(byId("ns-single-model-trigger")), 5000, "the model screen");
      await waitUntil(() => Boolean(byClass("ns-no-app")), 5000, "the line");
      const line = byClass("ns-no-app");
      const link = allElements(line).find((node) => node.localName === "a");
      await pause();
      console.log(JSON.stringify({ text: line.textContent.trim(), href: link?.getAttribute("href"),
        model: Boolean(byId("ns-single-model-trigger")), executorPill: Boolean(trigger()), mode: Boolean(byId("ns-mode-select")),
        plusHidden: byClass("ns-plus-wrap").hidden }));
    """, connections=NO_APPS, executors="[]")
    assert out["text"] == "Activate an app in Apps and models" and out["href"] == "#apps"
    assert out["model"] is True and out["executorPill"] is False and out["mode"] is False
    assert out["plusHidden"] is True      # nothing to switch to and no form in simple mode: the line says where to activate one


@needs_node
def test_an_office_without_an_area_is_its_coordinator_and_no_office_brings_the_app_back():
    out = run_scene(r"""
      await waitUntil(() => Boolean(trigger()) && Boolean(byId("ns-office-select")), 5000, "chip and office select");
      const seen = { start: options(byId("ns-office-select")), pill: trigger().textContent.trim(), title: chosen() };
      const select = byId("ns-office-select");
      select.value = "bakery";
      select.emit("change", { target: select, currentTarget: select });
      await waitUntil(() => !trigger() && Boolean(byClass("ns-where")) && /Bakery/.test(byClass("ns-where").textContent), 5000, "the coordinator");
      await pause(120);
      seen.where = byClass("ns-where").textContent.trim();
      await plusEntries();                       // OFA-T17: inside an office its select is in «＋»
      seen.office = options(byId("ns-office-select"));
      seen.mode = Boolean(byId("ns-mode-select"));
      seen.hash = location._hash;
      const back = byId("ns-office-select");
      back.value = "";
      back.emit("change", { target: back, currentTarget: back });
      await waitUntil(() => Boolean(trigger()), 5000, "the app chip again");
      seen.pillAgain = trigger().textContent.trim();
      seen.titleAgain = chosen();
      console.log(JSON.stringify(seen));
    """, offices=BAKERY)
    assert out["start"][0] == "No office" and out["pill"] == "claude-m" and out["title"] == "Claude · claude-m"
    assert "Bakery · The whole office" in out["office"] and out["office"][0] == "No office"
    assert "Bakery" in out["where"] and out["mode"] is False
    assert out["hash"] == "#new/office/bakery" or out["hash"].startswith("#new/office/bakery")
    assert out["pillAgain"] == "claude-m" and out["titleAgain"] == "Claude · claude-m"


@needs_node
def test_spanish_chip_texts():
    out = run_scene(r"""
      await waitUntil(() => Boolean(trigger()) && Boolean(byId("ns-office-select")), 5000, "chips");
      setLanguage("es");
      console.log(JSON.stringify({ none: t("new_session.no_office_chip"), coordinator: t("new_session.office_coordinator", { office: "Panadería" }),
        model: t("new_session.use_model_instead"), app: t("new_session.use_app_instead"), form: t("new_session.fill_form"),
        board: t("new_session.board_project"), activate: t("new_session.activate_an_app") }));
    """, offices=BAKERY)
    assert out == {"none": "Sin oficina", "coordinator": "Panadería · Toda la oficina", "model": "Usar un modelo en vez de una app",
                   "app": "Usar una app", "form": "Rellenar con un formulario", "board": "Proyecto del tablero",
                   "activate": "Activa una app en Apps y modelos"}


@needs_node
def test_plus_menu_uses_plain_names_and_goes_from_app_to_model_and_back():
    out = run_scene(r"""
      await waitUntil(() => Boolean(trigger()), 5000, "the app chip");
      const seen = { app: await plusEntries() };
      click(buttonNamed("Use a model instead of an app"));
      await waitUntil(() => Boolean(byId("ns-single-model-trigger")), 5000, "the model screen");
      seen.model = await plusEntries();
      click(buttonNamed("Use an app"));
      await waitUntil(() => Boolean(trigger()), 5000, "the app chip again");
      await waitUntil(() => /^Claude · /.test(chosen()), 5000, "the first app chosen again");
      seen.pill = trigger().textContent.trim();
      seen.title = chosen();
      console.log(JSON.stringify(seen));
    """)
    assert out["app"] == ["Use a model instead of an app"]
    assert out["model"] == ["Use an app"]
    assert out["pill"] == "claude-m" and out["title"] == "Claude · claude-m"


@needs_node
def test_advanced_plus_menu_keeps_the_technical_names():
    out = run_scene(r"""
      await waitUntil(() => Boolean(byClass("ns-plus")), 5000, "the box");
      await pause();
      console.log(JSON.stringify({ entries: await plusEntries() }));
    """, mode="advanced")
    assert "Use an app" in out["entries"] and "View as form" in out["entries"]


@needs_node
def test_board_project_shows_only_with_an_office_chosen():
    # The board projects come from the recent runs (project_name); the Coordinator is the only one that uses them.
    runs = "if (path.startsWith(\"/gui/api/runs\")) return reply([{ id: \"r1\", project_name: \"Alpha\", status: \"completed\" }]);"
    body = SCENE.replace("if (path.startsWith(\"/gui/api/runs\")) return reply([]);", runs)
    out = run_node(body.replace("__SAVED__", "[]").replace("__MODE_NAME__", '"simple"').replace("__CONNECTIONS__", TWO_APPS)
                   .replace("__EXECUTORS__", TWO_OPTIONS).replace("__OFFICES__", BAKERY) + r"""
      await waitUntil(() => Boolean(trigger()) && Boolean(byId("ns-office-select")), 5000, "chips");
      await pause(120);
      click(byClass("ns-plus"));
      const noOffice = Boolean(byId("ns-project-select"));
      const select = byId("ns-office-select");
      select.value = "bakery";
      select.emit("change", { target: select, currentTarget: select });
      await waitUntil(() => !trigger() && Boolean(byClass("ns-where")), 5000, "the coordinator");
      await pause(150);
      click(byClass("ns-plus"));
      await waitUntil(() => Boolean(byId("ns-project-select")), 5000, "the board project select");
      const projectSelect = byId("ns-project-select");
      const labelNode = allElements(root).find((node) => node.localName === "label" && node.getAttribute("for") === "ns-project-select");
      const seen = { noOffice, label: projectSelect.getAttribute("aria-label"), first: options(projectSelect)[0],
        described: Boolean(projectSelect.getAttribute("aria-describedby")), hiddenLabel: hasClass(labelNode, "sr-only"),
        help: Boolean(byId("help-chat-project-select-hint")) };
      // Kept from GUI3: choosing a project keeps the choice.
      projectSelect.value = "Alpha";
      projectSelect.emit("change", { target: projectSelect, currentTarget: projectSelect });
      await pause(80);
      console.log(JSON.stringify({ ...seen, value: byId("ns-project-select").value }));
      render(null, root);
    """)
    assert out["noOffice"] is False
    assert out["label"] == "Board project" and out["first"] == "Board project"
    assert out["described"] is True and out["hiddenLabel"] is True and out["help"] is True
    assert out["value"] == "Alpha"


@needs_node
def test_a_launch_still_asks_the_same_confirmation_for_an_editable_folder():
    # GUI5-T38 is unchanged: an app with a quota nearly used up still asks before the launch.
    out = run_scene(r"""
      await waitUntil(() => /^Claude · /.test(chosen()), 5000, "the app chip");
      const input = byId("ns-composer-input");
      input.value = "Fix the page title";
      input.emit("input", { target: input, currentTarget: input });
      await waitUntil(() => !byClass("ns-send").disabled, 5000, "the arrow is ready");
      byClass("ns-composer").emit("submit", { target: byClass("ns-composer") });
      await waitUntil(() => Boolean(byClass("ns-confirm")), 5000, "the confirmation card");
      await pause();
      console.log(JSON.stringify({ launched: calls.some((call) => call.path === "/gui/api/executors/launch"),
        reasons: allElements(byClass("ns-confirm")).filter((node) => node.localName === "li").length }));
    """, connections="""[{ id: "claude_cli", enabled: true, available: true,
      quota: { windows: [{ window: "weekly", used_percent: 97 }] } }]""",
        executors="""[{ executor_id: "claude_cli", available: true, models: ["claude-m"], efforts: [] }]""")
    assert out["launched"] is False and out["reasons"] >= 1


@needs_node
def test_simple_app_box_keeps_its_bar_help_and_context_row():
    # Kept from GUI5-T16/T30 now that simple mode opens on the app: one «＋», the app pill and one «↑», each with its help, and a
    # context row that holds only the office chip (no mode select).
    out = run_scene(r"""
      await waitUntil(() => Boolean(trigger()) && Boolean(byId("ns-office-select")), 5000, "app box and office chip");
      await pause();
      const visible = (node) => { for (let item = node; item; item = item.parentNode) if (item.hidden) return false; return true; };
      const boxShell = byClass("ns-composer-shell");
      const part = (name) => allElements(boxShell).find((node) => hasClass(node, name));
      const bar = allElements(part("ns-box-controls")).filter((node) => ["button", "select"].includes(node.localName)
        && !hasClass(node, "help-toggle") && visible(node)).map((node) => node.id || node.getAttribute("class"));
      console.log(JSON.stringify({
        context: allElements(part("ns-composer-context")).map((node) => node.id).filter((id) => id.startsWith("ns-")),
        bar, help: allElements(part("ns-composer-help")).filter((node) => hasClass(node, "hint-text")).map((node) => node.id),
        described: [byClass("ns-plus"), trigger(), byClass("ns-send"), byId("ns-office-select")]
          .every((node) => Boolean(node.getAttribute("aria-describedby"))) }));
    """, offices=BAKERY)
    assert out["context"] == ["ns-office-select"]
    assert out["bar"] == ["ns-plus", "ns-executor-trigger", "btn ns-send"]
    assert out["help"] == ["help-chat-composer-hint", "help-chat-box-menu-hint", "help-chat-executor-launch-picker-hint",
                           "help-chat-executor-launch-hint"]
    assert out["described"] is True


@needs_node
def test_simple_coordinator_of_an_office_keeps_the_welcome_starters_in_the_plus_menu():
    # OFA-T17: nothing is under the box of an office, so «＋» has what the suggestions did, but the guided flow: the areas are
    # the buttons of the page. The box without an office is the app, which has no starters.
    out = run_scene(r"""
      await waitUntil(() => Boolean(trigger()) && Boolean(byId("ns-office-select")), 5000, "chips");
      const noOffice = await plusEntries();
      click(byClass("ns-plus"));
      const select = byId("ns-office-select");
      select.value = "bakery";
      select.emit("change", { target: select, currentTarget: select });
      await waitUntil(() => !trigger() && Boolean(byClass("ns-where")), 5000, "the coordinator");
      await pause(150);
      const plusHidden = Boolean(byClass("ns-plus-slot")?.hidden);
      const entries = await plusEntries();
      const starters = allElements(byClass("ns-plus-menu")).filter((node) => node.localName === "button" && !hasClass(node, "help-toggle"));
      console.log(JSON.stringify({ noOffice, plusHidden, entries, under: allElements(root).filter((node) => hasClass(node, "ns-suggestion")).length,
        described: starters.every((node) => Boolean(node.getAttribute("aria-describedby"))),
        mockNotes: allElements(root).filter((node) => hasClass(node, "ns-mock-note")).length }));
    """, offices=BAKERY)
    assert out["noOffice"] == ["Use a model instead of an app"]
    assert out["entries"] == ["Add texts", "Resume previous work", "Help"]                # OFA-T26: «Add texts» is of the office
    assert out["described"] is True and out["mockNotes"] == 0
    assert out["plusHidden"] is False and out["under"] == 0


@needs_node
def test_resuming_a_coordinator_folder_in_simple_mode_does_not_change_the_saved_mode():
    # The saved mode («orchestrator» or «single») is the one advanced mode opens on. In simple mode the box of a folder last
    # used with the Coordinator opens on the app, but the saved mode must stay «orchestrator».
    from tests.test_gui9_new_session_visual import FOLDER_OFFICE_ROUTES
    from tests.test_gui_project_folders import run_folder_scene

    out = run_folder_scene(FOLDER_OFFICE_ROUTES.replace("__SHELL__", json.dumps((JS / "shell-state.js").as_uri())) + r"""
      api.connections = [{ id: "codex_cli", enabled: true, available: true }];
      api.executors = [{ executor_id: "codex_cli", available: true, models: ["gpt-test"], efforts: [] }];
      const kept = new Map();
      storage.getItem = (key) => kept.get(key) || null;
      storage.setItem = (key, value) => kept.set(key, value);
      const shell = await import(__SHELLURL__);
      shell.writeNewSessionMode("orchestrator");
      const root = await mount("en");
      await waitUntil(() => cards(root).length === 4, 5000, "four recent folders");
      click(card(root, "archive"));
      await waitUntil(() => label(root) === "Folder: archive", 5000, "archive chosen");
      await pause(120);
      console.log(JSON.stringify({ mode: shell.readNewSessionMode(), posts: calls.filter((call) => call.method === "POST").length }));
    """.replace("__SHELLURL__", json.dumps((JS / "shell-state.js").as_uri())))
    assert out == {"mode": "orchestrator", "posts": 0}


# --- geometry (Edge) -------------------------------------------------------------------------------------------------

@needs_node
@needs_edge
def test_chips_and_the_box_bar_fit_in_one_row_each_at_390_in_edge(tmp_path):
    from tests.test_gui5_t16 import run_edge
    body = r"""
        for (const [width, height] of [[375,812],[390,844]]) {
          await resize(width, height);
          for (const lang of ["en", "es"]) {
            const office = lang === "es" ? "Panadería del barrio · Toda la oficina" : "Neighborhood bakery · The whole office";
            const model = lang === "es" ? "gemini-4-argon-thinking-preview-12 · Máximo" : "gemini-4-argon-thinking-preview-12 · Max";
            const chip = `<div class="ns-box-select ns-office-select"><label class="sr-only" for="ns-office-select">Office</label><select id="ns-office-select"><option>${office}</option></select>${help}</div>`;
            const plus = `<div class="ns-control-slot ns-plus-slot"><div class="ns-plus-wrap"><button type="button" class="ns-plus">＋</button></div></div>`;
            const picker = `<div class="ns-control-slot ns-model-slot"><div class="ns-picker-slot ns-single-picker"><div class="ns-model-select"><button type="button" class="ns-auto-trigger">${model}</button></div></div></div>`;
            const send = `<div class="ns-control-slot ns-send-slot"><button type="submit" class="btn ns-send"><span aria-hidden="true">↑</span></button></div>`;
            const form = `<form class="ns-composer"><textarea id="ns-composer-input"></textarea><div class="ns-box-controls">${plus}${picker}${send}</div></form>`;
            await load(`<main class="content"><div class="ns"><div class="ns-composer-shell"><div class="ns-composer-context">${chip}</div>${form}</div></div></main>`, ".ns-box-controls");
            const result = await evaluate(`(() => {
              const bar = document.querySelector('.ns-box-controls');
              const center = el => { const r = el.getBoundingClientRect(); return (r.top+r.bottom)/2; };
              const items = [...bar.querySelectorAll('.ns-plus, .ns-auto-trigger, .ns-send')];
              const context = document.querySelector('.ns-composer-context');
              const select = document.querySelector('#ns-office-select');
              return {row:Math.max(...items.map(center))-Math.min(...items.map(center)),
                scroll:document.documentElement.scrollWidth-innerWidth,
                contextScroll:context.scrollWidth-context.clientWidth,
                chipRow:Math.max(...[...context.querySelectorAll('select, .help-toggle')].map(center))-Math.min(...[...context.querySelectorAll('select, .help-toggle')].map(center)),
                chipInside:select.getBoundingClientRect().right <= innerWidth + .5,
                targetMin:Math.min(...[...items, select].map(el => Math.min(el.getBoundingClientRect().width, el.getBoundingClientRect().height)))};
            })()`);
            cases.push({width,lang,...result});
          }
        }
    """
    cases = run_edge(body, tmp_path)
    assert len(cases) == 4
    failures = [case for case in cases if case["row"] > 4 or case["scroll"] > 0 or case["contextScroll"] > 0
                or case["chipRow"] > 4 or not case["chipInside"] or case["targetMin"] < 44]
    assert not failures, json.dumps(failures)
