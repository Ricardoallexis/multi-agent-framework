# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T39c: every launch of «Single session» is a row of the history on the left, inside the folder it ran in.

``GET /gui/api/executors/launches`` lists the launches (read only, the same token, at most 100). The sidebar shows each one
with its title, the app and its age, in the group of its registered folder (or «No project»), with the same status words
as a run, and opens its chat (``#new/exec/<task id>``). The session of the app that a launch already stands for is left out.
A session inside a registered folder takes the folder's registered name, so it shares the group with the folder's
launches (one rule, written in ``sidebar-model.js``). A launch tells the sidebar to read again through the bus, without the
event stream and without moving the chat. The pure helpers and the views run in Node (skipped without it); no real app,
server or folder of the person is used."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR
from multiagent.services import ServiceError
from multiagent.services.session_titles import task_title
from multiagent.services.tasks import STATUSES
from test_gui_executor_launch import GUI_LAUNCH, GuiWorld, allow_write, launch_body, post_launch, register_folder
from tests.test_gui9_launch import DOM_PRELUDE
from tests.test_gui_executor_chat_tracking import CLOCK
from tests.test_gui_executor_send_approves import EXECUTOR
from tests.test_gui_project_folders import FOLDER_SCENE

JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
LAUNCHES = "/gui/api/executors/launches"
FIELDS = {"task_id", "title", "state", "status", "folder_id", "executor_id", "executor_label", "created_at", "updated_at",
          "parent_task_id", "role"}   # ORQ-T72a: a review or analysis step names its author; a plain launch has None
LAUNCH_A = "gui-executor-" + "0123456789abcdef" * 2
LAUNCH_B = "gui-executor-" + "89abcdef01234567" * 2


def uri(name: str) -> str:
    return json.dumps((JS / name).as_uri())


def run_node(script: str, timeout: int = 60) -> dict:
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8",
                            cwd=STATIC_DIR, timeout=timeout)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


MODEL = f"""
  const {{ setLanguage, t }} = await import({uri("i18n.js")});
  const m = await import({uri("sidebar-model.js")});
  setLanguage("en");
"""


# -------- the route (server) --------

@pytest.fixture
def world(tmp_path, monkeypatch):
    instance = GuiWorld(tmp_path, monkeypatch)
    yield instance
    instance.client.close()
    instance.services.runs.close()


def launch(world, executor_id: str = "claude_cli", **values) -> str:
    response = post_launch(world, launch_body(executor_id, **values))
    assert response.status_code in (200, 202), response.text
    return response.json()["task_id"]


def listed(world, query: str = "?limit=50") -> list[dict]:
    response = world.client.get(LAUNCHES + query, headers=world.auth)
    assert response.status_code == 200, response.text
    return response.json()["launches"]


def test_the_route_lists_each_launch_newest_first_with_its_title_state_folder_and_app(world, tmp_path):
    world.configure({"claude_cli", "codex_cli"})
    folder_id = register_folder(world, tmp_path / "sitio")
    allow_write(world, folder_id)                                   # as the folder tests: Codex there needs no .git then
    first = launch(world, "claude_cli", task="Summarize the current project.\nAnd list the open questions.")
    second = launch(world, "codex_cli", task="Fix the page title", folder_id=folder_id)
    world.services.tasks.create_group("Plan-1", "Other work", actor="user:operator", authorized=True)
    world.services.tasks.create_task("Plan-1", "plan-task", "Other work", actor="user:operator")
    launches = listed(world)
    assert [item["task_id"] for item in launches] == [second, first]
    for item in launches:
        assert set(item) == FIELDS
        task = world.services.tasks.get_task(item["task_id"])
        assert item["title"] == task_title(task)
        assert (item["state"], item["status"]) == (task["state"], task["status"])
        assert (item["created_at"], item["updated_at"]) == (task["created_at"], task["updated_at"])
        assert item["executor_label"] is None          # only a CLI recipe has a label (EXA-T21c); the page names the house apps
        assert (item["parent_task_id"], item["role"]) == (None, None)
    assert launches[0]["title"] == "Fix the page title"
    assert launches[0]["folder_id"] == folder_id and launches[0]["executor_id"] == "codex_cli"
    assert launches[1]["title"] == "Summarize the current project."
    assert launches[1]["folder_id"] is None and launches[1]["executor_id"] == "claude_cli"


def test_the_route_takes_the_same_token_and_at_most_100(world):
    # Criterion 6: above the maximum, 422; without the token, 401.
    assert world.client.get(LAUNCHES + "?limit=50").status_code == 401
    assert world.client.get(LAUNCHES).status_code == 401
    for limit in ("500", "101", "0", "-1", "many"):
        assert world.client.get(LAUNCHES + "?limit=" + limit, headers=world.auth).status_code == 422, limit
    for limit in ("1", "100"):
        assert world.client.get(LAUNCHES + "?limit=" + limit, headers=world.auth).status_code == 200, limit
    assert world.client.get(LAUNCHES, headers=world.auth).json() == {"launches": []}


def test_the_limit_keeps_the_newest_and_without_one_the_list_has_50(world):
    tasks = world.services.tasks
    made = []
    for number in range(52):
        suffix = f"{number:032x}"
        tasks.create_group("GuiExec-" + suffix, "Launch", actor="user:operator", authorized=True)
        tasks.create_task("GuiExec-" + suffix, "gui-executor-" + suffix, f"Launch {number}", actor="user:operator",
                          objective=f"Launch {number}", continuity={"mode": "manual"})
        made.append("gui-executor-" + suffix)
    assert [item["task_id"] for item in listed(world, "?limit=2")] == [made[51], made[50]]
    everything = listed(world, "")
    assert len(everything) == 50 and everything[0]["task_id"] == made[51] and everything[-1]["task_id"] == made[2]
    assert everything[0]["executor_id"] is None                     # never routed: no app is invented
    assert len(listed(world, "?limit=100")) == 52


def test_a_launch_refused_before_it_started_is_not_listed(world, monkeypatch):
    # A refusal leaves the task cancelled with no attempt; the chat gave the text back to the box, so it is no chat of the
    # history. A launch that ran stays listed whatever its state.
    world.configure({"claude_cli"})
    started = launch(world)
    # SEC-T09: an app that is off is refused before the click and before any task, so it leaves nothing at all.
    off = world.client.post(GUI_LAUNCH, headers=world.auth, json=launch_body("antigravity_cli"))
    assert off.status_code == 409 and off.json()["detail"]["details"]["reason"] == "executor_disabled"

    def refuse(*args, **kwargs):
        raise ServiceError("invalid_state", "Synthetic refusal", status=409, details={"reason": "synthetic_refusal"})

    # A refusal inside the start, after the click, is the one that leaves its task cancelled with no attempt.
    monkeypatch.setattr(world.services.executors, "run_task", refuse)
    refused = post_launch(world, launch_body("claude_cli"))
    assert refused.status_code == 409 and refused.json()["detail"]["details"]["reason"] == "synthetic_refusal"
    gui_tasks = [task for task in world.services.tasks.list_tasks() if task["id"].startswith("gui-executor-")]
    assert sorted(task["status"] for task in gui_tasks) == sorted(["cancelled", world.services.tasks.get_task(started)["status"]])
    assert [item["task_id"] for item in listed(world)] == [started]


def test_only_the_launch_tasks_get_a_view_and_the_route_writes_nothing(world, monkeypatch):
    world.configure({"claude_cli"})
    started = launch(world)
    tasks = world.services.tasks
    tasks.create_group("Plan-1", "Other work", actor="user:operator", authorized=True)
    tasks.create_task("Plan-1", "gui-executor-lookalike", "Other work", actor="user:operator")   # not in a launch group
    tasks.create_group("guiexec-other", "Other work", actor="user:operator", authorized=True)      # another case
    tasks.create_task("guiexec-other", "other-1", "Other work", actor="user:operator")
    seen: list[str] = []
    real_get = tasks.get_task
    monkeypatch.setattr(tasks, "get_task", lambda task_id: seen.append(task_id) or real_get(task_id))
    for name in ("list_tasks", "list_groups"):
        monkeypatch.setattr(tasks, name, lambda *args, _name=name, **kwargs: pytest.fail(_name + " builds a view of every task"))

    def snapshot():
        with tasks.store.db.connect() as conn:
            events = conn.execute("SELECT COUNT(*), MAX(seq) FROM team_events").fetchone()
            rows = conn.execute("SELECT id, state, revision, updated_at FROM tasks ORDER BY id").fetchall()
        return tuple(events), [tuple(row) for row in rows]

    before = snapshot()
    assert [item["task_id"] for item in listed(world)] == [started]
    assert seen == [started]
    assert snapshot() == before


# -------- the model (sidebar-model.js) --------

@needs_node
def test_one_rule_puts_a_session_in_the_registered_folder_it_is_in():
    out = run_node(MODEL + r"""
      const folders = m.folderRows([
        { id: "F1", name: "sitio", path: "D:\\Projects\\Example\\site-web\\" },
        { id: "F2", name: "docs", path: "D:\\Projects\\Example\\site-web\\docs" },
        { id: "F3", name: "notes", path: "/home/person/Notes/" },
        { id: "", name: "no id", path: "D:\\x" }, null, "D:\\y",
      ]);
      const where = (cwd) => m.folderOf(cwd, folders)?.id ?? null;
      console.log(JSON.stringify({
        rows: folders.map((folder) => [folder.id, folder.name]),
        same: where("D:\\Projects\\Example\\site-web"), caseAndSlash: where("d:/projects/example/SITE-WEB//"),
        inside: where("D:\\Projects\\Example\\site-web\\src\\app"), innermost: where("D:\\Projects\\Example\\site-web\\docs\\api\\"),
        sibling: where("D:\\Projects\\Example\\site-web-old"), parent: where("D:\\Projects\\Example"),
        posix: where("/home/person/Notes/today"), posixCase: where("/home/person/notes/today"),
        empty: where(""), none: where(null), noFolders: m.folderOf("D:\\Projects\\Example\\site-web", []),
        keys: [m.pathKey("C:\\A\\\\b\\"), m.pathKey("/srv//x/"), m.pathKey("\\\\server\\share\\x\\"), m.pathKey("C:\\")],
      }));
    """)
    assert out["rows"] == [["F1", "sitio"], ["F2", "docs"], ["F3", "notes"]]
    # Equal or inside, without case and with any separator on Windows; the innermost registered folder wins.
    assert (out["same"], out["caseAndSlash"], out["inside"], out["innermost"]) == ("F1", "F1", "F1", "F2")
    assert (out["sibling"], out["parent"]) == (None, None)            # «site-web-old» is not inside «site-web»
    assert (out["posix"], out["posixCase"]) == ("F3", None)           # outside Windows the case counts
    assert (out["empty"], out["none"], out["noFolders"]) == (None, None, None)
    assert out["keys"] == ["c:/a/b", "/srv/x", "//server/share/x", "c:"]


@needs_node
def test_a_sibling_folder_that_shares_the_prefix_is_not_inside_the_registered_folder():
    out = run_node(MODEL + r"""
      const folders = m.folderRows([{ id: "F1", name: "site", path: "C:/work/site" }]);
      const where = (cwd) => m.folderOf(cwd, folders)?.id ?? null;
      console.log(JSON.stringify({ sibling: where("C:/work/site2"), siblingInside: where("C:/work/site2/src"),
        same: where("C:/work/site"), upper: where("C:/WORK/Site/"), inside: where("C:/work/site/src"),
        direct: [m.inFolder("C:/work/site2", "C:/work/site"), m.inFolder("C:/work/site/x", "C:/work/site"),
          m.inFolder("/srv/a b ", "/srv/a b")] }));
    """)
    assert (out["sibling"], out["siblingInside"]) == (None, None)       # «site2» is not inside «site»
    assert (out["same"], out["upper"], out["inside"]) == ("F1", "F1", "F1")
    assert out["direct"] == [False, True, False]       # a trailing space belongs to the name


@needs_node
def test_a_session_in_a_registered_folder_takes_its_name_and_the_others_keep_their_folder_name():
    out = run_node(MODEL + r"""
      const folders = [{ id: "F1", name: "sitio", path: "D:\\Projects\\Example\\site-web" }];
      const sessions = [
        { id: "claude:s1", source: "claude", title: "Fix header", cwd: "d:\\projects\\example\\SITE-WEB\\", status: "idle" },
        { id: "codex:s2", source: "codex", title: "Old copy", cwd: "D:\\Projects\\Example\\site-web-old", status: "idle" },
        { id: "codex:s3", source: "codex", title: "Nowhere", cwd: null, status: "idle" },
        { id: "copilot:s4", source: "copilot", title: "Other task", cwd: "/home/p/.maf/executor_runs/task-T-7", status: "idle",
          task_ids: ["T-7"] },
      ];
      const pick = (items) => items.map((item) => [item.key, item.project, item.folder]);
      console.log(JSON.stringify({ before: pick(m.sessionItems(sessions)), after: pick(m.sessionItems(sessions, { folders })) }));
    """)
    assert out["before"] == [["claude:s1", "SITE-WEB", "d:\\projects\\example\\SITE-WEB\\"],
                             ["codex:s2", "site-web-old", "D:\\Projects\\Example\\site-web-old"],
                             ["codex:s3", "No project", ""],
                             ["copilot:s4", "task-T-7", "/home/p/.maf/executor_runs/task-T-7"]]
    # Only the session inside the registered folder changes group; the folder of the tooltip stays its own cwd.
    assert out["after"] == [["claude:s1", "sitio", "d:\\projects\\example\\SITE-WEB\\"]] + out["before"][1:]


@needs_node
def test_the_drafts_an_app_prepared_leave_no_row_in_simple_mode_and_a_readable_one_in_advanced():
    out = run_node(MODEL + r"""
      const { setCurrentMode } = await import(__GUI_MODE__);
      const work = "C:\\Users\\person\\.maf\\executor_runs\\";
      const hex = (digit) => digit.repeat(32);
      const json = '{"name":"Web team","areas":[]}';
      const sessions = [
        { id: "codex:d1", source: "codex", title: json, cwd: work + "task-app-draft-" + hex("a"), status: "idle" },   // not linked yet
        { id: "claude:d2", source: "claude", title: json, cwd: "/tmp/elsewhere", status: "idle", task_ids: ["app-draft-" + hex("b")] },
        { id: "copilot:d3", source: "copilot", title: null, cwd: work + "task-app-draft-" + hex("c") + "\\", status: "idle",
          task_ids: ["app-draft-" + hex("c")] },
        { id: "codex:chat", source: "codex", title: "Why is app-draft-" + hex("a") + " listed?", cwd: "D:\\Projects\\notes",
          status: "idle", task_ids: ["T-app-draft-7"] },
        { id: "codex:named", source: "codex", title: "My folder", cwd: "D:\\Projects\\task-app-draft-notes", status: "idle" },
      ];
      const pick = (items) => items.map((item) => [item.key, item.title, item.project, item.route.join("/")]);
      const out = {};
      for (const mode of ["simple", "advanced"]) {
        setCurrentMode(mode);                      // the bar gives no mode: it is the one on screen
        out[mode] = pick(m.sessionItems(sessions));
      }
      setLanguage("es");
      out.spanish = m.sessionItems(sessions.slice(0, 1), { mode: "advanced" })[0].title;
      out.asked = m.sessionItems(sessions, { mode: "simple" }).length;
      out.kept = sessions.length;
      console.log(JSON.stringify(out));
    """.replace("__GUI_MODE__", uri("gui-mode.js")))
    chat = ["codex:chat", "Why is app-draft-" + "a" * 32 + " listed?", "notes", "sessions/codex:chat"]
    named = ["codex:named", "My folder", "task-app-draft-notes", "sessions/codex:named"]
    # The task's id decides (its link, or the work folder the framework names after it); a title or a similar folder does not.
    assert out["simple"] == [chat, named]
    assert out["advanced"] == [[key, "Internal draft", "No project", "sessions/" + key]
                               for key in ("codex:d1", "claude:d2", "copilot:d3")] + [chat, named]
    assert (out["spanish"], out["asked"], out["kept"]) == ("Borrador interno", 2, 5)


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_the_list_of_sessions_follows_the_same_rule_for_the_drafts(mode):
    out = run_node(DOM_PRELUDE + r"""
      const { render, html } = await import(__PREACT__);
      const { setLanguage } = await import(__I18N__);
      const { setCurrentMode } = await import(__MODE__);
      const { Sessions } = await import(__SESSIONS__);
      setLanguage("en");
      setCurrentMode("__GUI_MODE__");
      document.addEventListener = () => {};
      document.removeEventListener = () => {};
      const at = "2026-12-20T10:00:00Z";
      const row = (id, extra) => ({ id, native_id: id, source: "codex", surface: "cli", title: '{"name":"Web team"}', status: "idle",
        cwd: "D:\\Projects\\notes", created_at: at, updated_at: at, parent_id: null, models: [], tokens: null, child_count: 0, task_ids: [], ...extra });
      const pages = [
        [row("d1", { cwd: "C:\\maf\\executor_runs\\task-app-draft-" + "a".repeat(32) })],     // a whole page of drafts: the next one is read
        [row("d2", { task_ids: ["app-draft-" + "b".repeat(32)] }), row("chat", { title: "Why is app-draft-1 listed?" })],
      ];
      let reads = 0;
      globalThis.fetch = async (path) => ({ ok: true, status: 200, json: async () => {
        if (!String(path).startsWith("/gui/api/sessions")) return {};
        const page = pages[reads++] || [];
        return { sessions: page, next_cursor: reads < pages.length ? "next" : null, warnings: [], hint: null };
      } });
      const root = document.createElement("div");
      render(html`<${Sessions} token="fake" route=${{ section: "sessions", id: null }} active=${true} mode="__GUI_MODE__" />`, root);
      const titles = () => allElements(root).filter((node) => hasClass(node, "session-title")).map((node) => node.textContent);
      await waitUntil(() => titles().length > 0, 5000, "rows");
      const more = allElements(root).find((node) => node.localName === "button" && node.textContent.trim() === "Load more");
      if (more) { more.emit("click"); await waitUntil(() => titles().length > 1, 5000, "the second page"); }
      const shown = titles();
      const box = allElements(root).find((node) => node.localName === "input" && node.type === "checkbox");   // «Show subagents»
      if (box) { box.checked = true; box.emit("change", { target: box, currentTarget: box }); await new Promise((resolve) => setTimeout(resolve, 50)); }
      process.stdout.write(JSON.stringify({ shown, withSubagents: titles(), box: Boolean(box), text: root.textContent }) + "\n", () => process.exit(0));
    """.replace("__PREACT__", json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri()))
        .replace("__I18N__", uri("i18n.js")).replace("__SESSIONS__", uri("sessions.js")).replace("__MODE__", uri("gui-mode.js"))
        .replace("__GUI_MODE__", mode))
    expected = ["Why is app-draft-1 listed?"]
    if mode == "advanced":
        expected = ["Internal draft", "Internal draft"] + expected
    assert out["shown"] == expected and out["withSubagents"] == expected
    assert '{"name"' not in out["text"]


@needs_node
def test_a_launch_row_has_its_title_folder_app_dot_and_the_address_of_its_chat():
    out = run_node(MODEL + r"""
      const folders = [{ id: "F1", name: "sitio", path: "D:\\Projects\\Example\\site-web" }];
      const at = "2026-12-10T10:00:00Z";
      const launches = [
        { task_id: "gui-executor-aa", title: "Fix the page title", state: "running", status: "running", folder_id: "F1",
          executor_id: "codex_cli", created_at: "2026-12-10T09:59:00Z", updated_at: at },
        { task_id: "gui-executor-bb", title: "Summarize", state: "submitted", status: "submitted", folder_id: null,
          executor_id: "claude_cli", created_at: at, updated_at: null },
        { task_id: "gui-executor-cc", title: "", state: "failed", status: "failed", folder_id: "F-removed",
          executor_id: "antigravity_cli", created_at: at, updated_at: at },
        { task_id: "gui-executor-dd", title: "Check", state: "paused", status: "paused", folder_id: null,
          executor_id: "copilot_cli", created_at: at, updated_at: at },
        { task_id: "gui-executor-ee", title: "Never routed", state: "running", status: "running", folder_id: null,
          executor_id: null, created_at: at, updated_at: at },
        { task_id: "", title: "no id" }, null,
      ];
      const items = m.launchItems(launches, folders);
      const rows = (mode) => items.map((item) => ({ ...item, label: m.appLabel(item.app, mode) }));
      console.log(JSON.stringify({ advanced: rows("advanced"), simple: rows("simple").map((row) => row.label),
        empty: m.launchItems(undefined, undefined), noFolders: m.launchItems(launches.slice(0, 1)).map((item) => item.project) }));
    """)
    rows = out["advanced"]
    assert [row["key"] for row in rows] == ["launch:gui-executor-" + x for x in ("aa", "bb", "cc", "dd", "ee")]
    assert all(row["kind"] == "launch" for row in rows)
    assert [row["route"] for row in rows] == [["new/exec", "gui-executor-" + x] for x in ("aa", "bb", "cc", "dd", "ee")]
    assert [row["title"] for row in rows] == ["Fix the page title", "Summarize", "Chat with one app", "Check",
                                              "Never routed"]
    # The registered name of its folder; with no folder, or one removed from the register, «No project» (criterion 5).
    assert [row["project"] for row in rows] == ["sitio", "No project", "No project", "No project", "No project"]
    assert [row["folder"] for row in rows] == ["D:\\Projects\\Example\\site-web", "", "", "", ""]
    assert [row["app"] for row in rows][:4] == ["codex", "claude", "antigravity", "copilot"]
    assert [row["label"] for row in rows][:4] == ["Codex", "Claude", "Antigravity", "Copilot"]
    assert out["simple"] == ["Codex", "Claude", "Antigravity", "Copilot", "Another app"]
    assert [(row["dot"], row["detail"]) for row in rows] == [
        ("working", "Running"), ("finished", "Complete"), ("error", "Failed"), ("working", "Paused"), ("working", "Running")]
    assert [row["updatedAt"] for row in rows] == ["2026-12-10T10:00:00Z"] * 5   # without updated_at, created_at
    assert out["empty"] == [] and out["noFolders"] == ["No project"]


@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_a_launch_says_its_state_with_the_words_of_a_run(lang):
    pairs = {"running": "running", "claimed": "running", "validating": "running", "ready": "queued", "blocked": "queued",
             "paused": "paused", "needs_changes": "paused", "submitted": "completed", "accepted": "completed",
             "failed": "failed", "cancelled": "cancelled"}
    out = run_node(MODEL + f"""
      setLanguage({json.dumps(lang)});
      const pairs = {json.dumps(pairs)};
      const same = Object.entries(pairs).map(([status, run]) => {{
        const launch = m.launchItems([{{ task_id: "gui-executor-x", status, state: status === "ready" || status === "blocked" ? "open" : status }}])[0];
        const twin = m.runItems([{{ id: "r1", status: run }}])[0];
        return [status, launch.dot === twin.dot && launch.detail === twin.detail, launch.dot, launch.detail];
      }});
      const every = {json.dumps(list(STATUSES))}.map((status) => [status, m.launchItems([{{ task_id: "x", status, state: status }}])[0].detail]);
      console.log(JSON.stringify({{ same, every }}));
    """)
    assert all(row[1] for row in out["same"]), out["same"]
    assert {row[0] for row in out["same"]} == set(STATUSES)          # every task status has a run's words
    assert all(detail and detail != status for status, detail in out["every"]), out["every"]
    words = {row[0]: (row[2], row[3]) for row in out["same"]}
    if lang == "es":
        assert words["running"] == ("working", "En ejecución") and words["submitted"] == ("finished", "Completada")
        assert words["failed"] == ("error", "Falló") and words["cancelled"] == ("finished", "Cancelada")
        assert words["paused"] == ("working", "Pausada")


@needs_node
def test_a_launch_and_its_app_session_make_one_row_and_a_launch_with_no_folder_makes_no_task_group():
    out = run_node(MODEL + r"""
      const A = __A__, B = __B__;
      const folders = [{ id: "F1", name: "sitio", path: "D:\\Projects\\Example\\site-web" }];
      const at = "2026-12-10T10:00:00Z";
      const launchA = (extra = {}) => ({ task_id: A, title: "Fix the page title", state: "running", status: "running",
        folder_id: "F1", executor_id: "codex_cli", created_at: at, updated_at: at, ...extra });
      const launchB = { task_id: B, title: "Summarize", state: "running", status: "running", folder_id: null,
        executor_id: "claude_cli", created_at: at, updated_at: at };
      const appSession = (taskIds) => ({ id: "codex:a1", source: "codex", title: "Fix the page title", status: "active",
        cwd: "D:\\Projects\\Example\\site-web", task_ids: taskIds, updated_at: at });
      // A launch with no folder works in <local_dir>/executor_runs/task-<task id>; before the link its session says only that.
      const noFolderSession = { id: "claude:b1", source: "claude", title: null, status: "active", task_ids: [],
        cwd: "C:\\Users\\person\\.maf\\executor_runs\\" + "task-" + B + "\\", updated_at: at };
      const otherSession = { id: "claude:c1", source: "claude", title: "Notes", status: "idle", task_ids: ["T-7"],
        cwd: "D:\\Projects\\Example\\site-web\\docs", updated_at: at };
      const view = (sessions, launches) => m.buildGroups(m.sessionItems(sessions, { launches, folders })
        .concat(m.launchItems(launches, folders))).map((group) => [group.name, group.items.map((item) => item.key)]);
      console.log(JSON.stringify({
        running: view([appSession([]), otherSession], [launchA()]),
        linked: view([appSession([A]), otherSession], [launchA({ state: "submitted", status: "submitted" })]),
        noFolder: view([noFolderSession], [launchB]),
        noFolderLinked: view([{ ...noFolderSession, task_ids: [B] }], [launchB]),
        notListed: view([appSession(["gui-executor-older"])], []),
      }));
    """.replace("__A__", json.dumps(LAUNCH_A)).replace("__B__", json.dumps(LAUNCH_B)))
    # While the app runs in the folder its session is not linked yet: two rows, in the same group (said here, not hidden).
    assert out["running"] == [["sitio", ["codex:a1", "claude:c1", "launch:" + LAUNCH_A]]]
    # Criterion 3: once the session is linked to the launch's task, one row for that launch.
    assert out["linked"] == [["sitio", ["claude:c1", "launch:" + LAUNCH_A]]]
    # Criterion 2: with no folder, the row is in «No project» and no group is named after the work folder.
    for groups in (out["noFolder"], out["noFolderLinked"]):
        assert groups == [["No project", ["launch:" + LAUNCH_B]]]
        assert not any(name.startswith("task-") for name, _ in groups)
    # A session linked to a launch that is not in the list (older than the 50 read) stays, as today.
    assert out["notListed"] == [["sitio", ["codex:a1"]]]


@needs_node
def test_the_current_row_of_a_launch_is_its_chat_address_and_the_other_rows_keep_their_rule():
    out = run_node(MODEL + r"""
      const launch = m.launchItems([{ task_id: "gui-executor-x", status: "running" }])[0];
      const run = m.runItems([{ id: "r1", status: "running" }], "simple")[0];
      const session = m.sessionItems([{ id: "claude:a", source: "claude" }])[0];
      console.log(JSON.stringify({
        exec: m.isCurrent(launch, { section: "new", kind: "exec", id: "gui-executor-x" }),
        otherExec: m.isCurrent(launch, { section: "new", kind: "exec", id: "gui-executor-y" }),
        plainNew: m.isCurrent(launch, { section: "new", id: null }),
        runThreadSameId: m.isCurrent(launch, { section: "new", id: "gui-executor-x" }),
        run: m.isCurrent(run, { section: "new", id: "r1" }), runAtExec: m.isCurrent(run, { section: "new", kind: "exec", id: "r1" }),
        session: m.isCurrent(session, { section: "sessions", id: "claude:a" }),
      }));
    """)
    assert out == {"exec": True, "otherExec": False, "plainNew": False, "runThreadSameId": False, "run": True,
                   "runAtExec": False, "session": True}


# -------- the bus (bus.js) --------

@needs_node
def test_publish_local_reaches_every_listener_without_the_stream():
    out = run_node(f"""
      const bus = await import({uri("bus.js")});
      const seen = [];
      const offA = bus.subscribe((body) => {{ seen.push(["a", body.type]); throw new Error("a broken view"); }});
      const offB = bus.subscribe((body) => {{ seen.push(["b", body.type, body.task_id ?? null]); }});
      bus.publishLocal({{ type: bus.EXECUTOR_LAUNCH_EVENT, task_id: "gui-executor-x" }});
      bus.publishLocal(null);
      bus.publishLocal("gui.executor_launch");
      bus.publishEvent({{ id: "1", type: "message", data: JSON.stringify({{ type: "run.updated", run_id: "r1" }}) }});
      offA(); offB();
      bus.publishLocal({{ type: "late" }});
      console.log(JSON.stringify({{ seen, name: bus.EXECUTOR_LAUNCH_EVENT }}));
    """)
    assert out["name"] == "gui.executor_launch"
    assert out["seen"] == [["a", "gui.executor_launch"], ["b", "gui.executor_launch", "gui-executor-x"],
                           ["a", "run.updated"], ["b", "run.updated", None]]


# -------- the sidebar (sidebar.js) --------

SIDEBAR_SCENE = DOM_PRELUDE + r"""
  document.addEventListener = () => {};
  document.removeEventListener = () => {};
  const { setCurrentMode } = await import(__GUI_MODE__);
  const { setLanguage, t } = await import(__I18N__);
  const { render, html } = await import(__PREACT__);
  const { Sidebar } = await import(__SIDEBAR__);
  const bus = await import(__BUS__);
  const { parseRoute } = await import(__ROUTE__);
  const reply = (payload, status = 200) => ({ ok: status < 400, status, json: async () => payload });
  const calls = [];
  const api = { sessions: [], launches: [], folders: [], launchesStatus: 200 };
  globalThis.fetch = async (path) => {
    calls.push(path);
    if (path.startsWith("/gui/api/sessions?")) return reply({ sessions: api.sessions, next_cursor: null, warnings: [], hint: null });
    if (path.startsWith("/gui/api/runs?")) return reply([]);
    if (path.startsWith("/gui/api/executors/launches?")) return api.launchesStatus === 200 ? reply({ launches: api.launches })
      : reply({ detail: { code: "internal", message: "Server message" } }, api.launchesStatus);
    if (path === "/gui/api/project-folders") return reply({ folders: api.folders });
    if (path === "/gui/api/offices") return reply({ offices: [] });
    if (path === "/gui/api/projects") return reply({ projects: [] });
    return reply({});
  };
  let hashChanges = 0;
  window.addEventListener("hashchange", () => { hashChanges += 1; });
  const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const byClass = (root, name) => allElements(root).find((node) => hasClass(node, name));
  const groupOf = (node) => { let item = node; while (item && !(item.localName === "details" && hasClass(item, "group"))) item = item.parentNode; return item; };
  const rows = (root) => allElements(root).filter((node) => node.localName === "a" && hasClass(node, "side-item")
    && (node.getAttribute("href") || "").startsWith("#")).map((node) => ({
      href: node.getAttribute("href"), current: node.getAttribute("aria-current"), tip: node.getAttribute("title"),
      title: byClass(node, "side-title")?.textContent ?? null, meta: byClass(node, "side-meta")?.textContent ?? null,
      dot: byClass(node, "status-dot")?.getAttribute("title") ?? null,
      group: byClass(groupOf(node) || node, "group-name")?.textContent ?? null }));
  const groups = (root) => allElements(root).filter((node) => hasClass(node, "group-name")).map((node) => node.textContent);
  const alerts = (root) => allElements(root).filter((node) => node.getAttribute?.("role") === "alert").map((node) => node.textContent);
  const show = async (root, route, mode) => {
    render(html`<${Sidebar} token="fake" status="connected" route=${route} sections=${[]} mode=${mode} />`, root);
    await waitUntil(() => allElements(root).some((node) => hasClass(node, "side-summary") && node.getAttribute("aria-busy") === "false"),
      5000, "the list");
    await pause(30);
  };
"""


def run_sidebar_scene(steps: str) -> dict:
    script = (SIDEBAR_SCENE + steps) \
        .replace("__GUI_MODE__", uri("gui-mode.js")).replace("__I18N__", uri("i18n.js")) \
        .replace("__PREACT__", json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())) \
        .replace("__SIDEBAR__", uri("sidebar.js")).replace("__BUS__", uri("bus.js")).replace("__ROUTE__", uri("route.js")) \
        .replace("__A__", json.dumps(LAUNCH_A)).replace("__B__", json.dumps(LAUNCH_B))
    return run_node(script, timeout=120)


@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_the_sidebar_shows_the_launches_in_their_folder_and_marks_the_open_chat(lang):
    out = run_sidebar_scene(r"""
      setLanguage(__LANG__);
      setCurrentMode("advanced");
      const now = new Date().toISOString();
      api.folders = [{ id: "F1", name: "sitio", path: "D:\\Projects\\Example\\site-web", available: true }];
      api.launches = [
        { task_id: __A__, title: "Fix the page title", state: "running", status: "running", folder_id: "F1",
          executor_id: "codex_cli", created_at: now, updated_at: now },
        { task_id: __B__, title: "Summarize the project", state: "submitted", status: "submitted", folder_id: null,
          executor_id: "claude_cli", created_at: now, updated_at: now },
      ];
      api.sessions = [
        { id: "codex:linked", source: "codex", title: "Fix the page title", cwd: "D:\\Projects\\Example\\site-web",
          status: "idle", task_ids: [__A__], updated_at: now },
        { id: "claude:folderless", source: "claude", title: null, status: "idle", task_ids: [], updated_at: now,
          cwd: "C:\\Users\\person\\.maf\\executor_runs\\task-" + __B__ },
        { id: "claude:notes", source: "claude", title: "Notes", cwd: "d:\\projects\\example\\SITE-WEB\\docs\\", status: "idle",
          task_ids: [], updated_at: now },
      ];
      const root = document.createElement("div");
      location._hash = "#sessions";
      await show(root, parseRoute(location.hash), "advanced");
      const listed = rows(root);
      // Criterion 4: a click on the row opens the launch's chat; that address marks the row.
      const href = listed.find((row) => row.title === "Fix the page title").href;
      location.hash = href;
      await show(root, parseRoute(location.hash), "advanced");
      const opened = rows(root);
      const out = { listed, opened, groups: groups(root), alerts: alerts(root), route: parseRoute(href), hashChanges,
        reads: calls.filter((path) => path.includes("/executors/launches") || path === "/gui/api/project-folders"),
        words: { now: t("sessions.just_now"), none: t("shell.no_project"), working: t("common.status.dot.working.label"),
          running: t("common.status.run.running.label"), finished: t("common.status.dot.finished.label"),
          complete: t("common.status.run.completed.label") } };
      render(null, root);
      console.log(JSON.stringify(out));
    """.replace("__LANG__", json.dumps(lang)))
    words = out["words"]
    listed = {row["title"]: row for row in out["listed"]}
    assert "/gui/api/executors/launches?limit=50" in out["reads"] and "/gui/api/project-folders" in out["reads"]
    fix = listed["Fix the page title"]
    assert fix["href"] == "#new/exec/" + LAUNCH_A and fix["group"] == "sitio"
    assert fix["meta"] == "Codex · " + words["now"] and fix["current"] is None
    assert fix["dot"] == f"{words['working']} ({words['running'].lower()})"
    assert fix["tip"] == "D:\\Projects\\Example\\site-web"
    summary = listed["Summarize the project"]
    assert summary["group"] == words["none"] and summary["href"] == "#new/exec/" + LAUNCH_B
    assert summary["dot"] == f"{words['finished']} ({words['complete'].lower()})"
    assert listed["Notes"]["group"] == "sitio"                                   # a session in the folder joins its launches
    # Criterion 3: the linked session and the folderless one are not rows of their own.
    assert sorted(listed) == ["Fix the page title", "Notes", "Summarize the project"]
    assert not any(name.startswith("task-") for name in out["groups"])           # criterion 2
    assert out["route"] == {"section": "new", "id": LAUNCH_A, "kind": "exec"}
    marked = [row["title"] for row in out["opened"] if row["current"] == "page"]
    assert marked == ["Fix the page title"]
    assert out["alerts"] == []


@needs_node
def test_a_folder_removed_from_the_register_moves_its_launches_to_no_project_and_a_failed_read_keeps_the_list():
    out = run_sidebar_scene(r"""
      setLanguage("en");
      setCurrentMode("advanced");
      const now = new Date().toISOString();
      api.folders = [{ id: "F1", name: "sitio", path: "D:\\Projects\\Example\\site-web" }];
      api.launches = [{ task_id: __A__, title: "Fix the page title", state: "running", status: "running", folder_id: "F1",
        executor_id: "codex_cli", created_at: now, updated_at: now }];
      const root = document.createElement("div");
      await show(root, { section: "new", id: null }, "advanced");
      const before = rows(root).map((row) => [row.title, row.group]);
      // The person removes the folder from the register; a launch notice reads the folders and the launches again.
      api.folders = [];
      bus.publishLocal({ type: bus.EXECUTOR_LAUNCH_EVENT, task_id: __A__ });
      await waitUntil(() => rows(root).some((row) => row.group === "No project"), 5000, "the move");
      const moved = rows(root).map((row) => [row.title, row.group]);
      const movedAlerts = alerts(root);
      // A read of the launches that fails leaves the rows it had.
      api.launchesStatus = 500;
      const reads = calls.length;
      bus.publishLocal({ type: bus.EXECUTOR_LAUNCH_EVENT, task_id: __A__ });
      await waitUntil(() => calls.slice(reads).some((path) => path.startsWith("/gui/api/executors/launches")), 5000, "the read");
      await pause(100);
      const kept = rows(root).map((row) => [row.title, row.group]);
      render(null, root);
      console.log(JSON.stringify({ before, moved, movedAlerts, kept, hashChanges }));
    """)
    assert out["before"] == [["Fix the page title", "sitio"]]
    assert out["moved"] == [["Fix the page title", "No project"]] and out["movedAlerts"] == []     # criterion 5
    assert out["kept"] == [["Fix the page title", "No project"]]
    assert out["hashChanges"] == 0


@needs_node
def test_a_launch_that_only_replaces_the_address_marks_its_row_without_a_route_notice():
    out = run_sidebar_scene(r"""
      setLanguage("en");
      setCurrentMode("advanced");
      const now = new Date().toISOString();
      api.launches = [
        { task_id: __A__, title: "Fix the page title", state: "running", status: "running", folder_id: null,
          executor_id: "codex_cli", created_at: now, updated_at: now },
        { task_id: __B__, title: "Summarize the project", state: "running", status: "running", folder_id: null,
          executor_id: "claude_cli", created_at: now, updated_at: now },
      ];
      const root = document.createElement("div");
      location._hash = "#new";
      await show(root, parseRoute(location.hash), "advanced");     // the route stays «#new», as the chat's does after a launch
      const before = rows(root).map((row) => [row.title, row.current]);
      // history.replaceState puts the launch's address in the bar: no hashchange, so no new route reaches the sidebar.
      location._hash = "#new/exec/" + __A__;
      bus.publishLocal({ type: bus.EXECUTOR_LAUNCH_EVENT, task_id: __A__ });
      await waitUntil(() => rows(root).some((row) => row.current === "page"), 5000, "the marked row");
      const after = rows(root).map((row) => [row.title, row.current]);
      // Another address (a plain one) marks nothing in the list again.
      location._hash = "#new";
      bus.publishLocal({ type: bus.EXECUTOR_LAUNCH_EVENT, task_id: __A__ });
      await waitUntil(() => rows(root).every((row) => row.current === null), 5000, "the mark gone");
      render(null, root);
      console.log(JSON.stringify({ before, after, hashChanges }));
    """)
    assert out["before"] == [["Fix the page title", None], ["Summarize the project", None]]
    assert out["after"] == [["Fix the page title", "page"], ["Summarize the project", None]]
    assert out["hashChanges"] == 0                      # no route notice: the chat that the route's counter keys is not remounted


# -------- a launch from «New session» with the sidebar beside it --------

LAUNCH_WITH_SIDEBAR = r"""
  document.addEventListener = () => {};
  document.removeEventListener = () => {};
  const { Sidebar } = await import(__SIDEBAR__);
  const bus = await import(__BUS__);
  const folderFetch = globalThis.fetch;
  globalThis.fetch = async (path, options = {}) => {   // what the shell around the sidebar reads, answered empty
    try { return await folderFetch(path, options); } catch (error) {
      if ((options.method || "GET") === "GET" && String(error.message).startsWith("Unexpected fake API request")) return reply({});
      throw error;
    }
  };
  const notices = [];
  bus.subscribe((body) => { if (body.type === bus.EXECUTOR_LAUNCH_EVENT) notices.push({ task_id: body.task_id ?? null, at: realNow() }); });
  let launchRows = [];
  api.routes["GET /gui/api/executors/launches?limit=50"] = () => reply({ launches: launchRows });
  api.routes["GET /gui/api/projects"] = () => reply({ projects: [] });
  api.routes["GET /gui/api/sessions?limit=100"] = () => reply({ sessions: [], next_cursor: null, warnings: [], hint: null });
  const groupOf = (node) => { let item = node; while (item && !(item.localName === "details" && hasClass(item, "group"))) item = item.parentNode; return item; };
  const sideRows = (root) => allElements(root).filter((node) => node.localName === "a" && hasClass(node, "side-item")
    && (node.getAttribute("href") || "").startsWith("#new/exec/")).map((node) => ({
      href: node.getAttribute("href"), title: byClass(node, "side-title")?.textContent ?? null,
      meta: byClass(node, "side-meta")?.textContent ?? null, dot: byClass(node, "status-dot")?.getAttribute("title") ?? null,
      group: byClass(groupOf(node) || node, "group-name")?.textContent ?? null }));
"""


@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_a_launch_in_a_folder_is_in_its_group_within_2_s_and_the_chat_does_not_move(lang):
    script = EXECUTOR + CLOCK + LAUNCH_WITH_SIDEBAR + r"""
      thaw();
      api.connections = [codex(50)];
      api.executors = codexOptions();
      api.folders = [folder("fld-1", "sitio")];
      setLanguage(__LANG__);
      setCurrentMode("advanced");
      const side = document.createElement("div");
      render(html`<${Sidebar} token="fake" status="connected" route=${{ section: "new", id: null }} sections=${[]} mode="advanced" />`, side);
      await waitUntil(() => allElements(side).some((node) => hasClass(node, "side-summary") && node.getAttribute("aria-busy") === "false"),
        5000, "the sidebar");
      const root = await mount(__LANG__);
      await openExecutor(root, "codex_cli", "gpt-test");
      await chooseRow(root, 1, "sitio");
      await ready(root, "Fix the page title");
      let hashChanges = 0;
      window.addEventListener("hashchange", () => { hashChanges += 1; });
      let release = null;
      api.routes["POST /gui/api/executors/launch"] = () => new Promise((resolve) => { release = resolve; });
      freeze();
      const clicked = Date.now();
      const clickedReal = realNow();
      submit(root);
      await waitFor(() => launches().length === 1 && Boolean(release), "the launch POST");
      const taskId = "gui-executor-" + launches()[0].body.launch_ref;
      const row = (state) => ({ task_id: taskId, title: "Fix the page title", state, status: state, folder_id: "fld-1",
        executor_id: "codex_cli", created_at: iso(clicked), updated_at: iso(clicked) });
      launchRows = [row("running")];
      await waitFor(() => sideRows(side).length === 1, "the launch row");
      const appeared = { after: realNow() - clickedReal, ...sideRows(side)[0], notices: notices.length };
      // The first read of the launch answers (the task exists): the history is told again.
      api.routes["GET /gui/api/executors/launch/" + taskId] = () => reply({ task: { task_id: taskId, state: "running",
        status: "running", sessions: [], attempts: [], routings: [] }, latest_result: null });
      await advance(4000);
      await waitFor(() => notices.length === 2, "the notice of the first read");
      // The launch ends: the chat tells the history, which shows the row as finished.
      launchRows = [row("submitted")];
      release(reply({ task_id: taskId, launch: { outcome: "submitted" }, status: { task: { task_id: taskId, state: "submitted",
        status: "submitted", sessions: [], attempts: [{ outcome: "submitted", created_at: iso(clicked + 3000) }] },
        latest_result: { summary: "Checked 28 pages.", attempt: 1, ref: "result://" + taskId + "/1" } } }));
      await waitFor(() => notices.length === 3, "the notice of the end");
      const finishedWord = t("common.status.dot.finished.label");
      await waitFor(() => (sideRows(side)[0]?.dot || "").startsWith(finishedWord), "the finished row");
      const out = { appeared, ended: sideRows(side)[0], notices: notices.map((notice) => notice.task_id), taskId, hashChanges,
        chat: Boolean(byClass(root, "ns-executor-response")), rows: sideRows(side).length,
        words: { now: t("sessions.just_now"), finished: finishedWord, complete: t("common.status.run.completed.label") } };
      render(null, root);
      render(null, side);
      console.log(JSON.stringify(out));
    """
    script = FOLDER_SCENE + script
    script = script.replace("__GUI_MODE__", uri("gui-mode.js")).replace("__I18N__", uri("i18n.js")) \
        .replace("__PREACT__", json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())) \
        .replace("__NEW_SESSION__", uri("new-session.js")).replace("__SIDEBAR__", uri("sidebar.js")) \
        .replace("__BUS__", uri("bus.js")).replace("__LANG__", json.dumps(lang))
    out = run_node(script, timeout=120)
    appeared, words = out["appeared"], out["words"]
    # Criterion 1: within 2 s of the click the group «sitio» has the launch's row, titled, aged «just now».
    assert appeared["after"] <= 2000, appeared
    assert appeared["group"] == "sitio" and appeared["title"] == "Fix the page title"
    assert appeared["meta"] == "Codex · " + words["now"] and appeared["href"] == "#new/exec/" + out["taskId"]
    assert appeared["notices"] == 1                                                # the click told the history
    # The first read and the end tell it again; every notice names the launch.
    assert out["notices"] == [out["taskId"]] * 3
    assert out["ended"]["dot"] == f"{words['finished']} ({words['complete'].lower()})" and out["rows"] == 1
    assert out["chat"] is True
    assert out["hashChanges"] == 0                                                 # criterion 7: the chat never moved


@needs_node
def test_the_sidebar_never_asks_for_the_chats_again_while_it_waits_for_them():
    """A slow list used to pile up one request per event and per minute until the browser had no connection left."""
    out = run_sidebar_scene(r"""
      setCurrentMode("advanced");
      const inner = globalThis.fetch;
      const waiting = [];
      let asked = 0;
      globalThis.fetch = (path) => {
        if (!path.startsWith("/gui/api/sessions?")) return inner(path);
        asked += 1;
        return new Promise((resolve) => waiting.push(() => resolve(reply({ sessions: api.sessions, next_cursor: null, warnings: [], hint: null }))));
      };
      const root = document.createElement("div");
      const draw = (status) => render(html`<${Sidebar} token="fake" status=${status} route=${parseRoute("#sessions")} sections=${[]} mode="advanced" />`, root);
      for (let turn = 0; turn < 4; turn += 1) { draw("connected"); await pause(30); draw("reconnecting"); await pause(30); }
      const whileWaiting = asked;
      const now = new Date().toISOString();
      waiting.shift()();                 // the first answer is the old, empty list
      await pause(60);
      const after = asked;               // what was asked for meanwhile is read once, not four times
      api.sessions = [{ id: "claude:notes", source: "claude", title: "Notes", cwd: "D:\\Example", status: "idle", task_ids: [], updated_at: now }];
      waiting.shift()?.();
      await pause(60);
      const out = { whileWaiting, after, end: asked, titles: rows(root).map((row) => row.title) };
      render(null, root);
      console.log(JSON.stringify(out));
    """)
    assert out == {"whileWaiting": 1, "after": 2, "end": 2, "titles": ["Notes"]}
