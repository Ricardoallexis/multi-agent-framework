# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI3-T06: one entry box, remembered mode and confirmation-only launches (Node, no TestClient)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.gui_text import ui_text
from tests.test_gui9_launch import DOM_PRELUDE
from multiagent.gui import STATIC_DIR


JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def run_node(script: str) -> dict:
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", timeout=60, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@needs_node
def test_mode_is_remembered_and_blocked_storage_falls_back_to_orchestrator():
    uri = json.dumps((JS / "shell-state.js").as_uri())
    out = run_node(f"""
      import * as state from {uri};
      const values = new Map();
      globalThis.window = {{localStorage: {{getItem: (key) => values.get(key) || null,
        setItem: (key, value) => values.set(key, value)}}}};
      const first = state.readNewSessionMode();
      state.writeNewSessionMode('single');
      const saved = state.readNewSessionMode();
      const key = [...values.keys()][0];
      window.localStorage = {{getItem: () => {{throw Error('blocked');}}, setItem: () => {{throw Error('blocked');}}}};
      state.writeNewSessionMode('single');
      console.log(JSON.stringify({{first, saved, blocked: state.readNewSessionMode(), key}}));
    """)
    assert out == {"first": "orchestrator", "saved": "single", "blocked": "orchestrator",
                   "key": "multiagent.gui.new-session-mode"}


@needs_node
def test_model_selector_counts_disconnected_without_selecting_them():
    uri = json.dumps((JS / "model-picker-model.js").as_uri())
    out = run_node(f"""
      Object.defineProperty(globalThis, 'navigator', {{value: {{language: 'es-MX'}}, configurable: true}});
      const {{buildModelPicker}} = await import({uri});
      const empty = buildModelPicker({{connections: []}});
      const listed = buildModelPicker({{connections: [
        {{id:'ollama', enabled:true, available:true}},
        {{id:'gemini', enabled:true, available:false, reason:'limit_reached'}},
        {{id:'codex_cli', enabled:false, available:false, missing_step:'enable'}}
      ]}}, 'gemini');
      console.log(JSON.stringify({{empty: empty.models.length, models: listed.models.map(x=>x.id),
        disconnected: listed.disconnected.length, selected: listed.selectedId,
        limit: listed.disconnected[0].reason}}));
    """)
    assert out["empty"] == 0
    assert out["models"] == ["ollama"] and out["disconnected"] == 2 and out["selected"] is None
    assert "Límite alcanzado" in out["limit"]


@needs_node
def test_project_selector_prefills_but_still_asks_and_run_requires_confirmation():
    uri = json.dumps((JS / "new-session-model.js").as_uri())
    out = run_node(f"""
      Object.defineProperty(globalThis, 'navigator', {{value: {{language: 'es-MX'}}, configurable: true}});
      const m = await import({uri});
      const picked = m.reduce(m.createConversation(), {{type:'pick', workflow:{{id:'sample',bundle:'general'}},
        spec:{{inputs:[]}}, project:'Proyecto reciente'}});
      const answered = m.reduce(picked, {{type:'send',text:'Proyecto reciente'}});
      const cleared = m.reduce(answered, {{type:'project', project:''}});
      console.log(JSON.stringify({{phase:picked.phase, question:m.currentQuestion(picked)?.key,
        prefill:picked.answers[m.PROJECT_KEY], after:answered.phase,
        project:m.runBody(answered).project_name, cleared:cleared.phase}}));
    """)
    assert out == {"phase": "ask", "question": "@project", "prefill": "Proyecto reciente",
                   "after": "confirm", "project": "Proyecto reciente", "cleared": "ask"}


@needs_node
def test_one_box_menu_and_limit_banners_stay_visible_in_each_mode():
    view = ui_text((JS / "new-session.js"))
    picker = ui_text((JS / "model-picker.js"))
    css = (STATIC_DIR / "new-session.css").read_text(encoding="utf-8")
    assert view.count('<textarea id="ns-composer-input"') == 1
    assert 'id="single-task"' not in view and 'id="single-executor-task"' not in view
    assert "¿Cómo quieres empezar?" not in view
    assert 'aria-label="Más opciones"' in view and "Usar una app" in view and "Ver como formulario" in view
    assert "adjunto" not in view.lower() and "attachment" not in view.lower()
    assert 'value="connect"' in picker and "Conectar otro… (" in picker
    assert 'Modo MOCK: respuestas sintéticas, sin modelos.' in view
    assert view.count("<${LimitBanner} notice=${activeLimit}") == 2
    assert view.count("<${LimitBanner} notice=${activeLimitNotice}") == 1      # VOF-T03: the office filters the notice
    assert "ns-box-controls" in css and "ns-plus-menu" in css
    assert 'onClick=${launch}>${busy ? "Lanzando…" : "Aprobar y lanzar"}' in view


def test_welcome_starters_remain_in_the_plus_menu_without_extra_entries_elsewhere():
    view = (JS / "new-session.js").read_text(encoding="utf-8")
    box = view[view.index("function SessionBox"):view.index("// SES-T03:")]
    assert 'hidden=${!menuAvailable}' in box
    # UX-T09: in simple mode the starters are the three suggestions under the box, so «＋» lists them in advanced mode only.
    assert 'const plusStarters = showStarters && !simpleBox' in box
    assert 'const menuAvailable = Boolean(menuTop) || allowExecutor || formAvailable || plusStarters || projectAvailable' in box
    assert 'plusStarters && STARTERS.map((starter)' in box
    assert 'onClick=${() => { setMenuOpen(false); onStarter(starter); }}' in box
    assert '...${helpFor("chat.starters")}' in box
    assert 'showStarters=${conv.phase === "welcome" && !officeSingle}' in view
    assert 'onStarter=${chooseStarter}' in view
    assert '<${Starters} disabled=${busy} onPick=${chooseStarter} />' not in view
    assert 'mock && currentMode() === "advanced"' in view
    assert 'class=${currentMode() === "simple" ? "sr-only" : "muted small"}' in view
    help_en = (JS / "help-text-shell.js").read_text(encoding="utf-8")
    help_es = (STATIC_DIR / "i18n" / "es" / "shell.js").read_text(encoding="utf-8")
    # The help is also read outside Mock mode, so it says when the Mock sentence applies.
    assert "In MOCK mode, results are synthetic and no models run." in help_en
    assert "En modo MOCK, las respuestas son sintéticas y no se usan modelos." in help_es
    assert "MOCK mode: synthetic results, no models." not in help_en
    assert "Modo MOCK: respuestas sintéticas, sin modelos." not in help_es


def test_escape_closes_the_plus_menu_from_its_button_too():
    # Esc closes the «＋» menu with the focus on the button as well as inside the menu, and gives the focus back to «＋».
    view = ui_text((JS / "new-session.js"))
    wrap = view[view.index('<div class="ns-plus-wrap"'):view.index('class="ns-plus"')]
    assert 'event.key === "Escape" && menuOpen' in wrap and "menuButton.current?.focus()" in wrap
    menu = view[view.index('class="ns-plus-menu"'):view.index('</div>`}', view.index('class="ns-plus-menu"'))]
    assert "onKeyDown" not in menu


def test_box_selects_line_up_by_their_top():
    # GUI5-T03: compact chip controls sit on one centered bar at >= 44 px without stacked labels pushing Send down.
    css = (STATIC_DIR / "new-session.css").read_text(encoding="utf-8")
    row = re.search(r"\.ns-box-controls \{([^}]*)\}", css).group(1)
    assert "align-items: center" in row and "align-items: end" not in row
    assert "margin-top: 0" in re.search(r"\.ns-plus-wrap \{([^}]*)\}", css).group(1)
    send = re.search(r"\.ns-box-controls \.ns-send \{([^}]*)\}", css).group(1)
    assert "min-height: var(--target)" in send and "calc(1.25rem + 3px)" not in send


def test_project_select_fills_its_row_in_the_plus_menu():
    # The bar's chip rule (auto width, at most 12rem) also reaches the select inside «＋»; there it takes the menu row.
    css = (STATIC_DIR / "new-session.css").read_text(encoding="utf-8")
    assert "min-width: min(16rem, 75vw)" in re.search(r"\.ns-plus-menu \.ns-project-select \{([^}]*)\}", css).group(1)
    assert "max-width: min(100%, 12rem)" in css
    menu_select = re.search(r"\.ns-box-controls \.ns-plus-menu \.ns-project-select select \{([^}]*)\}", css)
    assert menu_select and "width: 100%" in menu_select.group(1) and "max-width: 100%" in menu_select.group(1)


@needs_node
def test_each_welcome_starter_is_reached_from_the_plus_menu_in_simple_and_advanced():
    # GUI5-T02: the three starting choices left the canvas for «＋». In both modes each one is in the menu (with its
    # help), nowhere else, and choosing it leaves the conversation the model gives for that command. Simple mode hides
    # the long Mock note and keeps the workflow status for screen readers only.
    preact = json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())
    script = DOM_PRELUDE + r"""
      const { setCurrentMode } = await import(__GUI_MODE__);
      const { render, html } = await import(__PREACT__);
      const { NewSession } = await import(__NEW_SESSION__);
      const m = await import(__MODEL__);
      const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
      const catalog = [{ id: "plain", description: "A sample workflow" }];
      globalThis.fetch = async (path) => {
        if (path === "/gui/api/offices") return reply({ offices: [] });
        if (path === "/gui/api/bundles") return reply([{ name: "general" }]);
        if (path.startsWith("/gui/api/workflows")) return reply(catalog);
        if (path === "/gui/api/connections") return reply({ connections: [] });
        if (path.startsWith("/gui/api/runs")) return reply([]);
        throw new Error("Unexpected fake API request: " + path);
      };
      const isButton = (node, label) => node.localName === "button" && node.textContent.trim() === label;
      const results = [];
      for (const mode of ["advanced"]) {
        for (const starter of m.STARTERS) {
          setCurrentMode(mode);
          location._hash = "#new";
          const root = document.createElement("div");
          render(html`<${NewSession} token="fake" mock=${true} />`, root);
          await waitUntil(() => /\d+ workflows? disponibles?\./.test(root.textContent), 5000, "workflow catalog in " + mode);
          const plus = allElements(root).find((node) => hasClass(node, "ns-plus"));
          const wrapHidden = plus.parentNode.hidden;
          plus.emit("click", { target: plus });
          await waitUntil(() => allElements(root).some((node) => hasClass(node, "ns-plus-menu")), 5000, "plus menu");
          const menu = allElements(root).find((node) => hasClass(node, "ns-plus-menu"));
          const inMenu = new Set(allElements(menu));
          const labels = m.STARTERS.map((item) => item.label);
          const menuStarters = allElements(menu).filter((node) => labels.some((label) => isButton(node, label)));
          const elsewhere = allElements(root).filter((node) => !inMenu.has(node) && labels.some((label) => isButton(node, label)));
          const status = allElements(root).find((node) => node.localName === "p" && node.getAttribute("aria-live") === "polite");
          const before = {
            wrapHidden,
            menu: menuStarters.map((node) => node.textContent.trim()),
            described: menuStarters.every((node) => Boolean(node.getAttribute("aria-describedby"))),
            elsewhere: elsewhere.length,
            mockNotes: allElements(root).filter((node) => hasClass(node, "ns-mock-note")).length,
            statusClass: status ? status.getAttribute("class") : null,
          };
          const pick = menuStarters.find((node) => isButton(node, starter.label));
          pick.emit("click", { target: pick });
          const expected = m.reduce(m.createConversation(), { type: "command", name: starter.id, rest: "", echo: starter.label, catalog });
          const texts = expected.messages.map((message) => message.text);
          await waitUntil(() => {
            const log = allElements(root).find((node) => node.getAttribute?.("role") === "log");
            return log && texts.every((text) => log.textContent.includes(text));
          }, 5000, starter.id + " conversation in " + mode);
          results.push({ mode, id: starter.id, ...before,
            menuClosed: !allElements(root).some((node) => hasClass(node, "ns-plus-menu")),
            phase: expected.phase,
            cards: allElements(root).some((node) => node.localName === "button" && node.textContent.includes("Plain")) });
          render(null, root);
        }
      }
      console.log(JSON.stringify(results));
    """.replace("__PREACT__", preact).replace("__NEW_SESSION__", json.dumps((JS / "new-session.js").as_uri())) \
        .replace("__GUI_MODE__", json.dumps((JS / "gui-mode.js").as_uri())) \
        .replace("__MODEL__", json.dumps((JS / "new-session-model.js").as_uri()))
    results = run_node(script)
    assert len(results) == 3
    for item in results:
        assert item["wrapHidden"] is False and item["menuClosed"] is True
        assert item["menu"] == ["Usar un flujo guiado", "Seguir un trabajo", "Ayuda"]
        assert item["described"] is True and item["elsewhere"] == 0
        assert item["mockNotes"] == (1 if item["mode"] == "advanced" else 0)
        assert item["statusClass"] == ("sr-only" if item["mode"] == "simple" else "muted small")
    assert [(item["mode"], item["id"], item["phase"]) for item in results] == [
        (mode, starter, phase) for mode in ("advanced",)
        for starter, phase in (("workflow", "choose"), ("continuar", "continue"), ("ayuda", "welcome"))]
    assert [item["cards"] for item in results if item["id"] == "workflow"] == [True]


@needs_node
def test_project_selector_in_plus_menu_keeps_selection_and_help_in_both_modes():
    preact = json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())
    script = DOM_PRELUDE + r"""
      const { setCurrentMode } = await import(__GUI_MODE__);
      const { render, html } = await import(__PREACT__);
      const { NewSession } = await import(__NEW_SESSION__);
      const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
      globalThis.fetch = async (path) => {
        if (path === "/gui/api/offices") return reply({ offices: [{ id: "bakery", name: "Bakery" }] });
        if (path === "/gui/api/bundles") return reply([{ name: "general" }]);
        if (path.startsWith("/gui/api/workflows")) return reply([]);
        if (path === "/gui/api/connections") return reply({ connections: [] });
        if (path.startsWith("/gui/api/composer/options")) return reply({ options: [] });
        if (path.startsWith("/gui/api/runs")) return reply([{ id: "r1", project_name: "Alpha", status: "completed" }]);
        throw new Error("Unexpected fake API request: " + path);
      };
      const results = [];
      for (const mode of ["advanced"]) {   // UX-T07: only advanced has the Coordinator's «＋» with the board project at «#new»
        setCurrentMode(mode);
        location._hash = "#new";
        const root = document.createElement("div");
        render(html`<${NewSession} token="fake" mock=${true} />`, root);
        await waitUntil(() => Boolean(allElements(root).find((node) => hasClass(node, "ns-plus"))), 5000, "plus button");
        await waitUntil(() => root.textContent.includes("Alpha"), 5000, "recent project");
        const controls = allElements(root).find((node) => hasClass(node, "ns-box-controls"));
        const plus = allElements(controls).find((node) => hasClass(node, "ns-plus"));
        const context = allElements(root).find((node) => hasClass(node, "ns-composer-context"));
        const officeSelect = allElements(context).find((node) => node.id === "ns-office-select");
        const officeLabel = allElements(context).find((node) => node.localName === "label" && node.getAttribute("for") === "ns-office-select");
        const modeSelect = allElements(context).find((node) => node.id === "ns-mode-select");
        const closed = !allElements(controls).some((node) => node.id === "ns-project-select");
        const visibleControls = allElements(controls).filter((node) => !node.hidden
          && ["button", "select", "a"].includes(node.localName)
          && !hasClass(node, "help-toggle") && !hasClass(node.parentNode, "ns-plus-menu")).length;
        plus.emit("click", { target: plus });
        await waitUntil(() => Boolean(allElements(controls).find((node) => hasClass(node, "ns-plus-menu"))), 5000, "plus menu");
        const menu = allElements(controls).find((node) => hasClass(node, "ns-plus-menu"));
        const projectSelect = allElements(menu).find((node) => node.id === "ns-project-select");
        const projectLabel = allElements(menu).find((node) => node.localName === "label" && node.getAttribute("for") === "ns-project-select");
        const help = allElements(menu).find((node) => node.id === "help-chat-project-select-hint");
        projectSelect.value = "Alpha";
        projectSelect.emit("change", { target: projectSelect, currentTarget: projectSelect });
        await waitUntil(() => allElements(root).find((node) => hasClass(node, "ns-where"))?.textContent.includes("Alpha"), 5000, "where Alpha");
        // Keyboard: «＋» is a native button (Enter and Space click it). The project help opens from its «?»; Esc there closes only
        // the help, and Esc on the select closes the menu and gives the focus back to «＋».
        const keyboardButton = plus.localName === "button" && plus.type === "button";
        let focused = 0;
        plus.focus = () => { focused += 1; };
        const toggle = allElements(projectSelect.parentNode).find((node) => hasClass(node, "help-toggle"));
        toggle.parentNode.parentNode.querySelector = (selector) => (selector === ".help-toggle" ? toggle : null);   // no querySelector in the fake DOM
        toggle.emit("click", { target: toggle });
        const more = () => allElements(root).find((node) => node.id === "help-chat-project-select-more");
        await waitUntil(() => more()?.hidden === false, 5000, "project help open");
        const helpShown = allElements(root).find((node) => node.id === "help-chat-project-select-hint")?.hidden === false;
        const helpEscape = toggle.emit("keydown", { key: "Escape", bubbles: true });
        await waitUntil(() => more()?.hidden === true, 5000, "project help closed");
        const menuAfterHelpEscape = allElements(controls).some((node) => hasClass(node, "ns-plus-menu"));
        const selectEscape = projectSelect.emit("keydown", { key: "Escape", bubbles: true });
        await waitUntil(() => !allElements(controls).some((node) => hasClass(node, "ns-plus-menu")), 5000, "menu closed by Esc");
        results.push({ mode, keyboardButton, helpShown, helpEscape: helpEscape.defaultPrevented, menuAfterHelpEscape,
          selectEscape: selectEscape.defaultPrevented, focused, expanded: plus.getAttribute("aria-expanded"),
          closed, menuSelect: Boolean(projectSelect),
          hiddenLabels: hasClass(projectLabel, "sr-only") && hasClass(officeLabel, "sr-only"),
          contextControls: Boolean(officeSelect && modeSelect),
          described: Boolean(projectSelect.getAttribute("aria-describedby")), help: Boolean(help),
          value: projectSelect.value, where: allElements(root).find((node) => hasClass(node, "ns-where")).textContent,
          visibleControls });
        render(null, root);
      }
      console.log(JSON.stringify(results));
    """.replace("__PREACT__", preact).replace("__NEW_SESSION__", json.dumps((JS / "new-session.js").as_uri())) \
        .replace("__GUI_MODE__", json.dumps((JS / "gui-mode.js").as_uri()))
    out = run_node(script)
    assert len(out) == 1
    for item in out:
        assert item["closed"] and item["menuSelect"] and item["hiddenLabels"]
        assert item["described"] and item["help"]
        assert item["value"] == "Alpha" and "Alpha" in item["where"]
        assert item["visibleControls"] == 3 and item["contextControls"]
        assert item["keyboardButton"] and item["helpShown"] and item["helpEscape"] and item["menuAfterHelpEscape"]
        assert item["selectEscape"] and item["focused"] == 1 and item["expanded"] == "false"
