# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T01a: the simple-mode bar is short. The header has «+ New session», a magnifier (Ctrl K) and «« beside the name; the
rows are «Pendientes», «Oficinas» and «Apps y agentes»; there is no «Más» and no «Oficinas» section. The footer is one row:
the limits chip («62 % used (38 % left)»), «Personalizar» and a «?» menu with «Guía rápida» and «Mostrar ayudas». The
connection is only its dot while it is fine. On a phone the top bar links to «Pendientes (n)». Advanced mode is unchanged,
and every section that left the bar is still reachable (Ctrl+K, «Personalizar › Más herramientas», the chip, «Ver todas»)."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from edge_gate import needs_edge
from multiagent.gui import STATIC_DIR
from tests.test_gui3_context_panel import _shell_dom_prelude
from tests.test_gui5_t36 import SERIALIZE, _run_edge
from tests.test_ux_t02 import SHOW, run_customize

JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

URIS = {
    "__PREACT__": STATIC_DIR / "vendor" / "htm-preact-standalone.module.js", "__I18N__": JS / "i18n.js",
    "__MODE__": JS / "gui-mode.js", "__EXT__": JS / "extensions.js", "__ROUTE__": JS / "route.js", "__SHELL__": JS / "shell.js",
    "__SIDEBAR__": JS / "sidebar.js", "__MODEL__": JS / "sidebar-model.js", "__PALETTE__": JS / "command-palette-model.js",
    "__APPS_I18N__": STATIC_DIR / "extensions" / "apps" / "i18n.js",
}
NOW = "2026-12-10T10:00:00Z"
QUOTA_62 = {"connections": [{"id": "copilot_cli", "kind": "executor", "checked_at": NOW, "quota": {
    "status": "ok", "windows": [{"window": "monthly", "used_percent": 62.0, "resets_at": "2026-12-31T00:00:00Z"}]}}]}
NO_QUOTA = {"connections": [{"id": "claude_cli", "kind": "executor", "checked_at": NOW, "quota": None}]}
# The sections the Ctrl+K dialog offers in simple mode before UX-T01a (e44964a): the bar changes, the palette does not.
PALETTE_SIMPLE = {"new", "offices", "project", "apps", "sessions", "usage", "customize", "packages", "start", "floor_plan",
                  "tasks", "concurrency"}


def _script(body: str) -> str:
    for name, path in URIS.items():
        body = body.replace(name, json.dumps(path.as_uri()))
    return body


def run_node(body: str) -> dict:
    result = subprocess.run([NODE, "--input-type=module", "-e", _script(body)], capture_output=True, text=True,
                            encoding="utf-8", timeout=90, cwd=STATIC_DIR)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


# The views of the real extensions, with their group: offices, project and apps are rows; approvals is a tab of «Pendientes»;
# tasks, floor plan and «work at once» are in «Más» (advanced) and «Personalizar › Más herramientas».
VIEWS = r"""
  const fakeView = () => html`<p>view</p>`;
  for (const [id, label, group, icon, order] of [["offices", "Offices", "primary", "building", 30],
      ["project", "Projects", "primary", "folder", 40], ["apps", t("ext.apps.view"), "primary", "apps", 70],
      ["approvals", "Approvals", "pending", "shield", 45], ["tasks", "Tasks", "more", "check", 44],
      ["floor_plan", "Floor plan", "more", "map", 35], ["concurrency", "Work at once", "more", "apps", 75]]) {
    registerView({ id, owner: id, label, group, icon, order, mode: "simple", component: fakeView });
  }
  const ADVANCED = new Set(["runs", "evaluation", "teams", "plans", "map"]);
  const sections = [...["sessions", "runs", "usage", "evaluation", "teams", "plans", "map", "customize", "packages", "start"]
      .map((id) => ({ id, label: t("main." + id), icon: "dot", mode: ADVANCED.has(id) ? "advanced" : "simple" })),
    ...registeredViews().map((view) => ({ id: view.id, label: view.label, group: view.group, icon: view.icon, mode: view.mode }))];
"""

SCENE = r"""
  const { render, html } = await import(__PREACT__);
  const { setLanguage, t } = await import(__I18N__);
  await import(__APPS_I18N__);
  const { setCurrentMode } = await import(__MODE__);
  const { registerView, registeredViews } = await import(__EXT__);
  const { parseRoute } = await import(__ROUTE__);
  setLanguage(__LANG__);
  setCurrentMode(__GUI_MODE__);
""" + VIEWS + r"""
  const CONNECTIONS = __CONNECTIONS__;
  const PENDING = __PENDING__;
  const START = __START__;
  for (const [k, v] of __STORED__) store.set(k, v);
  globalThis.fetch = async (path) => {
    const url = String(path);
    const json = (body) => ({ ok: true, status: 200, json: async () => body });
    if (url.startsWith("/gui/api/connections")) return json(CONNECTIONS);
    if (url === "/gui/api/pending") return json({ items: PENDING, count: PENDING.length });
    if (url.startsWith("/gui/api/pending/background")) return json({ items: [] });
    if (url.startsWith("/gui/api/inbox/policy")) return json({ enabled: false, reason: "" });
    if (url.startsWith("/gui/api/sessions")) return json({ sessions: [], hint: null });
    if (url.startsWith("/gui/api/runs")) return json([]);
    if (url.startsWith("/gui/api/executors/launches")) return json({ launches: [] });
    if (url.startsWith("/gui/api/project-folders")) return json({ folders: [] });
    if (url === "/gui/api/offices") return json({ offices: [{ id: "o1", name: "Office one" }] });
    if (url.startsWith("/gui/api/offices/")) return json({ areas: [] });
    if (url === "/gui/api/projects") return json({ projects: [{ id: "p1", name: "Project one" }] });
    if (url.startsWith("/gui/api/start")) return json(START);
    if (url.startsWith("/gui/api/activities")) return json({ projects: [] });
    return json({});
  };
  setNarrow(__NARROW__);
  const { Shell } = await import(__SHELL__);
  const { Sidebar } = await import(__SIDEBAR__);
  const root = document.createElement("div");
  document.body.appendChild(root);
  const all = (scope = root) => allElements(scope);
  const byClass = (name, scope = root) => all(scope).filter((node) => hasClass(node, name));
  const one = (name, scope = root) => byClass(name, scope)[0] || null;
  const text = (node) => node ? node.textContent.replace(/\s+/g, " ").trim() : null;
  const click = (node) => node.emit("click", { target: node });
  const key = (node, name) => node.emit("keydown", { key: name, isComposing: false, target: node });
  const pause = (ms = 40) => new Promise((resolve) => setTimeout(resolve, ms));
  const controls = (scope) => scope ? all(scope).filter((node) => ["button", "a"].includes(node.localName) && !hasClass(node, "help-toggle")) : [];
  const draw = (mode, status = "connected", statusText = t("main." + status)) => {
    setCurrentMode(mode);
    render(html`<${Shell} status=${status} statusText=${statusText} mock=${false}
      sidebar=${html`<${Sidebar} token="fake" status=${status} route=${{ section: "sessions", id: null }} sections=${sections} mode=${mode} />`}
      panel=${html`<div>panel</div>`}><div>main view</div><//>`, root);
  };
  const dialogOpen = (name) => all().some((node) => node.localName === "dialog" && hasClass(node, name) && node.hasAttribute("open"));
  const paletteOpen = () => dialogOpen("palette");
  const footerButton = (name) => controls(one("side-footer")).find((node) => text(node) === name || node.getAttribute("aria-label") === name) || null;
  const token = (node) => node.localName === "h1" ? "title" : hasClass(node, "menu-only") ? "menu" : hasClass(node, "top-search") ? "search"
    : hasClass(node, "side-hide") ? "hide" : hasClass(node, "top-pending") ? "pending" : hasClass(node, "panel-only") ? "panel" : node.localName;
  const facts = () => {
    const bar = one("topbar");
    const search = one("top-search-btn");
    const projects = byClass("side-section").find((node) => ["projects", "boards"].includes(node.getAttribute("data-section")));   // UX-T11: simple mode calls the boards «Tableros»
    const plus = projects ? one("side-mini", projects) : null;
    const chip = one("limit-chip");
    const conn = one("side-connection");
    const topPending = one("top-pending");
    return {
      nav: controls(one("side-top")).map((node) => ({ tag: node.localName, cls: node.getAttribute("class") || "",
        href: node.getAttribute("href"), name: node.getAttribute("aria-label") || text(node) })),
      topbar: bar.childNodes.filter((node) => node.nodeType === 1 && !hasClass(node, "help-block")).map(token),
      search: search && { label: search.getAttribute("aria-label"), keys: search.getAttribute("aria-keyshortcuts"), text: text(search),
        described: Boolean(search.getAttribute("aria-describedby")) },
      sideSearch: Boolean(one("side-search-btn")),
      moreButton: Boolean(one("side-more-button")), moreNotice: Boolean(one("side-more-notice")),
      moreList: Boolean(document.getElementById("side-more")),
      sections: byClass("side-section").map((node) => node.getAttribute("data-section")),
      projectPlus: plus && plus.getAttribute("aria-label"),
      footerRow: Boolean(one("side-footer-row")), footerTools: Boolean(one("side-footer-tools")),
      footerControls: controls(one("side-footer-row") || one("side-footer")).filter((node) => !one("limits-popover") || !one("limits-popover").contains(node))
        .filter((node) => !document.getElementById("help-menu") || !document.getElementById("help-menu").contains(node))
        .map((node) => node.getAttribute("aria-label") || text(node)),
      chip: chip && { text: text(chip), value: text(one("limit-chip-value")), titleHidden: hasClass(one("limit-chip-title"), "sr-only") },
      conn: conn && { cls: conn.getAttribute("class"), role: conn.getAttribute("role"), sr: text(one("sr-only", conn)),
        visible: text(one("side-connection-text", conn)), all: text(conn) },
      topPending: topPending && { text: text(topPending), href: topPending.getAttribute("href"), tag: topPending.localName },
      hash: location.hash,
    };
  };
  const ready = async () => {
    await waitUntil(() => Boolean(one("side-footer")) && text(one("pending-count")) === String(PENDING.length), 5000, "pending count");
    await waitUntil(() => byClass("side-title").some((node) => text(node) === "Project one"), 5000, "projects list");
    if (CONNECTIONS.connections.some((item) => item.quota)) await waitUntil(() => Boolean(one("limit-chip-value")), 5000, "chip value");
    await pause(60);
  };
"""


def run_scene(steps: str, *, mode: str = "simple", lang: str = "en", connections: dict = QUOTA_62, pending: int = 0,
              start_pending: bool = False, stored: dict | None = None, narrow: bool = False) -> dict:
    items = [{"id": f"approval:{i}", "type": "approval", "since": f"2026-12-01T10:0{i}:00Z", "title": f"Item {i}"}
             for i in range(pending)]
    start = {"all_done": False, "pending": ["apps"]} if start_pending else {"all_done": True, "pending": []}
    body = (SCENE.replace("__LANG__", json.dumps(lang)).replace("__GUI_MODE__", json.dumps(mode))
            .replace("__CONNECTIONS__", json.dumps(connections)).replace("__PENDING__", json.dumps(items))
            .replace("__START__", json.dumps(start)).replace("__STORED__", json.dumps(list((stored or {}).items())))
            .replace("__NARROW__", json.dumps(narrow)))
    return run_node(_shell_dom_prelude() + body + steps + "\n  render(null, root);\n")


DRAW = """
  draw(__MODE__NAME__);
  await ready();
"""


def _draw(mode: str) -> str:
    return DRAW.replace("__MODE__NAME__", json.dumps(mode))


# --- The model: rows of the bar and the Ctrl+K sections ---------------------------------------------------------------

MODEL = r"""
  const { html } = await import(__PREACT__);
  const { t } = await import(__I18N__);
  const { registerView, registeredViews } = await import(__EXT__);
  const { barRows, navigationSections, onPaletteRequest, requestPalette } = await import(__MODEL__);
  const { sectionEntries } = await import(__PALETTE__);
""" + VIEWS + r"""
  const builtins = sections.filter((s) => !s.group);
  const extensions = sections.filter((s) => s.group);
  const ids = (rows) => rows.map((row) => row.id);
  const nav = (mode, pinned = [], start = false) => navigationSections(builtins, extensions, pinned, mode, start);
  const bar = (mode, pinned = [], start = false) => ids(barRows(nav(mode, pinned, start), { mode, sections, startPending: start }));
  const palette = (mode, pinned = [], start = false) => sectionEntries(nav(mode, pinned, start), [], mode).map((entry) => entry.route[0]);
  const target = new EventTarget();
  let heard = 0;
  const off = onPaletteRequest(() => { heard += 1; }, target);
  const sent = requestPalette(target);
  off();
  requestPalette(target);
  console.log(JSON.stringify({
    simple: bar("simple"), simplePinned: bar("simple", ["usage", "packages"]), simpleStart: bar("simple", [], true),
    advanced: bar("advanced", ["usage"]), advancedPrimary: ids(nav("advanced", ["usage"]).primary),
    paletteSimple: palette("simple"), paletteStart: palette("simple", [], true), palettePinned: palette("simple", ["usage"]),
    helpInMore: nav("simple").more.some((row) => row.action === "help"), sent, heard,
  }));
"""


@needs_node
def test_the_simple_bar_lists_offices_and_apps_and_start_only_while_a_step_is_missing():
    out = run_node(MODEL)
    assert out["simple"] == ["offices", "apps"]                       # «Proyectos» left the rows; «Pendientes» is its own link
    assert out["simplePinned"] == ["offices", "apps"]                 # pins are an advanced-mode choice
    assert out["simpleStart"] == ["offices", "apps"]                  # UX-T06: «Inicio» is never a row of the simple bar
    assert out["advanced"] == out["advancedPrimary"] and "project" in out["advanced"] and "usage" in out["advanced"]


@needs_node
def test_ctrl_k_offers_the_same_sections_as_before_and_more_keeps_the_help_row():
    out = run_node(MODEL)
    assert set(out["paletteSimple"]) == PALETTE_SIMPLE
    assert set(out["paletteStart"]) == PALETTE_SIMPLE and set(out["palettePinned"]) == PALETTE_SIMPLE
    assert out["helpInMore"] is True
    assert out["sent"] is True and out["heard"] == 1                # the magnifier asks the one palette to open


# --- Criteria 1, 2 and 10: the header, the rows, «Más» and the sections -----------------------------------------------

@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_simple_header_has_four_navigation_controls_the_magnifier_and_no_more(lang):
    out = run_scene(_draw("simple") + r"""
  const before = facts();
  click(byClass("side-section").find((node) => node.getAttribute("data-section") === "boards").childNodes[0].childNodes[1]);
  console.log(JSON.stringify({ ...before, afterPlus: location.hash }));
""", lang=lang, pending=2, stored={"multiagent.gui.pinned-sections": json.dumps(["usage"])})
    nav = out["nav"]
    assert len(nav) == 4, nav
    assert "side-new-btn" in nav[0]["cls"]
    assert nav[1]["tag"] == "a" and nav[1]["href"] == "#pending"
    assert [item["name"] for item in nav[2:]] == ["Offices", "Apps and models" if lang == "en" else "Apps y modelos"]
    assert out["topbar"][:4] == ["menu", "title", "search", "hide"], out["topbar"]
    assert out["search"] == {"label": "Search (Ctrl K)" if lang == "en" else "Buscar (Ctrl K)", "keys": "Control+K", "text": "",
                             "described": True}
    assert out["sideSearch"] is False
    assert (out["moreButton"], out["moreNotice"], out["moreList"]) == (False, False, False)
    assert out["sections"] == ["folders", "recent", "boards"]           # no «Oficinas» section in simple mode; UX-T11: «Proyectos» (folders), «Recientes», «Tableros»
    assert out["projectPlus"] == ("New project" if lang == "en" else "Nuevo proyecto")
    assert out["afterPlus"] == "#project"


@needs_node
def test_simple_header_has_no_start_row_while_a_step_is_missing():
    out = run_scene(_draw("simple") + "console.log(JSON.stringify(facts()));", start_pending=True)
    assert [item["name"] for item in out["nav"][2:]] == ["Offices", "Apps and models"]   # UX-T06: the card replaces the row


@needs_node
def test_advanced_mode_keeps_its_bar_more_and_footer():
    out = run_scene(_draw("advanced") + "console.log(JSON.stringify(facts()));", mode="advanced")
    assert out["sideSearch"] is True and out["search"] is None
    assert (out["moreButton"], out["moreNotice"], out["moreList"]) == (True, True, True)
    assert out["sections"] == ["offices", "projects", "recent"] and out["projectPlus"] is None
    assert "Projects" in [item["name"] for item in out["nav"]]
    assert out["footerTools"] is True and out["footerRow"] is False
    assert out["footerControls"][1:] == ["Settings", "Help", "Quick guide"]
    assert out["chip"]["value"] == "62 % used (38 % left)"              # every quota percent says what is left, in both modes
    assert out["conn"]["visible"] is None and out["conn"]["all"] == "Connected"


# --- Criteria 3 and 4: what left the bar is still reachable -----------------------------------------------------------

@needs_node
def test_every_moved_section_is_reachable_in_two_clicks_or_less():
    out = run_scene(_draw("simple") + r"""
  const reach = {};
  click(controls(one("side-scroll")).find((node) => text(node) === t("shell.see_all")));   // UX-T11: «Ver todo» in simple mode
  reach.sessions = location.hash;
  click(one("limit-chip"));
  await pause();
  reach.chipOpen = !document.getElementById("limits-popover").hidden;
  click(controls(document.getElementById("limits-popover")).find((node) => text(node) === t("limits.view_all")));
  reach.usage = location.hash;
  click(footerButton(t("shell.customize")));
  reach.customize = location.hash;
  click(one("top-search-btn"));
  await waitUntil(paletteOpen, 3000, "the palette");
  reach.paletteByButton = paletteOpen();
  reach.routes = Object.fromEntries(["sessions", "usage", "customize", "packages", "tasks", "floor_plan", "concurrency", "start"]
    .map((id) => [id, parseRoute("#" + id).section]));
  console.log(JSON.stringify(reach));
""")
    assert out["sessions"] == "#sessions"                               # «Ver todo»: one click
    assert out["chipOpen"] is True and out["usage"] == "#usage"         # the chip, then «Ver todo»: two clicks
    assert out["customize"] == "#customize"                             # «Personalizar» in the footer: one click
    assert out["paletteByButton"] is True
    assert out["routes"] == {name: name for name in out["routes"]}      # the addresses still open their sections


@needs_node
def test_ctrl_k_still_opens_the_palette_in_simple_mode():
    out = run_scene(_draw("simple") + r"""
  document.dispatchEvent({ type: "keydown", key: "k", ctrlKey: true, metaKey: false, altKey: false, shiftKey: false,
    isComposing: false, target: document.body, preventDefault() { this.defaultPrevented = true; } });
  await waitUntil(paletteOpen, 3000, "the palette");
  console.log(JSON.stringify({ open: paletteOpen() }));
""")
    assert out["open"] is True


@needs_node
def test_more_tools_of_customize_open_packages_tasks_floor_plan_and_work_at_once():
    out = run_customize(SHOW, mode="simple")
    assert [tool["opens"] for tool in out["tools"]] == ["packages", "tasks", "floor_plan", "concurrency"]


# --- Criterion 5: the chip ------------------------------------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize(("lang", "value", "name"), [("en", "62 % used (38 % left)", "Usage limits"),
                                                     ("es", "62 % usado (queda 38 %)", "Límites de uso")])
def test_the_simple_chip_says_used_and_left_and_nothing_without_data(lang, value, name):
    out = run_scene(_draw("simple") + "console.log(JSON.stringify(facts()));", lang=lang)
    assert out["chip"]["value"] == value and out["chip"]["titleHidden"] is True
    assert out["chip"]["text"].startswith(name)                        # the name stays for screen readers
    empty = run_scene(_draw("simple") + "console.log(JSON.stringify(facts()));", lang=lang, connections=NO_QUOTA)
    assert empty["chip"]["value"] is None and empty["chip"]["titleHidden"] is False
    assert empty["chip"]["text"] == name and "%" not in empty["chip"]["text"]


# --- Criterion 6: the connection ------------------------------------------------------------------------------------------

@needs_node
def test_the_connection_is_only_a_dot_while_connected_and_says_what_is_wrong_otherwise():
    out = run_scene(_draw("simple") + r"""
  const ok = facts().conn;
  draw("simple", "offline");
  await pause();
  console.log(JSON.stringify({ ok, offline: facts().conn }));
""")
    ok, offline = out["ok"], out["offline"]
    assert "dot-only" in ok["cls"] and ok["role"] == "status" and ok["sr"] == "Connected" and ok["visible"] is None
    assert "dot-only" not in offline["cls"] and offline["role"] == "status" and offline["visible"] == "Offline"


# --- Criterion 7: the «?» menu --------------------------------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize(("lang", "names"), [("en", ["Quick guide", "Show help tips", "First steps"]), ("es", ["Guía rápida", "Mostrar ayudas", "Primeros pasos"])])
def test_the_help_menu_works_with_the_keyboard_and_turns_help_on(lang, names):
    out = run_scene(_draw("simple") + r"""
  const button = one("help-menu-btn");
  const menu = () => document.getElementById("help-menu");
  const items = () => all(menu()).filter((node) => /^menuitem/.test(node.getAttribute("role") || ""));
  const at = () => items().indexOf(document.activeElement);
  const o = { haspopup: button.getAttribute("aria-haspopup"), controls: button.getAttribute("aria-controls"),
    label: button.getAttribute("aria-label"), hidden0: menu().hidden, expanded0: button.getAttribute("aria-expanded"),
    menuRole: menu().getAttribute("role"), footer: facts().footerControls };
  click(button);
  await pause();
  o.open = !menu().hidden;
  o.expanded1 = button.getAttribute("aria-expanded");
  o.roles = items().map((node) => node.getAttribute("role"));
  o.names = items().map(text);
  o.tabindex = items().map((node) => node.getAttribute("tabindex"));
  o.checked0 = items()[1].getAttribute("aria-checked");
  o.focus = [at()];
  for (const name of ["ArrowDown", "ArrowDown", "End", "Home", "ArrowUp"]) { key(document.activeElement, name); await pause(10); o.focus.push(at()); }
  key(document.activeElement, "Escape");
  await pause();
  o.esc = { hidden: menu().hidden, back: document.activeElement === button, expanded: button.getAttribute("aria-expanded") };
  click(button);
  await pause();
  click(items()[1]);
  await pause();
  o.help = { data: one("app").getAttribute("data-help"), stored: store.get("multiagent.gui.help-mode"), hidden: menu().hidden,
    back: document.activeElement === button };
  click(button);
  await pause();
  o.checked1 = items()[1].getAttribute("aria-checked");
  click(items()[0]);
  await waitUntil(() => dialogOpen("quick-guide"), 3000, "the quick guide");
  o.guide = { open: dialogOpen("quick-guide"), hidden: menu().hidden };
  console.log(JSON.stringify(o));
""", lang=lang)
    assert out["haspopup"] == "menu" and out["controls"] == "help-menu" and out["menuRole"] == "menu"
    assert out["label"] == ("Help" if lang == "en" else "Ayuda")
    assert out["hidden0"] is True and out["expanded0"] == "false"
    assert out["footer"][1:] == [("Settings" if lang == "en" else "Ajustes"), out["label"]]   # three controls
    assert out["open"] is True and out["expanded1"] == "true"
    assert out["roles"] == ["menuitem", "menuitemcheckbox", "menuitem"] and out["names"] == names
    assert out["checked0"] == "false"
    assert out["tabindex"] == [None, None, None]                         # Tab also walks the three items (no tabindex="-1")
    assert out["focus"] == [0, 1, 2, 2, 0, 2]                           # first item on open; arrows wrap; Home and End
    assert out["esc"] == {"hidden": True, "back": True, "expanded": "false"}
    assert out["help"] == {"data": "on", "stored": "on", "hidden": True, "back": True}
    assert out["checked1"] == "true"
    assert out["guide"] == {"open": True, "hidden": True}


@needs_node
@pytest.mark.parametrize("help_on", [False, True])
def test_help_menu_tab_skips_help_controls_and_outside_click_closes_it(help_on):
    out = run_scene(_draw("simple") + r"""
  const button = one("help-menu-btn");
  const menu = () => document.getElementById("help-menu");
  const items = () => all(menu()).filter((node) => /^menuitem/.test(node.getAttribute("role") || ""));
  const visible = (node) => {
    for (let parent = node; parent; parent = parent.parentNode) {
      if (parent.hidden || (!__HELP_ON__ && hasClass(parent, "help-block"))) return false;
    }
    return true;
  };
  // Fake DOM has no native Tab navigation. Apply its normal focus order after dispatching the real key event.
  const tab = () => {
    const current = document.activeElement;
    const event = key(current, "Tab");
    if (event.defaultPrevented) return;
    const order = all().filter((node) => ["button", "a", "input"].includes(node.localName) && !node.disabled && visible(node));
    const next = order[order.indexOf(current) + 1] || null;
    current.emit("focusout", { relatedTarget: next });
    if (next) next.focus(); else document.activeElement = null;
  };
  click(button);
  await pause();
  const described = [button, ...items()].every((node) =>
    (node.getAttribute("aria-describedby") || "").split(/\s+/).filter(Boolean).every((id) => Boolean(document.getElementById(id))));
  tab();
  await pause();
  const first = { nextIsSecondItem: document.activeElement === items()[1], stillOpen: !menu().hidden };
  tab();
  await pause();
  tab();
  await pause();
  const outsideMenu = !menu().contains(document.activeElement);
  if (!menu().hidden) { click(button); await pause(); }
  click(button);
  await pause(200);   // allow the open-menu effect to install its document pointer listener
  const outsideClickOpenBefore = !menu().hidden;
  document.dispatchEvent({ type: "pointerdown", target: document.body });
  await pause();
  console.log(JSON.stringify({ described, first, outsideMenu, outsideClickOpenBefore, outsideClickClosed: menu().hidden }));
""".replace("__HELP_ON__", json.dumps(help_on).lower()), stored={"multiagent.gui.help-mode": "on" if help_on else "off"})
    assert out["described"] is True
    assert out["first"] == {"nextIsSecondItem": True, "stillOpen": True}
    assert out["outsideMenu"] is True
    assert out["outsideClickOpenBefore"] is True and out["outsideClickClosed"] is True


# --- Criterion 9: the phone top bar -------------------------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize(("lang", "label"), [("en", "Pending (2)"), ("es", "Pendientes (2)")])
def test_the_phone_top_bar_links_to_pending_only_when_something_waits(lang, label):
    two = run_scene(_draw("simple") + "console.log(JSON.stringify(facts()));", lang=lang, pending=2, narrow=True)
    assert two["topPending"] == {"text": label, "href": "#pending", "tag": "a"}
    assert two["topbar"].index("menu") < two["topbar"].index("title") < two["topbar"].index("pending")
    none = run_scene(_draw("simple") + "console.log(JSON.stringify(facts()));", lang=lang, pending=0, narrow=True)
    assert none["topPending"] is None
    wide = run_scene(_draw("simple") + "console.log(JSON.stringify(facts()));", lang=lang, pending=2)
    assert wide["topPending"] is None                                   # on a desktop the «Pendientes» row is right there
    advanced = run_scene(_draw("advanced") + "console.log(JSON.stringify(facts()));", mode="advanced", pending=2, narrow=True)
    assert advanced["topPending"] is None


# --- Criterion 8: the footer row in Edge -----------------------------------------------------------------------------------

MARKUP = SERIALIZE + r"""
  if (__NARROW__) { click(one("menu-only").childNodes[0]); await pause(); }
  click(one("limit-chip"));                // both popovers open: each must open upward over the row, inside the bar
  click(one("help-menu-btn"));
  await pause();
  console.log(JSON.stringify({ html: root.childNodes.map(toHtml).join("") }));
"""

MEASURE = r"""(() => {
  const box = (el) => el.getBoundingClientRect();
  const footer = document.querySelector(".side-footer");
  const side = document.getElementById("sidebar");
  const parts = [".side-footer .limit-chip", ".side-footer .footer-customize", ".side-footer .help-menu-btn"].map((s) => document.querySelector(s));
  const found = parts.every(Boolean);
  const b = found ? parts.map(box) : [];
  const f = box(footer);
  const pending = document.querySelector(".top-pending");
  const search = document.querySelector(".top-search-btn");
  const inView = (el) => Boolean(el) && el.getClientRects().length > 0 && box(el).left >= -0.5 && box(el).right <= innerWidth + 0.5;
  const s = box(side);
  const inBar = (el) => Boolean(el) && el.getClientRects().length > 0 && box(el).left >= s.left - 0.5 && box(el).right <= s.right + 0.5
    && box(el).top >= s.top - 0.5 && box(el).bottom <= box(document.querySelector(".side-footer-row")).top + 0.5;
  return {
    found, drawer: getComputedStyle(side).visibility,
    oneRow: found && Math.max(...b.map((r) => r.top)) < Math.min(...b.map((r) => r.bottom)),
    inOrder: found && b[0].right <= b[1].left + 0.5 && b[1].right <= b[2].left + 0.5,
    inside: found && b.every((r) => r.left >= f.left - 0.5 && r.right <= f.right + 0.5),
    minHeight: found ? Math.min(...b.map((r) => r.height)) : 0,
    footerScroll: footer.scrollWidth - footer.clientWidth, sideScroll: side.scrollWidth - side.clientWidth,
    pageScroll: document.documentElement.scrollWidth - innerWidth,
    sideInView: box(side).right <= innerWidth + 0.5,
    pending: pending ? { text: pending.textContent.trim(), inView: inView(pending), height: box(pending).height } : null,
    search: search ? { inView: inView(search), width: box(search).width, height: box(search).height } : null,
    menuInBar: inBar(document.getElementById("help-menu")), limitsInBar: inBar(document.getElementById("limits-popover")),
    menuTargets: Math.min(...[...document.querySelectorAll(".help-menu-item")].map((el) => box(el).height)),
  };
})()"""


def _markup(lang: str, narrow: bool) -> str:
    out = run_scene(_draw("simple") + MARKUP.replace("__NARROW__", json.dumps(narrow)), lang=lang, pending=2, narrow=narrow)
    return out["html"]


@needs_node
@needs_edge
def test_the_footer_controls_share_one_row_at_1280_and_390_in_edge(tmp_path):
    pages = {f"{lang}-{size}": _markup(lang, size == "390") for lang in ("en", "es") for size in ("1280", "390")}
    stored = tmp_path / "pages.json"          # the markup is too long for a command line: Edge's script reads it from a file
    stored.write_text(json.dumps(pages), encoding="utf-8")
    body = f"""
      const pages = JSON.parse(readFileSync({json.dumps(str(stored))}, "utf8"));
      for (const name of Object.keys(pages)) {{
        const width = name.endsWith("390") ? 390 : 1280;
        await resize(width, width === 390 ? 844 : 800);
        await load(pages[name], ".side-footer");
        cases.push({{ name, width, ...(await evaluate({json.dumps(MEASURE)})) }});
      }}
    """
    cases = _run_edge(body, tmp_path)
    assert len(cases) == 4
    for case in cases:
        assert case["found"] and case["drawer"] == "visible", case
        assert case["oneRow"] and case["inOrder"] and case["inside"], case
        assert case["minHeight"] >= 44, case
        assert case["footerScroll"] <= 0 and case["sideScroll"] <= 0 and case["pageScroll"] <= 0 and case["sideInView"], case
        if case["width"] == 390:   # UX-T01c: on a phone «Search» is a row of the drawer, not a magnifier in the top bar
            assert case["search"] is None, case
        else:
            assert case["search"]["inView"] and case["search"]["width"] >= 44 and case["search"]["height"] >= 44, case
        assert case["menuInBar"] and case["limitsInBar"] and case["menuTargets"] >= 44, case
        if case["width"] == 390:
            assert case["pending"]["inView"] and case["pending"]["height"] >= 44, case
            assert case["pending"]["text"] in ("Pending (2)", "Pendientes (2)"), case
        else:
            assert case["pending"] is None, case
