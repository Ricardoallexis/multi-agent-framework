# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T48: one row per task in «Projects», no internal text in simple mode, subagents nested under their chat, and the two
«+» of «Projects».

The pure models and the sidebar (a fake DOM) run in Node, skipped without it; names, titles and folders are invented and no real
folder, app or server is used."""
from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR
from multiagent.services import session_titles
from edge_gate import needs_edge
from tests.test_gui5_t36 import SERIALIZE, _run_edge
from tests.test_session_titles import CLAUDE_ID, CODEX_ID, INTERNAL, listed, record_session, world, write_claude, write_codex  # noqa: F401
from tests.test_ux_t11 import BASIC, run_scene

JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
SHELL_EN = STATIC_DIR / "i18n" / "en" / "shell.js"
SHELL_ES = STATIC_DIR / "i18n" / "es" / "shell.js"

PARENT = "gui-executor-" + "a" * 32
REVIEW = PARENT + "-review-1"
ANALYSIS = PARENT + "-analysis-1"


def uri(name: str) -> str:
    return json.dumps((JS / name).as_uri())


def run_node(script: str) -> dict:
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8",
                            cwd=STATIC_DIR, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


MODEL = f"""
  const {{ setLanguage }} = await import({uri("i18n.js")});
  const m = await import({uri("sidebar-model.js")});
  const text = await import({uri("session-text.js")});
  setLanguage("en");
"""

FOLDERS = [{"id": "f-alpha", "path": "D:/work/alpha", "name": "alpha"}]


def launch_row(task_id: str, created: str, *, status: str = "running", title: str = "Read ENCARGOS", app: str = "codex_cli",
               folder: str | None = "f-alpha", **extra) -> dict:
    return {"task_id": task_id, "title": title, "state": status, "status": status, "folder_id": folder, "executor_id": app,
            "created_at": created, "updated_at": created, **extra}


def native(sid: str, created: str, *, source: str = "codex", cwd: str = "D:/work/alpha", title=None, internal: bool = True,
           task_ids=None) -> dict:
    return {"id": f"{source}:{sid}", "source": source, "title": title, "title_internal": internal, "status": "idle", "cwd": cwd,
            "created_at": created, "updated_at": created, "parent_id": None, "task_ids": task_ids or []}


T0 = "2026-12-10T09:05:00Z"
T20 = "2026-12-10T09:05:20Z"


# -------- the native session of a launch (model) --------

@needs_node
def test_a_native_session_of_a_launch_is_one_row_while_it_runs_and_when_it_ends():
    out = run_node(MODEL + f"""
      const folders = {json.dumps(FOLDERS)};
      const running = [{json.dumps(launch_row(PARENT, T0))}];
      const done = [{json.dumps(launch_row(PARENT, T0, status="submitted"))}];
      const internal = {json.dumps(native("n1", T20))};
      const linked = {json.dumps(native("n1", T20, title="Read ENCARGOS", internal=False))};
      const byIds = {json.dumps(native("n1", T20, title="Another title", internal=False, task_ids=[PARENT]))};
      const rows = (sessions, launches) => m.sessionItems(sessions, {{ launches, folders }}).length;
      console.log(JSON.stringify({{
        running: rows([internal], running), titleOnly: rows([linked], done), byIds: rows([byIds], done),
        late: rows([internal], done),
      }}));
    """)
    assert out == {"running": 0, "titleOnly": 1, "byIds": 0, "late": 0}   # an equal title alone is no identity: both rows stay


@needs_node
def test_a_native_session_outside_the_launch_stays():
    out = run_node(MODEL + f"""
      const folders = {json.dumps(FOLDERS)};
      const launches = [{json.dumps(launch_row(PARENT, T0))}];
      const rows = (session) => m.sessionItems([session], {{ launches, folders }}).length;
      console.log(JSON.stringify({{
        before: rows({json.dumps(native("n1", "2026-12-10T08:55:00Z"))}),
        afterWindow: rows({json.dumps(native("n1", "2026-12-10T09:09:00Z"))}),
        otherApp: rows({json.dumps(native("n1", T20, source="claude"))}),
        otherFolder: rows({json.dumps(native("n1", T20, cwd="D:/work/beta"))}),
        person: rows({json.dumps(native("n1", T20, title="my own question", internal=False))}),
        inside: rows({json.dumps(native("n1", T20, cwd="D:/work/alpha/sub"))}),
      }}));
    """)
    assert out == {"before": 1, "afterWindow": 1, "otherApp": 1, "otherFolder": 1, "person": 1, "inside": 0}


# -------- simple mode and the internal text --------

@needs_node
def test_simple_mode_folds_the_environment_context_and_advanced_mode_shows_it():
    out = run_node(MODEL + r"""
      const items = [
        { kind: "user_message", text: "<environment_context>\n  <cwd>D:/work</cwd>\n</environment_context>" },
        { kind: "user_message", text: "  <environment_context>x</environment_context>" },
        { kind: "user_message", text: "hello" },
        { kind: "assistant_message", text: "hi" },
      ];
      const simple = text.simpleItems(items);
      console.log(JSON.stringify({ simple: simple.items.map((item) => item.text), hidden: simple.hidden,
        advanced: text.advancedItems(items).length, isInternal: text.isInternalPrompt(items[0].text),
        person: text.isInternalPrompt("Please explain the <environment_context> tag") }));
    """)
    assert out["simple"] == ["hello", "hi"] and out["hidden"] == 2
    assert out["advanced"] == 4 and out["isInternal"] is True and out["person"] is False


@needs_node
def test_the_internal_prompt_lists_of_js_and_python_are_the_same():
    out = run_node(MODEL + "console.log(JSON.stringify(text.INTERNAL_PROMPT_STARTS));")
    assert out == list(session_titles.INTERNAL_PROMPT_STARTS)
    assert "<environment_context>" in out
    assert session_titles.is_internal_prompt("<environment_context>\n<cwd>x</cwd>") is True
    assert session_titles.is_internal_prompt("hello <environment_context>") is False


# -------- subagents nested under their chat (model) --------

@needs_node
def test_a_review_and_an_analysis_are_children_of_their_parent_never_top_level_rows():
    out = run_node(MODEL + f"""
      const launches = [
        {json.dumps(launch_row(PARENT, T0, status="submitted"))},
        {json.dumps(launch_row(REVIEW, T20, app="copilot_cli", title="Review it"))},
        {json.dumps(launch_row(ANALYSIS, "2026-12-10T09:06:00Z", title="Analysis of it", status="submitted"))},
        {json.dumps(launch_row("gui-executor-" + "c" * 32 + "-review-2-3", T20, app="copilot_cli", title="Round three"))},
        {json.dumps(launch_row("gui-executor-" + "d" * 32, T20, title="Other", parent_task_id=PARENT, role="review"))},
      ];
      const groups = m.buildGroups(m.launchItems(launches, {json.dumps(FOLDERS)}));
      const flat = groups.flatMap((group) => group.items);
      const top = flat.filter((item) => item.key === "launch:{PARENT}")[0];
      console.log(JSON.stringify({{
        top: flat.map((item) => item.title),
        children: top.children.map((child) => [child.role, child.app, child.dot]),
        counts: groups[0].counts,
        orphan: flat.some((item) => item.title === "Round three"),
        parentOf: m.launchItems(launches.slice(1, 2), []).map((item) => [item.parentKey, item.role]),
      }}));
    """)
    assert out["top"] == ["Round three", "Read ENCARGOS"]            # the orphan has no parent in the list: it stays visible
    assert out["children"] == [["review", "copilot", "working"], ["review", "codex", "working"], ["analysis", "codex", "finished"]]
    assert out["counts"] == {"codex": 1, "copilot": 1}                  # the orphan and the parent; children are not conversations
    assert out["orphan"] is True and out["parentOf"] == [["launch:" + PARENT, "review"]]


# -------- the sidebar (fake DOM) --------

# A bounded wait on a condition of the page (never a fixed pause): it gives up after `ms` and the assertions then say what is missing.
UNTIL = """
  const until = async (done, ms = 3000) => {
    const end = Date.now() + ms;
    while (Date.now() < end) { if (done()) return true; await new Promise((resolve) => setTimeout(resolve, 10)); }
    return false;
  };
"""


def scene(steps: str, data: dict, **kwargs) -> dict:
    return run_scene(UNTIL + steps, data=data, **kwargs)


GROUP_TITLES = "hist().groups.filter((group) => group.titles.length).map((group) => [group.name, group.titles])"   # beta is registered, with no chat


@needs_node
def test_one_send_leaves_one_row_while_it_runs_and_after_it_ends():
    running = {"sessions": [native("n1", T20)], "launches": [launch_row(PARENT, T0)], "runs": [], "boards": []}
    ended = {"sessions": [native("n1", T20, title="Read ENCARGOS", internal=False, task_ids=[PARENT])],
             "launches": [launch_row(PARENT, T0, status="submitted")], "runs": [], "boards": []}
    steps = f"await settle(); console.log(JSON.stringify({{ groups: {GROUP_TITLES}, recent: hist().recentTitles }}));"
    for data in (running, ended):
        out = scene(steps, data)
        assert out == {"groups": [["alpha", ["Read ENCARGOS"]]], "recent": []}


def nested_data(review_status: str) -> dict:
    return {"sessions": [], "runs": [], "boards": [],
            "launches": [launch_row(PARENT, T0, status="submitted"),
                         launch_row(REVIEW, T20, status=review_status, app="copilot_cli", title="Review it")]}


NESTED_FACTS = """
  const group = byClass("side-group")[0];
  const rows = byClass("side-item", group);
  const toggle = one("side-sub-toggle", group);
  const nest = () => ({
    top: byClass("side-title", group).map(text), items: rows.length,
    children: byClass("side-child-text", group).map(text),
    childHrefs: byClass("side-child-link", group).map((link) => link.getAttribute("href")),
    toggle: toggle ? { text: text(toggle), expanded: toggle.getAttribute("aria-expanded"), controls: toggle.getAttribute("aria-controls") } : null,
    listOpen: Boolean(one("side-children", group)) && !one("side-children", group).hidden,
    nestedInItem: (() => { let node = one("side-children", group); while (node && node.localName !== "li") node = node.parentNode; return Boolean(node) && node.parentNode.localName === "ul"; })(),
  });
"""


@needs_node
def test_a_running_review_is_a_child_row_under_its_chat():
    out = scene("await settle();" + NESTED_FACTS + "console.log(JSON.stringify(nest()));", nested_data("running"))
    assert out["top"] == ["Read ENCARGOS"] and out["items"] == 1
    assert out["children"] == ["Review · Copilot · Running"] and out["listOpen"] is True and out["nestedInItem"] is True
    assert out["childHrefs"] == ["#new/exec/" + REVIEW]
    assert out["toggle"]["expanded"] == "true"


@needs_node
def test_a_finished_review_folds_into_a_counter_that_opens_with_the_keyboard():
    out = scene("""await settle();""" + NESTED_FACTS + r"""
  const before = nest();
  const button = one("side-sub-toggle", group);
  key(button, "Enter");   // a button: Enter and Space are its click
  click(button);
  await until(() => one("side-sub-toggle", group).getAttribute("aria-expanded") === "true");
  console.log(JSON.stringify({ before, after: nest() }));
""", nested_data("submitted"))
    assert out["before"]["listOpen"] is False and out["before"]["toggle"]["text"].endswith("1 review")
    assert out["before"]["toggle"]["expanded"] == "false" and out["before"]["toggle"]["controls"]
    assert out["after"]["listOpen"] is True and out["after"]["toggle"]["expanded"] == "true"
    assert out["after"]["children"] == ["Review · Copilot · Complete"]


@needs_node
def test_a_review_whose_parent_is_not_in_the_visible_part_does_not_show_alone():
    launches = [launch_row("gui-executor-" + c * 32, f"2026-12-10T09:0{i}:00Z", status="submitted", title=f"Chat {c}")
                for i, c in enumerate("bcde", start=1)]
    launches.append(launch_row("gui-executor-" + "b" * 32 + "-review-1", "2026-12-10T09:07:00Z", status="running", app="copilot_cli",
                               title="Review of b"))   # «Chat b» is the oldest: it is under «See 1 more»
    data = {"sessions": [], "runs": [], "boards": [], "launches": launches}
    out = scene("""await settle();
  const group = byClass("side-group")[0];
  const before = { titles: byClass("side-title", group).map(text), children: byClass("side-child", group).length };
  const more = controls(group).find((node) => hasClass(node, "show-list-more"));
  click(more);
  await until(() => byClass("side-title", group).length > before.titles.length);
  console.log(JSON.stringify({ before, after: { titles: byClass("side-title", group).map(text), children: byClass("side-child", group).length } }));
""", data)
    assert out["before"] == {"titles": ["Chat e", "Chat d", "Chat c"], "children": 0}
    assert out["after"]["titles"][-1] == "Chat b" and out["after"]["children"] == 1


# -------- the two «+» of «Projects» --------

PICK = """
  globalThis.multiagentDesktop = { pickFolder: async () => {
    if (globalThis.__reply === "fail") throw new Error("no window");
    if (globalThis.__reply === "cancel") return { cancelled: true, folder: null };
    if (globalThis.__reply === "wait") await new Promise((resolve) => { globalThis.__release = resolve; });
    const folder = { id: "f-gamma", path: "D:/work/gamma", name: "gamma" };
    FOLDERS.push(folder);
    return { cancelled: false, folder };
  } };
"""


@needs_node
def test_the_plus_of_the_section_adds_a_project_and_opens_no_chat():
    out = scene("await settle();" + PICK + r"""
  const plus = one("side-mini", section("folders"));
  const before = { hash: location.hash, groups: hist().groups.map((group) => group.name) };
  click(plus);
  await until(() => hist().groups.length > before.groups.length);
  const after = { hash: location.hash, groups: hist().groups.map((group) => group.name), focused: document.activeElement ? text(document.activeElement) : null,
    stored: store.get("multiagent.gui.new-session-folder") ?? null };
  console.log(JSON.stringify({ before, after }));
""", BASIC)
    assert out["after"]["hash"] == out["before"]["hash"]               # no chat opened
    assert out["after"]["groups"] == out["before"]["groups"] + ["gamma"]   # the project shows at once, with no chats
    assert out["after"]["focused"] == "gamma" and out["after"]["stored"] is None


@needs_node
def test_cancelling_the_window_changes_nothing_and_a_failure_says_so():
    out = scene("await settle();" + PICK + r"""
  const plus = () => one("side-mini", section("folders"));
  const alerts = () => all(section("folders")).filter((node) => node.getAttribute("role") === "alert").map(text);
  const hash = location.hash;
  const groups = hist().groups.length;
  globalThis.__reply = "cancel";
  click(plus()); await until(() => !plus().disabled && document.activeElement === plus());
  const cancelled = { hash: location.hash === hash, groups: hist().groups.length === groups, focus: document.activeElement === plus(), alerts: alerts() };
  globalThis.__reply = "fail";
  click(plus()); await until(() => alerts().length === 1 && !plus().disabled);
  const failed = { hash: location.hash === hash, groups: hist().groups.length === groups, alerts: alerts().length };
  console.log(JSON.stringify({ cancelled, failed }));
""", BASIC)
    assert out["cancelled"] == {"hash": True, "groups": True, "focus": True, "alerts": []}
    assert out["failed"] == {"hash": True, "groups": True, "alerts": 1}


@needs_node
def test_the_plus_is_disabled_while_the_window_is_open():
    out = scene("await settle();" + PICK + r"""
  const plus = () => one("side-mini", section("folders"));
  globalThis.__reply = "wait";
  click(plus()); await until(() => plus().disabled);
  const during = plus().disabled;
  click(plus());                                   // a second click opens no second window
  globalThis.__release(); await until(() => !plus().disabled);
  console.log(JSON.stringify({ during, after: plus().disabled }));
""", BASIC)
    assert out == {"during": True, "after": False}


@needs_node
def test_the_plus_of_a_project_opens_a_new_chat_with_that_folder():
    out = scene("await settle();" + r"""
  store.set("multiagent.gui.new-session-folder", "f-alpha");   // the folder used last
  const beta = byClass("side-group").find((group) => text(one("side-group-name", group)) === "beta");
  const plus = one("side-group-plus", beta);
  const label = plus.getAttribute("aria-label");
  click(plus);
  console.log(JSON.stringify({ label, hash: location.hash, stored: store.get("multiagent.gui.new-session-folder") }));
""", BASIC)
    assert out == {"label": "New chat in beta", "hash": "#new", "stored": "f-beta"}


@needs_node
def test_the_two_plus_buttons_have_distinct_names_and_are_reached_with_tab():
    out = scene("await settle();" + r"""
  const section_plus = one("side-mini", section("folders"));
  const groups = byClass("side-group");
  const pluses = groups.map((group) => one("side-group-plus", group));
  const names = [section_plus.getAttribute("aria-label"), ...pluses.map((node) => node.getAttribute("aria-label"))];
  console.log(JSON.stringify({ names, tags: pluses.map((node) => node.localName), tabindex: pluses.map((node) => node.getAttribute("tabindex")),
    inGroup: groups.map((group, i) => one("side-group-head", group) !== null && one("side-group-head", group).contains(pluses[i])) }));
""", BASIC)
    assert out["names"][0] == "Add a project" and sorted(out["names"][1:]) == ["New chat in alpha", "New chat in beta"]
    assert out["tags"] == ["button", "button"] and out["tabindex"] == [None, None] and out["inGroup"] == [True, True]


@needs_node
def test_with_no_registered_project_the_section_says_how_to_add_one():
    out = scene("""FOLDERS.length = 0;
  await settle();
  const body = text(one("side-section-body", section("folders")));
  console.log(JSON.stringify({ body, plus: one("side-mini", section("folders")).getAttribute("aria-label") }));
""", {"sessions": [], "launches": [], "runs": [], "boards": []})
    assert "Use + to add a folder as a project" in out["body"]
    assert out["plus"] == "Add a project"


def keys(path) -> dict[str, str]:
    return dict(re.findall(r'"(shell\.[a-z0-9_]+)":\s*"((?:[^"\\]|\\.)*)"', path.read_text(encoding="utf-8")))


def test_the_new_texts_exist_in_english_and_spanish_and_the_old_one_is_gone():
    en, es = keys(SHELL_EN), keys(SHELL_ES)
    new = {key for key in en if key not in es} | {key for key in es if key not in en}
    assert not new, new
    assert en["shell.add_folder"] == "Add a project" and es["shell.add_folder"] == "Agregar un proyecto"
    assert en["shell.new_chat_in"] == "New chat in {project}" and es["shell.new_chat_in"] == "Chat nuevo en {project}"
    for table in (en, es):
        assert not any(value in ("Choose a folder", "Elegir una carpeta") for key, value in table.items() if key.startswith("shell."))
        assert "{project}" in table["shell.new_chat_in"]
    # The button names the person reads for nested subagents.
    for key in ("shell.subagent_review", "shell.subagent_analysis", "shell.subagent_count_review_one", "shell.subagent_count_review_other",
                "shell.subagent_count_analysis_one", "shell.subagent_count_analysis_other", "shell.no_folders_hint"):
        assert key in en and key in es


# -------- review fixes (Copilot) --------

@needs_node
def test_a_finished_native_session_linked_by_task_ids_leaves_one_row_and_the_work_folder_needs_a_listed_launch():
    own = "gui-executor-" + "b" * 32
    out = run_node(MODEL + f"""
      const folders = {json.dumps(FOLDERS)};
      const launches = [{json.dumps(launch_row(PARENT, T0, status="submitted"))}];
      const rows = (session) => m.sessionItems([session], {{ launches, folders }}).length;
      const base = {json.dumps(native("w", T20, title="hello", internal=False))};
      const at = (cwd) => rows({{ ...base, cwd }});
      console.log(JSON.stringify({{
        finished: rows({json.dumps(native("n1", T20, title="Read ENCARGOS", internal=False, task_ids=[PARENT]))}),
        listed: at("D:/runs/task-{PARENT}"), unlisted: at("D:/runs/task-{own}"), plainName: at("D:/runs/task-gui-executor-zzz"),
      }}));
    """)
    assert out == {"finished": 0, "listed": 0, "unlisted": 1, "plainName": 1}   # a folder of a launch we do not list keeps its chat


def test_a_chat_recorded_by_a_task_carries_that_task_id(world):
    stores, services = world
    write_claude(stores, title=INTERNAL)
    record_session(services, CLAUDE_ID, "Review the menu", "Review the menu of the web", "t-menu")
    write_codex(stores)
    found = listed(services)
    assert found[CLAUDE_ID]["task_ids"] == ["t-menu"] and found[CLAUDE_ID]["title_internal"] is False
    assert found[CODEX_ID]["task_ids"] == []
    assert services.sessions.get_session("claude:" + CLAUDE_ID)["task_ids"] == ["t-menu"]


@needs_node
def test_a_chat_of_the_person_with_the_same_title_keeps_its_row():
    out = run_node(MODEL + f"""
      const folders = {json.dumps(FOLDERS)};
      const launches = [{json.dumps(launch_row(PARENT, T0, status="submitted"))}];
      const real = {json.dumps(native("real", T20, title="Read ENCARGOS", internal=False))};
      const linked = {json.dumps(native("own", T20, title="Read ENCARGOS", internal=False, task_ids=[PARENT]))};
      const rows = m.sessionItems([real, linked], {{ launches, folders }});
      console.log(JSON.stringify(rows.map((row) => row.key)));
    """)
    assert out == ["codex:real"]             # only the one linked by task_ids merges; the equal title alone never hides a chat


def test_the_hidden_native_session_stays_reachable_and_the_launch_row_keeps_its_state():
    # The sessions view and the chat details read the server's list, never the sidebar's rows.
    for name in ("sessions.js", "session-detail.js", "session-items.js"):
        source = (JS / name).read_text(encoding="utf-8")
        assert "sessionItems" not in source and "standsForLaunch" not in source, name
    if NODE is None:
        pytest.skip("node is not installed")
    out = run_node(MODEL + f"""
      const folders = {json.dumps(FOLDERS)};
      const launches = [{json.dumps(launch_row(PARENT, T0))}];
      const items = [...m.sessionItems([{json.dumps(native("n1", T20))}], {{ launches, folders }}), ...m.launchItems(launches, folders)];
      console.log(JSON.stringify(items.map((item) => [item.kind, item.dot, item.route[0], item.folderId])));
    """)
    assert out == [["launch", "working", "new/exec", "f-alpha"]]      # the running dot and the chat (its stop control) are the launch's


TWIN_FOLDERS = [{"id": "f-one", "path": "D:/work/site", "name": "site"}, {"id": "f-two", "path": "D:/old/site", "name": "site"}]


@needs_node
def test_two_registered_folders_with_the_same_name_are_two_groups_and_each_plus_carries_its_own_id():
    data = {"sessions": [], "launches": [launch_row(PARENT, T0, folder="f-two", status="submitted")], "runs": [], "boards": []}
    out = scene("""FOLDERS.length = 0;
  FOLDERS.push(...""" + json.dumps(TWIN_FOLDERS) + r""");
  await settle();
  const groups = byClass("side-group");
  const names = groups.map((group) => text(one("side-group-name", group)));
  const plus = groups.map((group) => one("side-group-plus", group));
  const second = groups.find((group) => text(one("side-group-name", group)).includes("old"));
  click(one("side-group-plus", second));
  console.log(JSON.stringify({ names, labels: plus.map((node) => node.getAttribute("aria-label")),
    stored: store.get("multiagent.gui.new-session-folder"), titles: byClass("side-title", second).map(text) }));
""", data)
    assert sorted(out["names"]) == ["site old", "site work"]            # the folder that holds each one tells them apart
    assert sorted(out["labels"]) == ["New chat in site (old)", "New chat in site (work)"]
    assert out["stored"] == "f-two" and out["titles"] == ["Read ENCARGOS"]


@needs_node
def test_a_failed_reload_after_picking_says_so_and_a_long_list_stops_at_fifty():
    out = scene("await settle();" + PICK + r"""
  const base = globalThis.fetch;
  globalThis.fetch = async (path, init) => { if (String(path).startsWith("/gui/api/project-folders") && globalThis.__down) throw new Error("down"); return base(path, init); };
  globalThis.__down = true;
  click(one("side-mini", section("folders")));
  await until(() => all(section("folders")).some((node) => node.getAttribute("role") === "alert"));
  const alerts = all(section("folders")).filter((node) => node.getAttribute("role") === "alert").map(text);
  console.log(JSON.stringify({ alerts }));
""", BASIC)
    assert len(out["alerts"]) == 1 and "could not confirm" in out["alerts"][0]
    many = [{"id": f"f-{i:03d}", "path": f"D:/work/p{i:03d}", "name": f"p{i:03d}",
             "last_opened_at": f"2026-12-10T08:{i % 60:02d}:00Z"} for i in range(60)]
    out = scene("FOLDERS.length = 0; FOLDERS.push(..." + json.dumps(many) + r""");
  await settle();
  const count = () => byClass("side-group").length;
  const more = () => controls(section("folders")).find((node) => hasClass(node, "show-list-more"));
  const first = count();
  const label = text(more());
  click(more());
  await until(() => more().getAttribute("aria-expanded") === "true");
  console.log(JSON.stringify({ first, label, after: count(), expanded: more().getAttribute("aria-expanded") }));
""", {"sessions": [], "launches": [], "runs": [], "boards": []})
    assert out["first"] == 50 and out["label"] == "Show 10 more" and out["after"] == 60 and out["expanded"] == "true"


@needs_node
@needs_edge
def test_the_two_plus_buttons_are_visible_44_px_focusable_and_do_not_overflow_at_390_in_edge(tmp_path):
    data = {"sessions": [], "launches": [], "runs": [], "boards": []}
    out = run_scene(UNTIL + SERIALIZE + r"""
  await settle();
  click(one("menu-only").childNodes[0]);
  await until(() => byClass("side-scroll").length > 0 && byClass("side-group").length >= 2);
  console.log(JSON.stringify({ html: root.childNodes.map(toHtml).join("") }));
""", data=data, narrow=True)
    stored = tmp_path / "pages.json"
    stored.write_text(json.dumps({"page": out["html"]}), encoding="utf-8")
    body = f"""
      const pages = JSON.parse(readFileSync({json.dumps(str(stored))}, "utf8"));
      await resize(390, 844);
      await load(pages.page, ".side-scroll");
      cases.push(await evaluate({json.dumps(PLUS_MEASURE)}));
    """
    (case,) = _run_edge(body, tmp_path)
    assert case["sectionPlus"]["w"] >= 44 and case["sectionPlus"]["h"] >= 44 and case["sectionPlus"]["focus"] is True, case
    assert case["projectPlus"]["count"] == 2, case
    for plus in case["projectPlus"]["items"]:
        assert plus["w"] >= 44 and plus["h"] >= 44 and plus["focus"] is True and plus["opacity"] == 1 and plus["inside"], case
    assert case["scrollX"] <= 0, case


PLUS_MEASURE = r"""(() => {
  const section = document.querySelector('.side-section[data-section="folders"]');
  const info = (node) => { node.focus(); const box = node.getBoundingClientRect();
    return { w: Math.round(box.width), h: Math.round(box.height), focus: document.activeElement === node,
      opacity: Number(getComputedStyle(node).opacity), inside: box.left >= 0 && box.right <= innerWidth }; };
  const plus = [...section.querySelectorAll(".side-group-plus")];
  return { sectionPlus: info(section.querySelector(".side-section-head .side-mini")),
    projectPlus: { count: plus.length, items: plus.map(info) },
    scrollX: document.documentElement.scrollWidth - innerWidth };
})()"""
