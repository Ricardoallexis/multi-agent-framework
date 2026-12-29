# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""The single-app chat clears locally and keeps its launch choices."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR
from tests.test_gui_executor_chat_tracking import scene
from tests.test_gui_executor_reopen import scene as reopen_scene


NODE = shutil.which("node")
JS = STATIC_DIR / "js"
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def node(body: str) -> dict:
    script = f"import {{ parseClearCommand }} from {json.dumps((JS / 'chat-switch-model.js').as_uri())};\n" + body
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", cwd=STATIC_DIR, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@needs_node
def test_only_bare_clear_commands_are_intercepted():
    assert node("console.log(JSON.stringify(Object.fromEntries([' /clear ', '/LIMPIAR', '/clear something', '/clearx'].map(x => [x, parseClearCommand(x)]))))") == {
        " /clear ": True, "/LIMPIAR": True, "/clear something": False, "/clearx": False,
    }


@needs_node
def test_chat_wires_clear_before_follow_up_and_review():
    source = (JS / "new-session.js").read_text(encoding="utf-8")
    send = source[source.index("  function send(value) {", source.index("function SingleExecutorSession(")):
                  source.index("  function startOver()", source.index("function SingleExecutorSession("))]
    assert "parseClearCommand" in send
    assert send.index("parseClearCommand") < send.index("if (canFollow)")
    assert send.index("parseClearCommand") < send.index("decisionHub.current?.handle")


@needs_node
def test_the_button_and_the_command_share_the_clear_action():
    source = (JS / "new-session.js").read_text(encoding="utf-8")
    session = source[source.index("function SingleExecutorSession("):source.index("export function NewSession(")]
    assert 'onClear=${freshChat}' in session                                  # «/clear» and «/limpiar»
    assert '<${FreshChat} topic="chat.clear"' in session and 'onClick=${freshChat} />' in session     # UX-T34: the button beside the title
    assert "new_session.start_over" not in source                            # the old button at the end is gone


@needs_node
def test_busy_chat_clears_from_menu_without_waiting_for_its_post():
    out = scene(r"""
      const run = await launchAndHold({ appearsAt: 0, mode: "advanced" });
      await advance(5000);
      const root = run.root;
      await waitFor(() => Boolean(buttonNamed(root, t("chat_switch.plus_clear"))), "the clear menu entry");
      click(buttonNamed(root, t("chat_switch.plus_clear")));
      await waitFor(() => location.hash === "#new" && !byClass(root, "ns-track") && !box(root).disabled,
        "a new writable chat");
      await waitFor(() => byId(root, "ns-executor-trigger")?.textContent.trim() === "gpt-test", "the same model, chosen");
      const before = { hash: location.hash, notice: byClass(root, "ns-cleared-notice")?.textContent || "",
        link: allElements(byClass(root, "ns-cleared-notice")).find((node) => node.localName === "a")?.getAttribute("href") || "",
        pill: byId(root, "ns-executor-trigger")?.textContent.trim() || "", choice: byId(root, "ns-executor-trigger")?.getAttribute("title") || "", posts: launches().length };
      let freshRelease;
      api.routes["POST /gui/api/executors/launch"] = () => new Promise((resolve) => { freshRelease = resolve; });
      await ready(root, "Do the next task");
      submit(root);
      await waitFor(() => launches().length === 2 && Boolean(freshRelease), "the new launch without waiting");
      await pause(100);
      const sent = { box: box(root).value, track: Boolean(byClass(root, "ns-track")), posts: launches().length,
        notice: byClass(root, "ns-cleared-notice")?.textContent || "" };
      run.release(refuse(409, "executor_busy"));
      await pause(100);
      const after = { box: box(root).value, track: Boolean(byClass(root, "ns-track")), posts: launches().length,
        notice: byClass(root, "ns-cleared-notice")?.textContent || "" };
      console.log(JSON.stringify({ before, sent, after, old: run.taskId }));
      render(null, root);
    """)
    assert out["before"]["hash"] == "#new"
    assert out["before"]["posts"] == 1
    assert out["before"]["link"] == "#new/exec/" + out["old"]
    assert "still working" in out["before"]["notice"]
    assert out["before"]["pill"] == "gpt-test" and out["before"]["choice"] == "Codex · gpt-test"
    assert out["after"]["box"] == "" and out["after"]["track"] is True
    assert out["after"]["posts"] == 2
    assert out["after"] == out["sent"] and out["sent"]["notice"] == ""   # the late refusal changes nothing; the notice went with the message


@needs_node
def test_start_over_from_reopened_chat_keeps_choice_and_blocks_a_missing_folder():
    out = reopen_scene(r"""
      api.connections = [codex(50)];
      api.executors = codexOptions(["high"]);
      api.routes["GET " + STATUS_PATH] = () => reply(doneOf(Date.now() - 10000, 5,
        { request: { ...REQUEST, folder_id: "missing-folder" } }));
      api.routes["GET /gui/api/project-folders"] = () => reply({ folders: [] });
      const root = await reopen("#new/exec/" + TASK_ID, { mode: "advanced" });
      await waitFor(() => Boolean(buttonNamed(root, t("chat_switch.plus_clear"))), "the reopened chat");
      click(buttonNamed(root, t("chat_switch.plus_clear")));
      await waitFor(() => location.hash === "#new" && Boolean(byClass(root, "ns-folder-bar")), "the new chat");
      await waitFor(() => allElements(root).some((node) => node.textContent === t("new_session.folder_error_missing")),
        "the missing-folder reason");
      const seen = { hash: location.hash, pill: byId(root, "ns-executor-trigger")?.textContent.trim() || "",
        choice: byId(root, "ns-executor-trigger")?.getAttribute("title") || "", folder: byClass(root, "ns-folder-bar")?.textContent || "",
        reason: t("new_session.folder_error_missing"), text: root.textContent,
        sendDisabled: byClass(root, "ns-send")?.disabled, posts: writes().length,
        notice: Boolean(byClass(root, "ns-cleared-notice")) };
      console.log(JSON.stringify(seen));
      render(null, root);
    """)
    assert out["hash"] == "#new" and out["pill"] == "gpt-test · High" and out["choice"] == "Codex · gpt-test · High"
    assert out["reason"] in out["text"]
    assert out["sendDisabled"] is True and out["posts"] == 0
    assert out["notice"] is True                       # UX-T34: one way to start over, and it always says where the old chat is


@needs_node
def test_clear_command_in_follow_up_creates_no_post_and_links_the_old_chat():
    out = scene(r"""
      const run = await launchAndHold({ appearsAt: 0 });
      await advance(5000);
      await answer(run, finished(run));
      type(run.root, "/limpiar");
      await pause(50);
      submit(run.root);
      await waitFor(() => location.hash === "#new" && Boolean(byClass(run.root, "ns-cleared-notice")),
        "the cleared chat");
      const notice = byClass(run.root, "ns-cleared-notice");
      console.log(JSON.stringify({ posts: launches().length, box: box(run.root).value,
        link: allElements(notice).find((node) => node.localName === "a")?.getAttribute("href"), old: run.taskId }));
      render(null, run.root);
    """)
    assert out == {"posts": 1, "box": "", "link": "#new/exec/" + out["old"], "old": out["old"]}


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_plus_clear_preserves_unsent_text_in_both_modes(mode):
    out = scene(r"""
      const run = await launchAndHold({ appearsAt: 0, mode: __MODE__ });
      await advance(5000);
      await answer(run, finished(run));
      type(run.root, "Keep this draft");
      await waitFor(() => Boolean(buttonNamed(run.root, t("chat_switch.plus_clear"))), "the clear option");
      click(buttonNamed(run.root, t("chat_switch.plus_clear")));
      await waitFor(() => location.hash === "#new" && Boolean(byClass(run.root, "ns-cleared-notice")),
        "the cleared chat");
      console.log(JSON.stringify({ posts: launches().length, box: box(run.root).value,
        notice: byClass(run.root, "ns-cleared-notice").getAttribute("role") }));
      render(null, run.root);
    """.replace("__MODE__", json.dumps(mode)))
    assert out == {"posts": 1, "box": "Keep this draft", "notice": "status"}


@needs_node
def test_reopened_chat_keeps_model_and_folder_for_the_next_confirmation_with_the_level_of_the_person():
    out = reopen_scene(r"""
      api.connections = [codex(50)];
      api.executors = codexOptions(["medium", "high"]);      // UX-T33: the old chat ran with High; the level of a new one is the person's, Normal
      const oldFolder = { id: "folder-1", name: "Work", path: "C:/work", available: true, permission: "read" };
      api.routes["GET " + STATUS_PATH] = () => reply(doneOf(Date.now() - 10000, 5,
        { request: { ...REQUEST, folder_id: oldFolder.id } }));
      api.routes["GET /gui/api/project-folders"] = () => reply({ folders: [oldFolder] });
      const root = await reopen("#new/exec/" + TASK_ID, { mode: "advanced" });
      await waitFor(() => Boolean(buttonNamed(root, t("chat_switch.plus_clear"))), "the reopened chat");
      click(buttonNamed(root, t("chat_switch.plus_clear")));
      await waitFor(() => location.hash === "#new" && byClass(root, "ns-folder-bar")?.textContent.includes("Work"),
        "the old folder in the new chat");
      await ready(root, "Do the next task");
      submit(root);
      await waitFor(() => Boolean(byClass(root, "ns-confirm")) || launches().length === 1,
        "the ordinary launch flow");
      const confirmation = byClass(root, "ns-confirm")?.textContent || "";
      if (confirmation) click(buttonNamed(root, t("new_session.approve_and_launch")));
      await waitFor(() => launches().length === 1, "the confirmed launch");
      const seen = { posts: launches().length, folder: byClass(root, "ns-folder-bar")?.textContent || "",
        confirmation, body: launches()[0].body, hash: location.hash };
      console.log(JSON.stringify(seen));
      render(null, root);
    """)
    assert out["posts"] == 1
    assert "Work" in out["folder"] and out["hash"] == "#new"
    assert out["body"]["executor_id"] == "codex_cli"
    assert out["body"]["model"] == "gpt-test" and out["body"]["effort"] == "medium"
    assert out["body"]["folder_id"] == "folder-1"


@needs_node
def test_clear_leaves_an_open_review_in_the_previous_chat():
    out = scene(r"""
      const run = await launchAndHold({ appearsAt: 0 });
      await advance(5000);
      await answer(run, { ...finished(run), chain: { step: "reviewing", state: "running" } });
      await waitFor(() => Boolean(buttonNamed(run.root, t("chat_switch.plus_clear"))), "the clear option");
      click(buttonNamed(run.root, t("chat_switch.plus_clear")));
      await waitFor(() => location.hash === "#new" && !byClass(run.root, "ns-track"), "the new chat");
      console.log(JSON.stringify({ posts: launches().length, reviewPosts: calls.filter((call) =>
        call.method === "POST" && call.path.includes("/review")).length,
        notice: Boolean(byClass(run.root, "ns-cleared-notice")), box: box(run.root).value }));
      render(null, run.root);
    """)
    assert out == {"posts": 1, "reviewPosts": 0, "notice": True, "box": ""}


@needs_node
def test_a_late_folder_read_cannot_replace_the_folder_chosen_in_the_new_chat():
    out = reopen_scene(r"""
      api.connections = [codex(50)];
      api.executors = codexOptions();
      const old = { id: "old-folder", name: "Old", path: "C:/old", available: true, permission: "read" };
      const other = { id: "other-folder", name: "Other", path: "C:/other", available: true, permission: "read" };
      api.folders = [other];
      api.routes["GET " + STATUS_PATH] = () => reply(doneOf(Date.now() - 10000, 5,
        { request: { ...REQUEST, folder_id: old.id } }));
      let release, reads = 0;
      api.routes["GET /gui/api/project-folders"] = () => {
        reads += 1;
        return reads === 1 ? new Promise((resolve) => { release = resolve; }) : reply({ folders: [other] });
      };
      const root = await reopen("#new/exec/" + TASK_ID);
      await waitFor(() => Boolean(buttonNamed(root, t("chat_switch.plus_clear"))), "the reopened chat");
      click(buttonNamed(root, t("chat_switch.plus_clear")));
      await waitFor(() => Boolean(release) && location.hash === "#new", "the pending folder read");
      await chooseRow(root, 1, "Other");
      release(reply({ folders: [old] }));
      await pause(80);
      console.log(JSON.stringify({ folder: byClass(root, "ns-folder-btn")?.textContent || "",
        unavailable: Boolean(byClass(root, "ns-folder-unavailable")), posts: writes().filter((call) => call.method === "POST").length }));
      render(null, root);
    """)
    assert "Other" in out["folder"] and "Old" not in out["folder"]
    assert out["unavailable"] is False and out["posts"] == 0


@needs_node
def test_a_reopened_chat_whose_app_still_works_says_so_and_nothing_stops():
    out = reopen_scene(r"""
      api.connections = [codex(50)];
      api.executors = codexOptions(["high"]);
      api.routes["GET " + STATUS_PATH] = () => reply(statusOf(Date.now() - 10000));
      const root = await reopen("#new/exec/" + TASK_ID);
      await waitFor(() => Boolean(byClass(root, "ns-plus")), "the reopened chat");
      await waitFor(() => Boolean(buttonNamed(root, t("chat_switch.plus_clear"))), "the clear entry");
      click(buttonNamed(root, t("chat_switch.plus_clear")));
      await waitFor(() => location.hash === "#new" && Boolean(byClass(root, "ns-cleared-notice")), "the new chat");
      console.log(JSON.stringify({ notice: byClass(root, "ns-cleared-notice").textContent, posts: writes().length,
        expected: [t("chat_switch.cleared_notice"), t("chat_switch.cleared_running_note"), t("chat_switch.cleared_open_old")].join(" ") }));
      render(null, root);
    """)
    assert out["notice"] == out["expected"]                       # the three sentences, each apart from the next
    assert out["posts"] == 0


@needs_node
@pytest.mark.parametrize("state", ["submitted", "accepted", "failed", "cancelled", "paused"])
def test_a_reopened_chat_in_any_ended_state_clears_with_its_app_and_model_and_the_level_of_the_person(state):
    out = reopen_scene(r"""
      api.connections = [codex(50)];
      api.executors = codexOptions(["medium", "high"]);      // UX-T33: the old chat ran with High; the level of a new one is the person's, Normal
      api.routes["GET " + STATUS_PATH] = () => reply(statusOf(Date.now() - 10000, { state: __STATE__, status: __STATE__,
        attempts: [{ outcome: "submitted", created_at: iso(Date.now()) }] }));
      const root = await reopen("#new/exec/" + TASK_ID, { mode: "advanced" });
      await waitFor(() => Boolean(byClass(root, "ns-plus")), "the reopened chat");
      await waitFor(() => Boolean(buttonNamed(root, t("chat_switch.plus_clear"))), "the clear entry");
      click(buttonNamed(root, t("chat_switch.plus_clear")));
      await waitFor(() => location.hash === "#new" && Boolean(byClass(root, "ns-cleared-notice")), "the new chat");
      const notice = byClass(root, "ns-cleared-notice").textContent;
      await pause(200);                                    // the effects of the new address ran
      await ready(root, "Do the next task");
      submit(root);
      await waitFor(() => launches().length === 1, "the launch");
      console.log(JSON.stringify({ body: launches()[0].body, running: notice.includes(t("chat_switch.cleared_running_note")) }));
      render(null, root);
    """.replace("__STATE__", json.dumps(state)))
    assert out["running"] is False
    assert (out["body"]["executor_id"], out["body"]["model"], out["body"]["effort"]) == ("codex_cli", "gpt-test", "medium")
    assert "folder_id" not in out["body"]


@needs_node
def test_a_late_refusal_of_the_old_chat_tells_the_history_and_leaves_the_new_screen_alone():
    out = scene(r"""
      const { subscribe, EXECUTOR_LAUNCH_EVENT } = await import(__BUS__);
      const told = [];
      subscribe((event) => { if (event?.type === EXECUTOR_LAUNCH_EVENT) told.push(event.task_id); });
      const run = await launchAndHold({ appearsAt: 0 });
      await advance(5000);
      await waitFor(() => Boolean(buttonNamed(run.root, t("chat_switch.plus_clear"))), "the clear entry");
      click(buttonNamed(run.root, t("chat_switch.plus_clear")));
      await waitFor(() => location.hash === "#new" && !box(run.root).disabled, "the new chat");
      type(run.root, "Being written now");
      const before = told.length;
      run.release(refuse(409, "executor_busy"));
      await pause(100);
      console.log(JSON.stringify({ told: told.slice(before), old: run.taskId, box: box(run.root).value, alerts: alerts(run.root) }));
      render(null, run.root);
    """.replace("__BUS__", json.dumps((JS / "bus.js").as_uri())))
    assert out["told"] == [out["old"]]                            # the row of a launch that never was goes at once
    assert out["box"] == "Being written now" and out["alerts"] == []


@needs_node
def test_a_launch_that_ends_after_the_person_left_still_is_the_last_app_and_keeps_its_folder_context():
    out = scene(r"""
      const kept = new Map();
      Object.defineProperty(window, "localStorage", { configurable: true, value: { getItem: (key) => kept.get(key) ?? null,
        setItem: (key, value) => { kept.set(key, String(value)); }, removeItem: (key) => { kept.delete(key); } } });
      const { readNewSessionExecutor, writeNewSessionExecutor } = await import(__SHELL__);
      api.folders = [folder("fld-1", "site-web")];
      const run = await launchAndHold({ appearsAt: 0 });
      const chosen = launches()[0].body.folder_id || "";
      await advance(5000);
      writeNewSessionExecutor("");
      location.hash = "#new";
      await waitFor(() => !byClass(run.root, "ns-track"), "the fresh screen");
      run.release(reply({ task_id: run.taskId, launch: { outcome: "submitted" }, status: finished(run) }));
      await pause(100);
      console.log(JSON.stringify({ last: readNewSessionExecutor(), chosen, track: Boolean(byClass(run.root, "ns-track")) }));
      render(null, run.root);
    """.replace("__SHELL__", json.dumps((JS / "shell-state.js").as_uri())))
    assert out["last"] == "codex_cli" and out["track"] is False


@needs_node
def test_the_text_of_an_open_confirmation_goes_to_the_new_chat():
    out = reopen_scene(r"""
      api.connections = [codex(95)];                       // the quota is nearly used up: a follow-up asks first
      api.executors = codexOptions(["high"]);
      api.routes["GET " + STATUS_PATH] = () => reply(doneOf(Date.now() - 10000, 5));
      const root = await reopen("#new/exec/" + TASK_ID);
      await waitFor(() => box(root) && !box(root).disabled, "the finished chat");
      await ready(root, "Not sent yet");
      submit(root);
      await waitFor(() => Boolean(card(root)), "the confirmation");
      await waitFor(() => Boolean(buttonNamed(root, t("chat_switch.plus_clear"))), "the clear entry");
      click(buttonNamed(root, t("chat_switch.plus_clear")));
      await waitFor(() => location.hash === "#new" && Boolean(byClass(root, "ns-cleared-notice")), "the new chat");
      console.log(JSON.stringify({ box: box(root).value, posts: launches().length, card: Boolean(card(root)) }));
      render(null, root);
    """)
    assert out == {"box": "Not sent yet", "posts": 0, "card": False}


FOLDER_CLEAR = r"""
  api.connections = [codex(50)];
  api.executors = codexOptions(["high"]);
  const withFolder = (id) => { api.routes["GET " + STATUS_PATH] = () => reply(doneOf(Date.now() - 10000, 5,
    { request: { ...REQUEST, folder_id: id } })); };
  const startOver = async (root) => {
    await waitFor(() => Boolean(buttonNamed(root, t("chat_switch.plus_clear"))), "the reopened chat");
    click(buttonNamed(root, t("chat_switch.plus_clear")));
    await waitFor(() => location.hash === "#new" && Boolean(byClass(root, "ns-folder-bar")) && !byClass(root, "ns-track"), "the new chat");
    await pause(200);                                      // the effects of the new address ran
  };
  const times = (root, text) => allElements(root).filter((node) => node.childNodes.length === 1 && node.textContent === text).length;
  const folderNote = (root) => byClass(root, "ns-folder-unavailable")?.textContent ?? null;
"""


@needs_node
def test_while_the_folder_is_read_the_box_waits_and_says_it_is_being_read():
    out = reopen_scene(FOLDER_CLEAR + r"""
      withFolder("fld-1");
      let release = null, reads = 0;
      api.routes["GET /gui/api/project-folders"] = () => { reads += 1;
        return reads < 2 ? reply({ folders: [folder("fld-1", "site-web")] }) : new Promise((resolve) => { release = release || resolve; }); };
      const root = await reopen("#new/exec/" + TASK_ID);
      await waitFor(() => reads === 1 && Boolean(stateNode(root) || byClass(root, "ns-executor-response")), "the chat");
      await pause(60);
      await startOver(root);
      type(root, "Do the next task");
      await pause(60);
      const reading = { note: folderNote(root), send: byClass(root, "ns-send").disabled, label: label(root) };
      submit(root); enter(root);
      await pause(60);
      reading.posts = launches().length;
      release(reply({ folders: [folder("fld-1", "site-web")] }));
      await waitFor(() => !byClass(root, "ns-send").disabled, "the folder is read");
      console.log(JSON.stringify({ reading, words: t("new_session.recent_folders_loading"), after: { note: folderNote(root), label: label(root) } }));
      render(null, root);
    """)
    assert out["reading"]["note"] == out["words"]                 # not «cannot be reached»: nobody knows that yet
    assert out["reading"]["send"] is True and out["reading"]["posts"] == 0
    assert out["after"]["note"] is None and out["after"]["label"].endswith(": site-web")


@needs_node
def test_a_folder_that_is_gone_is_said_once_and_opening_the_list_does_not_send_without_a_folder():
    out = reopen_scene(FOLDER_CLEAR + r"""
      withFolder("fld-gone");
      api.folders = [folder("fld-2", "other")];
      const root = await reopen("#new/exec/" + TASK_ID);
      await startOver(root);
      const missing = t("new_session.folder_error_missing");
      await waitFor(() => root.textContent.includes(missing), "the reason");
      type(root, "Do the next task");
      await pause(60);
      const said = { times: times(root, missing), note: folderNote(root), label: label(root), where: byClass(root, "ns-where").textContent };
      await openMenu(root, 1);
      await pause(60);
      const opened = { note: folderNote(root), send: byClass(root, "ns-send").disabled };
      click(byClass(root, "ns-folder-clear"));               // «Work without a folder» is the person's own choice
      await waitFor(() => !byClass(root, "ns-send").disabled, "no folder, by choice");
      console.log(JSON.stringify({ said, opened, missing, none: t("new_session.folder_none"), posts: launches().length }));
      render(null, root);
    """)
    said = out["said"]
    assert said["times"] == 1 and said["note"] == out["missing"] and said["label"] == out["none"]
    assert "()" not in said["where"] and ":  " not in said["where"]
    assert out["opened"] == {"note": out["missing"], "send": True} and out["posts"] == 0


@needs_node
def test_leaving_while_the_folder_is_read_does_not_leave_it_unreadable_for_ever():
    out = reopen_scene(FOLDER_CLEAR + r"""
      withFolder("fld-1");
      let release = null, hold = false;
      api.routes["GET /gui/api/project-folders"] = () => (hold && !release ? new Promise((resolve) => { release = resolve; })
        : reply({ folders: [folder("fld-1", "site-web")] }));
      const root = await reopen("#new/exec/" + TASK_ID);
      await waitFor(() => Boolean(buttonNamed(root, t("chat_switch.plus_clear"))), "the chat");
      await pause(60);
      hold = true;
      await startOver(root);
      location.hash = "#new/exec/" + TASK_ID;
      await waitFor(() => Boolean(buttonNamed(root, t("chat_switch.plus_clear"))), "the old chat again");
      release(reply({ folders: [folder("fld-1", "site-web")] }));
      await pause(60);
      location.hash = "#new";
      await waitFor(() => Boolean(byClass(root, "ns-folder-bar")), "the new screen");
      await pause(60);
      console.log(JSON.stringify({ note: folderNote(root), label: label(root) }));
      render(null, root);
    """)
    assert out["note"] is None and out["label"].endswith(": site-web")


@needs_node
def test_a_chat_without_a_folder_does_not_take_the_folder_remembered_from_before():
    out = reopen_scene(FOLDER_CLEAR + r"""
      const kept = new Map();
      Object.defineProperty(window, "localStorage", { configurable: true, value: { getItem: (key) => kept.get(key) ?? null,
        setItem: (key, value) => { kept.set(key, String(value)); }, removeItem: (key) => { kept.delete(key); } } });
      const { readNewSessionFolder, writeNewSessionFolder } = await import(__SHELL__);
      writeNewSessionFolder("fld-1");
      api.folders = [folder("fld-1", "site-web")];
      withFolder(null);
      const root = await reopen("#new/exec/" + TASK_ID);
      await startOver(root);
      await pause(100);
      type(root, "Do the next task");
      await waitFor(() => !byClass(root, "ns-send").disabled, "the box");
      submit(root);
      await waitFor(() => launches().length === 1, "the launch");
      console.log(JSON.stringify({ label: label(root), none: t("new_session.folder_none"), body: launches()[0].body, stored: readNewSessionFolder() }));
      render(null, root);
    """.replace("__SHELL__", json.dumps((JS / "shell-state.js").as_uri())))
    assert out["label"] == out["none"] and "folder_id" not in out["body"]
    assert out["stored"] == ""                                      # nor after a reload of the new chat


@needs_node
def test_a_recent_folder_that_cannot_be_opened_says_why_once():
    out = scene(r"""
      api.connections = [codex(50)];
      api.executors = codexOptions();
      api.folders = [folder("fld-9", "old-drive", { available: false, unavailable_reason: "folder_invalid" })];
      const root = await mount("en", "advanced");
      await openExecutor(root, "codex_cli", "gpt-test");
      const row = () => allElements(byClass(root, "ns-folders")).find((node) => node.localName === "button" && node.textContent.includes("old-drive"));
      await waitFor(() => Boolean(row()), "the recent folder");
      click(row());
      const why = t("new_session.folder_error_invalid");
      await waitFor(() => root.textContent.includes(why), "the reason");
      console.log(JSON.stringify({ times: root.textContent.split(why).length - 1 }));
      render(null, root);
    """)
    assert out["times"] == 1


@needs_node
def test_clear_on_an_empty_screen_with_a_blocked_folder_only_empties_the_box():
    out = scene(r"""
      api.connections = [codex(50)];
      api.executors = codexOptions();
      api.folders = [folder("fld-9", "old-drive", { available: false, unavailable_reason: "drive_or_folder_missing" })];
      const root = await mount("en");
      await openExecutor(root, "codex_cli", "gpt-test");
      await chooseRow(root, 1, "old-drive");
      type(root, "/clear");
      await pause(60);
      enter(root);
      await pause(60);
      const cleared = box(root).value;
      type(root, "A real message");
      await pause(60);
      enter(root);
      await pause(60);
      console.log(JSON.stringify({ cleared, kept: box(root).value, posts: launches().length, notice: Boolean(byClass(root, "ns-cleared-notice")) }));
      render(null, root);
    """)
    assert out == {"cleared": "", "kept": "A real message", "posts": 0, "notice": False}


@needs_node
def test_a_launch_without_a_name_of_its_own_is_cleared_too():
    out = scene(r"""
      const real = globalThis.crypto;
      Object.defineProperty(globalThis, "crypto", { value: undefined, configurable: true });
      const run = await launchAndHold({ appearsAt: 0 });
      const before = { ref: launches()[0].body.launch_ref ?? null, hash: location.hash };
      await waitFor(() => Boolean(buttonNamed(run.root, t("chat_switch.plus_clear"))), "the clear entry");
      click(buttonNamed(run.root, t("chat_switch.plus_clear")));
      await waitFor(() => !byClass(run.root, "ns-track") && !box(run.root).disabled, "the new chat");
      Object.defineProperty(globalThis, "crypto", { value: real, configurable: true });
      const after = { hash: location.hash, box: box(run.root).value, notice: byClass(run.root, "ns-cleared-notice")?.textContent.trim() ?? null };
      console.log(JSON.stringify({ before, after, said: t("chat_switch.cleared_notice") + " " + t("chat_switch.cleared_running_note") }));
      render(null, run.root);
    """)
    assert out["before"] == {"ref": None, "hash": "#new"}
    assert out["after"] == {"hash": "#new", "box": "", "notice": out["said"]}   # it has no address to link to


@needs_node
@pytest.mark.parametrize("text", ["/clear the table", "/clearx"])
def test_a_message_that_only_starts_like_the_command_is_sent_first_and_as_a_follow_up(text):
    out = reopen_scene(r"""
      api.connections = [codex(50)];
      api.executors = codexOptions();
      const root = await mount("en");
      await openExecutor(root, "codex_cli", "gpt-test");
      await ready(root, __TEXT__);
      submit(root);
      await waitFor(() => launches().length === 1, "the first message");
      render(null, root);
      api.routes["GET " + STATUS_PATH] = () => reply(doneOf(Date.now() - 10000, 5));
      const again = await reopen("#new/exec/" + TASK_ID);
      await waitFor(() => box(again) && !box(again).disabled, "the finished chat");
      await ready(again, __TEXT__);
      submit(again);
      await waitFor(() => launches().length === 2, "the follow-up");
      console.log(JSON.stringify({ sent: launches().map((call) => call.body.task), of: launches()[1].body.follow_up_of, id: TASK_ID }));
      render(null, again);
    """.replace("__TEXT__", json.dumps(text)))
    assert out["sent"] == [text, text] and out["of"] == out["id"]


@needs_node
def test_the_late_answer_of_the_old_launch_does_not_touch_the_folder_of_the_new_chat():
    out = scene(r"""
      const kept = new Map();
      Object.defineProperty(window, "localStorage", { configurable: true, value: { getItem: (key) => kept.get(key) ?? null,
        setItem: (key, value) => { kept.set(key, String(value)); }, removeItem: (key) => { kept.delete(key); } } });
      const { writeNewSessionFolder } = await import(__SHELL__);
      writeNewSessionFolder("fld-1");
      api.folders = [folder("fld-1", "site-web")];
      const run = await launchAndHold({ appearsAt: 0 });
      const root = run.root;
      await advance(5000);
      api.routes["GET /gui/api/project-folders"] = () => new Promise(() => {});       // the new chat is still reading its folder
      await waitFor(() => Boolean(buttonNamed(root, t("chat_switch.plus_clear"))), "the clear entry");
      click(buttonNamed(root, t("chat_switch.plus_clear")));
      await waitFor(() => location.hash === "#new" && Boolean(byClass(root, "ns-folder-unavailable")), "the new chat");
      const patches = () => calls.filter((call) => call.method === "PATCH").length;
      const before = patches();
      run.release(reply({ task_id: run.taskId, launch: { outcome: "submitted" }, status: finished(run) }));
      await waitFor(() => patches() > before, "the context of the old launch");
      await pause(100);
      console.log(JSON.stringify({ folder: launches()[0].body.folder_id, note: byClass(root, "ns-folder-unavailable")?.textContent ?? null,
        reading: t("new_session.recent_folders_loading") }));
      render(null, root);
    """.replace("__SHELL__", json.dumps((JS / "shell-state.js").as_uri())))
    assert out["folder"] == "fld-1" and out["note"] == out["reading"]


AFTER_CLEAR = r"""
  const clearFromMenu = async (root) => {
    await waitFor(() => Boolean(buttonNamed(root, t("chat_switch.plus_clear"))), "the clear entry");
    click(buttonNamed(root, t("chat_switch.plus_clear")));
    await waitFor(() => location.hash === "#new" && Boolean(byClass(root, "ns-cleared-notice")) && !box(root).disabled, "the new chat");
    await pause(200);                                      // the effects of the new address ran
  };
  const notices = (root) => allByClass(root, "ns-cleared-notice").map((node) =>
    allElements(node).find((item) => item.localName === "a").getAttribute("href"));
"""


@needs_node
def test_the_notice_goes_with_the_next_message_and_start_over_never_shows_it():
    out = scene(AFTER_CLEAR + r"""
      const run = await launchAndHold({ appearsAt: 0 });
      await advance(5000);
      await clearFromMenu(run.root);                       // the POST of the old chat is still open: a new screen
      const seen = { cleared: notices(run.root), old: "#new/exec/" + run.taskId };
      await ready(run.root, "Do the next task");
      submit(run.root);
      await waitFor(() => launches().length === 2, "the second launch");
      await pause(60);
      seen.sent = notices(run.root);
      const second = "gui-executor-" + launches()[1].body.launch_ref;
      api.routes["GET /gui/api/executors/launch/" + second] = () => reply({ ...finished(run), task: { ...finished(run).task, task_id: second } });
      run.release(reply({ task_id: second, launch: { outcome: "submitted" }, status: finished(run) }));
      await waitFor(() => Boolean(buttonNamed(run.root, t("chat_switch.plus_clear"))) && !buttonNamed(run.root, t("chat_switch.plus_clear")).disabled,
        "the second answer");
      await waitFor(() => !box(run.root).disabled, "the box of the second chat");
      type(run.root, "/clear"); await pause(50); submit(run.root);
      await waitFor(() => notices(run.root).length > 0 && !byClass(run.root, "ns-track"), "the third chat");
      seen.again = { shown: notices(run.root), second: "#new/exec/" + second };
      console.log(JSON.stringify(seen));
      render(null, run.root);
    """)
    assert out["cleared"] == [out["old"]] and out["sent"] == []
    assert out["again"]["shown"] == [out["again"]["second"]]      # one notice, of the chat just left


@needs_node
def test_clearing_the_new_chat_again_names_the_chat_that_was_just_left():
    out = scene(AFTER_CLEAR + r"""
      const run = await launchAndHold({ appearsAt: 0 });
      await advance(5000);
      await clearFromMenu(run.root);
      await ready(run.root, "Do the next task");
      submit(run.root);
      await waitFor(() => launches().length === 2, "the second launch");
      await pause(60);
      run.release(reply({ task_id: "gui-executor-" + launches()[1].body.launch_ref, launch: { outcome: "submitted" }, status: finished(run) }));
      await waitFor(() => Boolean(buttonNamed(run.root, t("chat_switch.plus_clear"))) && !buttonNamed(run.root, t("chat_switch.plus_clear")).disabled, "the answer");
      click(buttonNamed(run.root, t("chat_switch.plus_clear")));
      await waitFor(() => !byClass(run.root, "ns-track") && !box(run.root).disabled, "the clean screen");
      await pause(60);
      console.log(JSON.stringify({ shown: notices(run.root), hash: location.hash, left: "#new/exec/gui-executor-" + launches()[1].body.launch_ref }));
      render(null, run.root);
    """)
    assert out["shown"] == [out["left"]] and out["hash"] == "#new"


@needs_node
@pytest.mark.parametrize("busy", [True, False])
def test_another_chat_and_back_leave_the_notice_behind_and_keep_what_was_not_sent(busy):
    out = reopen_scene(AFTER_CLEAR + r"""
      const run = await launchAndHold({ appearsAt: 0 });
      await advance(5000);
      if (!__BUSY__) { await answer(run, finished(run)); type(run.root, "An unsent text"); }
      await clearFromMenu(run.root);
      const root = run.root;
      const seen = { cleared: notices(root).length };
      api.routes["GET " + STATUS_PATH] = () => reply(doneOf(Date.now() - 10000, 5));
      location.hash = "#new/exec/" + TASK_ID;               // another chat of the list
      await waitFor(() => Boolean(byClass(root, "ns-executor-response")), "another chat");
      seen.other = notices(root).length;
      location.hash = "#new";                                // «New session»
      await waitFor(() => !byClass(root, "ns-executor-response") && Boolean(box(root)), "the new session");
      if (!__BUSY__) await waitFor(() => Boolean(box(root).value), "what was not sent");
      await pause(100);
      seen.fresh = { notices: notices(root).length, box: box(root).value };
      console.log(JSON.stringify(seen));
      render(null, root);
    """.replace("__BUSY__", json.dumps(busy)))
    assert out == {"cleared": 1, "other": 0, "fresh": {"notices": 0, "box": "" if busy else "An unsent text"}}      # UX-T34


@needs_node
def test_another_app_chosen_after_clearing_never_gets_the_model_of_the_first():
    out = scene(AFTER_CLEAR + r"""
      api.routes["GET /gui/api/connections"] = () => reply({ connections: [codex(50), { id: "claude_cli", enabled: true, available: true }] });
      api.routes["GET /gui/api/composer/executors"] = () => reply({ executors: [...codexOptions(),
        { executor_id: "claude_cli", available: true, models: ["claude-test"], efforts: [] }] });
      const run = await launchAndHold({ appearsAt: 0, mode: "advanced" });
      await advance(5000);
      await clearFromMenu(run.root);
      const root = run.root;
      const row = () => allElements(root).find((node) => node.getAttribute?.("data-executor") === "codex_cli");
      await waitFor(() => Boolean(row()), "the apps");
      click(buttonNamed(root, t("new_session.back_to_model_session")));
      await waitFor(() => !byId(root, "ns-executor-trigger"), "the session with a model");
      const claude = () => allElements(root).find((node) => node.localName === "button" && node.textContent.includes("Claude"));
      await waitFor(() => Boolean(claude()), "Claude in the model's menu");
      click(claude());
      await waitFor(() => byId(root, "ns-executor-trigger")?.getAttribute("title") === "Claude · claude-test", "Claude's chat");
      await pause(100);
      type(root, "Do the next task");
      await pause(60);
      submit(root);
      await pause(100);
      console.log(JSON.stringify({ pill: byId(root, "ns-executor-trigger").textContent.trim(), notices: notices(root).length,
        body: launches()[1]?.body ?? null, send: byClass(root, "ns-send").disabled }));
      render(null, root);
    """)
    assert out["pill"] == "claude-test" and out["notices"] == 0
    assert out["body"] and out["body"]["model"] == "claude-test"  # not the first app's model, which only stops the send


@needs_node
def test_a_chat_opened_at_once_after_clearing_leaves_nothing_for_the_next_new_session():
    out = reopen_scene(AFTER_CLEAR + r"""
      api.connections = [codex(50)];
      api.executors = codexOptions();
      api.routes["GET " + STATUS_PATH] = () => reply(doneOf(Date.now() - 10000, 5));
      const root = await reopen("#new/exec/" + TASK_ID);
      await waitFor(() => Boolean(box(root)) && !box(root).disabled, "the chat");
      type(root, "An unsent text");
      await pause(60);
      await waitFor(() => Boolean(buttonNamed(root, t("chat_switch.plus_clear"))), "the clear entry");
      click(buttonNamed(root, t("chat_switch.plus_clear")));
      location.hash = "#new/exec/" + TASK_ID;                // another click before the clean screen is there
      await pause(300);
      location.hash = "#new";                                // «New session»
      await waitFor(() => !byClass(root, "ns-executor-response") && Boolean(box(root)), "the new session");
      await pause(300);
      console.log(JSON.stringify({ notices: notices(root).length, box: box(root).value }));
      render(null, root);
    """)
    assert out == {"notices": 0, "box": ""}
