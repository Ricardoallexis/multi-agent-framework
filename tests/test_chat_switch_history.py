# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T65: two linked chats say so. The new one shows, folded, the chat it comes from, a heading for the change and the
exact context its app received; the person's bubble has only the person's words. The old one says with whom it went on.

Everything comes from the links the server keeps, so it is the same after a reload. The network and the clock are fakes,
except in the test of the real server."""
from __future__ import annotations

import functools
import http.server
import json
import re
import socket
import threading
import time
from pathlib import Path

import pytest
import uvicorn

from edge_gate import STYLES_IN_JS, EdgeServer, needs_edge
from multiagent.api import create_app
from multiagent.gui import STATIC_DIR
from multiagent.gui.security import ApprovalSessions
from multiagent.services import ApplicationServices
from multiagent.services.chat_context import CONTEXT_SEPARATOR
from test_orq_t71b import world  # noqa: F401  (the fixtures are used by name)
from test_orq_t73a_backend import agy  # noqa: F401
from tests.test_chat_switch import SEND_AND_HOLD, SWITCH, quota_wait, show
from tests.test_gui5_t16 import run_edge
from tests.test_gui5_t49 import needs_node, scene
from tests.test_gui5_t68 import AUTHOR, Live, _detector, _plans, live, live_chat  # noqa: F401

pytestmark = needs_node

JS = STATIC_DIR / "js"
MESSAGE = "Now fix the footer"
CONTEXT = "Original request: the page title.\n\nLatest reply: done."

# TASK_ID is the chat on the screen. `known` is what the server answers; `turns` and `objective`, the chat's own words.
HISTORY = r"""
  const OLD = "gui-executor-" + "a".repeat(32);
  const OLDER = "gui-executor-" + "b".repeat(32);
  const NEXT = "gui-executor-" + "c".repeat(32);
  const LINKS_PATH = "/gui/api/executors/launch-links?limit=200";
  const SEPARATOR = __SEPARATOR__;
  const MESSAGE = __MESSAGE__;
  const CONTEXT = __CONTEXT__;
  const pathOf = (id) => "/gui/api/executors/launch/" + id;
  const linkOf = (extra = {}) => ({ old_task_id: OLD, old_state: "submitted", old_wait: null, old_executor_id: "claude_cli",
    old_executor_label: null, old_turns_count: 3, new_task_id: TASK_ID, new_title: "Now fix the footer", new_executor_id: "codex_cli",
    new_executor_label: null, launch_ref: REF, mode: "summary", message_chars: MESSAGE.length, task_sha256: "1a2b3c4d".repeat(8),
    created_at: "2026-12-23T10:00:00Z", ...extra });
  let known = [linkOf()];
  let turns = null;
  let attempt = 1;
  objective = MESSAGE + SEPARATOR + CONTEXT;
  api.routes["GET " + LINKS_PATH] = () => reply({ links: known });
  api.routes["GET " + STATUS_PATH] = () => { const status = statusNow(); status.task.attempt = attempt;
    return reply(turns ? { ...status, turns } : status); };
  const person = (text) => ({ by: "person", text, at: iso(T0) });
  const app = (summary, number = 1, outcome = "submitted") => ({ by: "app", attempt: number, outcome, summary, at: iso(T0) });
  const oldStatus = (id, list, extra = {}) => ({ executors: [], task: { task_id: id, state: "submitted", status: "submitted", attempt: 1,
    sessions: [], attempts: [], routings: [] }, latest_result: null, chain: null, review: null,
    request: { title: "Old", objective: list[0]?.text || "", executor_id: "claude_cli", model: "opus-secret" }, turns: list, ...extra });
  api.routes["GET " + pathOf(OLD)] = () => reply(oldStatus(OLD, [person("Fix the page title"), app("I fixed the title.")]));
  const linkReads = () => calls.filter((call) => call.path === LINKS_PATH).length;
  const readsOf = (id) => calls.filter((call) => call.method === "GET" && call.path === pathOf(id)).length;
  const fold = (root) => allByClass(root, "ns-before").at(-1) || null;     // of the chat just before; the older ones come first (UX-T36)
  const details = (root) => allElements(fold(root)).find((node) => node.localName === "details");
  const summaryOf = (root) => (fold(root) ? allElements(fold(root)).find((node) => node.localName === "summary").textContent.trim() : null);
  const unfold = async (root, open = true) => { const node = details(root); node.open = open;
    node.emit("toggle"); node.emit("Toggle"); await pause(80); };       // the name Preact gives it without `ontoggle` in the fake DOM
  const before = (root) => (fold(root) ? allElements(fold(root)).filter((node) => hasClass(node, "ns-msg") || hasClass(node, "ns-round-note"))
    .map((node) => [hasClass(node, "ns-user") ? "you" : hasClass(node, "ns-round-note") ? "note" : "app",
      node.childNodes.filter((child) => !hasClass(child, "sr-only")).map((child) => child.textContent).join("")]) : []);
  const mark = (root) => byClass(root, "ns-switch-mark");
  const markTitle = (root) => { const node = byClass(root, "ns-switch-mark-title"); return node ? [node.localName, node.textContent] : null; };
  const sentBox = (root) => (byClass(root, "ns-switch-sent") && !byClass(root, "ns-switch-sent").hidden ? byClass(root, "ns-switch-sent").textContent : null);
  const continued = (root) => { const node = byClass(root, "ns-continued"); if (!node) return null;
    const link = allElements(node).find((item) => item.localName === "a");
    return { text: allElements(node).find((item) => item.localName === "p").textContent, link: link.textContent, href: link.getAttribute("href") }; };
  const said = (root) => allElements(thread(root)).filter((node) => hasClass(node, "ns-user"))
    .map((node) => node.childNodes.filter((child) => !hasClass(child, "sr-only")).map((child) => child.textContent).join(""));
  const tagsIn = (node) => [...new Set(allElements(node).map((item) => item.localName))];
""".replace("__SEPARATOR__", json.dumps(CONTEXT_SEPARATOR)).replace("__MESSAGE__", json.dumps(MESSAGE)) \
    .replace("__CONTEXT__", json.dumps(CONTEXT))


def history(steps: str, result: str) -> dict:
    out = scene(HISTORY + "\n      twoApps();\n" + steps + show(result))
    assert out.pop("errors") == []
    return out


# --- 1, 6: the fold ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("lang, words", [("en", ["Before, with Claude · 3 messages", "Before, with Claude · 1 message"]),
                                         ("es", ["Antes, con Claude · 3 mensajes", "Antes, con Claude · 1 mensaje"])])
def test_the_fold_starts_closed_with_the_count_and_reads_the_old_chat_once_when_it_opens(lang, words):
    out = history(r"""
      let root = await open({ lang: __LANG__ });
      await waitUntil(() => Boolean(fold(root)), 5000, "the fold");
      const closed = { summary: summaryOf(root), open: Boolean(details(root).open), reads: readsOf(OLD), shown: before(root) };
      await unfold(root);
      const opened = { reads: readsOf(OLD), shown: before(root), inThread: allElements(thread(root)).includes(fold(root)),
        links: linksIn(fold(root)) };
      await unfold(root, false);
      await unfold(root);
      await unfold(root, false);
      await unfold(root);
      const again = { reads: readsOf(OLD), shown: before(root), writes: writes().length };
      render(null, root);
      known = [linkOf({ old_turns_count: 1 })];
      root = await open({ lang: __LANG__ });
      await waitUntil(() => Boolean(fold(root)), 5000, "the second fold");
    """.replace("__LANG__", json.dumps(lang)), "{ closed, opened, again, one: summaryOf(root), old: OLD }")
    assert out["closed"] == {"summary": words[0], "open": False, "reads": 0, "shown": []}
    chat = [["you", "Fix the page title"], ["app", "I fixed the title."]]
    assert out["opened"]["reads"] == 1 and out["opened"]["shown"] == chat and out["opened"]["inThread"] is False
    assert [item["href"] for item in out["opened"]["links"]] == ["#new/exec/" + out["old"]] and out["opened"]["links"][0]["text"]
    assert out["again"] == {"reads": 1, "shown": chat, "writes": 0}
    assert out["one"] == words[1]


@pytest.mark.parametrize("status", [404, 500, "empty"])
def test_an_old_chat_that_cannot_be_read_says_so_in_the_fold_and_the_new_chat_goes_on(status):
    out = history(r"""
      const good = api.routes["GET " + pathOf(OLD)];
      api.routes["GET " + pathOf(OLD)] = () => (__STATUS__ === "empty" ? reply({}) : refuse(__STATUS__, "not_found"));
      const root = await open({ lang: "en" });
      await waitUntil(() => Boolean(fold(root)), 5000, "the fold");
      await unfold(root);
      const failed = { text: byClass(root, "ns-before-failed")?.textContent ?? null, shown: before(root) };
      const chat = { said: said(root), mark: markTitle(root), alerts: alerts(root), box: box(root).disabled };
      api.routes["GET " + pathOf(OLD)] = good;
      await unfold(root, false);
      await unfold(root);
    """.replace("__STATUS__", json.dumps(status)),
                  "{ failed, chat, retry: { failed: Boolean(byClass(root, 'ns-before-failed')), shown: before(root), reads: readsOf(OLD) } }")
    assert out["failed"] == {"text": "The previous chat could not be read.", "shown": []}
    assert out["chat"] == {"said": [MESSAGE], "mark": ["h3", "Now Codex continues · received a summary"], "alerts": [], "box": False}
    assert out["retry"] == {"failed": False, "shown": [["you", "Fix the page title"], ["app", "I fixed the title."]], "reads": 2}


# --- 2: the mark ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("mode, kind", [("simple", "summary"), ("advanced", "full"), ("simple", "none"), ("advanced", "none")])
def test_the_mark_is_a_heading_that_says_what_was_received_and_shows_it_exactly(mode, kind):
    out = history(r"""
      const KIND = __KIND__;
      known = [linkOf({ mode: KIND })];
      if (KIND === "none") objective = MESSAGE;
      const root = await open({ lang: "en", mode: __MODE__ });
      await waitUntil(() => Boolean(mark(root)), 5000, "the mark");
      const button = () => allElements(mark(root)).find((node) => node.localName === "button" && !hasClass(node, "help-toggle"));
      const closed = { title: markTitle(root), button: button()?.textContent ?? null, expanded: button()?.getAttribute("aria-expanded") ?? null, sent: sentBox(root) };
      let opened = null;
      let hidden = null;
      if (button()) {
        click(button());
        await pause(60);
        opened = { button: button().textContent, expanded: button().getAttribute("aria-expanded"), sent: sentBox(root),
          controls: button().getAttribute("aria-controls") === byClass(root, "ns-switch-sent").id };
        click(button());
        await pause(60);
        hidden = sentBox(root);
      }
      const facts = byClass(root, "ns-switch-mark-facts")?.textContent ?? null;
      const whole = plain(mark(root)) + plain(fold(root));
    """.replace("__KIND__", json.dumps(kind)).replace("__MODE__", json.dumps(mode)), "{ closed, opened, hidden, facts, whole }")
    what = {"summary": "a summary", "full": "the full conversation", "none": "nothing from the previous chat"}[kind]
    assert out["closed"]["title"] == ["h3" if mode == "simple" else "h4", "Now Codex continues · received " + what]
    assert out["closed"]["sent"] is None and out["hidden"] is None
    if kind == "none":
        assert out["closed"]["button"] is None and out["opened"] is None
    else:
        assert out["closed"]["button"] == "See what was sent" and out["closed"]["expanded"] == "false"
        assert out["opened"] == {"button": "Hide it", "expanded": "true", "sent": CONTEXT, "controls": True}
    if mode == "simple":                                      # no model, no figure, no hash
        assert out["facts"] is None and "gpt-test" not in out["whole"] and "opus" not in out["whole"]
    else:
        tokens = "About 20 tokens" if kind == "full" else "0 tokens"
        assert out["facts"] == f"Model: gpt-test · {tokens} · SHA-256: 1a2b3c4d"


# --- 3: the bubble ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("with_turns", [True, False])
def test_the_bubble_has_only_the_persons_words_with_emojis_and_dashes(with_turns):
    message = "\U0001f600 First \U0001f469\u200d\U0001f4bb\n\n---\nContext: mine, <b>not</b> yours"
    out = history(r"""
      const words = __WORDS__;
      objective = words + SEPARATOR + CONTEXT;
      known = [linkOf({ message_chars: words.length })];
      if (__TURNS__) turns = [person(objective), app("Done."), person("And the header"), app("Done too.", 2)];
      const root = await open({ lang: "en" });
      await waitUntil(() => Boolean(mark(root)), 5000, "the mark");
      const linked = said(root);
      click(allElements(mark(root)).find((node) => node.textContent === "See what was sent"));
      await pause(60);
      const sent = sentBox(root);
      const tags = tagsIn(thread(root)).includes("b");
      render(null, root);
      known = [];                                             // the same text without a link is the person's, whole
      const plainRoot = await open({ lang: "en" });
      await pause(80);
      const unlinked = said(plainRoot);
      const parts = [fold(plainRoot), mark(plainRoot), continued(plainRoot)];
      render(null, plainRoot);
    """.replace("__WORDS__", json.dumps(message)).replace("__TURNS__", json.dumps(with_turns)), "{ linked, sent, tags, unlinked, parts }")
    assert out["linked"] == ([message, "And the header"] if with_turns else [message])
    assert out["sent"] == CONTEXT and out["tags"] is False
    assert out["unlinked"][0] == message + CONTEXT_SEPARATOR + CONTEXT
    assert all(not part for part in out["parts"])


def test_the_context_is_never_drawn_while_the_links_are_read_and_a_failed_read_says_nothing():
    out = history(r"""
      let release = null;
      api.routes["GET " + LINKS_PATH] = () => new Promise((resolve) => { release = resolve; });
      const root = await open({ lang: "en" });
      await waitUntil(() => Boolean(release), 5000, "the open read");
      const reading = { said: said(root), fold: Boolean(fold(root)) };
      release(reply({ links: known }));
      await waitUntil(() => Boolean(fold(root)), 5000, "the late link");
      const late = { said: said(root), mark: markTitle(root)?.[1] };
      render(null, root);
      api.routes["GET " + LINKS_PATH] = () => refuse(500, "broken");
      const failed = await open({ lang: "en" });
      await pause(80);
      const seen = { said: said(failed), alerts: alerts(failed), fold: Boolean(fold(failed)), box: box(failed).disabled };
      render(null, failed);
    """, "{ reading, late, seen, writes: writes().length }")
    assert out["reading"] == {"said": [MESSAGE], "fold": False}
    assert out["late"] == {"said": [MESSAGE], "mark": "Now Codex continues · received a summary"}
    assert out["seen"] == {"said": [MESSAGE + CONTEXT_SEPARATOR + CONTEXT], "alerts": [], "fold": False, "box": False}
    assert out["writes"] == 0


# --- 1, late links: the chat that waited for an approval ---------------------------------------------------------------

def test_a_link_that_was_not_out_yet_is_read_again_once_when_the_app_starts():
    out = history(r"""
      const link = known;
      known = [];
      attempt = 0;
      author.state = "open";
      const root = await reopen("#new/exec/" + TASK_ID, { lang: "en", mode: "simple" });
      await waitUntil(() => linkReads() === 1, 5000, "the first read");
      await advance(4000);
      const waiting = { reads: linkReads(), fold: Boolean(fold(root)) };
      known = link;
      attempt = 1;
      author.state = "running";
      await advance(4000);
      await waitUntil(() => Boolean(fold(root)), 5000, "the fold");
      const begun = { reads: linkReads(), said: said(root) };
      await advance(12000);
      const later = linkReads();
    """, "{ waiting, begun, later }")
    assert out["waiting"] == {"reads": 1, "fold": False}
    assert out["begun"] == {"reads": 2, "said": [MESSAGE]} and out["later"] == 2


# --- 4: the old chat --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("lang, words", [("en", ["This chat continued with Copilot.", "Open the new chat"]),
                                         ("es", ["Este chat siguió con Copilot.", "Abrir el chat nuevo"])])
def test_the_old_chat_says_with_whom_it_went_on_and_still_takes_messages_and_decisions(lang, words):
    out = history(r"""
      objective = "Fix the page title";
      known = [linkOf({ old_task_id: TASK_ID, new_task_id: NEXT, new_executor_id: "copilot_cli" }),       // the newest comes first
        linkOf({ old_task_id: TASK_ID, new_task_id: OLDER, new_executor_id: "claude_cli" })];
      const root = await open({ lang: __LANG__, mode: "advanced" });
      await waitUntil(() => Boolean(continued(root)), 5000, "the note");
      const note_ = continued(root);
      const other = [Boolean(fold(root)), Boolean(mark(root)), said(root)];
      await say(root, "And the header");
      await waitUntil(() => launches().length === 1, 5000, "the follow-up");
      await pause(80);
      const follow = launches()[0].body;
      render(null, root);
      reviewBack("ready");
      const second = await open({ lang: __LANG__, mode: "advanced" });
      await waitUntil(() => Boolean(decision(second)), 5000, "the decision again");
      click(allElements(decision(second)).find((node) => node.localName === "button" && node.textContent.trim() === t("new_session.review_accept")));
      await waitUntil(() => Boolean(confirmBox(second)), 5000, "the question");
      click(allElements(confirmBox(second)).find((node) => node.localName === "button" && !hasClass(node, "secondary") && !hasClass(node, "help-toggle")));
      await waitUntil(() => decisionPosts().length === 1, 5000, "the decision's POST");
      const decided = decisionPosts()[0].body.action;
      await pause(80);
      render(null, second);
    """.replace("__LANG__", json.dumps(lang)), "{ note: note_, other, follow, decided, next: NEXT, id: TASK_ID }")
    assert out["note"] == {"text": words[0], "link": words[1], "href": "#new/exec/" + out["next"]}
    assert out["other"] == [False, False, ["Fix the page title"]]
    assert out["follow"]["follow_up_of"] == out["id"] and out["follow"]["task"] == "And the header"
    assert out["decided"] == "accept"


def test_who_leaves_while_it_is_sent_and_comes_back_sees_that_the_chat_went_on():
    out = scene(HISTORY + SWITCH + "\n      twoApps();\n      known = [];\n      objective = 'Fix the page title';\n"
                + SEND_AND_HOLD.replace("let state =", "let newState =").replace("state ===", "newState ===").replace("{ state }", "{ state: newState }")
                + r"""
      render(null, root);
      location._hash = "#runs";
      const back = await open({ lang: "en", mode: "simple" });
      await advance(4000);
      const early = { note: continued(back), reads: linkReads(), timers: timers.size };
      known = [linkOf({ old_task_id: TASK_ID, new_task_id: newId, new_executor_id: "copilot_cli" })];
      newState = "running";
      await advance(4000);
      await waitUntil(() => Boolean(continued(back)), 5000, "the note");
      const seen = { ...continued(back), reads: linkReads() };
      await advance(8000);
      const later = { reads: linkReads(), timers: timers.size, hash: location.hash };
      const { publishLocal, EXECUTOR_LAUNCH_EVENT } = await import(__BUS__);
      const say_ = async (task_id) => { publishLocal({ type: EXECUTOR_LAUNCH_EVENT, task_id }); await pause(60); return linkReads() - later.reads; };
      const told = [await say_(TASK_ID), await say_(newId)];           // its own news, and a chat it already names
      known = [linkOf({ old_task_id: TASK_ID, new_task_id: NEXT, new_executor_id: "claude_cli" }), ...known];
      told.push(await say_(NEXT));
      const newest = continued(back);
      render(null, back);
      told.push(await say_(OLDER));
    """.replace("__BUS__", json.dumps((JS / "bus.js").as_uri()))
                + show("{ early, seen, later, told, newest, newId, NEXT, launches: launches().length, id: TASK_ID }").replace("render(null, root);", ""))
    assert out["errors"] == []
    assert out["early"] == {"note": None, "reads": out["early"]["reads"], "timers": 1}       # only launchSwitch waits
    assert out["seen"]["text"] == "This chat continued with Copilot." and out["seen"]["href"].endswith(out["newId"])
    assert out["seen"]["reads"] == out["early"]["reads"] + 1
    assert out["later"] == {"reads": out["seen"]["reads"], "timers": 0, "hash": "#new/exec/" + out["id"]}
    assert out["told"] == [0, 0, 1, 1]
    assert out["newest"]["href"].endswith(out["NEXT"]) and out["launches"] == 1


# --- answers that arrive late, and going from one chat to another -------------------------------------------------------

def test_an_old_answer_never_covers_a_newer_one():
    out = history(r"""
      const held = [];
      objective = "Fix the page title";
      api.routes["GET " + LINKS_PATH] = () => new Promise((resolve) => { held.push(resolve); });
      const root = await open({ lang: "en" });
      const { publishLocal, EXECUTOR_LAUNCH_EVENT } = await import(__BUS__);
      publishLocal({ type: EXECUTOR_LAUNCH_EVENT, task_id: NEXT });
      await waitUntil(() => held.length === 2, 5000, "two reads");
      held[1](reply({ links: [linkOf({ old_task_id: TASK_ID, new_task_id: NEXT })] }));
      await waitUntil(() => Boolean(continued(root)), 5000, "the note");
      held[0](reply({ links: [] }));
      await pause(80);
      const kept = Boolean(continued(root));
      publishLocal({ type: EXECUTOR_LAUNCH_EVENT, task_id: OLDER });
      await waitUntil(() => held.length === 3, 5000, "the third read");
      held[2](refuse(500, "broken"));
      await pause(80);
    """.replace("__BUS__", json.dumps((JS / "bus.js").as_uri())), "{ kept, failed: Boolean(continued(root)) }")
    assert out == {"kept": True, "failed": True}


def test_going_to_another_chat_with_reads_open_brings_nothing_of_the_first_one():
    out = history(r"""
      const held = [];
      api.routes["GET " + pathOf(OLD)] = () => new Promise((resolve) => { held.push(() => resolve(reply(
        oldStatus(OLD, [person("Fix the page title"), app("I fixed the title.")], { latest_result: { summary: "I fixed the title.", attempt: 1, ref: "result://old/1" } })))); });
      const root = await open({ lang: "en" });
      await waitUntil(() => Boolean(fold(root)), 5000, "the fold");
      await unfold(root);
      const reading = Boolean(byClass(root, "ns-before-reading"));
      const late = [];
      api.routes["GET " + LINKS_PATH] = () => new Promise((resolve) => { late.push(resolve); });
      const { publishLocal, EXECUTOR_LAUNCH_EVENT } = await import(__BUS__);
      publishLocal({ type: EXECUTOR_LAUNCH_EVENT, task_id: NEXT });
      await waitUntil(() => late.length === 1, 5000, "the first chat's read");
      location.hash = "#new/exec/" + OLD;
      await waitUntil(() => held.length === 2, 5000, "the second chat's read");
      held[1]();
      await waitUntil(() => late.length === 2, 5000, "the second chat's links");
      late[1](reply({ links: known }));
      await waitUntil(() => Boolean(continued(root)), 5000, "the note of the old chat");
      late[0](reply({ links: [linkOf({ old_task_id: OLDER, new_task_id: OLD })] }));
      held[0]();
      await pause(80);
    """.replace("__BUS__", json.dumps((JS / "bus.js").as_uri())), "{ reading, fold: Boolean(fold(root)), said: said(root), note: continued(root).href, id: TASK_ID }")
    assert out == {"reading": True, "fold": False, "said": ["Fix the page title"], "note": "#new/exec/" + out["id"], "id": out["id"]}


# --- 7: what the new chat sends ----------------------------------------------------------------------------------------

def test_accepting_asking_for_a_review_and_stopping_name_only_the_new_chat():
    out = history(r"""
      let root = await open({ lang: "en", mode: "advanced" });
      await waitUntil(() => Boolean(fold(root)) && Boolean(ask(root)), 5000, "the new chat");
      await unfold(root);
      click(ask(root));
      await waitUntil(() => buttonNamed(root, "Launch review")?.disabled === false || Boolean(panel(root)), 5000, "the panel");
      await waitUntil(() => allElements(panel(root)).some((node) => node.localName === "button" && hasClass(node, "btn") && !hasClass(node, "secondary") && !node.disabled), 5000, "the panel's button");
      click(allElements(panel(root)).find((node) => node.localName === "button" && hasClass(node, "btn") && !hasClass(node, "secondary")));
      await waitUntil(() => askPosts().length === 1, 5000, "the review");
      await pause(80);
      render(null, root);
      review = null;
      reviewerState = "running";
      author.state = "running";
      api.routes["POST " + STATUS_PATH + "/stop"] = () => reply({ stopped: true });
      root = await open({ lang: "en", mode: "advanced" });
      await waitUntil(() => Boolean(fold(root)) && Boolean(buttonNamed(root, "Stop")), 5000, "the running chat");
      click(buttonNamed(root, "Stop"));
      await waitUntil(() => Boolean(buttonNamed(root, "Yes, stop")), 5000, "the question");
      click(buttonNamed(root, "Yes, stop"));
      await waitUntil(() => stopPosts().length === 1, 5000, "the stop");
      render(null, root);
      author.state = "submitted";
      root = await open({ lang: "en", mode: "advanced" });
      await waitUntil(() => Boolean(fold(root)) && Boolean(buttonNamed(root, "Accept")), 5000, "the finished chat");
      click(buttonNamed(root, "Accept"));
      await waitUntil(() => Boolean(byClass(root, "ns-accept-confirm")) || allElements(byClass(root, "ns-accept-offer")).filter((node) => node.localName === "button").length > 2, 5000, "the question");
      click(allElements(byClass(root, "ns-accept-offer")).find((node) => node.localName === "button" && /^Yes/.test(node.textContent.trim())));
      await waitUntil(() => plainPosts().length === 1, 5000, "the acceptance");
    """, "{ sent: writes().map((call) => [call.path, JSON.stringify(call.body ?? null)]), id: TASK_ID, old: OLD }")
    assert len(out["sent"]) == 3, out["sent"]
    assert all(out["id"] in path for path, _ in out["sent"]) and out["old"] not in json.dumps(out["sent"])


# --- 5, 8: the wait of the old chat -------------------------------------------------------------------------------------

@pytest.mark.parametrize("wait, state, words", [
    ("stopped", "cancelled", "The previous chat stopped waiting for its quota."),
    ("waiting", "paused", "The previous chat is still waiting for its quota."),
    (None, "cancelled", None), (None, "paused", None)])
def test_the_wait_of_the_old_chat_is_told_by_its_own_field_and_never_by_its_state(wait, state, words):
    out = history(r"""
      known = [linkOf({ old_wait: __WAIT__, old_state: __STATE__ })];
      const root = await open({ lang: "en" });
      await waitUntil(() => Boolean(mark(root)), 5000, "the mark");
    """.replace("__WAIT__", json.dumps(wait)).replace("__STATE__", json.dumps(state)),
                  "{ note: byClass(root, 'ns-switch-mark-wait')?.textContent ?? null, text: root.textContent.includes('waiting for its quota') }")
    assert out == {"note": words, "text": words is not None}


# --- 9: A -> B -> C, and a chat that is the new one and the old one ------------------------------------------------------

def test_in_a_chain_of_chats_the_fold_shows_the_clean_message_of_the_middle_one_and_its_rounds_as_notes():
    out = history(r"""
      const round = "Round 1 of 2, confirmed by the person at 10:30 (event 5)";
      const middle = "Second \u{1F600} request";
      known = [linkOf(), linkOf({ old_task_id: OLDER, new_task_id: OLD, message_chars: middle.length, launch_ref: "d".repeat(32) })];
      const list = [person(middle + SEPARATOR + "The first chat."), app("First answer."), person(round), app("", 2, "failed"), app("Second answer.", 3), app("", 4)];
      api.routes["GET " + pathOf(OLD)] = () => reply(oldStatus(OLD, list, { chain: { step: "waiting_person", round: 1 } }));
      let root = await open({ lang: "en" });
      await waitUntil(() => Boolean(fold(root)), 5000, "the fold");
      await unfold(root);
      const chained = { shown: before(root), text: plain(fold(root)) };
      render(null, root);
      api.routes["GET " + pathOf(OLD)] = () => reply(oldStatus(OLD, list.slice(0, 3)));       // without a chain it is the person's
      root = await open({ lang: "en" });
      await waitUntil(() => Boolean(fold(root)), 5000, "the fold");
      await unfold(root);
      const typed = before(root)[2];
      render(null, root);
      known = [linkOf({ old_task_id: TASK_ID, new_task_id: NEXT, new_executor_id: "copilot_cli" }), linkOf()];   // both at once
      root = await open({ lang: "en" });
      await waitUntil(() => Boolean(fold(root)), 5000, "the fold");
    """, "{ chained, typed, both: { said: said(root), mark: markTitle(root)[1], next: continued(root).text, before: summaryOf(root) }, round }")
    shown = out["chained"]["shown"]
    assert shown[0] == ["you", "Second \U0001f600 request"] and shown[1] == ["app", "First answer."]
    assert shown[2] == ["note", "Round 1 of 2 of changes. You confirmed it at 10:30."]
    assert shown[3][0] == "app" and shown[3][1] and shown[4] == ["app", "Second answer."] and len(shown) == 5
    assert "(event" not in out["chained"]["text"] and "The first chat." not in out["chained"]["text"]
    assert out["typed"] == ["you", out["round"]]
    assert out["both"] == {"said": [MESSAGE], "mark": "Now Codex continues · received a summary",
                           "next": "This chat continued with Copilot.", "before": "Before, with Claude · 3 messages"}


def test_the_texts_of_the_old_chat_and_the_context_are_text_and_a_recipe_keeps_its_name():
    out = history(r"""
      const nasty = "<img src=x onerror=alert(1)><b>bold</b>";
      objective = MESSAGE + SEPARATOR + nasty;
      known = [linkOf({ old_executor_id: "recipe_one", old_executor_label: "My <i>tool</i>" })];
      api.routes["GET " + pathOf(OLD)] = () => reply(oldStatus(OLD, [person(nasty), app(nasty)]));
      const root = await open({ lang: "en" });
      await waitUntil(() => Boolean(fold(root)), 5000, "the fold");
      await unfold(root);
      click(allElements(mark(root)).find((node) => node.textContent === "See what was sent"));
      await pause(60);
    """, "{ shown: before(root).map((item) => item[1]), sent: sentBox(root), summary: summaryOf(root), tags: tagsIn(fold(root)).concat(tagsIn(mark(root))), nasty }")
    assert out["shown"] == [out["nasty"]] * 2 and out["sent"] == out["nasty"]
    assert out["summary"] == "Before, with My <i>tool</i> · 3 messages"
    assert not {"img", "b", "i"} & set(out["tags"])


# --- the real server: the same after a reload and after the server starts again ------------------------------------------

class Restarted(Live):
    """The GUI server started again over the same files: new services, the same database, no new launch."""

    def __init__(self, world):  # noqa: F811
        self.world = world
        self.services = ApplicationServices.create(world.services.settings)
        self.services.connections.detector = _detector
        self.services.usage.plans = _plans(100)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        app = create_app(services=self.services)
        self.code = app.state.approval_sessions.bootstrap_code = "live-approval-code"
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning", timeout_graceful_shutdown=3))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        deadline = time.monotonic() + 20
        while not self.server.started:
            assert time.monotonic() < deadline, "the GUI server did not start"
            time.sleep(0.02)

    def close(self):
        super().close()
        self.services.runs.close()


LOOK = r"""
      const look = async (root) => {
        await waitPage(() => Boolean(byClass(root, "ns-before")) && Boolean(byClass(root, "ns-switch-mark")), "the linked chat");
        const details = allElements(byClass(root, "ns-before")).find((node) => node.localName === "details");
        details.open = true;
        details.emit("toggle");
        details.emit("Toggle");
        await waitPage(() => Boolean(byClass(byClass(root, "ns-before"), "ns-msg")), "the old messages");
        click(allElements(byClass(root, "ns-switch-mark")).find((node) => node.textContent === "See what was sent"));
        await pause(80);
        const words = (node) => node.childNodes.filter((child) => !hasClass(child, "sr-only")).map((child) => child.textContent).join("");
        return { summary: allElements(details).find((node) => node.localName === "summary").textContent.trim(),
          old: allByClass(byClass(root, "ns-before"), "ns-msg").map(words), mark: byClass(root, "ns-switch-mark-title").textContent,
          wait: byClass(root, "ns-switch-mark-wait")?.textContent ?? null, sent: byClass(root, "ns-switch-sent").textContent,
          said: allByClass(byClass(root, "ns-thread"), "ns-user").map(words) };
      };
"""


def test_on_the_real_server_everything_is_the_same_after_a_reload_and_a_restart(agy, live, tmp_path):  # noqa: F811
    message = "\U0001f600 Finish the footer\n\n---\nand the header"
    server = live()
    quota_wait(agy)
    first = live_chat(server, "{" + SWITCH + LOOK + r"""
      const root = await open({ lang: "en", mode: "simple" });
      await openCard(root, "antigravity_cli", "gemini-4-hydrogen", "high");
      await put(root, "ns-switch-message", __MESSAGE__);
      await pickContext(root, "summary");
      const context = preview(root);
      click(sendCard(root));
      await waitPage(() => location.hash.includes("gui-executor-") && !location.hash.endsWith(TASK_ID), "the new chat");
      const seen = await look(root);
    """.replace("__MESSAGE__", json.dumps(message)) + show("{ seen, context, hash: location.hash }") + "}", tmp_path)
    assert first["errors"] == []
    seen, new_id = first["seen"], first["hash"].rsplit("/", 1)[1]
    assert seen["said"] == [message] and seen["sent"] == first["context"] and seen["sent"]
    assert re.fullmatch(r"Before, with Codex · \d+ messages?", seen["summary"]) and seen["mark"].endswith("continues · received a summary")
    assert seen["wait"] == "The previous chat stopped waiting for its quota."
    old = agy.client.get(f"/gui/api/executors/launch/{AUTHOR}", headers=agy.auth).json()["turns"]
    assert seen["old"] == [turn.get("text") or turn.get("summary") for turn in old] and str(len(old)) in seen["summary"]

    again = LOOK + r"""
      const root = await reopen("#new/exec/" + __NEW__, { lang: "en", mode: "simple" });
      const seen = await look(root);
      const other = await reopen("#new/exec/" + TASK_ID, { lang: "en", mode: "simple" });
      await waitPage(() => Boolean(byClass(other, "ns-continued")), "the old chat's note");
      const link = allElements(byClass(other, "ns-continued")).find((node) => node.localName === "a").getAttribute("href");
      const posts = calls.filter((call) => call.method !== "GET").length;
      render(null, other);
    """.replace("__NEW__", json.dumps(new_id)) + show("{ seen, link, posts }")
    # The code of the approvals is for one use, and this is another browser: it gets its own. The chats and the server are the same.
    server.server.config.app.state.approval_sessions = ApprovalSessions(server.code)
    reloaded = live_chat(server, "{" + again + "}", tmp_path)
    restarted_server = Restarted(agy)
    try:
        restarted = live_chat(restarted_server, "{" + again + "}", tmp_path)
    finally:
        restarted_server.close()
    for out in (reloaded, restarted):
        assert out == {"seen": seen, "link": "#new/exec/" + new_id, "posts": 0, "errors": []}


# --- 10: the size and the help -----------------------------------------------------------------------------------------

def test_every_new_control_has_its_help_and_nothing_is_written_as_html():
    source = (JS / "chat-switch.js").read_text(encoding="utf-8")
    assert "innerHTML" not in source and "style=" not in source
    block = source[source.index("export function PreviousChatFold"):]
    assert re.search(r'<summary \.\.\.\$\{helpFor\("chat\.switch_history"', block)
    details = block[block.index("<details"):block.index("</details>")]
    assert "<${Help}" not in details                          # beside the summary: a closed <details> would hide it
    for name in ("summary", "button", "a"):
        for tag in re.findall(rf"<{name} [^`]*?>", block):
            assert 'helpFor("chat.switch_history"' in tag, tag


PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>t65</title><link rel="stylesheet" href="/app.css"><link rel="stylesheet" href="/new-session.css"></head>
<body><div class="app"><main class="content"><div class="ns ns-single" id="root"></div></main></div><script type="module">
  import { render, html } from "/vendor/htm-preact-standalone.module.js";
  import { setLanguage } from "/js/i18n.js";
  import { ContinuedNote, PreviousChatFold, SwitchMark } from "/js/chat-switch.js";
  const long = "https://example.test/" + "a".repeat(160) + " and the rest of it.\n";
  const sep = __SEPARATOR__;
  const link = { old_task_id: "gui-executor-old", old_wait: "waiting", old_executor_id: "antigravity_cli", old_turns_count: 12,
    new_task_id: "gui-executor-new", new_executor_id: "copilot_cli", launch_ref: "r", mode: "full", message_chars: 5, task_sha256: "1a2b3c4d5e6f" };
  const status = { task: {}, chain: { step: "waiting_person" }, turns: [{ by: "person", text: long }, { by: "app", attempt: 1, outcome: "submitted", summary: long.repeat(3) },
    { by: "person", text: "Round 1 of 2, confirmed by the person at 10:30 (event 5)" }, { by: "app", attempt: 2, outcome: "submitted", summary: "Done." }] };
  window.fetch = async () => new Response(JSON.stringify(status), { status: 200, headers: { "Content-Type": "application/json" } });
  const nameOf = (id) => ({ antigravity_cli: "Antigravity (agy)", copilot_cli: "Copilot" })[id];
  window.draw = async (lang, simple, help) => { setLanguage(lang); document.body.dataset.help = help; const root = document.getElementById("root"); render(null, root);
    render(html`<${PreviousChatFold} link=${link} links=${[link]} token="t" nameOf=${nameOf} />
      <${SwitchMark} link=${link} task=${"Hello" + sep + long.repeat(12)} model=${"model-" + "m".repeat(60)} simple=${simple} nameOf=${nameOf} />
      <${ContinuedNote} link=${link} nameOf=${nameOf} />`, root);
    const closed = document.querySelector(".ns-before details").open;
    document.querySelector(".ns-before summary").click();
    document.querySelector(".ns-switch-mark button.btn").click();
    for (let i = 0; i < 3000 && !document.querySelector(".ns-before .ns-msg"); i += 1) await new Promise((resolve) => setTimeout(resolve, 10));
    return closed; };
  const rgb = (text) => { const found = /rgba?\(([^)]+)\)/.exec(text); const [r, g, b, a = 1] = found[1].split(/[ ,/]+/).filter(Boolean).map(Number); return [r, g, b, a]; };
  const behind = (node) => { for (let at = node; at; at = at.parentElement) { const color = rgb(getComputedStyle(at).backgroundColor); if (color[3] === 1) return color; } return [255, 255, 255, 1]; };
  const light = ([r, g, b]) => { const [x, y, z] = [r, g, b].map((v) => { const c = v / 255; return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; }); return 0.2126 * x + 0.7152 * y + 0.0722 * z; };
  const ratio = (one, other) => { const [a, b] = [light(one), light(other)]; return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05); };
  window.measure = () => { const root = document.getElementById("root"); const box = (node) => node.getBoundingClientRect();
    const words = [...root.querySelectorAll("*")].filter((node) => node.getClientRects().length > 0 && !node.closest(".help-block")
      && [...node.childNodes].some((item) => item.nodeType === 3 && item.data.trim()));
    return { viewport: innerWidth, dark: matchMedia("(prefers-color-scheme: dark)").matches, scroll: document.documentElement.scrollWidth - innerWidth,
      out: words.filter((node) => box(node).right > innerWidth + .5 || box(node).left < -.5).map((node) => node.className || node.localName),
      targets: [...root.querySelectorAll("summary, button.btn, a")].map((node) => [node.textContent.trim().slice(0, 20), box(node).height, box(node).width]),
      text: words.map((node) => [node.localName + "." + node.className, ratio(rgb(getComputedStyle(node).color), behind(node))]).filter((item) => item[1] < 4.5),
      messages: root.querySelectorAll(".ns-before .ns-msg").length, notes: root.querySelectorAll(".ns-before .ns-round-note").length,
      sent: box(root.querySelector(".ns-switch-sent")).height, list: box(root.querySelector(".ns-before-list")).height,
      note: [getComputedStyle(root.querySelector(".ns-continued")).marginTop, box(root.querySelector(".ns-continued")).width / box(root).width],
      helps: [...root.querySelectorAll(".help-toggle")].filter((node) => node.checkVisibility()).length }; };
  window.ready = true;
</script></body></html>"""


@needs_edge
def test_the_fold_the_mark_and_the_note_fit_a_phone_with_large_targets_and_contrast(tmp_path):
    class Handler(http.server.SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"   # one connection for many files, as in CI-T16: with one per file Edge can lose one

        def guess_type(self, path):
            return {".js": "text/javascript", ".css": "text/css"}.get(Path(str(path)).suffix.lower()) or super().guess_type(path)

        def do_GET(self):
            if self.path.split("?")[0] != "/t65.html":
                return super().do_GET()
            body = PAGE.replace("__SEPARATOR__", json.dumps(CONTEXT_SEPARATOR)).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = EdgeServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(STATIC_DIR)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        cases = run_edge(r"""
          for (const width of [390, 1280]) for (const scheme of ["light", "dark"]) {
            await resize(width, 844);
            await send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-color-scheme", value: scheme }] });
            await send("Page.navigate", { url: "__URL__?" + width + scheme });
            for (let i = 0; !(await evaluate(`window.ready === true && document.readyState === "complete" && __STYLES_IN__ && location.search === "?${width}${scheme}"`)); i++) {
              if (i > 1200) throw new Error("the page did not load");
              await new Promise((resolve) => setTimeout(resolve, 25));
            }
            for (const lang of ["en", "es"]) for (const [simple, help] of [[true, "off"], [false, "on"]]) {
              await evaluate(`draw("${lang}", ${simple}, "${help}").then((open) => { window.opened = open; window.drawn = "${lang}${simple}"; })`);
              for (let i = 0; !(await evaluate(`window.drawn === "${lang}${simple}"`)); i++) {
                if (i > 200) throw new Error("the parts were not drawn");
                await new Promise((resolve) => setTimeout(resolve, 25));
              }
              cases.push({ width, scheme, lang, simple, opened: await evaluate("window.opened"), ...(await evaluate("measure()")) });
            }
          }
        """.replace("__URL__", f"http://127.0.0.1:{server.server_port}/t65.html").replace("__STYLES_IN__", STYLES_IN_JS), tmp_path)
    finally:
        server.shutdown()
        server.server_close()
    assert len(cases) == 16
    for case in cases:
        where = (case["width"], case["scheme"], case["lang"], case["simple"])
        assert case["dark"] is (case["scheme"] == "dark") and case["viewport"] == case["width"] and case["opened"] is False, where
        assert case["scroll"] <= 0 and case["out"] == [], (where, case["scroll"], case["out"])
        assert len(case["targets"]) == 4 and all(height >= 44 and width >= 44 for _, height, width in case["targets"]), (where, case["targets"])
        assert case["text"] == [], (where, case["text"])
        assert case["messages"] == 3 and case["notes"] == 1, where
        assert 44 <= case["sent"] <= 220 and case["list"] <= 520, (where, case["sent"], case["list"])     # long texts scroll inside
        assert case["note"] == ["0px", 1], (where, case["note"])      # one more line of the chat, not a page's notice
        assert case["helps"] == (0 if case["simple"] else 3), (where, case["helps"])
