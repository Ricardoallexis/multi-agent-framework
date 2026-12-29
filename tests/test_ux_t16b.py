# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T16b: the chat of a launch goes on in the same task.

When the app has finished (``submitted``), the box is back with up to 500 characters. A send posts ``follow_up_of`` (the
task) and the text; the chat draws the ``turns`` of the launch status in order. A 409 ``resume_unavailable`` says in plain
words why the app cannot go on with that session and offers «Continue in a new session», which only the person's click
posts (``follow_up_mode: "new_session"``). Failed, running or cancelled chats keep their box disabled. The clock and the
network are fakes here: no real time passes and no server runs."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from edge_gate import EDGE, needs_edge
from multiagent.gui import STATIC_DIR
from tests.test_gui5_t16 import EDGE_BOOT, EDGE_END
from tests.test_gui_executor_chat_tracking import CLOCK
from tests.test_gui_executor_reopen import TASK_ID
from tests.test_gui_executor_send_approves import EXECUTOR, SERIALIZE
from tests.test_gui_project_folders import run_folder_scene

JS = STATIC_DIR / "js"
I18N = STATIC_DIR / "i18n"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
KEYS = ["follow_up_placeholder", "follow_up_counter", "follow_up_long", "resume_open_in_app", "resume_no_session",
        "follow_up_new_session", "follow_up_busy", "follow_up_not_ready"]


def run_model(body: str) -> dict:
    script = body.replace("__MODEL__", json.dumps((JS / "new-session-model.js").as_uri())) \
        .replace("__I18N__", json.dumps((JS / "i18n.js").as_uri()))
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", timeout=60, cwd=STATIC_DIR)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


# --- the pure model --------------------------------------------------------------------------------------------------

@needs_node
def test_a_follow_up_body_names_the_task_never_a_folder_or_launch_and_new_session_only_when_asked():
    out = run_model(r"""
      const m = await import(__MODEL__);
      console.log(JSON.stringify({
        resume: m.executorLaunchBody("  Add a test ", "codex_cli", "gpt-a", "", false, "fld-1", "abc", { taskId: "gui-executor-x", mode: "resume" }),
        fresh: m.executorLaunchBody("Add a test", "codex_cli", "gpt-a", "high", true, "", "", { taskId: "gui-executor-x", mode: "new_session" }),
        launch: m.executorLaunchBody("Fix it", "codex_cli", "gpt-a", "", false, "fld-1", "abc"),
        limits: [m.FOLLOW_UP_MAX, m.FOLLOW_UP_COUNTER_FROM],
        reasons: ["session_open_in_app", "no_stored_session", "session_retired", "other"].map(m.resumeReasonKey),
      }));
    """)
    assert out["resume"] == {"task": "Add a test", "executor_id": "codex_cli", "model": "gpt-a", "effort": None,
                             "confirmed": True, "follow_up_of": "gui-executor-x"}
    assert out["fresh"] == {"task": "Add a test", "executor_id": "codex_cli", "model": "gpt-a", "effort": "high",
                            "confirmed": True, "follow_up_of": "gui-executor-x", "follow_up_mode": "new_session",
                            "accept_quota_warning": True}
    assert out["launch"] == {"task": "Fix it", "executor_id": "codex_cli", "model": "gpt-a", "effort": None,
                             "confirmed": True, "folder_id": "fld-1", "launch_ref": "abc"}
    assert out["limits"] == [500, 400]
    assert out["reasons"] == ["new_session.resume_open_in_app", "new_session.resume_no_session",
                              "new_session.resume_no_session", "new_session.resume_no_session"]


@needs_node
def test_the_turns_keep_their_order_and_a_status_without_turns_gives_none():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const turns = [{ by: "person", text: "One" }, { by: "app", attempt: 1, outcome: "submitted", summary: "Did one" },
        { by: "person", text: "Two" }, { by: "app", attempt: 2, outcome: "failed", summary: "" }, { by: "robot" }, null];
      console.log(JSON.stringify({ turns: m.followUpTurns(turns), none: [m.followUpTurns(undefined), m.followUpTurns([]), m.followUpTurns("x")] }));
    """)
    assert out["turns"] == [
        {"role": "user", "text": "One"}, {"role": "bot", "attempt": 1, "outcome": "submitted", "summary": "Did one"},
        {"role": "user", "text": "Two"}, {"role": "bot", "attempt": 2, "outcome": "failed", "summary": ""}]
    assert out["none"] == [None, None, None]


def _keys(lang: str) -> dict[str, str]:
    text = (I18N / lang / "new-session.js").read_text(encoding="utf-8")
    return dict(re.findall(r'^  "new_session\.([a-z_0-9]+)": "(.*)",$', text, flags=re.M))


def test_the_new_texts_exist_in_english_and_spanish_and_carry_the_cards_words():
    en, es = _keys("en"), _keys("es")
    for key in KEYS:
        assert key in en and key in es, key
    assert es["follow_up_placeholder"] == "Escribe para seguir con {app}…"
    assert es["follow_up_long"] == "Para un mensaje más largo, empieza un chat nuevo en esta carpeta"
    assert es["resume_open_in_app"].startswith("Abriste esta sesión en la app hace poco")
    assert es["resume_no_session"].startswith("La app ya no tiene esta sesión")
    assert es["follow_up_new_session"] == "Seguir en una sesión nueva"
    assert es["follow_up_busy"].startswith("La app todavía está trabajando")
    assert "{used}" in en["follow_up_counter"] and "{max}" in en["follow_up_counter"]
    for lang in ("en", "es"):
        text = (I18N / lang / "new-session.js").read_text(encoding="utf-8")
        assert text.rstrip().endswith("};") and "new_session.follow_up_placeholder" in text
        assert not text.rstrip().splitlines()[-2].lstrip().startswith('"new_session.follow_up')   # not at the end


# --- the screen in a fake DOM ----------------------------------------------------------------------------------------

FOLLOW = r"""
  const consoleProblems = [];
  for (const level of ["error", "warn"]) console[level] = (...args) => { consoleProblems.push(level + ": " + args.map(String).join(" ")); };
  process.on("unhandledRejection", (reason) => { consoleProblems.push("unhandled: " + String(reason)); });
  const TID = "gui-executor-" + "0123456789abcdef0123456789abcdef";
  const replaced = [];
  history.replaceState = (_state, _title, url) => { replaced.push(String(url)); location._hash = String(url); };
  const STATUS_PATH = "/gui/api/executors/launch/" + TID;
  const REQUEST = { title: "Fix the page title", objective: "Fix the page title", executor_id: "codex_cli",
    model: "gpt-test", effort: null, folder_id: null };
  const FIRST = [{ by: "person", text: "Fix the page title", at: "2026-12-10T10:00:00Z" },
    { by: "app", attempt: 1, outcome: "submitted", summary: "Fixed the title.", at: "2026-12-10T10:04:00Z" }];
  const SECOND = [...FIRST, { by: "person", text: "Add a test", at: "2026-12-10T10:05:00Z" },
    { by: "app", attempt: 2, outcome: "submitted", summary: "Added a test.", at: "2026-12-10T10:08:00Z" }];
  const NOW = Date.now() - 600000;
  const statusOf = (state, turns, extra = {}) => {
    const apps = turns.filter((turn) => turn.by === "app");
    const last = apps[apps.length - 1];
    return { executors: [], task: { task_id: TID, state, status: state, attempt: Math.max(1, apps.length), assignee: null,
      sessions: [], attempts: apps.map((turn) => ({ outcome: turn.outcome, created_at: turn.at, usage: { total_tokens: 18500 } })),
      routings: [{ seq: 1, created_at: iso(NOW) }], resume_blocked_until: null, hold: null, continuity: { mode: "manual" } },
      latest_result: last ? { summary: last.summary, attempt: last.attempt, ref: "result://" + TID + "/" + last.attempt } : null,
      request: REQUEST, turns, ...extra };
  };
  const conflict = (code, details = {}) => reply({ detail: { code, message: "Server message", details } }, 409);
  const firstPost = (state = "submitted", turns = FIRST) => {
    api.routes["POST /gui/api/executors/launch"] = () => reply({ task_id: TID, launch: { outcome: state }, status: statusOf(state, turns) });
    api.routes["GET " + STATUS_PATH] = () => reply(statusOf(state, turns));
  };
  const follows = () => launches().slice(1);
  const bubbleClasses = (root) => (byClass(root, "ns-thread")?.childNodes || []).filter((node) => node.nodeType === 1 && node.getAttribute("class")?.includes("ns-msg"))
    .map((node) => node.getAttribute("class"));
  const bubbleTexts = (root) => (byClass(root, "ns-thread")?.childNodes || []).filter((node) => node.nodeType === 1 && node.getAttribute("class")?.includes("ns-msg"))
    .map((node) => node.textContent);
  const sendBox = (root) => ({ disabled: box(root).disabled, max: box(root).getAttribute("maxlength"), placeholder: box(root).getAttribute("placeholder"),
    value: box(root).value, send: byClass(root, "ns-send")?.disabled });
  const startOver = (root, lang = "en") => buttonNamed(root, t("chat_switch.plus_clear"));
  const launchFirst = async ({ lang = "en", mode = "simple", state = "submitted", turns = FIRST, text = "Fix the page title" } = {}) => {
    thaw();
    calls.length = 0;
    api.connections = [codex(50)];
    api.executors = codexOptions();
    firstPost(state, turns);
    const root = await mount(lang, mode);
    await openExecutor(root, "codex_cli", "gpt-test");
    await ready(root, text);
    submit(root);
    await waitFor(() => launches().length === 1 && Boolean(byClass(root, "ns-executor-tracking")), "the first launch");
    await pause(60);
    return root;
  };
  const hold = () => {   // the next follow-up POST stays open until released
    const gate = {};
    api.routes["POST /gui/api/executors/launch"] = () => new Promise((resolve) => { gate.release = resolve; });
    return gate;
  };
  const sendFollow = async (root, text) => {
    type(root, text);
    await waitFor(() => !byClass(root, "ns-send").disabled, "the arrow is ready for the follow-up");
    submit(root);
  };
  const executorFollowBody = () => follows()[0]?.body;
"""


def scene(steps: str) -> dict:
    return run_folder_scene(EXECUTOR + CLOCK + FOLLOW + steps)


@needs_node
def test_after_a_submitted_launch_the_box_is_back_with_500_characters_and_start_over_stays():
    out = scene(r"""
      const root = await launchFirst();
      const seen = { box: sendBox(root), startOver: Boolean(startOver(root)), classes: bubbleClasses(root),
        counter: Boolean(byClass(root, "ns-follow-counter")), link: allElements(root).filter((n) => n.localName === "a"
          && n.textContent.trim() === t("new_session.follow_up_long")).map((n) => n.getAttribute("href")),
        words: t("new_session.follow_up_long") };
      type(root, "x".repeat(450));
      await waitFor(() => Boolean(byClass(root, "ns-follow-counter")), "the counter near the limit");
      seen.counter450 = byClass(root, "ns-follow-counter").textContent;
      type(root, "x".repeat(399));
      await waitFor(() => !byClass(root, "ns-follow-counter"), "no counter below 400");
      seen.console = consoleProblems;
      console.log(JSON.stringify(seen));
      render(null, root);
    """)
    assert out["box"]["disabled"] is False and out["box"]["max"] == "500"
    assert out["box"]["placeholder"].startswith("Type to continue with ") and out["box"]["placeholder"].endswith("…")
    assert out["box"]["value"] == "" and out["box"]["send"] is True        # nothing typed: the arrow waits
    assert out["startOver"] is True
    assert out["counter"] is False and out["counter450"] == "450 / 500"
    assert out["link"] == ["#new"] and out["words"] == "For a longer message, start a new chat in this folder"
    assert out["classes"] == ["ns-msg ns-user", "ns-msg ns-bot ns-executor-response"]   # the turns, the done line inside
    assert out["console"] == []


@needs_node
def test_a_follow_up_makes_one_post_with_the_task_and_its_text_and_the_box_is_left_empty_and_the_turns_follow():
    out = scene(r"""
      const root = await launchFirst();
      const first = launches()[0].body;
      const gate = hold();
      await sendFollow(root, "Add a test");
      await waitFor(() => follows().length === 1 && Boolean(gate.release), "the follow-up POST");
      await pause(60);
      const during = { box: sendBox(root), classes: bubbleClasses(root), texts: bubbleTexts(root), state: stateText(root),
        hash: location.hash, startOver: Boolean(startOver(root)) };
      api.routes["GET " + STATUS_PATH] = () => reply(statusOf("submitted", SECOND));
      gate.release(reply({ task_id: TID, launch: { outcome: "submitted" }, status: statusOf("submitted", SECOND) }));
      await waitFor(() => bubbleClasses(root).length === 4, "four bubbles");
      await pause(60);
      const after = { classes: bubbleClasses(root), texts: bubbleTexts(root), box: sendBox(root), posts: launches().length,
        body: executorFollowBody(), hash: location.hash };
      console.log(JSON.stringify({ first, during, after, you: t("new_session.you_prefix"), console: consoleProblems }));
      render(null, root);
    """)
    body = out["after"]["body"]
    assert out["after"]["posts"] == 2
    assert body == {"task": "Add a test", "executor_id": "codex_cli", "model": "gpt-test", "effort": None,
                    "confirmed": True, "follow_up_of": TASK_ID}              # criterion 2: no folder, no launch_ref
    assert re.fullmatch(r"[0-9a-f]{32}", out["first"]["launch_ref"])
    you = out["you"]
    # While it works: the person's bubble is there at once, then «Working», the box is closed, one address.
    assert out["during"]["box"]["value"] == "" and out["during"]["box"]["disabled"] is True
    assert out["during"]["texts"][2] == you + "Add a test"
    assert out["during"]["classes"][-2:] == ["ns-msg ns-user", "ns-msg ns-bot ns-track"] and out["during"]["state"].startswith("Working")
    assert out["during"]["hash"] == out["after"]["hash"] == "#new/exec/" + TASK_ID
    # Criterion 3: two turns of the person and two of the app, in order.
    assert out["after"]["classes"] == ["ns-msg ns-user", "ns-msg ns-bot ns-executor-response"] * 2
    assert [text.replace(you, "") for text in out["after"]["texts"]][::2] == ["Fix the page title", "Add a test"]
    assert "Added a test." in out["after"]["texts"][3] and "Fixed the title." in out["after"]["texts"][1]
    assert out["after"]["box"]["disabled"] is False and out["after"]["box"]["value"] == ""
    assert out["console"] == []


@needs_node
@pytest.mark.parametrize("lang,reason,phrase", [
    ("en", "session_open_in_app", "You opened this session in the app a moment ago."),
    ("en", "no_stored_session", "The app no longer has this session."),
    ("es", "session_retired", "La app ya no tiene esta sesión."),
    ("es", "session_open_in_app", "Abriste esta sesión en la app hace poco."),
])
def test_a_refused_resume_says_why_in_plain_words_and_the_new_session_only_posts_on_the_click(lang, reason, phrase):
    out = scene(r"""
      const root = await launchFirst({ lang: __LANG__ });
      const waiting = [...FIRST, { by: "person", text: "Add a test", at: "2026-12-10T10:05:00Z" }];
      api.routes["POST /gui/api/executors/launch"] = () => conflict("resume_unavailable", { reason: __REASON__ });
      api.routes["GET " + STATUS_PATH] = () => reply(statusOf("needs_changes", waiting));
      await sendFollow(root, "Add a test");
      await waitFor(() => Boolean(byClass(root, "ns-follow-resume")), "the plain sentence");
      await pause(60);
      const button = buttonNamed(root, t("new_session.follow_up_new_session"));
      const seen = { text: byClass(root, "ns-follow-resume").textContent, button: Boolean(button), posts: launches().length,
        box: sendBox(root), startOver: Boolean(startOver(root)), alerts: alerts(root), bubbles: bubbleTexts(root).length,
        name: t("new_session.follow_up_new_session") };
      api.routes["POST /gui/api/executors/launch"] = () => reply({ task_id: TID, launch: { outcome: "submitted" },
        status: statusOf("submitted", SECOND) });
      api.routes["GET " + STATUS_PATH] = () => reply(statusOf("submitted", SECOND));
      click(button);
      await waitFor(() => launches().length === 3, "the new-session POST");
      await waitFor(() => bubbleClasses(root).length === 4, "four bubbles after the new session");
      seen.second = launches()[2].body;
      seen.gone = !byClass(root, "ns-follow-resume");
      seen.console = consoleProblems;
      console.log(JSON.stringify(seen));
      render(null, root);
    """.replace("__LANG__", json.dumps(lang)).replace("__REASON__", json.dumps(reason)))
    assert phrase in out["text"] and out["button"] is True
    assert out["posts"] == 2                                      # the refused follow-up and nothing else: the person decides
    assert out["name"] == ("Seguir en una sesión nueva" if lang == "es" else "Continue in a new session")
    assert out["alerts"] == [] and out["startOver"] is True
    assert out["second"] == {"task": "Add a test", "executor_id": "codex_cli", "model": "gpt-test", "effort": None,
                             "confirmed": True, "follow_up_of": TASK_ID, "follow_up_mode": "new_session"}
    assert out["gone"] is True and out["console"] == []


@needs_node
@pytest.mark.parametrize("code,key", [("follow_up_busy", "follow_up_busy"), ("follow_up_not_ready", "follow_up_not_ready")])
def test_the_other_409s_say_so_and_give_the_text_back_or_offer_start_over(code, key):
    out = scene(r"""
      const root = await launchFirst({ lang: "es" });
      api.routes["POST /gui/api/executors/launch"] = () => conflict(__CODE__);
      await sendFollow(root, "Add a test");
      await waitFor(() => allElements(root).some((node) => node.getAttribute?.("role") === "alert"), "the message");
      await pause(60);
      console.log(JSON.stringify({ alerts: alerts(root), box: sendBox(root), startOver: Boolean(startOver(root)),
        expected: t("new_session." + __KEY__), resume: Boolean(byClass(root, "ns-follow-resume")),
        bubbles: bubbleTexts(root).length, console: consoleProblems }));
      render(null, root);
    """.replace("__CODE__", json.dumps(code)).replace("__KEY__", json.dumps(key)))
    assert out["alerts"] == [out["expected"]] and out["resume"] is False and out["console"] == []
    assert out["startOver"] is True and out["bubbles"] == 2        # the person's bubble goes back to the box
    assert out["box"]["value"] == "Add a test"                      # the text is given back, nothing was lost


@needs_node
@pytest.mark.parametrize("state", ["failed", "cancelled"])
def test_a_chat_that_failed_or_was_cancelled_keeps_its_box_open_and_offers_a_fresh_chat(state):
    out = scene(r"""
      const root = await launchFirst({ state: __STATE__ });
      console.log(JSON.stringify({ box: sendBox(root), startOver: Boolean(startOver(root)), counter: Boolean(byClass(root, "ns-follow-counter")),
        link: allElements(root).some((n) => n.localName === "a" && n.textContent.trim() === t("new_session.follow_up_long")),
        posts: launches().length }));
      render(null, root);
    """.replace("__STATE__", json.dumps(state)))
    # UX-T34: the person can write again; the empty box still sends nothing.
    assert out["box"]["disabled"] is False and out["box"]["send"] is True and out["startOver"] is True
    assert out["counter"] is False and out["link"] is False and out["posts"] == 1


@needs_node
def test_a_reopened_submitted_chat_can_go_on_and_a_running_one_cannot():
    out = scene(r"""
      freeze();
      api.routes["GET " + STATUS_PATH] = () => reply(statusOf("submitted", FIRST));
      const hash = "#new/exec/" + TID;
      const open = async (hashValue) => {
        setLanguage("en");
        setCurrentMode("simple");
        location._hash = hashValue;
        const root = document.createElement("div");
        render(html`<${NewSession} token="fake" mock=${false} />`, root);
        return root;
      };
      let root = await open(hash);
      await waitFor(() => Boolean(byClass(root, "ns-executor-response")), "the answer");
      await pause(100);
      const submitted = { box: sendBox(root), startOver: Boolean(startOver(root)), classes: bubbleClasses(root) };
      api.routes["POST /gui/api/executors/launch"] = () => reply({ task_id: TID, launch: { outcome: "submitted" },
        status: statusOf("submitted", SECOND) });
      api.routes["GET " + STATUS_PATH] = () => reply(statusOf("submitted", SECOND));
      await sendFollow(root, "Add a test");
      await waitFor(() => bubbleClasses(root).length === 4, "four bubbles");
      submitted.body = launches()[0].body;
      submitted.pill = byId(root, "ns-executor-trigger").disabled;
      render(null, root);
      calls.length = 0;
      api.routes["GET " + STATUS_PATH] = () => reply(statusOf("running", FIRST.slice(0, 1)));
      root = await open(hash);
      await waitFor(() => Boolean(stateText(root)), "the working line");
      await pause(60);
      const working = { box: sendBox(root), state: stateText(root), startOver: Boolean(startOver(root)),
        counter: Boolean(byClass(root, "ns-follow-counter")) };
      console.log(JSON.stringify({ submitted, working, console: consoleProblems }));
      render(null, root);
    """)
    assert out["submitted"]["box"]["disabled"] is False and out["submitted"]["box"]["max"] == "500"
    assert out["submitted"]["startOver"] is True
    assert out["submitted"]["classes"] == ["ns-msg ns-user", "ns-msg ns-bot ns-executor-response"]
    assert out["submitted"]["body"] == {"task": "Add a test", "executor_id": "codex_cli", "model": "gpt-test",
                                        "effort": None, "confirmed": True, "follow_up_of": TASK_ID}
    assert out["submitted"]["pill"] is False                         # the chip explains how to start a new chat; no app or model change
    assert out["working"]["box"]["disabled"] is True and out["working"]["state"].startswith("Working")
    assert out["working"]["startOver"] is True and out["working"]["counter"] is False
    assert out["console"] == []


@needs_node
@pytest.mark.parametrize("lang,phrase,button", [
    ("en", "Your message is saved, but Codex did not go on with this conversation.", "Continue in a new session"),
    ("es", "Tu mensaje quedó guardado, pero Codex no siguió esta conversación.", "Seguir en una sesión nueva"),
])
def test_a_reload_after_a_refused_resume_keeps_the_text_and_offers_the_new_session_again(lang, phrase, button):
    out = scene(r"""
      freeze();
      const waiting = [...FIRST, { by: "person", text: "Add a test", at: "2026-12-10T10:05:00Z" }];
      api.routes["GET " + STATUS_PATH] = () => reply(statusOf("needs_changes", waiting));
      setLanguage(__LANG__);
      setCurrentMode("simple");
      location._hash = "#new/exec/" + TID;
      const root = document.createElement("div");
      render(html`<${NewSession} token="fake" mock=${false} />`, root);
      await waitFor(() => Boolean(byClass(root, "ns-follow-resume")), "the notice after the reload");
      await pause(60);
      const seen = { text: byClass(root, "ns-follow-resume").textContent, texts: bubbleTexts(root), posts: launches().length,
        box: sendBox(root), startOver: Boolean(startOver(root)) };
      api.routes["POST /gui/api/executors/launch"] = () => reply({ task_id: TID, launch: { outcome: "submitted" },
        status: statusOf("submitted", SECOND) });
      api.routes["GET " + STATUS_PATH] = () => reply(statusOf("submitted", SECOND));
      click(buttonNamed(root, t("new_session.follow_up_new_session")));
      await waitFor(() => launches().length === 1, "the new-session POST");
      seen.body = launches()[0].body;
      seen.console = consoleProblems;
      console.log(JSON.stringify(seen));
      render(null, root);
    """.replace("__LANG__", json.dumps(lang)))
    assert phrase in out["text"] and out["posts"] == 0 and out["startOver"] is True   # nothing posts until the click
    assert any("Add a test" in text for text in out["texts"])                          # the saved text is still in the chat
    assert out["box"]["disabled"] is True
    assert out["body"] == {"task": "Add a test", "executor_id": "codex_cli", "model": "gpt-test", "effort": None,
                           "confirmed": True, "follow_up_of": TASK_ID, "follow_up_mode": "new_session"}
    assert out["console"] == []


@needs_node
def test_a_follow_up_asks_the_same_confirmation_as_the_first_send_for_a_folder_it_can_edit():
    out = scene(r"""
      thaw();
      REQUEST.folder_id = "fld-1";                  // the server's request names the task's folder
      api.connections = [codex(50)];
      api.executors = codexOptions();
      firstPost();
      const root = await mount("en");
      await openExecutor(root, "codex_cli", "gpt-test");
      api.folders = [folder("fld-1", "site-web", { permission: "write" })];
      await chooseRow(root, 1, "site-web");
      await ready(root, "Fix the page title");
      submit(root);
      await waitFor(() => Boolean(card(root)), "the card of the first send");
      click(buttonNamed(root, t("new_session.approve_and_launch")));
      await waitFor(() => launches().length === 1 && Boolean(byClass(root, "ns-executor-tracking")), "the first launch");
      await pause(60);
      await sendFollow(root, "Add a test");
      await waitFor(() => Boolean(card(root)), "the card of the follow-up");
      await pause(60);
      const asked = { posts: launches().length, reasons: reasons(root), box: sendBox(root), cardText: card(root).textContent };
      api.routes["POST /gui/api/executors/launch"] = () => reply({ task_id: TID, launch: { outcome: "submitted" },
        status: statusOf("submitted", SECOND) });
      api.routes["GET " + STATUS_PATH] = () => reply(statusOf("submitted", SECOND));
      click(buttonNamed(root, t("new_session.approve_and_launch")));
      await waitFor(() => launches().length === 2 && bubbleClasses(root).length === 4, "the approved follow-up");
      await pause(60);
      console.log(JSON.stringify({ asked, body: executorFollowBody(), card: Boolean(card(root)), console: consoleProblems }));
      render(null, root);
    """)
    assert out["asked"]["posts"] == 1 and out["asked"]["box"]["disabled"] is True
    assert len(out["asked"]["reasons"]) == 1 and "site-web" in out["asked"]["reasons"][0]
    assert "Add a test" in out["asked"]["cardText"]
    assert out["body"]["follow_up_of"] == TASK_ID and out["body"]["task"] == "Add a test" and "folder_id" not in out["body"]
    assert out["card"] is False and out["console"] == []


@needs_node
def test_the_source_has_one_poll_one_post_and_a_follow_up_never_names_a_folder_or_launch():
    source = (JS / "new-session.js").read_text(encoding="utf-8")
    executor = source[source.index("function SingleExecutorSession("):source.index("export function NewSession(")]
    assert executor.count("setInterval(") == 1 and executor.count("<${TrackClock}") == 1
    # one launch request for the first send and the follow-up; SEC-T09: it goes through the click, never a bare apiPost
    assert executor.count("launchWithClick(") == 1 and executor.count("apiPost(") == 0
    assert "follow_up_mode" not in executor and "innerHTML" not in executor


# --- real geometry in Edge (MAF_EDGE=1) ------------------------------------------------------------------------------

FOLLOW_MEASURE = r"""(() => {
  const rect = (node) => node.getBoundingClientRect();
  const inside = (node) => Boolean(node) && rect(node).left >= -0.5 && rect(node).right <= innerWidth + 0.5;
  const center = (node) => (rect(node).top + rect(node).bottom) / 2;
  const items = [...document.querySelectorAll(".ns-box-controls .ns-plus, .ns-box-controls .ns-auto-trigger, .ns-box-controls .ns-send")]
    .filter((node) => rect(node).height > 0);   // UX-T34: «+» is not drawn when it has nothing to offer
  const link = [...document.querySelectorAll("a")].find((node) => node.getAttribute("href") === "#new");
  return {
    counter: inside(document.querySelector(".ns-follow-counter")), link: inside(link),
    linkHidden: !link, row: Math.max(...items.map(center)) - Math.min(...items.map(center)), items: items.length,
    box: inside(document.querySelector(".ns-composer")),
    pageScroll: document.documentElement.scrollWidth - innerWidth,
  };
})()"""


@needs_node
@needs_edge
def test_the_box_the_counter_and_the_link_fit_at_390_px_and_the_bar_stays_in_one_row_in_edge(tmp_path):
    markup = run_folder_scene(EXECUTOR + CLOCK + FOLLOW + SERIALIZE + r"""
      const out = {};
      for (const lang of ["en", "es"]) {
        const root = await launchFirst({ lang });
        type(root, "x".repeat(450));
        await waitFor(() => Boolean(byClass(root, "ns-follow-counter")), "the counter in " + lang);
        out[lang] = root.childNodes.map(toHtml).join("");
        render(null, root);
      }
      console.log(JSON.stringify(out));
    """)
    page = tmp_path / "page.json"
    page.write_text(json.dumps(markup), encoding="utf-8")
    styles = tmp_path / "app-and-panels.css"
    styles.write_text((STATIC_DIR / "app.css").read_text(encoding="utf-8") + "\n"
                      + (STATIC_DIR / "panels.css").read_text(encoding="utf-8"), encoding="utf-8")
    body = f"""
      const page = JSON.parse(readFileSync({json.dumps(str(page))}, "utf8"));
      for (const [width, height] of [[375, 812], [390, 844]]) {{
        await resize(width, height);
        for (const lang of ["en", "es"]) {{
          await load(`<main class="content">${{page[lang]}}</main>`, ".ns-composer");
          cases.push({{ width, lang, ...(await evaluate({json.dumps(FOLLOW_MEASURE)})) }});
        }}
      }}
    """
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END, str(styles), str(STATIC_DIR / "new-session.css"),
         str(EDGE), str(tmp_path / "edge-profile")],
        capture_output=True, text=True, encoding="utf-8", timeout=120, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    cases = json.loads(result.stdout)
    assert len(cases) == 4
    for case in cases:
        assert case["counter"] is True and case["link"] is True and case["box"] is True, case
        assert case["pageScroll"] <= 0 and case["row"] <= 4 and case["items"] >= 2, case
