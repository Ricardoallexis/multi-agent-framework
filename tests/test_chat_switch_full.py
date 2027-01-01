# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T67: the context of the previous chat travels apart from the message, with a limit of its own.

What the card shows is what the launch carries and what «See what was sent» gives back; nothing is cut in silence. The server
makes the link of such a chat, so the page saves none. And a connection cut while a chat is switched never makes an app work
twice: the page asks for the new task twice, keeps its name for the next try and offers «Check again». The network and the clock
are fakes, except in the tests of the real server."""
from __future__ import annotations

import json
import subprocess

import pytest

from multiagent.gui import STATIC_DIR
from multiagent.services.chat_context import CONTEXT_SEPARATOR, PREVIOUS_CHAT_MAX
from test_orq_t71b import world  # noqa: F401  (the fixtures are used by name)
from test_orq_t73a_backend import agy  # noqa: F401
from tests.test_chat_switch import SWITCH, quota_wait, show, switch_scene
from tests.test_chat_switch_history import CONTEXT, LOOK, MESSAGE, history
from tests.test_gui5_t49 import NODE, needs_node
from tests.test_gui5_t68 import AUTHOR, live, live_chat  # noqa: F401
from tests.test_gui5_t73 import APPROVING, REAL_CUT, hold_run

pytestmark = needs_node

JS = STATIC_DIR / "js"
LINK_FAILED = "The link to this chat could not be saved. Nothing was sent."

# A server that takes the context apart. `texts` are the summary and the whole conversation.
APART = r"""
  const LONG = 24000;
  const apart = (extra = {}) => contextOf({ previous_chat_max: LONG, ...extra });
  onContext(() => reply(apart()));
  const exact = (root) => allElements(sw(root)).filter((node) => hasClass(node, "ns-switch-exact")).map((node) => node.textContent);
  const written = async (root, how = {}) => {
    await openCard(root);
    await put(root, "ns-switch-message", how.message ?? "Finish the footer");
    if (how.mode) await pickContext(root, how.mode);
    if (how.summary != null) await put(root, "ns-switch-preview", how.summary);
  };
  const arrived = (from) => waitUntil(() => location.hash !== from, 5000, "the new chat");
"""

# The launch as the real server takes it (a click, then the POST that may start the app), and a delayed read that waits 5 ms.
CUTS = APPROVING + r"""
  const plainTimeout = globalThis.setTimeout;
  globalThis.setTimeout = (fn, ms, ...args) => plainTimeout(fn, ms === 4000 ? 5 : ms, ...args);
  const newPath = (body) => "/gui/api/executors/launch/gui-executor-" + body.launch_ref;
  const newReads = () => calls.filter((call) => call.method === "GET" && sent().length > 0 && call.path === newPath(sent()[0].body)).length;
  const taskOf = (body, state = "running", extra = {}) => reply({ task: { task_id: "gui-executor-" + body.launch_ref, state, status: state,
    attempt: 1, sessions: [], attempts: [], routings: [], ...extra }, request: { objective: body.task, executor_id: body.executor_id, model: body.model } });
  const cutNow = () => { throw new TypeError("Failed to fetch"); };
  const cutLine = (root) => byClass(root, "ns-cut-status");
"""


def apart(steps: str, result: str, extra: str = "") -> dict:
    return switch_scene(APART + extra + steps + show(result))


# --- the pure rules ------------------------------------------------------------------------------------------------------

def test_with_two_limits_each_text_has_its_own_count_and_without_them_the_sum_stays():
    script = r"""
      const m = await import(__MODEL__);
      const context = (full, max) => ({ can_switch: { ok: true }, summary: { text: "S", tokens_estimated: 10 },
        full: { text: full, tokens_estimated: 9000 }, ...(max === undefined ? {} : { previous_chat_max: max }) });
      const full = (text, max, message = "") => { const row = m.buildContextChoices({ context: context(text, max), message }).choices[1]; return [row.disabled, row.reason]; };
      console.log(JSON.stringify({
        max: [undefined, null, 0, -1, "24000", 24000].map((value) => m.separateMax({ previous_chat_max: value })), none: m.separateMax(null),
        fits: full("a".repeat(24000), 24000, "m".repeat(4000)), emojis: full("\u{1F600}".repeat(24000), 24000), over: full("a".repeat(24001), 24000),
        cut: full(null, 24000), old: full("a".repeat(4000), undefined), oldFits: full("a".repeat(3000), undefined, "m"), smaller: full("abcdef", 5),
        two: m.composeSeparateSwitch({ message: "  Hi \u{1F600} ", contextText: " a\u{1F600}\n", maxContext: 4 }),
        long: m.composeSeparateSwitch({ message: "m".repeat(4001), contextText: "abcde", maxContext: 4 }),
        blank: m.composeSeparateSwitch({ message: "m", contextText: " \n", maxContext: 4 }).contextEmpty }));
    """.replace("__MODEL__", json.dumps((JS / "chat-switch-model.js").as_uri()))
    done = subprocess.run([NODE, "--input-type=module", "-"], input=script, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    assert out["max"] == [0, 0, 0, 0, 0, 24000] and out["none"] == 0
    assert out["fits"] == out["emojis"] == out["oldFits"] == [False, ""]
    assert out["over"] == out["cut"] == out["old"] == out["smaller"] == [True, "full_too_long"]
    assert out["two"] == {"separate": True, "text": "Hi \U0001f600", "messageChars": 5, "contextText": " a\U0001f600\n", "contextChars": 4,
                          "messageTooLong": False, "contextTooLong": False, "contextEmpty": False, "exceeds": False}
    assert out["long"]["messageTooLong"] is out["long"]["contextTooLong"] is out["long"]["exceeds"] is True
    assert out["blank"] is True


# --- 1, 2: the limits ----------------------------------------------------------------------------------------------------

def test_a_conversation_of_18000_characters_is_sent_whole_next_to_a_message_of_4000():
    out = apart(r"""
      const whole = "Person: " + "x".repeat(17992);
      onContext(() => reply(apart({ full: { text: whole, tokens_estimated: 5600 } })));
      const root = await open({ lang: "en", mode: "simple" });
      await written(root, { message: "m".repeat(4000), mode: "full" });
      const shown = { exact: exact(root).map((text) => text.length), card: { ...card3(root), message: 0, preview: 0 } };
      const from = location.hash;
      click(sendCard(root));
      await arrived(from);
      const body = launches()[0].body;
    """, "{ shown, task: body.task === 'm'.repeat(4000), same: body.previous_chat.text === whole, length: whole.length, links: linkPosts().length }")
    assert out["shown"]["exact"] == [4000, 18000]
    assert out["shown"]["card"]["send"] is False and out["shown"]["card"]["problems"] == [] and out["shown"]["card"]["mode"] == "full"
    assert out["task"] is out["same"] is True and out["length"] == 18000 and out["links"] == 0


@pytest.mark.parametrize("text", ["null", '"x".repeat(24001)'], ids=["not-given", "one-too-many"])
def test_a_conversation_over_the_limit_is_an_option_that_is_off_and_says_why(text):
    out = apart(r"""
      onContext(() => reply(apart({ full: { text: __TEXT__, tokens_estimated: 9000 } })));
      const root = await open({ lang: "en", mode: "simple" });
      await written(root);
    """.replace("__TEXT__", text), "{ off: contextRadio(root, 'full').disabled, why: plainOf(byClass(sw(root), 'ns-switch-reason')), mode: chosenContext(root), send: sendCard(root).disabled }")
    assert out == {"off": True, "why": "It is too long to send in full. Use the summary.", "mode": "summary", "send": False}


def test_a_text_over_its_limit_is_said_with_its_own_count_and_never_sent():
    out = apart(r"""
      const root = await open({ lang: "en", mode: "simple" });
      await written(root, { message: "m".repeat(4001) });
      const long = { problems: problems(root), send: sendCard(root).disabled };
      await put(root, "ns-switch-preview", "s".repeat(24001));
      const both = { problems: problems(root), send: sendCard(root).disabled, kept: preview(root).length };
      await put(root, "ns-switch-message", "m".repeat(4000));
      const summary = { problems: problems(root), send: sendCard(root).disabled };
      await put(root, "ns-switch-preview", " \n");
      const empty = { problems: problems(root), send: sendCard(root).disabled };
      await put(root, "ns-switch-preview", "\u{1F600}".repeat(24000));
      const fits = { problems: problems(root), send: sendCard(root).disabled };
      await pickContext(root, "none");
      await put(root, "ns-switch-message", "m".repeat(4001));
      const none = { problems: problems(root), send: sendCard(root).disabled };
    """, "{ long, both, summary, empty, fits, none, posts: writes().length }")
    message = "Your message is too long (4001 of 4000)."
    context = "The part of this chat it would receive is too long (24001 of 24000). Shorten the summary."
    assert out["long"] == out["none"] == {"problems": [message], "send": True}
    assert out["both"] == {"problems": [message, context], "send": True, "kept": 24001}
    assert out["summary"] == {"problems": [context], "send": True}
    assert out["empty"] == {"problems": ["The summary is empty. Write it, or choose “Nothing”."], "send": True}
    assert out["fits"] == {"problems": [], "send": False} and out["posts"] == 0


# --- 3, 5, 7: what is sent -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("server", ["apart", "older"])
@pytest.mark.parametrize("mode", ["summary", "full", "none"])
def test_the_context_goes_with_the_launch_and_only_nothing_or_an_older_server_save_the_link(mode, server):
    out = apart(r"""
      if (__SERVER__ === "older") onContext(() => reply(contextOf()));
      const root = await open({ lang: "en", mode: "simple" });
      await written(root, { message: "  Finish the footer \u{1F600}\n", mode: __MODE__, summary: __MODE__ === "summary" ? " My own summary\n" : null });
      const shown = exact(root);
      const from = location.hash;
      click(sendCard(root));
      await arrived(from);
    """.replace("__SERVER__", json.dumps(server)).replace("__MODE__", json.dumps(mode)),
                "{ shown, posts: writes().map((call) => call.path), body: launches()[0].body, link: linkPosts()[0]?.body ?? null, chat: TASK_ID }")
    message = "Finish the footer \U0001f600"
    context = {"summary": " My own summary\n", "full": "Person: Fix the page title\nCodex: Done", "none": None}[mode]
    base = {"executor_id": "copilot_cli", "model": "gpt-6-luna", "effort": None, "confirmed": True, "launch_ref": out["body"]["launch_ref"]}
    if server == "apart" and mode != "none":
        assert out["shown"] == [message, context] and out["link"] is None
        assert out["posts"] == ["/gui/api/executors/launch"]
        assert out["body"] == {**base, "task": message, "previous_chat": {"task_id": out["chat"], "mode": mode, "text": context, "expected_revision": 7}}
        return
    whole = message if mode == "none" else message + CONTEXT_SEPARATOR + context
    assert out["shown"] == [whole] and "previous_chat" not in out["body"]
    assert [path.rsplit("/", 1)[1] for path in out["posts"]] == ["continue-link", "launch"]
    assert out["body"]["task"] == out["link"]["task"] == whole.strip() and out["link"]["mode"] == mode
    assert out["link"]["launch_ref"] == out["body"]["launch_ref"]


@pytest.mark.parametrize("code, status", [("chat_changed", 409), ("data_not_allowed", 409), ("chat_busy", 409), ("context_not_saved", 500)])
def test_what_the_old_chat_refuses_comes_from_the_launch_and_nothing_written_is_lost(code, status):
    out = apart(r"""
      const root = await open({ lang: "en", mode: "simple" });
      await written(root, { summary: "My own summary" });
      const from = location.hash;
      api.routes["POST /gui/api/executors/launch"] = refuseWith(__CODE__, __STATUS__);
      if (__CODE__ === "data_not_allowed") onContext(() => reply(apart({ can_switch: { ok: false, reason: "data_not_allowed" }, summary: null, full: null })));
      click(sendCard(root));
      await waitUntil(() => cardRead(root) && problems(root).length > 0, 5000, "the refusal");
      await pause(60);
      const refused = { ...card3(root), reads: contextReads().length, moved: location.hash !== from };
      onContext(() => reply(apart({ revision: 9 })));
      if (refused.again) { click(again(root)); await pause(60); await waitUntil(() => contextReads().length === refused.reads + 1 && cardRead(root), 5000, "the card read again"); }
      api.routes["POST /gui/api/executors/launch"] = newTask("running");
      click(sendCard(root));
      await arrived(from);
    """.replace("__CODE__", json.dumps(code)).replace("__STATUS__", str(status)),
                "{ refused, refs: launches().map((call) => call.body.launch_ref), last: launches().at(-1).body }")
    refused = out["refused"]
    assert refused["message"] == "Finish the footer" and refused["moved"] is False and refused["send"] is False
    assert len(set(out["refs"])) == 2                                  # refused is over: the next one is another launch
    if code == "data_not_allowed":
        assert refused["mode"] == "none" and refused["problems"] == ["The data in this chat cannot be sent to that model."]
        assert "previous_chat" not in out["last"]
        return
    assert refused["mode"] == "summary" and refused["preview"] == "My own summary"
    assert refused["problems"] == ["The chat changed in the meantime." if code == "chat_changed" else LINK_FAILED]
    assert refused["reads"] == (2 if code == "chat_busy" else 1)
    assert out["last"]["previous_chat"]["text"] == "My own summary"
    assert out["last"]["previous_chat"]["expected_revision"] == (9 if code == "chat_changed" else 7)


# --- 4, 6 and the links: the chat that was switched to ---------------------------------------------------------------------

def test_what_was_sent_is_read_when_it_is_opened_and_once():
    out = history(r"""
      let broken = true;
      api.routes["GET " + STATUS_PATH + "/sent-context"] = () => (broken ? refuse(500, "broken") : reply({ mode: "summary", text: CONTEXT }));
      const reads = () => calls.filter((call) => call.path.endsWith("/sent-context")).length;
      objective = MESSAGE + SEPARATOR + "mine";              // the person's own words, whole: nothing is cut from them
      known = [linkOf({ separate: true, started: true, message_chars: objective.length })];
      const root = await open({ lang: "en", mode: "advanced" });
      await waitUntil(() => Boolean(mark(root)), 5000, "the mark");
      const press = async (name) => { click(allElements(mark(root)).find((node) => node.textContent === name)); await pause(80); };
      const facts = () => byClass(root, "ns-switch-mark-facts").textContent;
      const closed = { reads: reads(), sent: sentBox(root), said: said(root), facts: facts() };
      await press("See what was sent");
      const failed = { reads: reads(), sent: sentBox(root), state: byClass(root, "ns-switch-sent-state").textContent, facts: facts() };
      broken = false;
      await press("Hide it");
      await press("See what was sent");
      const opened = { reads: reads(), sent: sentBox(root), state: Boolean(byClass(root, "ns-switch-sent-state")), facts: facts() };
      await press("Hide it");
      await press("See what was sent");
    """, "{ closed, failed, opened, last: reads() }")
    no_figure = "Model: gpt-test · SHA-256: 1a2b3c4d"
    assert out["closed"] == {"reads": 0, "sent": None, "said": [MESSAGE + CONTEXT_SEPARATOR + "mine"], "facts": no_figure}
    assert out["failed"] == {"reads": 1, "sent": None, "state": "The previous chat could not be read.", "facts": no_figure}
    assert out["opened"] == {"reads": 2, "sent": CONTEXT, "state": False, "facts": "Model: gpt-test · About 20 tokens · SHA-256: 1a2b3c4d"}
    assert out["last"] == 2


def test_a_chat_of_the_first_step_is_cut_from_its_own_text_and_asks_the_server_for_nothing():
    out = history(r"""
      known = [linkOf({ separate: false, started: true })];
      const root = await open({ lang: "en" });
      await waitUntil(() => Boolean(mark(root)), 5000, "the mark");
      click(allElements(mark(root)).find((node) => node.textContent === "See what was sent"));
      await pause(80);
    """, "{ sent: sentBox(root), said: said(root), reads: calls.filter((call) => call.path.endsWith('/sent-context')).length }")
    assert out == {"sent": CONTEXT, "said": [MESSAGE], "reads": 0}


def test_the_old_chat_names_the_new_app_as_soon_as_it_starts():
    out = history(r"""
      const { EXECUTOR_LAUNCH_EVENT, publishLocal } = await import(__BUS__);
      known = [linkOf({ old_task_id: TASK_ID, new_task_id: NEXT, new_executor_id: null, separate: true, started: false })];
      const root = await open({ lang: "en" });
      await waitUntil(() => Boolean(continued(root)), 5000, "the note");
      const waiting = { text: continued(root).text, reads: linkReads() };
      known = [linkOf({ old_task_id: TASK_ID, new_task_id: NEXT, new_executor_id: "copilot_cli", separate: true, started: true })];
      publishLocal({ type: EXECUTOR_LAUNCH_EVENT, task_id: NEXT });
      await waitUntil(() => continued(root).text !== waiting.text, 5000, "the name of the app");
      const named = { text: continued(root).text, reads: linkReads() };
      publishLocal({ type: EXECUTOR_LAUNCH_EVENT, task_id: NEXT });
      await pause(80);
    """.replace("__BUS__", json.dumps((JS / "bus.js").as_uri())), "{ waiting, named, after: linkReads() }")
    assert out["waiting"] == {"text": "This chat continued with Another app.", "reads": 1}
    assert out["named"] == {"text": "This chat continued with Copilot.", "reads": 2} and out["after"] == 2


@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_while_it_waits_to_start_the_new_chat_names_the_chosen_app_and_its_bubble_is_clean(mode):
    out = apart(r"""
      const root = await open({ lang: "en", mode: __MODE__ });
      let id = "";
      api.routes["POST /gui/api/executors/launch"] = (body) => { id = "gui-executor-" + body.launch_ref;
        const status = { task: { task_id: id, state: "paused", status: "paused", attempt: 0, sessions: [], attempts: [], routings: [] },
          request: { title: "x", objective: body.task, executor_id: null, model: null, effort: null, folder_id: null },
          turns: [{ by: "person", text: body.task, at: iso(T0) }], latest_result: null, chain: null, review: null };
        api.routes["GET /gui/api/executors/launch/" + id] = () => reply(status);
        api.routes["GET /gui/api/executors/launch-links?limit=200"] = () => reply({ links: [{ old_task_id: TASK_ID, old_state: "submitted", old_wait: null,
          old_executor_id: "codex_cli", old_turns_count: 2, new_task_id: id, new_executor_id: null, new_executor_label: null, mode: "summary",
          message_chars: body.task.length, separate: true, started: false }] });
        return reply({ task_id: id, launch: { outcome: "secret_review_required" }, status }); };
      const from = location.hash;
      await written(root);
      click(sendCard(root));
      await arrived(from);
      const chat = await reopen("#new/exec/" + id, { lang: "en", mode: __MODE__ });
      await waitUntil(() => Boolean(byClass(chat, "ns-switch-mark-title")), 5000, "the mark");
      const said = allElements(byClass(chat, "ns-thread")).filter((node) => hasClass(node, "ns-user"))
        .map((node) => node.childNodes.filter((child) => !hasClass(child, "sr-only")).map((child) => child.textContent).join(""));
      const old = await reopen("#new/exec/" + TASK_ID, { lang: "en", mode: __MODE__ });
      await waitUntil(() => Boolean(byClass(old, "ns-continued")), 5000, "the note of the old chat");
    """.replace("__MODE__", json.dumps(mode)), """{ said, title: byClass(chat, 'ns-switch-mark-title')?.textContent, facts: byClass(chat, 'ns-switch-mark-facts')?.textContent ?? null,
      note: plainOf(byClass(old, 'ns-continued')) }""")
    assert out["said"] == ["Finish the footer"]
    assert out["title"] == "Now Copilot continues · received a summary"
    assert "This chat continued with Copilot." in out["note"]
    assert out["facts"] is None if mode == "simple" else out["facts"].startswith("Model: gpt-6-luna")


# --- 11: the connection is cut ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["summary", "none"])
def test_a_task_found_by_the_second_read_opens_its_chat_and_closes_the_old_wait(mode):
    out = apart(r"""
      onContext(() => reply(apart({ state: "paused", hold: { reason: "quota" } })));
      const readers = [];                  // who asks for the new task: the card that was cut, and then the chat it opens
      approving((body) => { api.routes["GET " + newPath(body)] = () => (readers.push(location.hash === from ? "card" : "chat") === 1
        ? refuse(404, "not_found") : taskOf(body)); return cutNow(); });
      const root = await open({ lang: "en", mode: "simple" });
      await written(root, { mode: __MODE__ });
      const from = location.hash;
      click(sendCard(root));
      await arrived(from);
      await waitUntil(() => readers.includes("chat"), 5000, "the first read of the new chat");
      await pause(60);
    """.replace("__MODE__", json.dumps(mode)), "{ readers, posts: sent().length, waits: waits().length, links: linkPosts().length, right: location.hash.endsWith(sent()[0].body.launch_ref) }", CUTS)
    assert out == {"readers": ["card", "card", "chat"], "posts": 1, "waits": 1, "links": 1 if mode == "none" else 0, "right": True}


@pytest.mark.parametrize("mode", ["summary", "none"])
def test_two_404s_give_everything_back_and_the_next_try_keeps_the_name(mode):
    out = apart(r"""
      let found = null;
      approving((body) => { if (found) { found = taskOf(found); return refuse(409, "launch_ref_used"); }
        api.routes["GET " + newPath(body)] = () => found && found.launch_ref ? taskOf(found) : refuse(404, "not_found"); return cutNow(); });
      const root = await open({ lang: "en", mode: "simple" });
      await written(root, { mode: __MODE__, summary: __MODE__ === "summary" ? "My own summary" : null });
      const from = location.hash;
      click(sendCard(root));
      await waitUntil(() => problems(root).length > 0 && !sendCard(root).disabled, 5000, "the card given back");
      const back = { ...card3(root), doubt: Boolean(cutLine(root)), reads: newReads(), stayed: location.hash === from };
      const first = sent()[0].body;
      api.routes["GET " + newPath(first)] = () => taskOf(first);            // it arrived after all
      approving(() => refuse(409, "launch_ref_used"));
      click(sendCard(root));
      await arrived(from);
    """.replace("__MODE__", json.dumps(mode)), "{ back, refs: launches().map((call) => call.body.launch_ref), hash: location.hash, links: linkPosts().map((call) => call.body.launch_ref) }", CUTS)
    back = out["back"]
    assert back["message"] == "Finish the footer" and back["mode"] == mode and back["send"] is False and len(back["problems"]) == 1
    assert back["preview"] == ("My own summary" if mode == "summary" else None)
    assert back["doubt"] is False and back["reads"] == 2 and back["stayed"] is True
    assert len(set(out["refs"])) == 1 and out["hash"].endswith(out["refs"][0])
    assert out["links"] == ([] if mode == "summary" else out["refs"][:1] * 2)


@pytest.mark.parametrize("mode", ["summary", "none"])
def test_a_changed_message_whose_first_one_arrived_waits_in_the_box_of_that_chat(mode):
    out = apart(r"""
      approving((body) => { api.routes["GET " + newPath(body)] = () => refuse(404, "not_found"); return cutNow(); });
      const root = await open({ lang: "en", mode: "simple" });
      await written(root, { mode: __MODE__ });
      const from = location.hash;
      click(sendCard(root));
      await waitUntil(() => problems(root).length > 0 && !sendCard(root).disabled, 5000, "the card given back");
      const first = sent()[0].body;
      api.routes["GET " + newPath(first)] = () => taskOf(first);
      approving(() => refuse(409, "launch_ref_used"));
      await put(root, "ns-switch-message", "Change the logo instead");
      click(sendCard(root));
      await arrived(from);
      const starts = sent().length;
      await waitUntil(() => Boolean(byClass(root, "ns-cut-first")), 5000, "the line that says it");
    """.replace("__MODE__", json.dumps(mode)), """{ starts, refs: [...new Set(launches().map((call) => call.body.launch_ref))].length, right: location.hash.endsWith(first.launch_ref),
      box: box(root).value, line: byClass(root, 'ns-cut-first').textContent }""", CUTS)
    assert out["refs"] == 1 and out["right"] is True and out["starts"] == (2 if mode == "summary" else 1)
    assert out["box"] == "Change the logo instead" and out["line"].startswith("Your first message had already been sent")


def test_with_nothing_a_changed_message_takes_a_new_name_only_after_looking_for_the_first_again():
    out = apart(r"""
      approving((body) => { api.routes["GET " + newPath(body)] = () => refuse(404, "not_found"); return cutNow(); });
      const root = await open({ lang: "en", mode: "simple" });
      await written(root, { mode: "none" });
      const from = location.hash;
      click(sendCard(root));
      await waitUntil(() => problems(root).length > 0 && !sendCard(root).disabled, 5000, "the card given back");
      approving(newTask("running"));
      await put(root, "ns-switch-message", "Change the logo instead");
      click(sendCard(root));
      await arrived(from);
    """, "{ reads: newReads(), refs: sent().map((call) => call.body.launch_ref), links: linkPosts().map((call) => [call.body.launch_ref, call.body.task]), hash: location.hash }", CUTS)
    assert out["reads"] == 4 and len(set(out["refs"])) == 2
    assert out["links"] == [[out["refs"][0], "Finish the footer"], [out["refs"][1], "Change the logo instead"]]
    assert out["hash"].endswith(out["refs"][1])


def test_a_retry_refused_for_another_reason_opens_the_first_message_if_it_arrived():
    out = apart(r"""
      approving((body) => { api.routes["GET " + newPath(body)] = () => refuse(404, "not_found"); return cutNow(); });
      const root = await open({ lang: "en", mode: "simple" });
      await written(root);
      const from = location.hash;
      click(sendCard(root));
      await waitUntil(() => problems(root).length > 0 && !sendCard(root).disabled, 5000, "the card given back");
      const first = sent()[0].body;
      api.routes["POST /gui/api/executors/launch"] = refuseWith("chat_changed");      // the server looks at the old chat before the name
      click(sendCard(root));
      await waitUntil(() => Boolean(again(root)) && !sendCard(root).disabled, 5000, "the first refusal");
      const refused = { problems: problems(root), stayed: location.hash === from };
      api.routes["GET " + newPath(first)] = () => taskOf(first);
      click(sendCard(root));
      await arrived(from);
    """, "{ refused, refs: launches().map((call) => call.body.launch_ref), hash: location.hash }", CUTS)
    assert out["refused"] == {"problems": ["The chat changed in the meantime."], "stayed": True}
    assert len(set(out["refs"])) == 1 and out["hash"].endswith(out["refs"][0])


def test_a_task_made_and_cancelled_before_it_started_is_no_chat_and_its_name_is_over():
    out = apart(r"""
      approving((body) => { api.routes["GET " + newPath(body)] = () => taskOf(body, "cancelled", { attempt: 0 }); return cutNow(); });
      const root = await open({ lang: "en", mode: "simple" });
      await written(root);
      const from = location.hash;
      click(sendCard(root));
      await waitUntil(() => problems(root).length > 0 && !sendCard(root).disabled, 5000, "the card given back");
      const back = { message: message(root), stayed: location.hash === from };
      approving(newTask("running"));
      click(sendCard(root));
      await arrived(from);
    """, "{ back, refs: [...new Set(launches().map((call) => call.body.launch_ref))].length }", CUTS)
    assert out == {"back": {"message": "Finish the footer", "stayed": True}, "refs": 2}


@pytest.mark.parametrize("ending", ["made", "none"])
def test_an_unreadable_task_locks_the_card_until_check_again_reads_it_and_posts_nothing(ending):
    out = apart(r"""
      onContext(() => reply(apart({ state: "paused", hold: { reason: "quota" } })));
      let respond = cutNow;
      approving((body) => { api.routes["GET " + newPath(body)] = () => respond(body); return cutNow(); });
      const root = await open({ lang: "en", mode: "simple" });
      await written(root);
      const from = location.hash;
      click(sendCard(root));
      await waitUntil(() => Boolean(cutLine(root)) && !buttonNamed(root, "Check again").disabled, 5000, "the uncertain line");
      click(sendCard(root));
      await escape(root);
      click(buttonNamed(root, "Stay with Codex"));
      await advance(8000);
      const doubt = { card: Boolean(sw(root)), message: message(root), send: sendCard(root).disabled, role: cutLine(root).getAttribute("role"),
        posts: sent().length, moved: location.hash !== from, waits: waits().length };
      const first = sent()[0].body;
      respond = () => (__ENDING__ === "made" ? taskOf(first) : refuse(404, "not_found"));
      click(buttonNamed(root, "Check again"));
      await waitUntil(() => (__ENDING__ === "made" ? location.hash !== from : problems(root).length > 0 && !sendCard(root).disabled), 5000, "the answer");
      await pause(60);
    """.replace("__ENDING__", json.dumps(ending)), """{ doubt, posts: sent().length, waits: waits().length, moved: location.hash !== from,
      line: ending === "none" && Boolean(cutLine(root)), message: message(root) }""".replace("ending", json.dumps(ending)), CUTS)
    assert out["doubt"] == {"card": True, "message": "Finish the footer", "send": True, "role": "status", "posts": 1, "moved": False, "waits": 0}
    assert out["posts"] == 1 and out["moved"] is (ending == "made") and out["waits"] == (1 if ending == "made" else 0)
    assert out["line"] is False and out["message"] == ("Finish the footer" if ending == "none" else None)


def test_who_leaves_during_the_doubt_keeps_the_screen_and_the_new_chat_says_that_the_old_one_still_waits():
    out = apart(r"""
      const { consumeStopWaitingFailure } = await import(__SWITCH__);
      onContext(() => reply(apart({ state: "paused", hold: { reason: "quota" } })));
      let fail = null;
      approving((body) => { api.routes["GET " + newPath(body)] = () => new Promise((_, reject) => { fail = () => reject(new TypeError("Failed to fetch")); }); return cutNow(); });
      const root = await open({ lang: "en", mode: "simple" });
      await written(root);
      click(sendCard(root));
      await waitUntil(() => Boolean(fail), 5000, "the read after the cut");
      render(null, root);
      location._hash = "#runs";
      fail();
      await pause(80);
      const id = "gui-executor-" + sent()[0].body.launch_ref;
    """.replace("__SWITCH__", json.dumps((JS / "chat-switch.js").as_uri())), "{ hash: location.hash, posts: sent().length, waits: waits().length, told: consumeStopWaitingFailure(id) }", CUTS)
    assert out == {"hash": "#runs", "posts": 1, "waits": 0, "told": True}


# --- the real server -------------------------------------------------------------------------------------------------------

def sent_context(world, task_id: str) -> dict:  # noqa: F811
    return world.client.get(f"/gui/api/executors/launch/{task_id}/sent-context", headers=world.auth).json()


def links(world) -> list[tuple]:  # noqa: F811
    rows = world.client.get("/gui/api/executors/launch-links", headers=world.auth).json()["links"]
    return [(row["old_task_id"], row["new_task_id"], row["mode"], row["separate"], row["started"]) for row in rows]


@pytest.mark.parametrize("mode", ["summary", "full"])
def test_on_the_real_server_what_is_seen_is_sent_and_shown_again(agy, live, tmp_path, mode):  # noqa: F811
    message, summary = "\n  \U0001f600 Finish the footer \n\n---\nand the header ", " My own summary \U0001f600 \n\n" + "x" * 20000
    server = live()
    quota_wait(agy)
    out = live_chat(server, "{" + SWITCH + LOOK + r"""
      const root = await open({ lang: "en", mode: "simple" });
      await openCard(root, "antigravity_cli", "gemini-4-hydrogen", "high");
      await put(root, "ns-switch-message", __MESSAGE__);
      await pickContext(root, __MODE__);
      if (__MODE__ === "summary") await put(root, "ns-switch-preview", __SUMMARY__);
      const shown = allElements(sw(root)).filter((node) => hasClass(node, "ns-switch-exact")).map((node) => node.textContent);
      click(sendCard(root));
      await waitPage(() => location.hash.includes("gui-executor-") && !location.hash.endsWith(TASK_ID), "the new chat");
      const posts = calls.filter((call) => call.method === "POST" && !call.path.includes("/approvals/"));
      const seen = await look(root);
    """.replace("__MESSAGE__", json.dumps(message)).replace("__MODE__", json.dumps(mode)).replace("__SUMMARY__", json.dumps(summary))
                    + show("{ shown, posts, hash: location.hash, seen }") + "}", tmp_path)
    assert out["errors"] == []
    asked, launch, stop = out["posts"]                                 # no link of the page: the launch carries the context
    assert [asked["status"], launch["status"], stop["status"]] == [409, 200, 200] and stop["path"].endswith("/stop-waiting")
    new_id = out["hash"].rsplit("/", 1)[1]
    assert launch["body"]["model"] == "gemini-4-hydrogen-high" and launch["body"]["effort"] is None    # the level of the card
    text, context = out["shown"]
    assert text == message.strip() and context == launch["body"]["previous_chat"]["text"] and (mode == "full" or context == summary)
    assert agy.services.tasks.get_task(new_id)["objective"] == text
    assert sent_context(agy, new_id) == {"mode": mode, "text": context}
    assert out["seen"]["sent"] == context and out["seen"]["said"] == [text]
    assert links(agy) == [(AUTHOR, new_id, mode, True, True)]


def test_a_key_in_the_context_waits_for_the_approval_in_a_clean_chat(agy, live, tmp_path):  # noqa: F811
    secret = "sk-" + "A1b2C3d4" * 4                                    # invented, and put together here
    server = live()
    before = len(agy.fake_agy.runs())
    out = live_chat(server, "{" + SWITCH + r"""
      const root = await open({ lang: "en", mode: "simple" });
      await openCard(root, "antigravity_cli", "gemini-4-hydrogen", "high");
      await put(root, "ns-switch-message", "Finish the footer");
      await pickContext(root, "summary");
      await put(root, "ns-switch-preview", "The key is " + __SECRET__);
      click(sendCard(root));
      await waitPage(() => location.hash.includes("gui-executor-") && !location.hash.endsWith(TASK_ID), "the new chat");
      const chat = await reopen(location.hash, { lang: "en", mode: "simple" });
      await waitPage(() => Boolean(byClass(chat, "ns-switch-mark-title")), "the mark");
      const said = allElements(byClass(chat, "ns-thread")).filter((node) => hasClass(node, "ns-user"))
        .map((node) => node.childNodes.filter((child) => !hasClass(child, "sr-only")).map((child) => child.textContent).join(""));
    """.replace("__SECRET__", json.dumps(secret)) + show("{ said, title: byClass(chat, 'ns-switch-mark-title').textContent, hash: location.hash }") + "}", tmp_path)
    new_id = out["hash"].rsplit("/", 1)[1]
    assert agy.services.tasks.get_task(new_id)["state"] == "paused" and len(agy.fake_agy.runs()) == before
    assert out["said"] == ["Finish the footer"] and out["title"] == "Now Antigravity continues · received a summary"
    assert [row[:4] for row in links(agy)] == [(AUTHOR, new_id, "summary", True)] and out["errors"] == []


# The connection really drops: the browser lets go of the POST once the server has the task. In `late` the page's two reads were
# too early, so the person sends the card again and the server refuses the used name.
@pytest.mark.parametrize("mode, late", [("summary", False), ("full", False), ("summary", True), ("none", True)])
def test_on_the_real_server_a_dropped_connection_never_makes_the_app_work_twice(agy, live, monkeypatch, tmp_path, mode, late):  # noqa: F811
    server = live()
    before = len(agy.fake_agy.runs())
    started = hold_run(agy, monkeypatch, tmp_path / "hold", "new")
    steps = REAL_CUT.replace("__CUT_WHEN__", "(body) => !cutId").replace("__RECEIVED__", "(status) => Boolean(status.task)") + r"""
      const cutting = globalThis.fetch;
      let early = __LATE__ ? 2 : 0;
      globalThis.fetch = async (path, options = {}) => (cutId && early > 0 && (options.method || "GET") === "GET" && path.endsWith(cutId)
        ? (early -= 1, { ok: false, status: 404, json: async () => ({ detail: { code: "not_found", message: "", details: {} } }) })
        : cutting(path, options));
      const slowTimeout = globalThis.setTimeout;
      globalThis.setTimeout = (fn, ms, ...args) => slowTimeout(fn, ms === 4000 ? 5 : ms, ...args);
      const root = await open({ lang: "en", mode: "simple" });
      await openCard(root, "antigravity_cli", "gemini-4-hydrogen", "high");
      await put(root, "ns-switch-message", "Finish the footer");
      await pickContext(root, __MODE__);
      const from = location.hash;
      click(sendCard(root));
      if (__LATE__) {
        await waitPage(() => problems(root).length > 0 && !sendCard(root).disabled, "the card given back");
        click(sendCard(root));
      }
      await waitPage(() => location.hash !== from, "the chat of the first send");
      const refs = [...new Set(launchPosts().map((call) => call.body.launch_ref))];
      release();
      for (const end = performance.now() + 60000; performance.now() < end && (await serverStatus(cutId)).task.state !== "submitted";) await pause(20);
      const state = (await serverStatus(cutId)).task.state;
    """.replace("__LATE__", json.dumps(late)).replace("__MODE__", json.dumps(mode))
    try:
        out = live_chat(server, "{" + SWITCH + steps + show("{ hash: location.hash, id: cutId, refs: refs.length, state }") + "}", tmp_path)
    finally:
        (tmp_path / "hold").unlink(missing_ok=True)
    assert out["hash"].endswith(out["id"]) and out["refs"] == 1 and out["state"] == "submitted" and out["errors"] == []
    assert started == [out["id"]] and len(agy.fake_agy.runs()) == before + 1
    assert links(agy) == [(AUTHOR, out["id"], mode, mode != "none", True)]


def test_the_limit_of_the_page_is_the_one_of_the_server():
    assert PREVIOUS_CHAT_MAX == 24000
    source = (JS / "chat-switch-model.js").read_text(encoding="utf-8")
    assert "24000" not in source and "previous_chat_max" in source       # never written twice: the page takes the number it is given
