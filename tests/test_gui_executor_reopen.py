# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T39b: the chat of a launch can be opened again from its own address, with its title.

``#new/exec/<task id>`` opens the chat of a launch of the single session with an executor: the person's text, the app's
status bubble («Working · <time>» while it runs, read every 4 s as in GUI5-T39a; «Done · <time> · <tokens>» and the answer
once it ended) and the read-only pill with the model and the effort the launch used (its title has the app too). The chat's heading is the
launch's title. The box stays disabled and «Start over» goes back to ``#new``. An address that is not a launch, or a launch
that does not exist, says «This chat was not found» with a link to ``#new``. When a launch starts, the address becomes the
chat's own with ``history.replaceState``: no ``hashchange``, the chat does not move, and a reload opens the same chat. The
clock and the network are fakes here: no real time passes and no server runs."""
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
from tests.test_gui_executor_send_approves import EXECUTOR, SERIALIZE
from tests.test_gui_project_folders import run_folder_scene

JS = STATIC_DIR / "js"
I18N = STATIC_DIR / "i18n"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
REF = "0123456789abcdef0123456789abcdef"
TASK_ID = "gui-executor-" + REF


def node(body: str):
    script = f"import * as route from {json.dumps((JS / 'route.js').as_uri())};\n" + body
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", cwd=STATIC_DIR, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@needs_node
def test_the_exec_address_is_a_thread_of_new_and_leaves_the_other_addresses_alone():
    out = node("""
      console.log(JSON.stringify({
        exec: route.parseRoute("#new/exec/x"), encoded: route.parseRoute("#new/exec/gui-executor-a%2Fb"),
        slash: route.parseRoute("#/new/exec/gui-executor-1"), href: route.execThreadHref("gui-executor-a/b c"),
        back: route.parseRoute(route.execThreadHref("gui-executor-a/b c")).id,
        empty: route.parseRoute("#new/exec/"), run: route.parseRoute("#new/run/r1"), acp: route.parseRoute("#new/acp/exec").kind,
        plain: route.parseRoute("#new"), runHref: route.threadHref("r1"),
      }));
    """)
    assert out["exec"] == {"section": "new", "id": "x", "kind": "exec"}
    assert out["encoded"] == {"section": "new", "id": "gui-executor-a/b", "kind": "exec"}
    assert out["slash"] == {"section": "new", "id": "gui-executor-1", "kind": "exec"}
    assert out["href"] == "#new/exec/gui-executor-a%2Fb%20c" and out["back"] == "gui-executor-a/b c"
    assert out["empty"]["section"] == "sessions"                       # no id: not a chat (as «#new/run/» before)
    assert out["run"] == {"section": "new", "id": "r1"} and out["acp"] == "acp" and out["plain"] == {"section": "new", "id": None}
    assert out["runHref"] == "#new/run/r1"


REOPEN = r"""
  const consoleProblems = [];
  for (const level of ["error", "warn"]) console[level] = (...args) => { consoleProblems.push(level + ": " + args.map(String).join(" ")); };
  process.on("unhandledRejection", (reason) => { consoleProblems.push("unhandled: " + String(reason)); });
  const REF = __REF__;
  const TASK_ID = "gui-executor-" + REF;
  const STATUS_PATH = "/gui/api/executors/launch/" + TASK_ID;
  const REQUEST = { title: "Fix the page title", objective: "Fix the page title\nand check the footer.",
    executor_id: "codex_cli", model: "gpt-test", effort: "high", folder_id: null };
  const statusOf = (T, task = {}, extra = {}) => ({ executors: [], task: { task_id: TASK_ID, state: "running", status: "running",
    attempt: 1, assignee: null, sessions: [], attempts: [], routings: [{ seq: 1, created_at: iso(T) }], resume_blocked_until: null,
    hold: null, continuity: { mode: "manual" }, ...task }, latest_result: null, request: REQUEST, ...extra });
  const doneOf = (T, seconds, extra = {}) => statusOf(T, { state: "submitted", status: "submitted",
    attempts: [{ outcome: "submitted", created_at: iso(T + seconds * 1000), usage: { total_tokens: 18500 } }] },
    { latest_result: { summary: "Checked 28 pages.", attempt: 1, ref: "result://" + TASK_ID + "/1" }, ...extra });
  const reopen = async (hash, { lang = "en", mode = "simple" } = {}) => {
    setLanguage(lang);
    setCurrentMode(mode);
    location._hash = hash;
    const root = document.createElement("div");
    render(html`<${NewSession} token="fake" mock=${false} />`, root);
    return root;
  };
  const statusReads = () => calls.filter((call) => call.path.startsWith("/gui/api/executors/launch/"));
  const writes = () => calls.filter((call) => call.method !== "GET");
  const executorPill = (root) => byId(root, "ns-executor-trigger");
  const heading = (root) => byClass(root, "ns-title")?.textContent ?? null;
  const where = (root) => byClass(root, "ns-where-line")?.textContent ?? null;
  const notFound = (root) => byClass(root, "ns-exec-missing");
  const links = (root) => allElements(root).filter((node) => node.localName === "a").map((node) => ({
    href: node.getAttribute("href"), text: node.textContent.trim() }));
  const replaced = [];
  history.replaceState = (_state, _title, url) => { replaced.push(String(url)); location._hash = String(url); };
"""


def scene(steps: str, clock: str = CLOCK) -> dict:
    return run_folder_scene(EXECUTOR + clock + REOPEN.replace("__REF__", json.dumps(REF)) + steps)


@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_a_finished_launch_reopens_with_the_persons_text_done_and_the_answer_and_posts_nothing(lang):
    out = scene(r"""
      freeze();
      const T = Date.now() - 600000;
      api.routes["GET " + STATUS_PATH] = () => reply(doneOf(T, 250));
      const root = await reopen("#new/exec/" + TASK_ID, { lang: __LANG__ });
      await waitFor(() => Boolean(byClass(root, "ns-executor-response")), "the answer");
      await pause(100);
      const seen = { you: bubble(root), state: stateText(root), clock: Boolean(clockNode(root)), bubbles: bubbles(root),
        answer: byClass(root, "ns-executor-response").textContent, heading: heading(root),
        pill: executorPill(root).textContent.trim(), pillTitle: executorPill(root).getAttribute("title"), pillDisabled: executorPill(root).disabled, where: where(root),
        box: box(root).value, typing: box(root).disabled, send: byClass(root, "ns-send").disabled,
        startOver: Boolean(buttonNamed(root, t("chat_switch.plus_clear"))), welcome: Boolean(byClass(root, "ns-home-mark")),
        hash: location.hash, replaced: replaced.length };
      const reads = statusReads().length;
      await advance(12000);
      seen.later = { reads: statusReads().length - reads, writes: writes().length, first: reads };
      seen.words = { you: t("new_session.you_prefix"), high: t("model_picker.effort_high") };
      click(buttonNamed(root, t("chat_switch.plus_clear")));
      await waitFor(() => Boolean(byClass(root, "ns-folder-bar")) && !byClass(root, "ns-track"), "a clean #new");
      seen.after = { hash: location.hash, box: box(root).value, typing: box(root).disabled };
      seen.console = consoleProblems;
      console.log(JSON.stringify(seen));
      render(null, root);
    """.replace("__LANG__", json.dumps(lang)))
    words = out["words"]
    # Criterion 3: the person's text, «Done · <time> · <tokens>» and the answer, read once with a GET and no POST.
    assert out["you"] == words["you"] + "Fix the page title\nand check the footer."
    assert out["state"] == ("Done · 4 min 10 s · 18.5 k tokens" if lang == "en" else "Listo · 4 min 10 s · 18,5 k tokens")
    assert out["clock"] is False and "Checked 28 pages." in out["answer"]
    assert out["bubbles"] == ["ns-msg ns-user", "ns-msg ns-bot ns-track", "ns-msg ns-bot ns-executor-response"]
    assert out["later"] == {"reads": 0, "writes": 0, "first": 1}               # it ended: no polling, nothing written
    # The chat is named by its title; the pill shows the model and effort of the launch, and its title the app too.
    assert out["heading"] == "Fix the page title"
    assert out["pill"] == "gpt-test · " + words["high"] and out["pillTitle"].startswith("Codex · " + out["pill"])
    assert out["pillDisabled"] is False
    assert out["where"].endswith("Codex · gpt-test · " + words["high"]) and "%" not in out["where"]   # no quota figure
    assert out["box"] == "" and out["typing"] is False and out["send"] is True   # UX-T16b: a submitted chat takes a follow-up; no text, no arrow
    assert out["startOver"] is True and out["welcome"] is False
    assert out["hash"] == "#new/exec/" + TASK_ID and out["replaced"] == 0  # a reopened chat leaves the address alone
    # «Start over» goes back to «#new», a clean box.
    assert out["after"] == {"hash": "#new", "box": "", "typing": False}
    assert out["console"] == []


@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_a_running_launch_reopens_working_with_its_time_and_is_read_every_4_s_until_it_ends(lang):
    check_running_launch(scene(RUNNING_LAUNCH.replace("__LANG__", json.dumps(lang))), lang)


@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_the_read_that_sees_the_end_stops_the_follow_at_once_even_with_the_short_steps_of_linux(lang):
    # CI-T06: a tick of the clock may come before the frame that cleans up after the draw of «Done», and then the finished
    # launch was read a sixth time. The same steps with one turn of Node's loop between ticks: far less than a frame. Only the
    # first move waits for the page's timers, because a later wait would let that cleanup run.
    short = CLOCK.replace("await pause(20);", "await new Promise(setImmediate);").replace("await pageEffects();\n", "if (!shift) await pageEffects();\n")
    assert "setImmediate" in short and "if (!shift)" in short
    check_running_launch(scene(RUNNING_LAUNCH.replace("__LANG__", json.dumps(lang)), clock=short), lang)


RUNNING_LAUNCH = r"""
      freeze();
      const T = Date.now() - 192000;
      let status = statusOf(T);
      const stamps = [];
      api.routes["GET " + STATUS_PATH] = () => { stamps.push(Date.now()); return reply(status); };
      api.routes["GET /gui/api/tasks/" + TASK_ID] = () => reply({ task_id: TASK_ID, attempt: 1, state: status.task.state,
        result: { attempt: 1 } });                                   // GUI5-T80: its answer asks nothing
      const root = await reopen("#new/exec/" + TASK_ID, { lang: __LANG__ });
      await waitFor(() => Boolean(stateNode(root)), "the status bubble");
      await pause(100);
      const first = { state: stateText(root), clock: clockNode(root)?.textContent ?? null, reads: stamps.length,
        hidden: clockNode(root)?.getAttribute("aria-hidden") ?? null, you: bubble(root) };
      await advance(12000);
      const working = { state: stateText(root), seconds: seconds(root), reads: stamps.length };
      status = doneOf(T, 205);
      await advance(4000);
      const done = { state: stateText(root), reads: stamps.length, clock: Boolean(clockNode(root)) };
      await advance(12000);
      const after = { reads: stamps.length, writes: writes().length, gaps: gaps(stamps), timers: [...timers.values()].length };
      console.log(JSON.stringify({ first, working, done, after, console: consoleProblems,
        words: { working: t("new_session.track_working"), you: t("new_session.you_prefix") } }));
      render(null, root);
"""


def check_running_launch(out: dict, lang: str) -> None:
    words = out["words"]
    # Criterion 4: «Working · 3 min 12 s» from the attempt's start, then a read every 4 s (never faster) until it ends.
    first = out["first"]
    assert first["state"] == words["working"] and first["clock"] == " · 3 min 12 s" and first["hidden"] == "true"
    assert first["reads"] == 1 and first["you"] == words["you"] + "Fix the page title\nand check the footer."
    assert out["working"] == {"state": words["working"], "seconds": 24, "reads": 4}
    expected = "Done · 3 min 25 s · 18.5 k tokens" if lang == "en" else "Listo · 3 min 25 s · 18,5 k tokens"
    assert out["done"] == {"state": expected, "reads": 5, "clock": False}
    assert out["after"]["reads"] == 5 and out["after"]["writes"] == 0 and out["after"]["timers"] == 0
    assert all(gap >= 4000 for gap in out["after"]["gaps"]), out["after"]["gaps"]
    assert out["console"] == []


@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_an_address_that_is_not_a_launch_or_a_launch_that_does_not_exist_says_not_found_with_no_console_error(lang):
    out = scene(r"""
      freeze();
      const result = {};
      const missing = "gui-executor-" + "cd".repeat(16);
      api.routes["GET /gui/api/executors/launch/" + missing] = () => refuse(404, "not_found");
      for (const [name, id] of [["other", "otra-cosa"], ["missing", missing], ["run", "r1"]]) {
        calls.length = 0;
        const root = await reopen("#new/exec/" + id, { lang: __LANG__ });
        await waitFor(() => Boolean(notFound(root)), "the not-found notice of " + name);
        await advance(12000);
        result[name] = { text: notFound(root).textContent, role: notFound(root).getAttribute("role"), links: links(root),
          reads: statusReads().length, writes: writes().length, box: Boolean(byId(root, "ns-composer-input")),
          alerts: alerts(root) };
        render(null, root);
      }
      result.console = consoleProblems;
      result.words = { missing: t("new_session.exec_not_found"), link: t("new_session.exec_new_session") };
      console.log(JSON.stringify(result));
    """.replace("__LANG__", json.dumps(lang)))
    words = out["words"]
    assert words["missing"] == ("This chat was not found." if lang == "en" else "No se encontró este chat.")
    # Criterion 5: «This chat was not found» and a link to «#new»; an address that is not a launch is never read.
    for name, reads in (("other", 0), ("missing", 1), ("run", 0)):
        seen = out[name]
        assert words["missing"] in seen["text"] and seen["role"] == "status", (name, seen)
        assert seen["links"] == [{"href": "#new", "text": words["link"]}], (name, seen)
        assert seen["reads"] == reads and seen["writes"] == 0 and seen["box"] is False and seen["alerts"] == [], (name, seen)
    assert out["console"] == []


@needs_node
def test_a_launch_takes_the_chats_address_without_hashchange_and_a_reload_opens_the_same_chat():
    out = scene(r"""
      const run = await launchAndHold({ appearsAt: 0 });
      const threadNode = thread(run.root);
      run.status = { ...run.status, request: { ...REQUEST, objective: "Fix the page title", effort: null } };
      await advance(5000);
      const during = { hash: location.hash, replaced: [...replaced], changes: run.hashChanges, state: stateText(run.root),
        same: thread(run.root) === threadNode, you: bubble(run.root), heading: heading(run.root) };
      // A reload keeps the address and runs no cleanup of the page: the browser starts the page again at that address.
      const address = location.hash;
      render(null, run.root);
      location._hash = address;
      const again = await reopen(address);
      await waitFor(() => Boolean(stateNode(again)), "the reopened chat");
      await pause(100);
      const reloaded = { you: bubble(again), state: stateText(again), heading: heading(again), pill: executorPill(again).getAttribute("title").split("\n")[0],
        reads: statusReads().filter((call) => call.path.endsWith(run.taskId)).length, posts: launches().length };
      console.log(JSON.stringify({ during, reloaded, taskId: run.taskId, console: consoleProblems,
        words: { working: t("new_session.track_working"), you: t("new_session.you_prefix") } }));
      render(null, again);
    """)
    words, during = out["words"], out["during"]
    # Criterion 6: the address is the chat's own from the click, set without «hashchange»; the chat did not move.
    assert during["hash"] == "#new/exec/" + out["taskId"] and during["replaced"] == ["#new/exec/" + out["taskId"]]
    assert during["changes"] == 0 and during["same"] is True and during["state"] == words["working"]
    assert during["you"] == words["you"] + "Fix the page title"
    assert during["heading"] == "Fix the page title"                       # the launch's title, once the task is read
    reloaded = out["reloaded"]
    assert reloaded["you"] == words["you"] + "Fix the page title" and reloaded["state"] == words["working"]
    assert reloaded["heading"] == "Fix the page title" and reloaded["pill"] == "Codex · gpt-test"
    assert reloaded["posts"] == 1 and reloaded["reads"] >= 2                # the reload only reads
    assert out["console"] == []


@needs_node
def test_start_over_a_refused_launch_and_leaving_the_chat_give_back_the_new_address_without_hashchange():
    out = scene(r"""
      const result = {};
      const overRun = await launchAndHold({ appearsAt: 0 });
      await advance(5000);
      await answer(overRun, finished(overRun));
      result.answered = { hash: location.hash };
      click(buttonNamed(overRun.root, t("chat_switch.plus_clear")));
      await waitFor(() => !byClass(overRun.root, "ns-track"), "the clean screen");
      await waitFor(() => location.hash === "#new" && box(overRun.root)?.value === "" && !box(overRun.root).disabled,
        "the address and the empty box");                   // CI-T09: the effects run after the paint
      result.startOver = { hash: location.hash, changes: overRun.hashChanges, box: box(overRun.root).value,
        typing: box(overRun.root).disabled };
      render(null, overRun.root);
      const refused = await launchAndHold();
      await advance(5000);
      result.held = { hash: location.hash };
      refused.release(refuse(409, "executor_busy"));
      await waitFor(() => alerts(refused.root).length > 0, "the error");
      await waitFor(() => location.hash === "#new" && box(refused.root)?.value === "Fix the page title", "the address and the text");
      result.refused = { hash: location.hash, changes: refused.hashChanges, box: box(refused.root).value };
      render(null, refused.root);
      const left = await launchAndHold({ appearsAt: 0, mode: "advanced" });   // UX-T07: only advanced has the mode select
      await advance(5000);
      await answer(left, finished(left));
      result.beforeLeaving = { hash: location.hash };
      await chooseMode(left.root, "orchestrator");
      await waitFor(() => !byId(left.root, "ns-executor-trigger"), "the coordinator");
      result.left = { hash: location.hash, changes: left.hashChanges };
      render(null, left.root);
      result.taskIds = [overRun.taskId, refused.taskId, left.taskId];
      result.console = consoleProblems;
      console.log(JSON.stringify(result));
    """)
    started, refused, left = out["taskIds"]
    assert out["answered"]["hash"] == "#new/exec/" + started               # the answer leaves the address as it was
    assert out["startOver"] == {"hash": "#new", "changes": 0, "box": "", "typing": False}
    assert out["held"]["hash"] == "#new/exec/" + refused
    assert out["refused"] == {"hash": "#new", "changes": 0, "box": "Fix the page title"}
    assert out["beforeLeaving"]["hash"] == "#new/exec/" + left
    assert out["left"] == {"hash": "#new", "changes": 0}                   # another mode: a reload opens «#new»
    assert out["console"] == []


@needs_node
def test_new_session_from_a_live_chat_gives_a_fresh_composer_and_its_address_opens_the_chat_again():
    out = scene(r"""
      const run = await launchAndHold({ appearsAt: 0 });
      await advance(5000);
      const live = { hash: location.hash, state: stateText(run.root), you: bubble(run.root) };
      const posts = launches().length;
      location.hash = "#new";                              // the sidebar's «New session», a link or Back
      await waitFor(() => !byClass(run.root, "ns-track") && !byClass(run.root, "ns-user"), "the fresh composer");
      await pause(150);
      const fresh = { hash: location.hash, box: box(run.root).value, disabled: box(run.root).disabled, tracks: allByClass(run.root, "ns-track").length,
        you: bubble(run.root), tracking: Boolean(byClass(run.root, "ns-executor-tracking")), replaced: [...replaced], posts: launches().length };
      const readsBefore = statusReads().length;
      await advance(12000);
      fresh.readsAfter = statusReads().length - readsBefore;   // the view no longer follows the run
      run.status = { ...run.status, request: REQUEST };
      location.hash = "#new/exec/" + run.taskId;           // the chat's own address opens it again
      await waitFor(() => Boolean(stateNode(run.root)), "the reopened chat");
      await pause(100);
      const again = { state: stateText(run.root), you: bubble(run.root), pill: executorPill(run.root)?.disabled ?? null,
        box: box(run.root).disabled };
      console.log(JSON.stringify({ live, posts, fresh, again, console: consoleProblems, words: { working: t("new_session.track_working") } }));
      render(null, run.root);
    """)
    assert out["live"]["hash"].startswith("#new/exec/") and out["live"]["state"] == out["words"]["working"]
    fresh = out["fresh"]
    assert fresh["hash"] == "#new" and fresh["box"] == "" and fresh["disabled"] is False
    assert fresh["tracks"] == 0 and fresh["you"] is None and fresh["tracking"] is False
    assert fresh["replaced"] == [out["live"]["hash"]] and fresh["posts"] == out["posts"] == 1   # no second launch
    assert fresh["readsAfter"] == 0
    again = out["again"]
    assert again["state"] == out["words"]["working"] and again["you"].endswith("and check the footer.") and again["box"] is True and again["pill"] is False
    assert out["console"] == []


@needs_node
def test_a_reopened_chat_without_a_routing_hides_the_executor_pill():
    out = scene(r"""
      freeze();
      const T = Date.now() - 60000;
      api.routes["GET " + STATUS_PATH] = () => reply(statusOf(T, { routings: [] }, {
        request: { ...REQUEST, executor_id: null, model: null, effort: null } }));
      const root = await reopen("#new/exec/" + TASK_ID);
      await waitFor(() => Boolean(stateNode(root)), "the reopened chat");
      await pause(100);
      console.log(JSON.stringify({ pill: Boolean(executorPill(root)), where: where(root), you: bubble(root),
        heading: heading(root), box: box(root).disabled, console: consoleProblems }));
      render(null, root);
    """)
    assert out["pill"] is False and out["you"] and out["heading"] == "Fix the page title" and out["box"] is True
    assert out["where"] in (None, "") and out["console"] == []


@needs_node
def test_a_failed_launch_reopened_in_simple_mode_keeps_its_status_and_last_attempt_lines():
    out = scene(r"""
      freeze();
      const T = Date.now() - 60000;
      api.routes["GET " + STATUS_PATH] = () => reply(statusOf(T, { state: "paused", status: "paused",
        attempts: [{ outcome: "failed", failure_kind: "other", created_at: iso(T + 3000) }] }));
      const root = await reopen("#new/exec/" + TASK_ID);
      await waitFor(() => Boolean(byClass(root, "ns-track-detail")), "the detail bubble");
      const seen = { state: stateText(root), cls: trackBubble(root)?.getAttribute("class"), bubbles: bubbles(root),
        detail: byClass(root, "ns-track-detail").textContent, words: [t("new_session.status"), t("new_session.last_attempt")],
        sentence: t("new_session.executor_failure_other"), console: consoleProblems };
      console.log(JSON.stringify(seen));
      render(null, root);
    """)
    assert out["state"] == out["sentence"] and "ns-track-failed" in out["cls"]
    assert out["bubbles"] == ["ns-msg ns-user", "ns-msg ns-bot ns-track ns-track-failed", "ns-msg ns-bot ns-track-detail"]
    assert all(word in out["detail"] for word in out["words"]) and out["console"] == []


# --- static rules ----------------------------------------------------------------------------------------------------

def _keys(lang: str) -> dict[str, str]:
    source = (I18N / lang / "new-session.js").read_text(encoding="utf-8")
    return dict(re.findall(r'^\s*"([^"]+)":\s*"((?:[^"\\]|\\.)*)"', source, flags=re.M))


def test_the_new_texts_exist_in_english_and_spanish():
    en, es = _keys("en"), _keys("es")
    assert set(en) == set(es)
    expected = {
        "new_session.exec_loading": ("Opening this chat…", "Abriendo este chat…"),
        "new_session.exec_not_found": ("This chat was not found.", "No se encontró este chat."),
        "new_session.exec_new_session": ("Start a new session", "Empezar una sesión nueva"),
    }
    for key, (english, spanish) in expected.items():
        assert en[key] == english and es[key] == spanish, key


def test_the_reopened_chat_reuses_the_launch_tracking_and_only_reads():
    source = (JS / "new-session.js").read_text(encoding="utf-8")
    executor = source[source.index("function SingleExecutorSession("):source.index("export function NewSession(")]
    # One status bubble, one answer bubble, one poll: the reopened chat sets the same state the launch sets.
    assert executor.count("<${TrackClock}") == 1 and executor.count("<${ReportCard}") == 1
    assert executor.count("setInterval(") == 1 and executor.count("launchWithClick(") == 1
    assert "history.replaceState" not in executor and "replaceAddress(" in executor
    new_session = source[source.index("export function NewSession("):]
    reopen = 'if (runId && route.kind === "exec") return html`<${SingleExecutorSession} key=${runId}'
    assert reopen in new_session
    assert new_session.index(reopen) < new_session.index("if (runId) return html`<${RunThread}")
    route = (JS / "route.js").read_text(encoding="utf-8")
    assert route.count("history.replaceState(") == 1


def test_the_server_reads_the_request_with_the_shared_title_helper_and_no_new_event():
    source = (STATIC_DIR.parent / "executor_launch_api.py").read_text(encoding="utf-8")
    status = source[source.index("def launch_status("):source.index('@api.post("/executors/launch")')]
    assert "task_title(" in status and "def task_title" not in source and "def short_title" not in source
    assert "append_event" not in status and "logger" not in status and "logging" not in status


# --- real geometry in Edge (MAF_EDGE=1) ------------------------------------------------------------------------------

REOPEN_MEASURE = r"""(() => {
  const box = (node) => node.getBoundingClientRect();
  const inside = (node) => Boolean(node) && box(node).left >= -0.5 && box(node).right <= innerWidth + 0.5;
  return {
    title: inside(document.querySelector(".ns-title")), pill: inside(document.querySelector("#ns-executor-trigger")),
    titleFits: document.querySelector(".ns-title").scrollWidth <= document.querySelector(".ns-title").clientWidth + 1,
    thread: inside(document.querySelector(".ns-thread")), missing: document.querySelector(".ns-exec-missing")
      ? inside(document.querySelector(".ns-exec-missing")) : null,
    pageScroll: document.documentElement.scrollWidth - innerWidth,
  };
})()"""


@needs_node
@needs_edge
def test_the_reopened_chat_and_its_long_title_stay_inside_the_page_at_390_and_1280_px_in_edge(tmp_path):
    # The longest title the server gives (60 characters and «…»), as one word with no place to break the line.
    long_title = "Revisa_el_formulario_de_contacto_y_el_pie_de_pagina_del_web" + "…"
    markup = scene(SERIALIZE + r"""
      freeze();
      const T = Date.now() - 600000;
      api.routes["GET " + STATUS_PATH] = () => reply(doneOf(T, 250, { request: { ...REQUEST, title: __TITLE__,
        model: "gpt-6.1-sol-with-a-long-model-name" } }));
      const root = await reopen("#new/exec/" + TASK_ID, { lang: "es" });
      await waitFor(() => Boolean(byClass(root, "ns-executor-response")), "the answer");
      await pause(100);
      const chat = root.childNodes.map(toHtml).join("");
      render(null, root);
      const other = await reopen("#new/exec/otra-cosa", { lang: "es" });
      await waitFor(() => Boolean(notFound(other)), "the not-found notice");
      const missing = other.childNodes.map(toHtml).join("");
      render(null, other);
      console.log(JSON.stringify({ chat, missing }));
    """.replace("__TITLE__", json.dumps(long_title)))
    page = tmp_path / "page.json"
    page.write_text(json.dumps(markup), encoding="utf-8")
    styles = tmp_path / "app-and-panels.css"
    styles.write_text((STATIC_DIR / "app.css").read_text(encoding="utf-8") + "\n"
                      + (STATIC_DIR / "panels.css").read_text(encoding="utf-8"), encoding="utf-8")
    body = f"""
      const page = JSON.parse(readFileSync({json.dumps(str(page))}, "utf8"));
      for (const [width, height] of [[390, 844], [1280, 800]]) {{
        await resize(width, height);
        for (const kind of ["chat", "missing"]) {{
          await load(`<main class="content">${{page[kind]}}</main>`, ".ns-title");
          cases.push({{ width, kind, ...(await evaluate({json.dumps(REOPEN_MEASURE)})) }});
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
        assert case["title"] is True and case["titleFits"] is True and case["pageScroll"] <= 0, case
        if case["kind"] == "chat":
            assert case["pill"] is True and case["thread"] is True, case
        else:
            assert case["missing"] is True, case
