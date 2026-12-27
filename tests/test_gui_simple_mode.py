# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""SIM-T02: simple and advanced mode in the views. The pure models run in Node (skipped without it); the rest is static.

The real ``SECTIONS`` of ``main.js`` and the real ``registerView`` calls of the simple extensions (``SIX``) are read from the
source and handed to Node as data, so a view that changes its ``mode`` changes these tests. No server, no browser."""
from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR
from gui_text import ui_text

JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
# The extension views of simple mode, a closed list. The name is from SIM-T02, when there were six; GUI5-T32 added «tasks».
SIX = ["approvals", "apps", "continuity", "document_alerts", "project", "task_waiting", "tasks"]
# GUI5-T29: the routes that simple mode answers with «This view is for advanced mode» (the advanced «SECTIONS» of main.js and
# «#tree», the second view of a session). A closed list, equal to those (test below). A simple view, such as the #tasks that
# GUI5-T32 adds, goes in SIX, never here.
ADVANCED_ROUTES = ("runs", "evaluation", "teams", "plans", "map", "tree")


def read(name: str) -> str:
    return ui_text(JS / name)


# The assertions below read Spanish text: select it before any module loads, whatever language the host has.
SPANISH_NAVIGATOR = ["--import", "data:text/javascript,Object.defineProperty(globalThis,'navigator',{value:{language:'es-MX'},configurable:true})"]


def run_node(source: str):
    result = subprocess.run([NODE, *SPANISH_NAVIGATOR, "--input-type=module", "-e", source], capture_output=True, text=True, encoding="utf-8",
                            cwd=STATIC_DIR, timeout=30, check=True)
    return json.loads(result.stdout)


def uri(name: str) -> str:
    return json.dumps((JS / name).as_uri())


def real_sections() -> list[dict]:
    """The built-in sections of main.js, as {id, label, icon, mode}."""
    block = re.search(r"const SECTIONS = \[(.*?)\n\];", read("main.js"), re.S)[1]
    rows = re.findall(r'\{ id: "(\w+)", label: "([^"]+)", icon: "(\w+)", mode: "(\w+)" \}', block)
    assert len(rows) == 10, rows   # every built-in section declares its mode
    return [{"id": a, "label": b, "icon": c, "mode": d} for a, b, c, d in rows]


def extension_words(name: str) -> dict[str, str]:
    """The English words of an extension's dictionary (``static/extensions/<name>/i18n.js``), by key."""
    source = (STATIC_DIR / "extensions" / name / "i18n.js").read_text(encoding="utf-8")
    english = source[:source.index("\nconst es")]
    return dict(re.findall(r'"([\w.]+)":\s*"((?:[^"\\]|\\.)*)"', english))


def real_extension_views() -> list[dict]:
    views = []
    for name in SIX:
        source = (STATIC_DIR / "extensions" / name / "index.js").read_text(encoding="utf-8")
        call = re.search(r"registerView\(\{(.*?)\}\);", source, re.S)[1]
        view = {key: re.search(key + r':\s*"([^"]*)"', call)[1] for key in ("id", "icon", "mode")}
        label = re.search(r'label:\s*(?:"([^"]*)"|t\("([^"]+)"\))', call)
        view["label"] = label[1] if label[1] is not None else extension_words(name)[label[2]]
        group = re.search(r'group:\s*"(\w+)"', call)
        if group:
            view["group"] = group[1]
        views.append(view)
    return views


SETUP = """
  import { navigationSections, runItems, sessionItems, isCurrent } from %s;
  import { sectionEntries, itemEntries, helpEntries, searchPalette } from %s;
  import { visibleIn } from %s;
  const sections = %s;
  const views = %s;
  const builtins = sections;
  const extensions = views;
  const ids = (list) => list.map((row) => row.id);
""" % (uri("sidebar-model.js"), uri("command-palette-model.js"), uri("gui-mode.js"),
       json.dumps(real_sections()) if NODE else "[]", json.dumps(real_extension_views()) if NODE else "[]")


@needs_node
def test_register_view_mode_defaults_to_advanced():
    out = run_node("""
      import { registerView, registeredViews } from %s;
      const base = { label: "X", component: () => null };
      registerView({ ...base, id: "plain" });
      registerView({ ...base, id: "calm", mode: "simple" });
      let error = "";
      try { registerView({ ...base, id: "odd", mode: "expert" }); } catch (e) { error = String(e.message); }
      console.log(JSON.stringify({ views: registeredViews().map((v) => [v.id, v.mode]), error }));
    """ % uri("extensions.js"))
    assert out["views"] == [["calm", "simple"], ["plain", "advanced"]]   # "odd" was refused
    assert "mode must be" in out["error"]


@needs_node
def test_simple_navigation_is_the_closed_list():
    out = run_node(SETUP + """
      const nav = navigationSections(builtins, extensions, [], "simple");
      console.log(JSON.stringify({
        primary: nav.primary, more: nav.more, pending: ids(nav.pending), sessionsRoute: ids(nav.more).includes("sessions"),
      }));
    """)
    rows = out["primary"] + out["more"]
    assert all(row["mode"] == "simple" for row in rows)
    primary_ids = [row["id"] for row in out["primary"]]
    more_ids = [row["id"] for row in out["more"]]
    assert "project" in primary_ids and "apps" in primary_ids
    assert {"usage", "customize", "help"} <= set(more_ids)
    assert not {"runs", "evaluation", "teams", "plans", "map", "tree"} & set(primary_ids + more_ids)
    assert sorted(out["pending"]) == sorted(["approvals", "continuity", "document_alerts", "task_waiting"])   # the four views of today
    assert "tasks" in more_ids and "tasks" not in primary_ids     # GUI5-T32: «Tasks» waits in «More»; «New session» links to it
    help_row = next(row for row in out["more"] if row["id"] == "help")
    assert help_row["action"] == "help"   # a row that turns help mode on, not a view


@needs_node
def test_simple_bar_never_has_inicio_and_waits_in_more():
    """INI-T03 / UX-T06: with the real sections, «Inicio» is no row of the simple bar, with or without a missing step; it waits in «Más»."""
    out = run_node(SETUP + """
      const waiting = navigationSections(builtins, extensions, [], "simple", true);
      const done = navigationSections(builtins, extensions, [], "simple", false);
      console.log(JSON.stringify({ waiting: ids(waiting.primary), waitingMore: ids(waiting.more), done: ids(done.primary), doneMore: ids(done.more) }));
    """)
    assert "start" not in out["waiting"] and "start" in out["waitingMore"]
    assert "start" not in out["done"] and "start" in out["doneMore"]


@needs_node
def test_advanced_navigation_unchanged():
    out = run_node(SETUP + """
      const plain = navigationSections(builtins, extensions);
      const explicit = navigationSections(builtins, extensions, [], "advanced");
      console.log(JSON.stringify({
        same: JSON.stringify(plain) === JSON.stringify(explicit),
        all: ids([...plain.primary, ...plain.more, ...plain.pending]),
      }));
    """)
    assert out["same"] is True
    expected = {section["id"] for section in real_sections()} | set(SIX)
    assert set(out["all"]) == expected and len(out["all"]) == len(expected)   # nothing hidden, nothing twice, no «Ayuda» row


@needs_node
def test_pinned_advanced_section_hidden_in_simple():
    out = run_node(SETUP + """
      const simple = navigationSections(builtins, extensions, ["runs"], "simple");
      const advanced = navigationSections(builtins, extensions, ["runs"], "advanced");
      console.log(JSON.stringify({ simple: ids([...simple.primary, ...simple.more]), advanced: ids(advanced.primary) }));
    """)
    assert "runs" not in out["simple"]
    assert "runs" in out["advanced"]


@needs_node
def test_palette_searches_only_visible():
    out = run_node(SETUP + """
      const items = sessionItems([{ id: "claude:1", source: "claude", cwd: "C:/work/Tienda", status: "active", title: "Arreglar el carrito" }])
        .concat(runItems([{ id: "r1", workflow_id: "review_flow", status: "running" }], "simple"));
      const tabs = [{ id: "all", label: "Todo", route: ["pending", null] }];
      const build = (mode) => {
        const nav = navigationSections(builtins, extensions, [], mode);
        return [...sectionEntries(nav, tabs, mode), ...itemEntries(items, mode), ...helpEntries({})];
      };
      const labels = (mode, query) => searchPalette(build(mode), query).map((entry) => entry.label);
      console.log(JSON.stringify({
        simpleRuns: labels("simple", "Ejecuciones"), simpleTeams: labels("simple", "Equipos"), simpleSession: labels("simple", "carrito"),
        simpleHelpRow: labels("simple", "Ayuda"), advancedRuns: labels("advanced", "Ejecuciones"), advancedTeams: labels("advanced", "Equipos"),
        simpleUsage: labels("simple", "Uso"),
      }));
    """)
    assert out["simpleRuns"] == [] and out["simpleTeams"] == []
    assert out["simpleSession"] == ["Arreglar el carrito"]
    assert out["simpleHelpRow"] == []   # the «Ayuda» row is not a screen: there is no route to open
    assert out["simpleUsage"] == ["Uso"]
    assert "Ejecuciones" in out["advancedRuns"] and "Equipos" in out["advancedTeams"]


@needs_node
def test_run_item_opens_thread_in_simple():
    out = run_node(SETUP + """
      const simple = runItems([{ id: "r1" }], "simple")[0];
      const advanced = runItems([{ id: "r1" }])[0];
      console.log(JSON.stringify({
        simple: simple.route, advanced: advanced.route,
        simpleCurrent: isCurrent(simple, { section: "new", id: "r1" }),
        simpleOtherId: isCurrent(simple, { section: "new", id: "r2" }),
        simpleTeamThread: isCurrent(simple, { section: "new", id: "r1", kind: "team" }),
        simpleOnRuns: isCurrent(simple, { section: "runs", id: "r1" }),
        advancedCurrent: isCurrent(advanced, { section: "runs", id: "r1" }),
      }));
    """)
    assert out["simple"] == ["new/run", "r1"] and out["advanced"] == ["runs", "r1"]
    assert out["simpleCurrent"] is True and out["advancedCurrent"] is True
    assert out["simpleOtherId"] is False and out["simpleTeamThread"] is False and out["simpleOnRuns"] is False


@needs_node
def test_visible_in_and_the_mode_holder():
    out = run_node("""
      import { MODES, DEFAULT_MODE, ADVANCED_ONLY_TEXT, currentMode, setCurrentMode, onModeChange, visibleIn, saveMode } from %s;
      const heard = [];
      const off = onModeChange((mode) => heard.push(mode));
      const start = currentMode();
      setCurrentMode("nonsense");
      setCurrentMode("advanced");
      setCurrentMode("advanced");
      off();
      setCurrentMode("simple");
      const calls = [];
      const post = async (path, token, body) => { calls.push([path, token, body]); return { mode: body.mode }; };
      const saved = await saveMode("tok", "advanced", post);
      let refused = "";
      try { await saveMode("tok", "expert", post); } catch (e) { refused = e.message; }
      console.log(JSON.stringify({
        MODES, DEFAULT_MODE, ADVANCED_ONLY_TEXT: ADVANCED_ONLY_TEXT.type(), start, heard, after: currentMode(), calls, saved,
        simpleShows: [visibleIn({ mode: "simple" }, "simple"), visibleIn({ mode: "advanced" }, "simple"), visibleIn({}, "simple"), visibleIn(null, "simple")],
        advancedShows: [visibleIn({ mode: "advanced" }, "advanced"), visibleIn({}, "advanced")],
        refused,
      }));
    """ % uri("gui-mode.js"))
    assert out["MODES"] == ["simple", "advanced"] and out["DEFAULT_MODE"] == "simple" and out["start"] == "simple"
    assert out["ADVANCED_ONLY_TEXT"] == "Esta vista es del modo avanzado"
    assert out["heard"] == ["advanced"]   # an invalid value and a repeat are not changes; a removed listener hears nothing
    assert out["calls"] == [["/gui/api/settings/mode", "tok", {"mode": "advanced"}]]
    assert out["saved"] == {"mode": "advanced"} and out["after"] == "advanced"   # saveMode followed the answer
    assert out["simpleShows"] == [True, False, False, False]   # a view with no mode is advanced (L4)
    assert out["advancedShows"] == [True, True]
    assert "mode must be" in out["refused"]


@needs_node
def test_pin_list_offers_only_visible_sections_in_simple_and_keeps_the_pins():
    out = run_node(SETUP + """
      import { pinnableSections, togglePinned } from %s;
      const all = [...builtins, ...extensions];
      const simple = pinnableSections(all, ["runs"], "simple");
      const advanced = pinnableSections(all, ["runs"], "advanced");
      console.log(JSON.stringify({
        simple: ids(simple), advanced: ids(advanced), advancedPinned: advanced.find((r) => r.id === "runs").pinned,
        kept: togglePinned(["runs"], "usage"),
      }));
    """ % uri("customize-model.js"))
    assert "runs" not in out["simple"] and "usage" in out["simple"]
    assert "runs" in out["advanced"] and out["advancedPinned"] is True
    assert out["kept"] == ["runs", "usage"]   # pinning in simple mode does not release the advanced pin


def test_advanced_only_text_and_the_line_with_its_button():
    assert "ADVANCED_ONLY_TEXT = html`<${advancedOnlyText} />`" in read("gui-mode.js")
    assert "Esta vista es del modo avanzado" in read("gui-mode.js")
    main = read("main.js")
    assert "<p class=\"advanced-only-text\">${ADVANCED_ONLY_TEXT}</p>" in main
    assert "Activar modo avanzado" in main and 'saveMode(token, "advanced")' in main
    assert 'helpFor("shell.advanced_only")' in main and 'topic="shell.advanced_only"' in main
    # the line replaces the view; the route is not touched
    assert "const blocked = modeKnown && !creating && !inPending && !visibleIn(tree ? { mode: \"advanced\" } : current, mode)" in main
    for view in ('<${Runs}', '<${Evaluation}', '<${Teams}', '<${Plans}', '<${WorkMap}', '<${AgentTree}', '<${view.component}'):
        line = next(row for row in main.splitlines() if view in row)
        assert "!blocked" in line, view
    assert "navigate(" not in main[main.index("function AdvancedOnly"):main.index("function NoToken")]


def test_new_session_heading_and_event_counter_follow_the_mode():
    main = (JS / "main.js").read_text(encoding="utf-8")
    # every simple #new screen (start, run, ACP, team and plan thread) draws its own title, so «New session» is not stacked above it
    # GUI5-T77: an executor chat opened from its address draws its own title in both modes
    assert 'const showHeading = !(creating && (mode === "simple" || route.kind === "exec"));' in main
    assert '${!showHeading ? null : section === "usage"' in main
    assert '${mode === "advanced" && lastEvent && html`<p class="muted small">${t("main.latest_event")} ${lastEvent}</p>`}' in main
    assert 'onEvent: (event) => { setLastEvent(event.id); publishEvent(event); }' in main
    assert '<h1 class="ns-title">${t("new_session.home_title")}</h1>' in (JS / "new-session.js").read_text(encoding="utf-8")
    sidebar = (JS / "sidebar.js").read_text(encoding="utf-8")
    assert 'onClick=${() => navigate(NEW_SECTION)}' in sidebar
    assert 'aria-keyshortcuts="Control+K"' in sidebar and 'setPaletteOpen(true)' in sidebar


def test_simple_new_session_subviews_use_h2_below_the_home_h1():
    source = (JS / "new-session.js").read_text(encoding="utf-8")
    create = (JS / "create-run.js").read_text(encoding="utf-8")
    assert '<h2 class="ns-title">${t("new_session.single_session")}</h2>' in source
    assert 'const ownHeading = simple || Boolean(reopenId);' in source
    assert 'ownHeading ? html`<h2 class="ns-title">${t("main.new_session")}</h2>`' in source
    assert 'headingLevel=${currentMode() === "simple" ? 2 : 3}' in source
    assert 'headingLevel = 3' in create and '<h2>${t("create_run.title")}</h2>' in create


def test_simple_subview_h2_titles_keep_the_look_of_the_old_h3():
    # «.content h2» in app.css is more specific than «.ns-title», and «.row > h3» does not reach an h2: the h2 titles of the
    # simple sub-views and of the form opened from #new keep the size and the header row they had as h3.
    app = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    css = (STATIC_DIR / "new-session.css").read_text(encoding="utf-8")
    assert re.search(r"\.content h2 \{[^}]*font-size: var\(--fs-xl\)", app)
    assert re.search(r"\.row > h3 \{[^}]*flex: 1 1 10rem", app)
    title = re.search(r"\.content h2\.ns-title \{([^}]*)\}", css)
    assert title and "font-size: 1.75rem" in title.group(1) and "line-height: 1.25" in title.group(1)
    header = re.search(r"\.create-run > \.row > h2 \{([^}]*)\}", css)
    assert header and all(part in header.group(1) for part in ("flex: 1 1 10rem", "min-width: 0", "overflow-wrap: anywhere"))


def test_simple_subview_panels_stay_one_heading_level_below_the_h2():
    # Under an h2 title (simple) the panels use an h3 drawn like the old h4; under the h3 title (advanced, #runs) they keep h4.
    source = (JS / "new-session.js").read_text(encoding="utf-8")
    create = (JS / "create-run.js").read_text(encoding="utf-8")
    single = source[source.index("export function SingleSession("):source.index("function ReportCard(")]
    executor = source[source.index("function SingleExecutorSession("):source.index("export function NewSession(")]
    assert 'headingLevel=${currentMode() === "simple" ? 3 : 4}' in single
    assert '<h3 class="ns-panel-title ns-confirm-title" tabindex="-1" ref=${cardTitle}>${t("new_session.confirm_this_launch")}</h3>' in executor
    assert '<h4 class="ns-confirm-title" tabindex="-1" ref=${cardTitle}>${t("new_session.confirm_this_launch")}</h4>' in executor
    # GUI5-T39a: in simple mode the chat is the tracking, so the tracking title is only the advanced card's h4.
    assert '<h3 class="ns-panel-title">${t("new_session.task_tracking")}</h3>' not in executor
    assert '${!simple && html`<h4>${t("new_session.task_tracking")}</h4>`}' in executor
    preview = create[create.index("export function PreviewPanel("):create.index("export function CreateRun(")]
    assert "headingLevel = 4" in preview and '<h3 id="preview-title" class="ns-panel-title">' in preview
    assert '<h4 id="preview-title">' in preview and "headingLevel=${headingLevel + 1}" in create
    runs = (JS / "runs.js").read_text(encoding="utf-8")
    assert "<${CreateRun}" in runs and "headingLevel" not in runs        # #runs keeps the h3 title and the h4 preview
    css = (STATIC_DIR / "new-session.css").read_text(encoding="utf-8")
    rule = re.search(r"\.panel > h3\.ns-panel-title \{([^}]*)\}", css)
    assert rule and "margin: 0 0 8px" in rule.group(1) and "font-size: 1em" in rule.group(1)


def test_sidebar_uses_the_unnamed_area_label_for_simple_navigation():
    source = (JS / "sidebar.js").read_text(encoding="utf-8")
    row = source[source.index("function OfficeRow"):source.index("export function Sidebar")]
    assert 'mode === "simple" ? t("new_session.unnamed_area") : area.id' in row
    assert '<span class="side-title">${name}</span>' in row
    assert 't("shell.new_in", { name })' in row
    assert 'plan=${hasFloorPlan} mode=${mode}' in source


def test_gui_mode_has_no_local_storage():
    source = read("gui-mode.js")
    assert "localStorage" not in source and "sessionStorage" not in source and "indexedDB" not in source


def test_the_six_extensions_declare_simple_and_the_built_ins_say_their_mode():
    for name in SIX:
        source = (STATIC_DIR / "extensions" / name / "index.js").read_text(encoding="utf-8")
        call = re.search(r"registerView\(\{(.*?)\}\);", source, re.S)[1]
        assert re.search(r'\bmode:\s*"simple"', call), name
    modes = {section["id"]: section["mode"] for section in real_sections()}
    assert {key for key, value in modes.items() if value == "simple"} == {"sessions", "usage", "customize", "packages", "start"}
    assert {key for key, value in modes.items() if value == "advanced"} == {"runs", "evaluation", "teams", "plans", "map"}
    assert 'mode: view.mode' in read("main.js")   # the registered views carry their mode into the sections


def test_the_wiring_reads_the_mode_from_the_server_and_follows_it():
    main = read("main.js")
    assert "setCurrentMode(s.mode)" in main and "onModeChange(setMode)" in main
    assert "mode=${mode}" in main
    sidebar = read("sidebar.js")
    assert "writeHelpMode(true)" in sidebar and 'helpFor("shell.help_mode", { scope: "more" })' in sidebar
    assert "runItems(data.runs, mode)" in sidebar and "navigationSections(" in sidebar and "pinned, mode, inStartSidebar(start.status))" in sidebar
    customize = read("customize.js")
    assert 'helpFor("customize.advanced_mode")' in customize and 'topic="customize.advanced_mode"' in customize
    assert 'saveMode(token, event.target.checked ? "advanced" : "simple")' in customize


def test_the_help_texts_exist_and_the_css_block_is_marked():
    text = read("help-text.js")
    for key in ("customize.advanced_mode", "shell.advanced_only"):
        assert f'"{key}": {{' in text
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    block = css[css.index("/* SIM-T02 */"):]
    assert ".advanced-only" in block and "style=" not in block and "url(" not in block


@needs_node
def test_simple_sidebar_invites_to_choose_a_folder_instead_of_naming_the_roots_setting():
    # GUI5-T27 (fault 1b): with no session roots and no sessions, the simple sidebar never shows the internal setting
    # gui_session_roots; it invites to choose a project folder in «New session». Advanced mode keeps its technical note.
    from tests.test_gui9_launch import DOM_PRELUDE

    script = DOM_PRELUDE + r"""
      document.addEventListener = () => {};
      document.removeEventListener = () => {};
      const { setCurrentMode } = await import(__GUI_MODE__);
      const { setLanguage } = await import(__I18N__);
      const { render, html } = await import(__PREACT__);
      const { Sidebar } = await import(__SIDEBAR__);
      const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
      globalThis.fetch = async (path) => {
        if (path.startsWith("/gui/api/sessions")) return reply({ sessions: [], next_cursor: null, warnings: [],
          hint: "Set gui_session_roots in the settings." });
        if (path.startsWith("/gui/api/runs")) return reply([]);
        if (path === "/gui/api/offices") return reply({ offices: [] });
        if (path === "/gui/api/projects") return reply([]);
        return reply({});
      };
      const out = {};
      for (const mode of ["simple", "advanced"]) for (const lang of ["en", "es"]) {
        setLanguage(lang);
        setCurrentMode(mode);
        location._hash = "#new";
        const root = document.createElement("div");
        render(html`<${Sidebar} token="fake" status="connected" route=${{ section: "new", id: null }} sections=${[]} mode=${mode} />`, root);
        await waitUntil(() => allElements(root).some((node) => mode === "simple" ? (node.localName === "p" && hasClass(node, "muted"))   // UX-T11: no summary line in simple mode
          : hasClass(node, "side-summary") && node.getAttribute("aria-busy") === "false"), 5000, mode + " " + lang);
        await new Promise((resolve) => setTimeout(resolve, 50));
        out[mode + "_" + lang] = allElements(root).filter((node) => node.localName === "p").map((node) => node.textContent);
        render(null, root);
      }
      process.stdout.write(JSON.stringify(out) + "\n", () => process.exit(0));
    """
    script = script.replace("__GUI_MODE__", uri("gui-mode.js")).replace("__I18N__", uri("i18n.js")) \
        .replace("__PREACT__", json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())) \
        .replace("__SIDEBAR__", uri("sidebar.js"))
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8",
                            cwd=STATIC_DIR, timeout=60)
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout)
    invite = {"en": "To see your Claude, Codex and Copilot sessions here, choose a project folder in “New chat”.",
              "es": "Para ver aquí tus sesiones de Claude, Codex y Copilot, elige una carpeta de proyecto en «Nuevo chat»."}
    for lang in ("en", "es"):
        simple = out[f"simple_{lang}"]
        assert invite[lang] in simple, simple
        assert not [text for text in simple if "gui_session_roots" in text], simple
        assert [text for text in out[f"advanced_{lang}"] if "gui_session_roots" in text], out[f"advanced_{lang}"]


def test_the_closed_list_of_advanced_routes_holds_every_advanced_section():
    advanced = {section["id"] for section in real_sections() if section["mode"] == "advanced"}
    assert advanced | {"tree"} == set(ADVANCED_ROUTES)
    assert len(set(ADVANCED_ROUTES)) == len(ADVANCED_ROUTES)


@needs_node
def test_simple_links_of_alerts_subagents_and_recent_conversations_never_lead_to_an_advanced_view():
    # GUI5-T29: a bounded check of the links three simple screens draw, not an audit of every view (GUI5-T31, S23): «Open run» of
    # «Document alerts» (alert-item.js), a framework step in the subagents panel of «Context» (subagents-panel.js) and the recent
    # conversations of «New session» (new-session.js, fault 1a of GUI5-T27). In simple mode none leads to ADVANCED_ROUTES, every
    # one opens a screen simple mode shows; in advanced mode the run links keep #runs, so nothing is lost.
    # GUI5-T32: «View folder tasks» of the chosen folder in «New session» (FolderSessions) leads to #tasks/<folder id>, a simple view.
    source = (JS / "new-session.js").read_text(encoding="utf-8")
    recent = re.search(r"^function RecentConversations\(\{ recent, simple \}\) \{[\s\S]*?^\}", source, re.M)
    assert recent is not None
    folder_start = re.search(r"^function FolderSessions\(\{ folder, state \}\) \{[\s\S]*?^\}", source, re.M)
    assert folder_start is not None
    folder = STATIC_DIR / "extensions" / "document_alerts"
    out = run_node("""
      import { html } from %s;
      import { setCurrentMode } from %s;
      import { routeHref, threadHref } from %s;
      import { setLanguage, t } from %s;
      import { AlertItem } from %s;
      import { childHref } from %s;
      await import(%s);   // the words of «Document alerts»
      const RecentConversations = new Function("html", "t", "threadHref", "routeHref", "statusInfo", "Help", "helpFor", "errorText",
        %s + "; return RecentConversations;")(html, t, threadHref, routeHref, () => ({ tone: "success", label: "Done" }),
        () => null, () => ({}), String);
      const FolderSessions = new Function("html", "t", "threadHref", "routeHref", "sessionStatusInfo", "Help", "helpFor",
        "isRegisteredView", %s + "; return FolderSessions;")(html, t, threadHref, routeHref, () => ({ label: "Idle" }),
        () => null, () => ({}), (id) => id === "tasks");
      // the links of a virtual tree; the «?» help has hooks and draws no link, so it is not called
      const hrefs = (node, found = []) => {
        if (Array.isArray(node)) { node.forEach((child) => hrefs(child, found)); return found; }
        if (!node || typeof node !== "object") return found;
        if (typeof node.type === "function") return node.type.name === "Help" ? found : hrefs(node.type(node.props), found);
        if (node.props && node.props.href) found.push(node.props.href);
        return hrefs(node.props && node.props.children, found);
      };
      setLanguage("en");
      const out = {};
      for (const mode of ["simple", "advanced"]) {
        setCurrentMode(mode);
        out[mode] = {
          alerts: hrefs(AlertItem({ alert: { id: 1, run_id: "run-7", state: "open", source: {} }, showRun: true })),
          subagents: [childHref({ source: "framework" }, "framework:run-7"),
                      childHref({ source: "claude", link_id: "claude:abc" }, "claude:abc")],
          recent: hrefs(RecentConversations({ recent: { runs: [{ id: "run-7", title: "First", status: "completed" }] },
                                              simple: mode === "simple" })),
          folder: hrefs(FolderSessions({ folder: { id: "fld-1", name: "site-web", path: "/projects/site-web" },
                                         state: { folderId: "fld-1", rows: [], error: null } })),
        };
      }
      console.log(JSON.stringify(out));
    """ % (json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri()), uri("gui-mode.js"), uri("route.js"),
           uri("i18n.js"), json.dumps((folder / "alert-item.js").as_uri()), uri("subagents-panel.js"),
           json.dumps((folder / "i18n.js").as_uri()), json.dumps(recent.group(0)), json.dumps(folder_start.group(0))))
    simple_screens = {section["id"] for section in real_sections() if section["mode"] == "simple"} | {"new"} | set(SIX)
    for origin, links in out["simple"].items():
        assert links, origin
        for href in links:
            section = href.removeprefix("#").split("/", 1)[0]
            assert section not in ADVANCED_ROUTES and section in simple_screens, (origin, href)
    assert out["simple"] == {"alerts": ["#new/run/run-7"], "subagents": ["#new/run/run-7", "#sessions/claude%3Aabc"],
                             "recent": ["#sessions", "#new/run/run-7"], "folder": ["#tasks/fld-1"]}
    assert out["advanced"] == {"alerts": ["#runs/run-7"], "subagents": ["#runs/run-7", "#sessions/claude%3Aabc"],
                               "recent": ["#runs", "#new/run/run-7"], "folder": ["#tasks/fld-1"]}
