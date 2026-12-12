# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T11: in simple mode the history is read by project. «Projects» has one group per folder (its last three chats, then «See N
more»), «Recent» has the chats that sit in no folder with «See all» at the end, and «Boards» (the boards of the project
extension) is folded at the bottom and only there when there is a board. No «Sessions» header, no «Activities» switch and no
summary line in simple mode; advanced mode keeps them. Every row opens a chat, never the advanced run list. The «+» of
«Projects» opens «New chat» and asks the folder button for focus. Names and titles are invented; no real folder is used."""
from __future__ import annotations

import json
import shutil

import pytest

from edge_gate import needs_edge
from tests.test_gui3_context_panel import _shell_dom_prelude
from tests.test_gui5_t36 import SERIALIZE, _run_edge
from tests.test_ux_t01a import NODE, SCENE, run_node

needs_node = pytest.mark.skipif(NODE is None or shutil.which("node") is None, reason="node is not installed")

NOW = "2026-12-10T10:00:00Z"
FOLDERS = [{"id": "f-alpha", "path": "D:/work/alpha", "name": "alpha"}, {"id": "f-beta", "path": "D:/work/beta", "name": "beta"}]


def _stamp(minute: int) -> str:
    return f"2026-12-10T09:{minute:02d}:00Z"


def session(sid: str, cwd: str, minute: int) -> dict:
    return {"id": sid, "source": "claude", "title": f"Chat {sid}", "status": "idle", "cwd": cwd, "created_at": _stamp(minute),
            "updated_at": _stamp(minute), "parent_id": None}


def launch(task: str, folder: str | None, minute: int) -> dict:
    return {"task_id": "gui-executor-" + task * 32, "title": f"Launch {task}", "state": "running", "status": "running",
            "folder_id": folder, "executor_id": "codex_cli", "created_at": _stamp(minute), "updated_at": _stamp(minute)}


def run(rid: str, project: str | None, minute: int) -> dict:
    return {"id": rid, "workflow_id": f"wf-{rid}", "status": "completed", "project_name": project, "created_at": _stamp(minute),
            "updated_at": _stamp(minute)}


# Two folders with one chat each, and two chats with no folder (a launch and a run).
BASIC = {"sessions": [session("a1", "D:/work/alpha", 5), session("b1", "D:/work/beta", 6)],
         "launches": [launch("c", None, 7)], "runs": [run("r9", None, 8)], "boards": []}


def run_scene(steps: str, *, data: dict | None = None, mode: str = "simple", lang: str = "en", narrow: bool = False) -> dict:
    data = {"sessions": [], "launches": [], "runs": [], "boards": [], **(data or {})}
    body = (SCENE.replace("__LANG__", json.dumps(lang)).replace("__GUI_MODE__", json.dumps(mode))
            .replace("__CONNECTIONS__", json.dumps({"connections": []})).replace("__PENDING__", "[]")
            .replace("__START__", json.dumps({"all_done": True, "pending": []})).replace("__STORED__", "[]")
            .replace("__NARROW__", json.dumps(narrow))
            .replace("json({ sessions: [], hint: null })", "json({ sessions: DATA.sessions, hint: null })")
            .replace("json({ launches: [] })", "json({ launches: DATA.launches })")
            .replace('json({ folders: [] })', "json({ folders: FOLDERS })")
            .replace('url.startsWith("/gui/api/runs")) return json([])', 'url.startsWith("/gui/api/runs")) return json(DATA.runs)')
            .replace('json({ projects: [{ id: "p1", name: "Project one" }] })', "json({ projects: DATA.boards })"))
    prelude = f"  const DATA = {json.dumps(data)};\n  const FOLDERS = {json.dumps(FOLDERS)};\n"
    return run_node(_shell_dom_prelude() + prelude + body + r"""
  const section = (id) => byClass("side-section").find((node) => node.getAttribute("data-section") === id) || null;
  const settle = async () => { draw(__MODE_NAME__); await pause(300); };
  const hist = () => ({
    sections: byClass("side-section").map((node) => node.getAttribute("data-section")),
    groups: byClass("side-group").map((group) => ({ name: text(one("side-group-name", group)),
      hrefs: byClass("side-item", group).map((link) => link.getAttribute("href")),
      titles: byClass("side-title", group).map(text),
      more: controls(group).filter((node) => hasClass(node, "show-list-more")).map(text) })),
    recent: section("recent") ? byClass("side-item", section("recent")).map((link) => link.getAttribute("href")) : null,
    recentTitles: section("recent") ? byClass("side-title", section("recent")).map(text) : null,
    seeAll: section("recent") ? controls(section("recent")).filter((node) => hasClass(node, "side-see-all")).map(text) : null,
    activities: Boolean(one("side-activities")), sessionsHead: Boolean(one("side-sessions-head")), summary: Boolean(one("side-summary")),
    scrollText: text(one("side-scroll")),
    headings: byClass("side-section").map((node) => text(one("side-section-toggle", node))),
  });
""".replace("__MODE_NAME__", json.dumps(mode)) + steps + "\n  render(null, root);\n")


# --- the model ----------------------------------------------------------------------------------------------------------------

@needs_node
def test_the_model_splits_folder_groups_from_the_chats_with_no_folder_and_routes_every_kind_to_a_chat():
    out = run_node(r"""
      const { setLanguage } = await import(__I18N__);
      setLanguage("en");
      const m = await import(__MODEL__);
      const folders = [{ id: "f", path: "D:/work/alpha", name: "alpha" }];
      const items = [
        ...m.sessionItems([{ id: "s1", source: "claude", status: "idle", cwd: "D:/work/alpha/sub", updated_at: "2026-12-10T09:01:00Z" },
                           { id: "s2", source: "claude", status: "idle", cwd: "D:/elsewhere/tool", updated_at: "2026-12-10T09:02:00Z" }], { folders }),
        ...m.launchItems([{ task_id: "gui-executor-" + "a".repeat(32), status: "running", folder_id: "f", updated_at: "2026-12-10T09:03:00Z" },
                          { task_id: "gui-executor-" + "b".repeat(32), status: "running", folder_id: null, updated_at: "2026-12-10T09:04:00Z" }], folders),
        ...m.runItems([{ id: "r1", status: "completed", project_name: "", updated_at: "2026-12-10T09:05:00Z" }], "simple"),
      ];
      const groups = m.buildGroups(items);
      const split = m.splitHistory(groups);
      console.log(JSON.stringify({
        all: groups.map((g) => [g.name, g.unfiled]), folders: split.folders.map((g) => g.name),
        recent: split.recent.map((item) => item.kind + ":" + item.route.join("/").slice(0, 16)),
        none: m.splitHistory(undefined),
        routes: [m.chatRoute({ route: ["new/exec", "x"] }), m.chatRoute({ route: ["new/run", "r"] }), m.chatRoute({ route: ["sessions", "s"] }),
                 m.chatRoute({ route: ["runs", "r2"], key: "run:r2" }), m.chatRoute({ route: ["thing", "q"], key: "thing:q9" }),
                 m.chatRoute({ route: ["project", "p"], key: "activity:a1" })],
      }));
    """)
    assert out["folders"] == ["alpha", "tool"]                         # «tool» is a session in a folder that is not registered: its group stays
    assert [name for name, unfiled in out["all"] if unfiled] == ["No project"]
    assert out["recent"] == ["run:new/run/r1", "launch:new/exec/gui-exe"]   # newest first; the launch with no folder and the run with no project
    assert out["none"] == {"folders": [], "recent": []}
    assert out["routes"] == [["new/exec", "x"], ["new/run", "r"], ["sessions", "s"], ["new/run", "r2"], ["sessions", "q9"], ["sessions", "a1"]]


@needs_node
def test_the_folder_button_gets_the_focus_when_it_appears_and_the_search_gives_up_after_its_tries():
    out = run_node(r"""
      const m = await import(__MODEL__);
      const calls = [];
      let present = false;
      const chip = { focus() { calls.push("focus"); } };
      const doc = { querySelector: (selector) => (selector === m.FOLDER_CHIP && present ? chip : null) };
      const later = [];
      const schedule = (fn) => later.push(fn);
      const first = m.focusFolderChip(doc, schedule, 3);       // not drawn yet: it asks again later
      present = true;
      later.shift()();                                          // drawn now
      const never = { querySelector: () => null };
      let waits = 0;
      const again = (fn) => { waits += 1; fn(); };
      const gave = m.focusFolderChip(never, again, 3);
      console.log(JSON.stringify({ first, calls, waits, gave, noDoc: m.focusFolderChip(null), selector: m.FOLDER_CHIP }));
    """)
    assert out == {"first": False, "calls": ["focus"], "waits": 3, "gave": False, "noDoc": False, "selector": ".ns-folder-btn"}


# --- criteria 1, 3, 4, 5, 6 and 7: the DOM -----------------------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize(("lang", "projects", "recent", "see_all"), [("en", "Projects", "Recent", "See all"),
                                                                    ("es", "Proyectos", "Recientes", "Ver todo")])
def test_two_folders_and_two_loose_chats_make_projects_with_two_groups_and_recent_with_two_rows(lang, projects, recent, see_all):
    out = run_scene("await settle();\n  console.log(JSON.stringify(hist()));", data=BASIC, lang=lang)
    assert out["sections"] == ["folders", "recent"]                    # no board: no «Boards» section (criterion 5)
    assert [name.split(" | ")[0].strip("▾▸ ") for name in out["headings"]] == [projects, recent]
    assert [group["name"] for group in out["groups"]] == ["beta", "alpha"]       # the one that moved last first
    assert len(out["recent"]) == 2 and out["seeAll"] == [see_all]
    assert "No project" not in out["scrollText"] and "Sin proyecto" not in out["scrollText"]


@needs_node
def test_a_group_of_five_shows_three_and_see_two_more_shows_the_other_two():
    data = {"sessions": [session(f"a{i}", "D:/work/alpha", i) for i in range(1, 6)], "launches": [], "runs": [], "boards": []}
    out = run_scene(r"""
  await settle();
  const before = hist().groups[0];
  const more = controls(one("side-group")).find((node) => hasClass(node, "show-list-more"));
  click(more);
  await pause(80);
  const after = hist().groups[0];
  console.log(JSON.stringify({ before, after }));
""", data=data)
    assert [len(out["before"]["hrefs"]), out["before"]["more"]] == [3, ["See 2 more"]]
    assert out["before"]["titles"][0].startswith("Chat a5")            # newest first
    assert [len(out["after"]["hrefs"]), out["after"]["more"]] == [5, ["Show fewer"]]


@needs_node
def test_simple_mode_has_no_sessions_header_no_activities_switch_and_no_summary_and_advanced_keeps_them():
    simple = run_scene("await settle();\n  console.log(JSON.stringify(hist()));", data=BASIC)
    assert (simple["activities"], simple["sessionsHead"], simple["summary"]) == (False, False, False)
    assert "Sessions" not in simple["scrollText"] and "Activities" not in simple["scrollText"]
    advanced = run_scene("await settle();\n  console.log(JSON.stringify(hist()));", data=BASIC, mode="advanced")
    assert (advanced["activities"], advanced["sessionsHead"], advanced["summary"]) == (True, True, True)
    assert "Sessions" in advanced["scrollText"] and "No project" in advanced["scrollText"]   # today's list, untouched
    assert advanced["groups"] == [] and "group" not in "".join(advanced["sections"])          # no simple-mode groups in advanced mode


@needs_node
def test_see_all_opens_the_sessions_list():
    out = run_scene(r"""
  await settle();
  click(controls(section("recent")).find((node) => hasClass(node, "side-see-all")));
  console.log(JSON.stringify({ hash: location.hash }));
""", data=BASIC)
    assert out["hash"] == "#sessions"


@needs_node
def test_boards_are_absent_with_none_and_folded_and_open_their_board_with_one():
    none = run_scene("await settle();\n  console.log(JSON.stringify(hist()));", data=BASIC)
    assert "boards" not in none["sections"]
    data = {**BASIC, "boards": [{"id": "p1", "name": "Board one"}]}
    out = run_scene(r"""
  await settle();
  const boards = section("boards");
  const body = byClass("side-section-body", boards)[0];
  console.log(JSON.stringify({ ...hist(), folded: body.hidden === true || body.hasAttribute("hidden"),
    expanded: one("side-section-toggle", boards).getAttribute("aria-expanded"),
    hrefs: byClass("side-item", boards).map((link) => link.getAttribute("href")),
    plus: one("side-mini", boards).getAttribute("aria-label") }));
""", data=data)
    assert out["sections"] == ["folders", "recent", "boards"]          # folded, at the end
    assert out["folded"] is True and out["expanded"] == "false"
    assert out["hrefs"] == ["#project/p1"] and out["plus"] == "New project"
    assert out["headings"][-1].split(" | ")[0].strip("▾▸ ") == "Boards"


@needs_node
def test_every_row_of_simple_mode_opens_a_chat_and_none_opens_the_run_list():
    data = {"sessions": [session("s1", "D:/work/alpha", 5), session("s2", "D:/loose/tool", 6)],
            "launches": [launch("e", "f-alpha", 7), launch("f", None, 8)],
            "runs": [run("r1", "Board run", 9), run("r2", None, 10)], "boards": []}
    out = run_scene("await settle();\n  \n  console.log(JSON.stringify({ hrefs: byClass('side-item', section('folders')).concat(byClass('side-item', section('recent'))).map((a) => a.getAttribute('href')) }));", data=data)
    hrefs = out["hrefs"]
    assert len(hrefs) == 6, hrefs
    assert not any(href.startswith("#runs") for href in hrefs), hrefs
    kinds = sorted({href.split("/")[0] + "/" + href.split("/")[1] if href.startswith("#new") else href.split("/")[0] for href in hrefs})
    assert kinds == ["#new/exec", "#new/run", "#sessions"]
    assert any(href.startswith("#new/exec/gui-executor-") for href in hrefs) and "#new/run/r1" in hrefs and "#sessions/s1" in hrefs


@needs_node
def test_the_plus_of_projects_adds_a_project_and_keeps_the_boards_plus_for_a_new_board():   # GUI5-T48: it no longer opens a chat
    data = {**BASIC, "boards": [{"id": "p1", "name": "Board one"}]}
    out = run_scene(r"""
  await settle();
  const plus = one("side-mini", section("folders"));
  const label = plus.getAttribute("aria-label");
  const before = location.hash;
  globalThis.multiagentDesktop = { pickFolder: async () => ({ cancelled: true, folder: null }) };
  click(plus);
  await pause(100);
  console.log(JSON.stringify({ label, same: location.hash === before }));
""", data=data)
    assert out == {"label": "Add a project", "same": True}


@needs_node
def test_simple_mode_marks_the_open_chat_and_a_launch_of_an_unregistered_folder_is_recent():
    # Kept from the launch tests that moved to advanced mode: simple mode still marks the open chat and files a folderless launch.
    data = {"sessions": [], "launches": [launch("c", "f-alpha", 7), launch("d", "f-gone", 8)], "runs": [], "boards": []}
    out = run_scene(r"""
  await settle();
  const id = "gui-executor-" + "c".repeat(32);
  render(html`<${Sidebar} token="fake" status="connected" route=${{ section: "new", id, kind: "exec" }} sections=${sections} mode="simple" />`, root);
  await pause(300);
  const marked = byClass("side-item").filter((link) => link.getAttribute("aria-current") === "page").map((link) => text(one("side-title", link)));
  console.log(JSON.stringify({ marked, groups: hist().groups.map((group) => group.name), recent: hist().recentTitles }));
""", data=data)
    assert out["marked"] == ["Launch c"]
    assert out["groups"] == ["alpha", "beta"] and out["recent"] == ["Launch d"]   # GUI5-T48: «beta» is registered, so it shows with no chat


@needs_node
def test_a_group_name_opens_its_folder_page_and_the_title_lists_its_folder():
    out = run_scene(r"""
  await settle();
  const name = one("side-group-name");
  console.log(JSON.stringify({ href: name.getAttribute("href"), title: name.getAttribute("title"), tag: name.localName }));
""", data=BASIC)
    assert out == {"href": "#folder/f-beta", "title": "D:/work/beta", "tag": "a"}   # UX-T12: it opened plain «New chat» before


# --- criterion 8: the drawer at 390 px, in Edge ------------------------------------------------------------------------------

MEASURE = r"""(() => {
  const box = (el) => el.getBoundingClientRect();
  const side = document.getElementById("sidebar");
  const scroll = document.querySelector(".side-scroll");
  const s = box(side);
  const inside = [...scroll.querySelectorAll(".side-section-head, .side-group-name, .side-item, .show-list-more")]
    .every((el) => { const r = box(el); return r.left >= s.left - 0.5 && r.right <= s.right + 0.5; });
  const targets = [...scroll.querySelectorAll(".side-group-name, .side-item, .show-list-more, .side-section-toggle, .side-mini")]
    .filter((el) => el.getClientRects().length > 0);
  return { sections: scroll.querySelectorAll(".side-section").length, groups: scroll.querySelectorAll(".side-group").length,
    inside, scrollX: scroll.scrollWidth - scroll.clientWidth, sideScroll: side.scrollWidth - side.clientWidth,
    pageScroll: document.documentElement.scrollWidth - innerWidth, drawer: getComputedStyle(side).visibility,
    minTarget: Math.min(...targets.map((el) => box(el).height)) };
})()"""


@needs_node
@needs_edge
def test_projects_and_recent_read_without_horizontal_overflow_in_the_drawer_at_390_in_edge(tmp_path):
    long_name = "a-very-long-folder-name-that-must-wrap-inside-the-drawer-instead-of-pushing-it-wider"
    data = {"sessions": [session(f"a{i}", "D:/work/alpha", i) for i in range(1, 5)] + [session("l1", f"D:/work/{long_name}", 20)],
            "launches": [launch("c", None, 21)], "runs": [run("r9", None, 22)], "boards": [{"id": "p1", "name": "Board one"}]}
    pages = {}
    for lang in ("en", "es"):
        out = run_scene(SERIALIZE + r"""
  await settle();
  click(one("menu-only").childNodes[0]);
  await pause(80);
  console.log(JSON.stringify({ html: root.childNodes.map(toHtml).join("") }));
""", data=data, lang=lang, narrow=True)
        pages[lang] = out["html"]
    stored = tmp_path / "pages.json"
    stored.write_text(json.dumps(pages), encoding="utf-8")
    body = f"""
      const pages = JSON.parse(readFileSync({json.dumps(str(stored))}, "utf8"));
      for (const name of Object.keys(pages)) {{
        await resize(390, 844);
        await load(pages[name], ".side-scroll");
        cases.push({{ name, ...(await evaluate({json.dumps(MEASURE)})) }});
      }}
    """
    cases = _run_edge(body, tmp_path)
    assert len(cases) == 2
    for case in cases:
        assert case["sections"] == 3 and case["groups"] >= 2, case
        assert case["inside"] and case["scrollX"] <= 0 and case["sideScroll"] <= 0 and case["pageScroll"] <= 0, case
        assert case["drawer"] == "visible" and case["minTarget"] >= 44, case
