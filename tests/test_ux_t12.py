# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T12: the page of a folder, ``#folder/<folder id>``. It opens from the folder's name in «Projects» (simple mode). It has the
folder's name, its permission, «+ New chat here» and a «⋯» menu; the tab «Chats» is always there, «Progress» only when the folder's
project name is the key of a board with at least one stage, and «Tasks» only when the folder has a task group. «Link a board»
saves the board's key as the folder's project name with one PATCH; «Remove the link» saves none. The board view and the tasks view
take an embedded mode; opened by their own routes they stay as they were. Names are invented; no real folder or token is used."""
from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from edge_gate import needs_edge
from multiagent.gui import STATIC_DIR
from tests.test_gui3_context_panel import _shell_dom_prelude
from tests.test_gui5_t36 import SERIALIZE, _run_edge
from tests.test_ux_t11 import BASIC, run_scene as run_sidebar

JS = STATIC_DIR / "js"
EXT = STATIC_DIR / "extensions"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

URIS = {
    "__PREACT__": STATIC_DIR / "vendor" / "htm-preact-standalone.module.js", "__I18N__": JS / "i18n.js", "__MODE__": JS / "gui-mode.js",
    "__ROUTE__": JS / "route.js", "__PAGE__": JS / "project-page.js", "__SHELL_STATE__": JS / "shell-state.js",
    "__PROJECT__": EXT / "project" / "index.js", "__TASKS__": EXT / "tasks" / "index.js", "__EXTENSIONS__": JS / "extensions.js",
}


def _script(body: str) -> str:
    for name, path in URIS.items():
        body = body.replace(name, json.dumps(path.as_uri()))
    return body


def run_node(body: str) -> dict:
    result = subprocess.run([NODE, "--input-type=module", "-e", _script(body)], capture_output=True, text=True, encoding="utf-8",
                            timeout=120, cwd=STATIC_DIR)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def _stamp(minute: int) -> str:
    return f"2026-12-10T09:{minute:02d}:00Z"


FOLDER = {"id": "f-alpha", "path": "D:/work/alpha", "name": "alpha", "permission": "read", "available": True, "project_name": None}
OTHER = {"id": "f-beta", "path": "D:/work/beta", "name": "beta", "permission": "write", "available": True, "project_name": None}


def session(sid: str, cwd: str, minute: int) -> dict:
    return {"id": sid, "source": "claude", "title": f"Chat {sid}", "status": "idle", "cwd": cwd, "created_at": _stamp(minute),
            "updated_at": _stamp(minute), "parent_id": None}


CHATS = [session("a1", "D:/work/alpha", 1), session("a2", "D:/work/alpha/sub", 2), session("a3", "D:/work/alpha", 3),
         session("b1", "D:/work/beta", 4)]


def stage(code: str, title: str) -> dict:
    return {"group_id": f"k1-{code}", "kind": "stage", "code": code, "title": title, "position": 1,
            "label": {"key": "todo", "text": "To do", "tone": "neutral"}, "authorized": True, "lifecycle_state": "open", "revision": 1,
            "phases": [], "planned_start": None, "planned_end": None, "closed_at": None, "counts": {}, "progress": {}, "tasks": []}


BOARD_ROW = {"id": "k1", "name": "k1", "title": "Board one", "archived": False, "stages": 2}
EMPTY_BOARD_ROW = {"id": "k0", "name": "k0", "title": "Board empty", "archived": False, "stages": 0}
BOARD = {"id": "k1", "name": "k1", "title": "Board one", "archived": False, "revision": 1, "visibility": "private", "progress": {},
         "counts": {}, "attention": {"reviews": [], "verifications": [], "mine": [], "blocked": []}, "activities": {},
         "stages": [stage("A", "Stage A"), stage("B", "Stage B")], "last_change": {"seq": 1}}
GROUP = {"id": "G1", "title": "Group one", "kind": "stage", "lifecycle_state": "open", "counts": {"review": 1}, "project_id": None,
         "label": {"key": "doing", "text": "Doing", "tone": "info"}}
TASK = {"id": "T-1", "title": "Change the page", "state": "submitted", "status": "submitted", "group_id": "G1", "revision": 3, "attempt": 1,
        "label": {"key": "review", "text": "Review", "tone": "warn"}, "result": {"summary": "Done."}, "reviews": []}

# The browser in Node: the fake DOM of the shell tests, a fake API that records every call, and the page drawn in a root.
SCENE = r"""
  const { render, html } = await import(__PREACT__);
  const { setLanguage } = await import(__I18N__);
  const { setCurrentMode } = await import(__MODE__);
  await import(__EXTENSIONS__);
  await import(__PROJECT__);
  await import(__TASKS__);
  const { ProjectPage } = await import(__PAGE__);
  const { readNewSessionFolder } = await import(__SHELL_STATE__);
  const DATA = __DATA__;
  const calls = [];
  const errors = [];
  console.error = (...args) => { errors.push(args.map(String).join(" ")); };
  const reply = (status, body) => ({ ok: status < 400, status, json: async () => body });
  globalThis.fetch = async (path, options = {}) => {
    const url = String(path);
    const method = options.method || "GET";
    const body = options.body ? JSON.parse(options.body) : undefined;
    calls.push({ method, path: url, body });
    if (url.startsWith("/gui/api/project-folders/") && method === "PATCH") {
      const id = decodeURIComponent(url.split("/").pop());
      const row = DATA.folders.find((item) => item.id === id);
      Object.assign(row, body);
      return reply(200, { folder: row });
    }
    if (url === "/gui/api/project-folders") return reply(200, { folders: DATA.folders });
    if (url.startsWith("/gui/api/sessions")) return reply(200, { sessions: DATA.sessions, hint: null });
    if (url.startsWith("/gui/api/runs")) return reply(200, []);
    if (url.startsWith("/gui/api/executors/launches")) return reply(200, { launches: [] });
    if (url === "/gui/api/projects") return reply(200, { projects: DATA.boards });
    if (url.startsWith("/gui/api/projects/") && url.endsWith("/costs")) return reply(404, { detail: "none" });
    if (url.startsWith("/gui/api/projects/")) return reply(200, DATA.board);
    if (url.startsWith("/gui/api/stream")) return reply(404, { detail: "none" });
    if (url.startsWith("/gui/api/task-groups")) return reply(200, { groups: DATA.groups });
    if (url.startsWith("/gui/api/tasks?")) return reply(200, { tasks: DATA.tasks });
    if (url.startsWith("/gui/api/tasks/")) return reply(200, DATA.task);
    if (url.startsWith("/gui/api/")) return reply(200, {});
    throw new Error("Unexpected call: " + url);
  };
  const root = document.createElement("div");
  document.body.appendChild(root);
  const all = (scope = root) => allElements(scope);
  const byClass = (name, scope = root) => all(scope).filter((node) => hasClass(node, name));
  const one = (name, scope = root) => byClass(name, scope)[0] || null;
  const text = (node) => node ? node.textContent.replace(/\s+/g, " ").trim() : null;
  const click = (node) => node.emit("click", { target: node, currentTarget: node });
  const pause = (ms = 40) => new Promise((resolve) => setTimeout(resolve, ms));
  const tabs = () => byClass("tab").map(text);
  const tabButton = (label) => byClass("tab").find((node) => text(node) === label);
  const button = (label) => all().find((node) => node.localName === "button" && text(node) === label);
  const patches = () => calls.filter((call) => call.method === "PATCH");
  const mount = async (id = "f-alpha", { lang = "en", mode = "simple" } = {}) => {
    setLanguage(lang);
    setCurrentMode(mode);
    render(html`<${ProjectPage} token="fake" folderId=${id} />`, root);
    await waitUntil(() => Boolean(one("project-page-head")) || Boolean(one("project-page-missing")), 5000, "the page");
    await pause(80);
  };
"""


def run_page(steps: str, *, folders=None, boards=None, board=None, groups=None, tasks=None, task=None, sessions=None) -> dict:
    data = {"folders": [dict(FOLDER), dict(OTHER)] if folders is None else folders, "sessions": CHATS if sessions is None else sessions,
            "boards": [BOARD_ROW, EMPTY_BOARD_ROW] if boards is None else boards, "board": board or BOARD,
            "groups": groups or [], "tasks": tasks or [], "task": task or TASK}
    body = SCENE.replace("__DATA__", json.dumps(data))
    return run_node(_shell_dom_prelude() + body + steps + "\n  render(null, root);\n")


# --- the route, the model and the sidebar link --------------------------------------------------------------------------------

@needs_node
def test_the_folder_route_is_a_section_with_an_id_and_extensions_cannot_take_it():
    out = run_node(r"""
      const route = await import(__ROUTE__);
      const extensions = await import(__EXTENSIONS__);
      let refused = "";
      try { extensions.registerView({ id: "folder", owner: "x", label: "X", group: "more", icon: "dot", order: 1, mode: "simple", component: () => null }); }
      catch (error) { refused = String(error.message); }
      console.log(JSON.stringify({ parsed: route.parseRoute("#folder/f%20one"), bare: route.parseRoute("#folder"), href: route.routeHref(route.FOLDER_SECTION, "f one"),
        reserved: extensions.RESERVED_SECTIONS.includes("folder"), refused }));
    """)
    assert out["parsed"] == {"section": "folder", "id": "f one"} and out["bare"] == {"section": "folder", "id": None}
    assert out["href"] == "#folder/f%20one" and out["reserved"] is True and "built-in screen" in out["refused"]


@needs_node
def test_a_group_is_matched_to_its_folder_by_name_and_a_loose_group_has_none():
    out = run_node(r"""
      const { folderIdOfGroup } = await import(__PAGE__);
      const folders = [{ id: "f1", name: "Alpha" }, { id: "f2", name: "Árbol" }];
      console.log(JSON.stringify([folderIdOfGroup({ name: "alpha" }, folders), folderIdOfGroup({ name: "ARBOL" }, folders),
        folderIdOfGroup({ name: "elsewhere" }, folders), folderIdOfGroup({ name: "" }, folders), folderIdOfGroup(null, null)]));
    """)
    assert out == ["f1", "f2", "", "", ""]


@needs_node
def test_a_group_name_of_a_registered_folder_opens_its_page_and_one_with_no_folder_opens_new_chat():
    data = {**BASIC, "sessions": BASIC["sessions"] + [{"id": "x1", "source": "claude", "title": "Chat x1", "status": "idle",
            "cwd": "D:/elsewhere/tool", "created_at": "2026-12-10T09:30:00Z", "updated_at": "2026-12-10T09:30:00Z", "parent_id": None}]}
    out = run_sidebar(r"""
  await settle();
  console.log(JSON.stringify(byClass("side-group").map((group) => [text(one("side-group-name", group)), one("side-group-name", group).getAttribute("href")])));
""", data=data)
    assert sorted(map(tuple, out)) == [("alpha", "#folder/f-alpha"), ("beta", "#folder/f-beta"), ("tool", "#new")]


# --- criteria 1 to 5 and 7: the page ------------------------------------------------------------------------------------------

@needs_node
def test_a_folder_with_three_chats_shows_chats_with_three_rows_and_no_progress_or_tasks_tab():
    out = run_page(r"""
  await mount();
  const rows = byClass("project-page-chat");
  console.log(JSON.stringify({ tabs: tabs(), title: text(one("project-page-title")), meta: text(one("project-page-meta")),
    hrefs: rows.map((row) => row.getAttribute("href")), titles: rows.map((row) => text(one("side-title", row))),
    primary: byClass("btn").filter((node) => !hasClass(node, "secondary") && !hasClass(node, "tab")).map(text),
    selected: byClass("tab").map((node) => node.getAttribute("aria-selected")), errors }));
""")
    assert out["tabs"] == ["Chats"] and out["selected"] == ["true"]
    assert out["title"] == "alpha" and out["meta"] == "Read only"
    assert out["hrefs"] == ["#sessions/a3", "#sessions/a2", "#sessions/a1"]          # newest first; the chat of beta is not here
    assert out["titles"] == ["Chat a3", "Chat a2", "Chat a1"]
    assert out["primary"] == ["+ New chat here"]                                      # the one primary button
    assert out["errors"] == []


@needs_node
@pytest.mark.parametrize(("lang", "chats", "progress", "tasks"), [("en", "Chats", "Progress", "Tasks"), ("es", "Chats", "Avance", "Tareas")])
def test_with_a_board_of_two_stages_and_a_task_group_the_three_tabs_show_and_the_board_has_no_selector(lang, chats, progress, tasks):
    folder = {**FOLDER, "project_name": "k1"}
    out = run_page(r"""
  await mount("f-alpha", { lang: __LANG__ });
  const names = tabs();
  click(tabButton(__PROGRESS__));
  await waitUntil(() => byClass("project-table").length > 0, 5000, "the stages of the board");
  const board = { text: text(one("tab-panel")), select: Boolean(document.getElementById("project-select")), picker: Boolean(one("project-picker")),
    newEntry: Boolean(one("project-new-entry")), stageButton: Boolean(one("project-stage-entry")), embedded: Boolean(one("project-embedded")),
    gets: calls.filter((call) => call.path.startsWith("/gui/api/projects")).map((call) => call.path) };
  click(tabButton(__TASKS__));
  await waitUntil(() => byClass("tasks-group").length > 0, 5000, "the task group");
  const tasksTab = { scope: Boolean(one("tasks-scope")), groups: byClass("tasks-group-title").map(text),
    gets: calls.filter((call) => call.path.startsWith("/gui/api/task-groups")).map((call) => call.path) };
  console.log(JSON.stringify({ names, board, tasksTab, errors }));
""".replace("__LANG__", json.dumps(lang)).replace("__PROGRESS__", json.dumps(progress)).replace("__TASKS__", json.dumps(tasks)),
        folders=[folder, dict(OTHER)], groups=[GROUP], tasks=[TASK])
    assert out["names"] == [chats, progress, tasks]
    assert "Stage A" in out["board"]["text"] and "Stage B" in out["board"]["text"]            # the two stages of the board
    assert out["board"]["select"] is False and out["board"]["picker"] is False and out["board"]["newEntry"] is False
    assert out["board"]["stageButton"] is True and out["board"]["embedded"] is True            # «Add a stage» stays
    assert out["board"]["gets"].count("/gui/api/projects") == 1 and "/gui/api/projects/k1" in out["board"]["gets"]   # the page read the list once; the board did not
    assert out["tasksTab"]["scope"] is False and out["tasksTab"]["groups"] == ["Group one"]
    assert out["tasksTab"]["gets"] == ["/gui/api/task-groups?folder_id=f-alpha", "/gui/api/task-groups?folder_id=f-alpha"]   # the page's and the tab's
    assert out["errors"] == []


@needs_node
def test_a_project_name_that_is_not_a_board_with_a_stage_shows_no_progress_tab():
    out = {}
    for name in ("k0", "nothing", "  "):
        out[name] = run_page(r"""
  await mount();
  console.log(JSON.stringify({ tabs: tabs(), errors }));
""", folders=[{**FOLDER, "project_name": name}, dict(OTHER)])
    assert all(value == {"tabs": ["Chats"], "errors": []} for value in out.values()), out          # no stage, no board, a blank name


@needs_node
def test_approve_in_the_tasks_tab_still_asks_for_the_confirmation_before_sending_anything():
    out = run_page(r"""
  await mount();
  click(tabButton("Tasks"));
  await waitUntil(() => byClass("tasks-group").length > 0, 5000, "the group");
  await waitUntil(() => byClass("tasks-task").length > 0, 5000, "the task");
  click(byClass("tasks-task")[0]);
  await waitUntil(() => Boolean(one("tasks-approve")), 5000, "the review buttons");
  click(one("tasks-approve"));
  await waitUntil(() => Boolean(one("tasks-confirm")), 5000, "the question");
  console.log(JSON.stringify({ question: text(one("tasks-confirm")), posts: calls.filter((call) => call.method === "POST").length,
    askChanges: Boolean(one("tasks-ask-changes")), errors }));
""", groups=[GROUP], tasks=[TASK])
    assert out["posts"] == 0 and out["askChanges"] is True and out["question"] and out["errors"] == []


@needs_node
def test_link_a_board_makes_one_patch_with_its_key_and_remove_the_link_makes_one_with_null():
    out = run_page(r"""
  await mount();
  click(one("project-page-more-btn"));
  await pause(30);
  const menu = { open: Boolean(one("project-page-menu")), entries: byClass("project-page-menu")[0] ? all(one("project-page-menu")).filter((n) => n.localName === "button" && !n.className.includes("help-toggle")).map(text) : [],
    unlinkDisabled: one("project-page-unlink").disabled, aria: one("project-page-more-btn").getAttribute("aria-label"), note: text(one("muted", one("project-page-menu"))) };
  click(button("Link a board"));
  await pause(30);
  const boards = byClass("project-page-board").map(text);
  click(byClass("project-page-board")[0]);
  await waitUntil(() => tabs().length === 2, 5000, "the progress tab");
  const linked = { patches: patches().map((call) => [call.path, call.body]), tabs: tabs(), menuClosed: !one("project-page-menu") };
  click(one("project-page-more-btn"));
  await pause(30);
  const unlinkEnabled = !one("project-page-unlink").disabled;
  click(one("project-page-unlink"));
  await waitUntil(() => tabs().length === 1, 5000, "the progress tab gone");
  console.log(JSON.stringify({ menu, boards, linked, unlinkEnabled, after: patches().map((call) => [call.path, call.body]), tabs: tabs(), errors }));
""")
    assert out["menu"]["open"] is True and out["menu"]["entries"] == ["Link a board", "Remove the link"]
    assert out["menu"]["unlinkDisabled"] is True and out["menu"]["aria"] == "More about this folder" and "project name" in out["menu"]["note"]
    assert out["boards"] == ["Board one", "Board empty"]
    assert out["linked"]["patches"] == [["/gui/api/project-folders/f-alpha", {"project_name": "k1"}]]      # one PATCH, nothing else in it
    assert out["linked"]["tabs"] == ["Chats", "Progress"] and out["linked"]["menuClosed"] is True
    assert out["unlinkEnabled"] is True
    assert out["after"] == [["/gui/api/project-folders/f-alpha", {"project_name": "k1"}], ["/gui/api/project-folders/f-alpha", {"project_name": None}]]
    assert out["tabs"] == ["Chats"] and out["errors"] == []


@needs_node
def test_a_failed_link_says_so_and_changes_nothing_and_no_board_says_there_is_none():
    out = run_page(r"""
  const fetched = globalThis.fetch;
  globalThis.fetch = async (path, options = {}) => (options.method === "PATCH" ? reply(500, { detail: "no" }) : fetched(path, options));
  await mount();
  click(one("project-page-more-btn"));
  await pause(30);
  click(button("Link a board"));
  await pause(30);
  click(byClass("project-page-board")[0]);
  await waitUntil(() => Boolean(one("message")), 5000, "the error");
  console.log(JSON.stringify({ alert: text(one("message")), tabs: tabs() }));
""")
    assert out == {"alert": "The link could not be saved.", "tabs": ["Chats"]}
    none = run_page(r"""
  await mount();
  click(one("project-page-more-btn"));
  await pause(30);
  click(button("Link a board"));
  await pause(30);
  console.log(JSON.stringify({ boards: byClass("project-page-board").length, none: text(one("project-page-no-boards")) }));
""", boards=[])
    assert none == {"boards": 0, "none": "There are no boards to link yet."}


@needs_node
def test_new_chat_here_opens_new_chat_with_this_folder_remembered_for_the_chip():
    out = run_page(r"""
  location.hash = "#folder/f-alpha";
  await mount();
  click(button("+ New chat here"));
  console.log(JSON.stringify({ hash: location.hash, folder: readNewSessionFolder() }));
""")
    assert out == {"hash": "#new", "folder": "f-alpha"}


@needs_node
@pytest.mark.parametrize(("lang", "message", "link"), [("en", "This folder was not found.", "New chat"), ("es", "No se encontró esta carpeta.", "Nuevo chat")])
def test_a_folder_that_does_not_exist_says_so_with_a_link_to_new_chat_and_no_console_errors(lang, message, link):
    out = run_page(r"""
  await mount("f-gone", { lang: __LANG__ });
  const anchor = all().find((node) => node.localName === "a");
  console.log(JSON.stringify({ message: text(one("project-page-missing")), link: text(anchor), href: anchor.getAttribute("href"),
    role: one("project-page-missing").getAttribute("role"), tabs: tabs(), errors }));
""".replace("__LANG__", json.dumps(lang)))
    assert out == {"message": message, "link": link, "href": "#new", "role": "alert", "tabs": [], "errors": []}


# --- criterion 6: the views opened by their own routes ---------------------------------------------------------------------------

@needs_node
def test_the_board_and_tasks_views_opened_by_their_own_routes_keep_their_selector_header_and_buttons():
    out = run_page(r"""
  const { ProjectView } = await import(__PROJECT__);
  const { TasksView } = await import(__TASKS__);
  render(html`<${ProjectView} token="fake" route=${{ section: "project", id: "k1" }} />`, root);
  await waitUntil(() => byClass("project-table").length > 0, 5000, "the board");
  const board = { select: Boolean(document.getElementById("project-select")), picker: Boolean(one("project-picker")),
    newEntry: Boolean(one("project-new-entry")), stage: Boolean(one("project-stage-entry")), embedded: Boolean(one("project-embedded")),
    options: all().filter((node) => node.localName === "option").map((node) => node.value) };
  render(html`<${TasksView} token="fake" route=${{ section: "tasks", id: "f-alpha" }} />`, root);
  await waitUntil(() => byClass("tasks-group").length > 0, 5000, "the groups");
  const tasks = { scope: text(one("tasks-scope-text")), all: Boolean(one("tasks-all")), refresh: Boolean(one("tasks-refresh")) };
  console.log(JSON.stringify({ board, tasks, errors }));
""", groups=[GROUP], tasks=[TASK])
    assert out["board"] == {"select": True, "picker": True, "newEntry": True, "stage": True, "embedded": False, "options": ["k1", "k0"]}
    assert out["tasks"]["scope"] and out["tasks"]["all"] is True and out["tasks"]["refresh"] is True and out["errors"] == []


def test_the_route_main_and_sidebar_change_only_where_the_card_says_and_the_help_texts_exist_in_both_languages():
    main = (JS / "main.js").read_text(encoding="utf-8")
    assert "FOLDER_SECTION" in main and "ProjectPage" in main and "folderPage" in main
    sidebar = (JS / "sidebar.js").read_text(encoding="utf-8")
    assert "group.folderId" in sidebar and "routeHref(FOLDER_SECTION, folderId)" in sidebar   # GUI5-T48: by id, not by name
    keys = ["folder_page", "folder_tab_chats", "folder_tab_progress", "folder_tab_tasks", "new_chat_here", "link_board", "unlink_board",
            "folder_more"]
    for language in ("en", "es"):
        source = (STATIC_DIR / "i18n" / language / "shell.js").read_text(encoding="utf-8")
        for key in keys:
            assert f'"shell.{key}":' in source, (language, key)
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    start = css.index("/* UX-T12")
    end = css.find("\n/* ", start + 1)
    added = css[start:end if end != -1 else len(css)]  # only the UX-T12 block; later cards add their own
    selectors = [line.split("{")[0].strip() for line in added.splitlines() if "{" in line and not line.startswith(("/*", " "))]
    assert selectors and all(selector.startswith(".project-page") for selector in selectors), selectors


# --- criterion 8: 390 px, in Edge ---------------------------------------------------------------------------------------------

MEASURE = r"""(() => {
  const box = (el) => el.getBoundingClientRect();
  const page = document.querySelector(".project-page");
  const p = box(page);
  const inside = [...page.querySelectorAll(".project-page-head *, .tabs, .tab, .project-page-menu *, .project-page-chat")]
    .filter((el) => el.getClientRects().length > 0)
    .every((el) => { const r = box(el); return r.left >= p.left - 0.5 && r.right <= p.right + 0.5; });
  const targets = [...page.querySelectorAll(".project-page-new, .project-page-more-btn, .tab, .project-page-link, .project-page-board, .project-page-unlink")]
    .filter((el) => el.getClientRects().length > 0);
  return { tabs: page.querySelectorAll(".tab").length, chats: page.querySelectorAll(".project-page-chat").length, inside,
    pageScroll: document.documentElement.scrollWidth - innerWidth, panelScroll: page.scrollWidth - page.clientWidth,
    minTarget: Math.min(...targets.map((el) => box(el).height)), width: p.width };
})()"""


@needs_node
@needs_edge
def test_the_header_the_menu_and_the_tabs_fit_a_390_px_screen_without_horizontal_overflow_in_edge(tmp_path):
    long_name = "a-very-long-folder-name-that-must-wrap-inside-the-page-instead-of-pushing-it-wider"
    folder = {**FOLDER, "path": f"D:/work/{long_name}", "name": long_name, "project_name": "k1", "permission": "write"}
    sessions = [session(f"a{i}", f"D:/work/{long_name}", i) for i in range(1, 5)]
    pages = {}
    for lang in ("en", "es"):
        out = run_page(SERIALIZE + r"""
  await mount("f-alpha", { lang: __LANG__ });
  click(one("project-page-more-btn"));
  await pause(30);
  click(button(__LINK__));
  await pause(30);
  console.log(JSON.stringify({ html: root.childNodes.map(toHtml).join("") }));
""".replace("__LANG__", json.dumps(lang)).replace("__LINK__", json.dumps("Link a board" if lang == "en" else "Vincular un tablero")),
            folders=[folder, dict(OTHER)], sessions=sessions, groups=[GROUP], tasks=[TASK])
        pages[lang] = out["html"]
    stored = tmp_path / "pages.json"
    stored.write_text(json.dumps(pages), encoding="utf-8")
    body = f"""
      const pages = JSON.parse(readFileSync({json.dumps(str(stored))}, "utf8"));
      for (const name of Object.keys(pages)) {{
        await resize(390, 844);
        await load(pages[name], ".project-page");
        cases.push({{ name, ...(await evaluate({json.dumps(MEASURE)})) }});
      }}
    """
    cases = _run_edge(body, tmp_path)
    assert len(cases) == 2
    for case in cases:
        assert case["tabs"] == 3 and case["chats"] == 4, case
        assert case["inside"] and case["pageScroll"] <= 0 and case["panelScroll"] <= 0, case
        assert case["minTarget"] >= 44, case
