# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T73: recover a send after its approved POST loses the connection."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time

import pytest

from multiagent.gui import STATIC_DIR
from edge_gate import EDGE, needs_edge
from tests.test_gui5_t16 import EDGE_BOOT, EDGE_END
from tests.test_gui5_t49 import texts
from tests.test_gui_executor_send_approves import scene
from tests.test_gui_executor_chat_tracking import CLOCK
from tests.test_ux_t16b import scene as follow_scene
from tests.test_gui5_t68 import AUTHOR, live, live_chat  # noqa: F401  (fixture)
from test_orq_t71b import world  # noqa: F401  (fixture)


NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


@needs_node
def test_cut_decision_uses_the_named_task_and_the_follow_up_turn():
    model = (STATIC_DIR / "js" / "new-session-model.js").as_uri()
    script = f"""
      const {{ cutReceipt }} = await import({json.dumps(model)});
      const before = {{ task: {{ attempt: 1 }}, turns: [{{ by: 'person', text: 'First' }}] }};
      const after = {{ task: {{ attempt: 2 }}, turns: [{{ by: 'person', text: 'First' }}, {{ by: 'person', text: 'Second' }}] }};
      const turnOnly = {{ ...after, task: {{ attempt: 1 }} }};
      const attemptOnly = {{ ...after, turns: before.turns }};
      console.log(JSON.stringify([
        cutReceipt('launch', {{ task: {{ state: 'open' }} }}),
        cutReceipt('launch', null), cutReceipt('launch', undefined),
        cutReceipt('follow', after, before), cutReceipt('follow', turnOnly, before),
        cutReceipt('follow', attemptOnly, before), cutReceipt('follow', before, before),
        cutReceipt('follow', null, before)
      ]));
    """
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", timeout=60, cwd=STATIC_DIR)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == ["received", "not_received", "unknown", "received", "received", "received",
                                         "not_received", "unknown"]


# As the real server: the first POST asks for the click, and only the POST with its approval may start the app.
APPROVING = r"""
  const approving = (approved) => {
    api.routes["POST /gui/api/approvals/apr-1/challenge"] = () => reply({ code: "code-1", sha256: "same" });
    api.routes["POST /gui/api/approvals/apr-1/decision"] = () => reply({ state: "approved" });
    api.routes["POST /gui/api/executors/launch"] = (body) => (body.approval_id ? approved(body)
      : reply({ detail: { code: "invalid_state", message: "Click needed", details: { reason: "user_click_required",
        cause: "executor_launch_click", approval_id: "apr-1", sha256: "same" } } }, 409));
  };
  const sent = () => launches().filter((call) => call.body.approval_id);
"""


ALERTS = r"""
  const alerts = (root) => allElements(root).filter((node) => node.getAttribute?.("role") === "alert")
    .map((node) => node.textContent);
"""


CUT = APPROVING + ALERTS + r"""
  api.connections = [codex(50)];
  api.executors = codexOptions();
  const nativeTimeout = globalThis.setTimeout;
  globalThis.setTimeout = (fn, ms, ...args) => nativeTimeout(fn, ms === 4000 ? 5 : ms, ...args);
  const statusPath = (body) => "/gui/api/executors/launch/gui-executor-" + body.launch_ref;
  const status = (body, state = "running", turns = []) => ({
    task: { task_id: "gui-executor-" + body.launch_ref, state, status: state, attempt: state === "running" ? 1 : 0,
      sessions: [], attempts: [] }, request: { objective: body.task, executor_id: "codex_cli", model: "gpt-test" }, turns });
  const reads = () => calls.filter((call) => call.method === "GET" && call.path.includes("/executors/launch/gui-executor-"));
"""
CUT_CLOCK = CUT.replace(ALERTS, CLOCK)


@needs_node
def test_first_cut_with_two_404s_restores_the_text_and_keeps_the_launch_name():
    out = scene(CUT + r"""
      approving((body) => {
        api.routes["GET " + statusPath(body)] = () => refuse(404, "not_found");
        throw new TypeError("Failed to fetch");
      });
      const root = await mount("en");
      await openExecutor(root, "codex_cli", "gpt-test");
      await ready(root, "Fix the page title");
      submit(root);
      await waitUntil(() => alerts(root).length === 1 && box(root).value === "Fix the page title", 5000, "the refusal");
      console.log(JSON.stringify({ reads: reads().length, posts: sent().length, box: box(root).value,
        bubble: bubble(root), unknown: Boolean(byClass(root, "ns-cut-status")), ref: launches()[0].body.launch_ref }));
      render(null, root);
    """)
    assert out["reads"] == 2 and out["posts"] == 1
    assert out["box"] == "Fix the page title" and out["bubble"] is None and out["unknown"] is False
    assert len(out["ref"]) == 32


@needs_node
def test_first_cut_racing_404_then_a_task_opens_the_chat_without_an_error():
    out = scene(CUT + r"""
      let count = 0;
      approving((body) => {
        api.routes["GET " + statusPath(body)] = () => ++count === 1 ? refuse(404, "not_found") : reply(status(body));
        throw new TypeError("Failed to fetch");
      });
      const root = await mount("en");
      await openExecutor(root, "codex_cli", "gpt-test");
      await ready(root, "Fix the page title");
      submit(root);
      await waitUntil(() => Boolean(byClass(root, "ns-executor-tracking")), 5000, "the chat");
      console.log(JSON.stringify({ reads: reads().length, posts: sent().length, box: box(root).value,
        bubble: bubble(root), alerts: alerts(root), unknown: Boolean(byClass(root, "ns-cut-status")) }));
      render(null, root);
    """)
    assert out["reads"] == 2 and out["posts"] == 1
    assert out["box"] == "" and "Fix the page title" in out["bubble"]
    assert out["alerts"] == [] and out["unknown"] is False


@needs_node
def test_unreadable_status_blocks_enter_and_send_until_check_again_reads_it():
    out = scene(CUT + r"""
      let statusRead = () => { throw new TypeError("Failed to fetch"); };
      approving((body) => {
        api.routes["GET " + statusPath(body)] = () => statusRead();
        throw new TypeError("Failed to fetch");
      });
      const root = await mount("en");
      await openExecutor(root, "codex_cli", "gpt-test");
      await ready(root, "Fix the page title");
      submit(root);
      await waitUntil(() => Boolean(byClass(root, "ns-cut-status"))
        && !buttonNamed(root, "Check again").disabled, 5000, "the uncertain line");
      enter(root); submit(root);
      const blocked = { posts: sent().length, disabled: box(root).disabled,
        status: byClass(root, "ns-cut-status").getAttribute("role"), bubble: bubble(root) };
      statusRead = () => reply(status(launches()[0].body));
      click(buttonNamed(root, "Check again"));
      await waitUntil(() => Boolean(byClass(root, "ns-executor-tracking")), 5000, "the checked chat");
      console.log(JSON.stringify({ blocked, posts: sent().length, alerts: alerts(root), box: box(root).value }));
      render(null, root);
    """)
    assert out["blocked"]["posts"] == out["posts"] == 1 and out["blocked"]["disabled"] is True
    assert out["blocked"]["status"] == "status" and "Fix the page title" in out["blocked"]["bubble"]
    assert out["alerts"] == [] and out["box"] == ""


@needs_node
def test_a_late_task_after_two_404s_uses_the_same_name_and_keeps_new_text():
    out = scene(CUT + r"""
      let original = null;
      approving((body) => {
        if (!original) {
          original = body;
          api.routes["GET " + statusPath(body)] = () => refuse(404, "not_found");
          throw new TypeError("Failed to fetch");
        }
        api.routes["GET " + statusPath(body)] = () => reply(status(original, "submitted", [{ by: "person", text: original.task }]));
        return reply({ detail: { code: "launch_ref_used", message: "Used", details: { field: "launch_ref" } } }, 409);
      });
      const root = await mount("en");
      await openExecutor(root, "codex_cli", "gpt-test");
      await ready(root, "Fix the page title");
      submit(root);
      await waitUntil(() => box(root).value === "Fix the page title" && alerts(root).length === 1, 5000, "the text restored");
      type(root, "Change the logo instead");
      await pause(60);
      submit(root);
      await waitUntil(() => Boolean(byClass(root, "ns-executor-tracking")), 5000, "the original chat");
      console.log(JSON.stringify({ posts: sent().map((call) => call.body), box: box(root).value,
        bubble: bubble(root), alerts: alerts(root) }));
      render(null, root);
    """)
    assert len(out["posts"]) == 2
    assert out["posts"][0]["launch_ref"] == out["posts"][1]["launch_ref"]
    assert out["posts"][1]["task"] == "Change the logo instead"
    assert out["box"] == "Change the logo instead" and "Fix the page title" in out["bubble"]
    assert out["alerts"] == []


# What the retry finds: the first task, started with another app, still at work.
LATE = r"""
  api.connections = [codex(50), { id: "copilot_cli", enabled: true, available: true }];
  api.executors = [...codexOptions(), { executor_id: "copilot_cli", available: true, models: ["gpt-other"], efforts: [] }];
  let original = null;
  let state = "running";
  const first = () => ({ ...status(original, state, [{ by: "person", text: original.task.trim() }]),
    request: { objective: original.task.trim(), executor_id: "codex_cli", executor_label: "Codex", model: "gpt-test", folder_id: null } });
  approving((body) => {
    if (!original) {
      original = body;
      api.routes["GET " + statusPath(body)] = () => refuse(404, "not_found");
      throw new TypeError("Failed to fetch");
    }
    api.routes["GET " + statusPath(original)] = () => reply(first());
    return reply({ detail: { code: "launch_ref_used", message: "Used", details: { field: "launch_ref" } } }, 409);
  });
  const line = (root) => byClass(root, "ns-cut-first");
  const giveUp = async (root, text) => {
    await openExecutor(root, "codex_cli", "gpt-test");
    await ready(root, text);
    submit(root);
    await waitUntil(() => box(root).value === text && alerts(root).length === 1, 5000, "the text restored");
  };
"""


@needs_node
@pytest.mark.parametrize("lang,start", [("en", "Your first message had already been sent"), ("es", "Tu primer mensaje ya se había enviado")])
def test_a_changed_retry_keeps_its_text_in_sight_while_the_first_task_works_and_a_line_says_why(lang, start):
    out = scene(CUT_CLOCK + LATE + r"""
      const root = await mount(__LANG__);
      await giveUp(root, "Fix the page title");
      thaw();
      type(root, "Change the logo instead");
      await pause(60);
      submit(root);
      await waitUntil(() => Boolean(byClass(root, "ns-executor-tracking")), 5000, "the original chat");
      const working = { box: box(root).value, disabled: box(root).disabled, line: line(root)?.textContent ?? null,
        role: line(root)?.getAttribute("role") };
      state = "submitted";
      await advance(4000);
      await waitUntil(() => !box(root).disabled, 5000, "the finished chat");
      const done = { box: box(root).value, line: Boolean(line(root)) };
      submit(root);
      await waitUntil(() => sent().length === 3, 5000, "the new text as a follow-up");
      await pause(60);
      console.log(JSON.stringify({ working, done, follow: sent()[2].body, after: Boolean(line(root)) }));
      render(null, root);
    """.replace("__LANG__", json.dumps(lang)))
    assert out["working"]["box"] == "Change the logo instead" and out["working"]["disabled"] is True
    assert out["working"]["line"].startswith(start) and out["working"]["role"] == "status"
    assert out["done"] == {"box": "Change the logo instead", "line": True}
    assert out["follow"]["task"] == "Change the logo instead" and out["follow"]["follow_up_of"].startswith("gui-executor-")
    assert out["after"] is False


@needs_node
def test_the_same_text_with_outer_spaces_is_not_a_new_text():
    out = scene(CUT + LATE + r"""
      const root = await mount("en");
      await giveUp(root, "  Fix the page title\nand keep the 🐢 logo  ");
      submit(root);
      await waitUntil(() => Boolean(byClass(root, "ns-executor-tracking")), 5000, "the original chat");
      console.log(JSON.stringify({ box: box(root).value, line: Boolean(line(root)), posts: sent().length }));
      render(null, root);
    """)
    assert out == {"box": "", "line": False, "posts": 2}


@needs_node
def test_a_retry_with_another_app_opens_the_first_task_and_names_the_app_at_work():
    out = scene(CUT + LATE + r"""
      const root = await mount("en");
      await giveUp(root, "Fix the page title");
      const row = allElements(root).find((node) => node.getAttribute?.("data-executor") === "copilot_cli");
      click(row);
      const choice = () => allElements(root).find((node) => node.localName === "input" && node.getAttribute("data-value") === "gpt-other");
      await waitUntil(() => Boolean(choice()), 5000, "the other app's models");
      click(choice());
      await waitUntil(() => byId(root, "ns-executor-trigger").textContent.includes("gpt-other"), 5000, "the other app");
      submit(root);
      await waitUntil(() => Boolean(byClass(root, "ns-executor-tracking")), 5000, "the original chat");
      console.log(JSON.stringify({ apps: sent().map((call) => call.body.executor_id), pill: byId(root, "ns-executor-trigger").textContent,
        where: whereFacts(root).text }));
      render(null, root);
    """)
    assert out["apps"] == ["codex_cli", "copilot_cli"]
    assert out["pill"] == "gpt-test" and out["where"] == "Where: Codex · gpt-test"


@needs_node
def test_a_connection_lost_before_the_approved_post_started_nothing_and_a_retry_keeps_the_first_name():
    out = scene(CUT + r"""
      approving((body) => {
        api.routes["GET " + statusPath(body)] = () => refuse(404, "not_found");
        throw new TypeError("Failed to fetch");
      });
      const approved = api.routes["POST /gui/api/executors/launch"];
      const offline = () => { throw new TypeError("Failed to fetch"); };
      const back = async (root, count) => {
        await pause(60);   // the page draws the send first: the POST is counted before that
        await waitUntil(() => launches().length === count && box(root).value === "Fix the page title"
          && alerts(root).length === 1 && !byClass(root, "ns-send").disabled, 5000, "the text restored " + count);
      };
      api.routes["POST /gui/api/executors/launch"] = offline;
      const root = await mount("en");
      await openExecutor(root, "codex_cli", "gpt-test");
      await ready(root, "Fix the page title");
      submit(root);
      await back(root, 1);
      const never = { reads: reads().length, unknown: Boolean(byClass(root, "ns-cut-status")) };
      api.routes["POST /gui/api/executors/launch"] = approved;            // the approved POST is cut: two 404s
      submit(root);
      await back(root, 3);
      api.routes["POST /gui/api/executors/launch"] = offline;             // the retry never reaches the server
      submit(root);
      await back(root, 4);
      api.routes["POST /gui/api/executors/launch"] = approved;
      submit(root);
      await back(root, 6);
      const refs = launches().map((call) => call.body.launch_ref);
      console.log(JSON.stringify({ never, sameName: refs[1] === refs[3] && refs[3] === refs[5], reads: reads().length }));
      render(null, root);
    """)
    assert out == {"never": {"reads": 0, "unknown": False}, "sameName": True, "reads": 4}


@needs_node
@pytest.mark.parametrize("made", [False, True])
def test_a_refused_retry_keeps_the_first_name_only_while_no_task_has_it(made):
    out = scene(CUT + r"""
      let count = 0;
      approving((body) => {
        count += 1;
        const read = "GET " + statusPath(body);
        if (count === 1) { api.routes[read] = () => refuse(404, "not_found"); throw new TypeError("Failed to fetch"); }
        if (count === 2) {
          if (__MADE__) api.routes[read] = () => reply(status(body, "cancelled"));
          return refuse(409, "executor_disabled");
        }
        return reply({ task_id: "gui-executor-" + body.launch_ref, launch: { outcome: "running" }, status: status(body) }, 202);
      });
      const root = await mount("en");
      await openExecutor(root, "codex_cli", "gpt-test");
      await ready(root, "Fix the page title");
      for (const posts of [1, 2]) {
        submit(root);
        await pause(60);
        await waitUntil(() => sent().length === posts && box(root).value === "Fix the page title" && alerts(root).length === 1
          && !byClass(root, "ns-send").disabled, 5000, "the text restored " + posts);
      }
      submit(root);
      await waitUntil(() => Boolean(byClass(root, "ns-executor-tracking")), 5000, "the chat");
      const refs = sent().map((call) => call.body.launch_ref);
      console.log(JSON.stringify({ retry: refs[0] === refs[1], last: refs[1] === refs[2] }));
      render(null, root);
    """.replace("__MADE__", json.dumps(made)))
    assert out == {"retry": True, "last": not made}


@needs_node
def test_the_chats_own_read_settles_the_doubt_without_the_button():
    out = scene(CUT_CLOCK + r"""
      let statusRead = () => { throw new TypeError("Failed to fetch"); };
      approving((body) => {
        api.routes["GET " + statusPath(body)] = () => statusRead();
        throw new TypeError("Failed to fetch");
      });
      const root = await mount("en");
      await openExecutor(root, "codex_cli", "gpt-test");
      await ready(root, "Fix the page title");
      thaw();
      submit(root);
      await waitUntil(() => buttonNamed(root, "Check again")?.disabled === false, 5000, "the uncertain line");
      await advance(4000);
      const still = Boolean(byClass(root, "ns-cut-status"));
      statusRead = () => reply(status(sent()[0].body, "submitted"));
      await advance(4000);
      await waitUntil(() => Boolean(byClass(root, "ns-executor-tracking")), 5000, "the chat");
      await waitUntil(() => !box(root).disabled, 5000, "the box");
      const count = reads().length;
      await advance(12000);
      console.log(JSON.stringify({ still, unknown: Boolean(byClass(root, "ns-cut-status")), posts: sent().length,
        box: box(root).value, alerts: alerts(root), later: reads().length - count }));
      render(null, root);
    """)
    assert out == {"still": True, "unknown": False, "posts": 1, "box": "", "alerts": [], "later": 0}


FOLLOW_CUT = APPROVING + r"""
  const nativeTimeout = globalThis.setTimeout;
  globalThis.setTimeout = (fn, ms, ...args) => nativeTimeout(fn, ms === 4000 ? 5 : ms, ...args);
  const statusReads = () => calls.filter((call) => call.method === "GET" && call.path === STATUS_PATH);
  const alertsNow = (root) => allElements(root).filter((node) => node.getAttribute?.("role") === "alert")
    .map((node) => node.textContent);
"""


@needs_node
@pytest.mark.parametrize("received", [True, False])
def test_follow_cut_reads_the_turn_twice_at_most_and_returns_text_only_when_absent(received):
    out = follow_scene(FOLLOW_CUT + r"""
      const root = await launchFirst();
      const received = __RECEIVED__;
      approving(() => {
        api.routes["GET " + STATUS_PATH] = () => reply(statusOf(received ? "open" : "submitted",
          received ? [...FIRST, { by: "person", text: "Add a test", at: iso(Date.now()) }] : FIRST));
        throw new TypeError("Failed to fetch");
      });
      const before = statusReads().length;
      await sendFollow(root, "Add a test");
      await waitFor(() => received ? Boolean(byClass(root, "ns-track-state")?.textContent.includes(t("new_session.resume_pending")))
        : box(root).value === "Add a test", "the follow-up receipt");
      console.log(JSON.stringify({ received, posts: sent().length, reads: statusReads().length - before,
        box: box(root).value, texts: bubbleTexts(root), state: stateText(root), alerts: alertsNow(root) }));
      render(null, root);
    """.replace("__RECEIVED__", "true" if received else "false"))
    assert out["posts"] == 1 and out["reads"] == (1 if received else 2)
    if received:
        assert out["alerts"] == []
        assert out["box"] == "" and out["state"] == "Your message is saved, but the app has not continued this session yet."
        assert any("Add a test" in text for text in out["texts"])
    else:
        assert out["box"] == "Add a test" and len(out["alerts"]) == 1


@needs_node
def test_failed_click_is_not_a_cut_and_does_not_read_the_status():
    out = scene(CUT + r"""
      api.routes["POST /gui/api/executors/launch"] = () => reply({ detail: { code: "invalid_state", message: "Click needed",
        details: { reason: "user_click_required", cause: "executor_launch_click", approval_id: "apr-1", sha256: "same" } } }, 409);
      api.routes["POST /gui/api/approvals/apr-1/challenge"] = () => { throw new TypeError("Failed to fetch"); };
      const root = await mount("en");
      await openExecutor(root, "codex_cli", "gpt-test");
      await ready(root, "Fix the page title");
      submit(root);
      await waitUntil(() => box(root).value === "Fix the page title" && alerts(root).length === 1, 5000, "the failed click");
      console.log(JSON.stringify({ reads: reads().length, posts: launches().length, box: box(root).value,
        unknown: Boolean(byClass(root, "ns-cut-status")) }));
      render(null, root);
    """)
    assert out == {"reads": 0, "posts": 1, "box": "Fix the page title", "unknown": False}


@needs_node
@pytest.mark.parametrize("status", [409, 422, 429])
def test_a_server_refusal_keeps_the_old_error_and_does_not_read_status(status):
    out = scene(CUT + r"""
      api.routes["POST /gui/api/executors/launch"] = () => reply({ detail: { code: __CODE__, message: "Server refusal",
        details: __DETAILS__ } }, __STATUS__);
      const root = await mount("en");
      await openExecutor(root, "codex_cli", "gpt-test");
      await ready(root, "Fix the page title");
      submit(root);
      await waitUntil(() => box(root).value === "Fix the page title" && alerts(root).length === 1, 5000, "the refusal");
      console.log(JSON.stringify({ reads: reads().length, box: box(root).value, alerts: alerts(root),
        unknown: Boolean(byClass(root, "ns-cut-status")) }));
      render(null, root);
    """.replace("__CODE__", json.dumps("limit_reached" if status == 429 else "invalid_state"))
        .replace("__DETAILS__", json.dumps({"limit": {"kind": "quota"}} if status == 429 else {}))
        .replace("__STATUS__", str(status)))
    assert out["reads"] == 0 and out["box"] == "Fix the page title"
    assert len(out["alerts"]) == 1 and out["unknown"] is False


@needs_node
def test_leaving_during_the_status_read_updates_history_without_painting_the_new_chat():
    script = CUT + r"""
      const { subscribe } = await import(__BUS__);
      const notices = [];
      const unsubscribe = subscribe((body) => notices.push(body));
      let finish = null;
      approving((body) => {
        api.routes["GET " + statusPath(body)] = () => new Promise((resolve) => { finish = resolve; });
        throw new TypeError("Failed to fetch");
      });
      const root = await mount("en");
      await openExecutor(root, "codex_cli", "gpt-test");
      await ready(root, "Fix the page title");
      submit(root);
      await waitUntil(() => Boolean(finish), 5000, "the status read");
      const id = "gui-executor-" + launches()[0].body.launch_ref;
      render(null, root);
      await pause(60);
      const fresh = await mount("en");
      finish(reply(status(launches()[0].body)));
      await pause(80);
      console.log(JSON.stringify({ box: box(fresh).value, oldBubble: Boolean(bubble(fresh)),
        notices: notices.filter((body) => body.task_id === id).length, alerts: alerts(fresh) }));
      unsubscribe();
      render(null, fresh);
    """
    out = scene(script.replace("__BUS__", json.dumps((STATIC_DIR / "js" / "bus.js").as_uri())))
    assert out["box"] == "" and out["oldBubble"] is False and out["alerts"] == []
    assert out["notices"] >= 2  # the click, then the result read for the sidebar


@needs_node
def test_check_again_has_localized_help_and_uses_a_44_pixel_button():
    en, es = texts("en"), texts("es")
    for found in (en, es):
        assert found["new_session.cut_unknown"] and found["new_session.cut_check_again"]
        assert "send" in found["new_session.cut_check_help"].lower() or "envía" in found["new_session.cut_check_help"]
    source = (STATIC_DIR / "js" / "new-session.js").read_text(encoding="utf-8")
    assert 'class="notice ns-cut-status" role="status"' in source
    assert 'class="btn secondary" disabled=${cutPending.checking} title=${t("new_session.cut_check_help")}' in source
    assert 'helpFor("chat.executor_launch", { scope: "cut-check" })' in source
    assert "innerHTML" not in source and " style=" not in source
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    assert ".btn {" in css and "min-height: var(--target)" in css


REAL_CUT = r"""
  const normalFetch = globalThis.fetch;
  let cutId = "";
  globalThis.fetch = async (path, options = {}) => {
    const body = options.body ? JSON.parse(options.body) : null;
    if (path !== "/gui/api/executors/launch" || !body?.approval_id || !(__CUT_WHEN__)(body))
      return normalFetch(path, options);
    const controller = new AbortController();
    const request = normalFetch(path, { ...options, signal: controller.signal });
    cutId = body.follow_up_of || "gui-executor-" + body.launch_ref;
    for (const end = performance.now() + 60000; ; ) {
      const read = await nativeFetch(base + "/gui/api/executors/launch/" + cutId,
        { headers: { Authorization: "Bearer " + __TOKEN__ } });
      if (read.ok && (__RECEIVED__)(await read.json())) break;
      if (performance.now() > end) throw new Error("The server did not record the send");
      await pause(20);
    }
    controller.abort();
    return request;
  };
  const launchPosts = () => calls.filter((call) => call.method === "POST" && call.path === "/gui/api/executors/launch");
"""


def hold_run(world, monkeypatch, hold, task_id):
    """The real server records the task or turn before the fake app may run."""
    hold.write_text("wait", encoding="utf-8")
    method = "resume_task" if task_id == AUTHOR else "run_task"
    real = getattr(world.services.executors, method)
    started = []

    def run(named, *args, **kwargs):
        if named == task_id or (task_id == "new" and named != AUTHOR):
            started.append(named)
            deadline = time.monotonic() + 90
            while hold.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
        return real(named, *args, **kwargs)

    monkeypatch.setattr(world.services.executors, method, run)
    return started


@needs_node
def test_real_server_first_launch_survives_a_dropped_approved_connection_once(world, live, monkeypatch, tmp_path):
    server = live()
    calls_before = len(world.fake_cli.calls("codex"))
    started = hold_run(world, monkeypatch, tmp_path / "hold", "new")
    steps = REAL_CUT.replace("__CUT_WHEN__", "(body) => !body.follow_up_of") \
        .replace("__RECEIVED__", "(status) => Boolean(status.task)") + r"""
      const root = await mount("en", "simple");
      await openExecutor(root, "codex_cli", "gpt-6.1-sol");
      await typedReady(root, "Fix the page title");
      submit(root);
      try { await waitUntil(() => Boolean(byClass(root, "ns-executor-tracking")), 5000, "the named chat after the cut"); }
      catch (error) { throw new Error(error + " " + JSON.stringify({ calls, cutId, box: box(root)?.value, alerts: alerts(root) })); }
      const before = { box: box(root).value, bubble: bubble(root), alerts: alerts(root), posts: launchPosts().length,
        reads: calls.filter((call) => call.method === "GET" && call.path.endsWith(cutId)).length };
      release();
      for (const end = performance.now() + 30000; ; ) {
        const result = await nativeFetch(base + "/gui/api/executors/launch/" + cutId,
          { headers: { Authorization: "Bearer " + __TOKEN__ } });
        if (result.ok && (await result.json()).task.state === "submitted") break;
        if (performance.now() > end) throw new Error("The fake app did not finish");
        await pause(20);
      }
      // The page sets its 4 s timer again a moment after it draws the task: one move of the clock may come before that.
      for (let turn = 0; turn < 5 && !byClass(root, "ns-executor-response"); turn += 1) { await advance(4000); await pause(200); }
      await waitUntil(() => Boolean(byClass(root, "ns-executor-response")), 5000, "the fake app answer");
      console.log(JSON.stringify({ before, after: { box: box(root).value, alerts: alerts(root) }, id: cutId }));
      render(null, root);
    """
    try:
        out = live_chat(server, steps, tmp_path)
    finally:
        (tmp_path / "hold").unlink(missing_ok=True)
    assert out["before"]["posts"] == 2 and out["before"]["reads"] >= 1
    assert out["before"]["box"] == "" and "Fix the page title" in out["before"]["bubble"]
    assert out["before"]["alerts"] == out["after"]["alerts"] == []
    assert started == [out["id"]]
    assert len(world.fake_cli.calls("codex")) == calls_before + 1


@needs_node
def test_real_server_refuses_the_retry_of_a_late_task_and_the_app_runs_once(world, live, monkeypatch, tmp_path):
    server = live()
    calls_before = len(world.fake_cli.calls("codex"))
    started = hold_run(world, monkeypatch, tmp_path / "hold", "new")
    steps = REAL_CUT.replace("__CUT_WHEN__", "(body) => !body.follow_up_of && !cutId") \
        .replace("__RECEIVED__", "(status) => Boolean(status.task)") + r"""
      const cutting = globalThis.fetch;
      let late = 2;                                  // the page's first two reads find no task, as when it is made after them
      globalThis.fetch = async (path, options = {}) => (cutId && late > 0 && (options.method || "GET") === "GET" && path.endsWith(cutId)
        ? (late -= 1, { ok: false, status: 404, json: async () => ({ detail: { code: "not_found", message: "", details: {} } }) })
        : cutting(path, options));
      const nativeTimeout = globalThis.setTimeout;
      globalThis.setTimeout = (fn, ms, ...args) => nativeTimeout(fn, ms === 4000 ? 5 : ms, ...args);
      const root = await mount("en", "simple");
      await openExecutor(root, "codex_cli", "gpt-6.1-sol");
      await typedReady(root, "Fix the page title");
      submit(root);
      await waitUntil(() => late === 0 && box(root).value === "Fix the page title" && !byClass(root, "ns-send").disabled, 5000, "the text restored");
      type(root, "Change the logo instead");
      await pause(60);
      submit(root);
      await waitUntil(() => Boolean(byClass(root, "ns-executor-tracking")), 5000, "the first task");
      console.log(JSON.stringify({ id: cutId, box: box(root).value, bubble: bubble(root), line: Boolean(byClass(root, "ns-cut-first")),
        refs: launchPosts().map((call) => call.body.launch_ref), alerts: alerts(root) }));
      release();
      for (const end = performance.now() + 30000; ; ) {
        const result = await nativeFetch(base + "/gui/api/executors/launch/" + cutId, { headers: { Authorization: "Bearer " + __TOKEN__ } });
        if (result.ok && (await result.json()).task.state === "submitted") break;
        if (performance.now() > end) throw new Error("The fake app did not finish");
        await pause(20);
      }
      render(null, root);
    """
    try:
        out = live_chat(server, steps, tmp_path)
    finally:
        (tmp_path / "hold").unlink(missing_ok=True)
    assert len(set(out["refs"])) == 1 and out["id"].endswith(out["refs"][0])
    assert out["box"] == "Change the logo instead" and out["line"] is True and "Fix the page title" in out["bubble"]
    assert out["alerts"] == [] and started == [out["id"]]
    assert len(world.fake_cli.calls("codex")) == calls_before + 1


@needs_node
def test_real_server_follow_up_turn_survives_a_dropped_approved_connection_once(world, live, monkeypatch, tmp_path):
    server = live()
    calls_before = len(world.fake_cli.calls("codex"))
    started = hold_run(world, monkeypatch, tmp_path / "hold", AUTHOR)
    steps = REAL_CUT.replace("__CUT_WHEN__", "(body) => body.follow_up_of === TASK_ID") \
        .replace("__RECEIVED__", "(status) => status.turns?.length > firstTurns") + r"""
      const firstTurns = (await serverStatus()).turns.length;
      const root = await open({ lang: "en" });
      await write(root, "Add a test");
      enter(root);
      try { await waitUntil(() => byClass(root, "ns-track-state")?.textContent.includes("saved"), 5000, "the saved turn"); }
      catch (error) { throw new Error(error + " " + JSON.stringify({ calls, cutId, box: box(root)?.value,
        line: byClass(root, "ns-track-state")?.textContent, alerts: alerts(root), turns: (await serverStatus()).turns })); }
      const before = { box: box(root).value, line: byClass(root, "ns-track-state")?.textContent,
        alerts: alerts(root), posts: launchPosts().length };
      release();
      let finalStatus = null;
      for (const end = performance.now() + 30000; ; ) {
        finalStatus = await serverStatus();
        if (finalStatus.turns.filter((turn) => turn.by === "app").length >= 2) break;
        if (performance.now() > end) throw new Error("The fake app did not answer: " + JSON.stringify(finalStatus));
        await pause(20);
      }
      console.log(JSON.stringify({ before, after: { box: box(root).value, alerts: alerts(root) }, id: cutId,
        final: { state: finalStatus.task.state, attempt: finalStatus.task.attempt } }));
      render(null, root);
    """
    try:
        out = live_chat(server, steps, tmp_path)
    finally:
        (tmp_path / "hold").unlink(missing_ok=True)
    assert out["before"]["posts"] == 2 and out["before"]["box"] == ""
    assert "saved" in out["before"]["line"] and out["before"]["alerts"] == out["after"]["alerts"] == []
    assert started == [AUTHOR]
    assert len(world.fake_cli.calls("codex")) == calls_before + 1


@needs_node
@needs_edge
def test_check_again_reaches_44_pixels_and_fits_at_390_in_edge(world, live, tmp_path):
    server = live()
    measure = r"""(() => {
      const button = document.querySelector(".ns-cut-status button");
      button?.scrollIntoView({ block: "center" });
      const rect = button?.getBoundingClientRect();
      const hit = rect && document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2);
      return { box: rect ? [rect.width, rect.height, rect.left, innerWidth - rect.right] : null,
        onTop: Boolean(hit && button.contains(hit)), overflow: document.documentElement.scrollWidth - innerWidth,
        help: button?.getAttribute("title"), role: document.querySelector(".ns-cut-status")?.getAttribute("role") };
    })()"""
    body = f"""
      const until = async (expression, label) => {{
        for (let tries = 0; tries < 400; tries += 1) {{
          if (await evaluate(`Boolean(${{expression}})`)) return;
          await new Promise((resolve) => setTimeout(resolve, 50));
        }}
        throw new Error("Timed out waiting for " + label + ": " + await evaluate("document.body.innerText"));
      }};
      await resize(390, 844);
      await send("Page.addScriptToEvaluateOnNewDocument", {{ source: `
        try {{ localStorage.setItem("multiagent.gui.language", "es"); }} catch (_) {{}}
        const originalFetch = window.fetch.bind(window);
        window.fetch = (path, options = {{}}) => {{
          const url = String(path);
          if (url.endsWith("/gui/api/executors/launch") && options.method === "POST" && JSON.parse(options.body).approval_id)
            return Promise.reject(new TypeError("Connection lost"));
          if (url.includes("/gui/api/executors/launch/gui-executor-") && (!options.method || options.method === "GET"))
            return Promise.reject(new TypeError("Connection lost"));
          return originalFetch(path, options);
        }};
      ` }});
      await send("Page.navigate", {{ url: {json.dumps(f"http://127.0.0.1:{server.port}/gui/#token={world.token}&approval={server.code}")} }});
      await until(`document.querySelector("#ns-executor-trigger") && document.querySelector("#ns-composer-input")`, "the chat");
      await evaluate(`document.querySelector("#ns-composer-input").focus()`);
      await send("Input.insertText", {{ text: "Fix the page title" }});
      await until(`document.querySelector(".ns-send") && !document.querySelector(".ns-send").disabled`, "the send button");
      await evaluate(`document.querySelector(".ns-send").click()`);
      await until(`document.querySelector(".ns-cut-status button:not(:disabled)")`, "the check button");
      cases.push(await evaluate({json.dumps(measure)}));
    """
    done = subprocess.run(
        [NODE, "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END, str(STATIC_DIR / "app.css"),
         str(STATIC_DIR / "new-session.css"), str(EDGE), str(tmp_path / "edge-profile")],
        capture_output=True, text=True, encoding="utf-8", timeout=120, env=os.environ.copy())
    assert done.returncode == 0, done.stderr
    (seen,) = json.loads(done.stdout)
    width, height, left, right = seen["box"]
    assert width >= 44 and height >= 44 and left >= 0 and right >= 0 and seen["onTop"] is True, seen
    assert seen["overflow"] <= 0 and seen["role"] == "status", seen
    assert seen["help"] == "Lee de nuevo el estado de este chat. No envía el mensaje ni lanza la app."
