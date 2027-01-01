# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T80: the questions of an app show in the chat, and its answers go back to the same app as one message.

The browser part runs on the fake page of ``test_ux_t16b``; what the server really answers to a session that cannot go on comes
from its own route with fake apps (``test_gui_executor_launch``); the last tests walk the real page in Edge (``MAF_EDGE=1``)."""
from __future__ import annotations

import base64
import json
import os
import re
from pathlib import Path

import pytest

from edge_gate import needs_edge
from multiagent.executors.copilot import CopilotAdapter
from multiagent.gui import STATIC_DIR
from test_executor_antigravity import service_run
from test_executor_services import claude_out, codex_out, copilot_out
from test_gui_executor_launch import allow_write, launch_body, post_launch, register_folder
from test_orq_t71b import AUTHOR_MODEL, world  # noqa: F401  (the fixture is used by name)
from test_orq_t73a_backend import MODEL, agy, result, usage  # noqa: F401
from tests.test_chat_switch_flow import AGY, edge, person, prompts, with_copilot  # noqa: F401
from tests.test_gui5_t68 import AUTHOR, live  # noqa: F401
from tests.test_gui9_launch import run_node
from tests.test_ux_t16b import needs_node, scene

JS = STATIC_DIR / "js"
APPS = ["codex_cli", "claude_cli", "copilot_cli", "antigravity_cli"]

# One finished chat whose app asked. ``taskView`` is what the server has for the task; a test changes it as another window would.
ASKED = r"""
  const TASK = "/gui/api/tasks/" + TID;
  const TONE = { id: "tone", header: "Tone", question: "Which tone?",
    options: [{ label: "Plain", description: "Short" }, { label: "Warm", description: "Friendly" }] };
  const taskOf = (state, attempt, extra = {}) => ({ state, attempt, revision: 2 + attempt, label: { key: "review" }, result: { attempt, ...extra } });
  let taskView = taskOf("submitted", 1, { questions: [TONE] });
  const serve = () => { api.routes["GET " + TASK] = () => reply(taskView); };
  const broken = (status) => { api.routes["GET " + TASK] = () => { if (!status) throw new Error("offline"); return reply({ detail: "no" }, status); }; };
  serve();
  const reads = () => calls.filter((call) => call.path === TASK).length;
  const shown = (node) => { if (!node) return false;
    for (let at = node; at; at = at.parentNode) if (at.hidden || at.getAttribute?.("hidden") !== null && at.getAttribute?.("hidden") !== undefined) return false;
    return true; };
  const cards = (root) => { const node = byClass(root, "question-cards"); return shown(node) ? node : null; };
  const radios = (root) => allElements(byClass(root, "question-cards") || root).filter((node) => node.localName === "input"
    && (node.type === "radio" || node.getAttribute("type") === "radio"));
  const picked = (root) => radios(root).findIndex((node) => node.checked);
  const pick = async (root, index = 0) => { radios(root)[index].emit("change"); await pause(30); };
  const sendCards = (root) => allElements(byClass(root, "question-cards")).find((node) => node.localName === "form").emit("submit");
  const named = (root, key, values) => { const node = buttonNamed(root, t(key, values)); return shown(node) ? node : null; };
  const words = (root) => { const read = (node) => node.nodeType === 3 ? node.data : shown(node) ? node.childNodes.map(read).join("") : "";
    return read(byClass(root, "ns-thread")); };
  // «Accept» and «Ask for a review»: two buttons, or one sentence that takes both answers.
  const decisions = (root) => words(root).includes(t("new_session.accept_prompt")) ? 2 : [named(root, "new_session.accept"), named(root, "new_session.review_ask")].filter(Boolean).length;
  const asks = async (options) => { const root = await launchFirst(options); await waitFor(() => Boolean(cards(root)), "the question"); return root; };
  const reopen = async () => { location._hash = "#new/exec/" + TID; const again = document.createElement("div");
    render(html`<${NewSession} token="fake" mock=${true} />`, again); await waitFor(() => Boolean(byClass(again, "ns-executor-tracking")), "the reopened chat");
    await pause(80); return again; };
  const refused = (status, code, details = {}) => reply({ detail: { code, message: "Server message", details } }, status);
  const SAVED = "Answers to your questions:\n- Tone: Plain";
  const took = () => { api.routes["POST /gui/api/executors/launch"] = () => next(); };
  const next = () => { taskView = taskOf("submitted", 2); api.routes["GET " + STATUS_PATH] = () => reply(statusOf("submitted", SECOND));
    return reply({ task_id: TID, launch: { outcome: "submitted" }, status: statusOf("submitted", SECOND) }); };
  const slow = () => { const open = []; api.routes["GET " + TASK] = () => new Promise((resolve) => { open.push(resolve); });
    return { open, release: () => { serve(); open.splice(0).forEach((resolve) => resolve(reply(taskView))); } }; };
  const pollers = () => [...timers.values()].filter((timer) => timer.ms === 4000).length;
"""


def asked(steps: str) -> dict:
    return scene(ASKED + steps)


# -------- where the questions come from and what the chat shows --------

def test_chat_questions_are_loaded_from_the_task_and_sent_by_the_usual_follow_up():
    source = (JS / "chat-questions.js").read_text(encoding="utf-8")
    chat = (JS / "new-session.js").read_text(encoding="utf-8")
    assert source.count('"/gui/api/tasks/"') == 1 and source.count("setInterval(") == 1
    assert "apiPost" not in source and "innerHTML" not in source and "style=" not in source
    assert 'postFollow(message, "resume"' in chat
    assert 'href="/gui/static/question-cards.css"' in (STATIC_DIR / "index.html").read_text(encoding="utf-8")


@needs_node
def test_a_finished_chat_shows_who_asks_under_the_answer_and_holds_the_decisions():
    out = asked(r"""
      const root = await asks({ mode: "advanced" });
      const inside = byClass(root, "ns-executor-response").childNodes.filter((node) => node.nodeType === 1);
      const place = (name) => inside.findIndex((node) => hasClass(node, name) || allElements(node).some((item) => hasClass(item, name)));
      console.log(JSON.stringify({ words: words(root), write: Boolean(named(root, "chat_questions.write")), decisions: decisions(root),
        box: sendBox(root), order: [0, place("ns-report"), place("question-cards")], console: consoleProblems }));
      render(null, root);
    """)
    assert "Which tone?" in out["words"] and "Codex asks:" in out["words"] and out["write"]
    assert out["decisions"] == 0 and out["box"]["disabled"]
    assert out["order"][2] > max(out["order"][:2]) and out["console"] == [], out


@needs_node
def test_a_result_without_questions_offers_the_same_as_before_and_is_read_once():
    out = asked(r"""
      taskView = taskOf("submitted", 1);
      const root = await launchFirst({ mode: "advanced" });
      await waitFor(() => decisions(root) === 2, "both decisions");
      const before = reads();
      await advance(13000);
      window.dispatchEvent({ type: "focus" });
      await pause(40);
      console.log(JSON.stringify({ more: reads() - before, box: sendBox(root), holder: shown(byClass(root, "chat-questions")),
        words: words(root), pollers: pollers(), console: consoleProblems }));
      render(null, root);
    """)
    assert out["more"] == 0 and out["pollers"] == 0 and not out["box"]["disabled"] and not out["holder"]
    assert "asks:" not in out["words"] and "Not sent" not in out["words"] and out["console"] == [], out


@needs_node
def test_questions_that_could_not_be_shown_are_told_in_one_line_and_the_person_goes_on():
    out = asked(r"""
      taskView = taskOf("submitted", 1, { questions: [] });
      const root = await launchFirst({ mode: "advanced" });
      await waitFor(() => words(root).includes(t("chat_questions.unavailable")), "the line");
      await waitFor(() => decisions(root) === 2, "both decisions");
      console.log(JSON.stringify({ cards: Boolean(cards(root)), box: sendBox(root), console: consoleProblems }));
      render(null, root);
    """)
    assert not out["cards"] and not out["box"]["disabled"] and out["console"] == []


# -------- point 1: the read of the questions fails --------

@needs_node
@pytest.mark.parametrize("status, tries", [(0, 3), (500, 3), (429, 3), (404, 0), (403, 0)])
def test_a_failed_read_says_so_offers_no_decision_and_lets_the_person_write(status, tries):
    out = asked(r"""
      broken(__STATUS__);
      const root = await launchFirst({ mode: "advanced" });
      await waitFor(() => words(root).includes(t("chat_questions.unread", { app: "Codex" })), "the line of the failed read");
      const first = reads();
      const timersThen = pollers();
      await advance(13000);
      const later = reads() - first;
      const line = words(root).split(t("chat_questions.unread", { app: "Codex" })).length - 1;
      const again = Boolean(named(root, "chat_questions.try_again"));
      const undecided = decisions(root);
      const boxNow = sendBox(root);
      await sendFollow(root, "Use a plain tone");
      await waitFor(() => follows().length === 1, "the typed message");
      console.log(JSON.stringify({ later, line, again, undecided, box: boxNow, timers: [timersThen, pollers()], sent: follows()[0].body.task,
        console: consoleProblems }));
      render(null, root);
    """.replace("__STATUS__", str(status)))
    assert out["later"] == tries and out["timers"][0] == (1 if tries else 0), out
    assert out["line"] == 1 and out["again"] and out["undecided"] == 0 and not out["box"]["disabled"]
    assert out["sent"] == "Use a plain tone" and out["console"] == []


@needs_node
@pytest.mark.parametrize("fails", [1, 2])
def test_no_decision_is_offered_when_only_the_read_of_the_questions_failed(fails):
    """The chat and the decision read the same address, each on its own: one may work while the other fails."""
    out = asked(r"""
      let count = 0;
      const down = [];
      api.routes["GET " + TASK] = () => { count += 1; if (down.includes(count)) return reply({ detail: "no" }, 404); return reply(taskView); };
      down.push(__FAILS__);
      const root = await launchFirst({ mode: "advanced" });
      await waitFor(() => count >= 2, "the two reads of the start");
      await pause(80);
      console.log(JSON.stringify({ unread: words(root).includes(t("chat_questions.unread", { app: "Codex" })), cards: Boolean(cards(root)),
        decisions: decisions(root), console: consoleProblems }));
      render(null, root);
    """.replace("__FAILS__", str(fails)))
    assert out["decisions"] == 0 and out["unread"] != out["cards"] and out["console"] == [], out


@needs_node
def test_a_read_that_hangs_or_comes_with_the_focus_is_never_doubled():
    out = asked(r"""
      const late = slow();
      const root = await launchFirst({ mode: "advanced" });
      await pause(40);
      const first = reads();
      await advance(13000);
      for (let times = 0; times < 5; times += 1) window.dispatchEvent({ type: "focus" });
      await pause(40);
      const hanging = reads();
      const undecided = decisions(root);
      const boxNow = sendBox(root).disabled;
      late.release();
      await waitFor(() => Boolean(cards(root)), "the question at last");
      const known = reads();
      window.dispatchEvent({ type: "focus" });
      await pause(40);
      console.log(JSON.stringify({ first, hanging, undecided, box: boxNow, focus: reads() - known, listeners: windowListeners.get("focus")?.size ?? 0,
        after: (render(null, root), await pause(40), [pollers(), windowListeners.get("focus")?.size ?? 0]), console: consoleProblems }));
    """)
    assert out["first"] == out["hanging"] and out["undecided"] == 0 and out["box"] is False, out
    assert out["focus"] == 1 and out["listeners"] == 1 and out["after"] == [0, 0] and out["console"] == [], out


@needs_node
@pytest.mark.parametrize("questions", [True, False])
@pytest.mark.parametrize("status", [500, 404])
def test_trying_again_checks_at_once_and_brings_the_questions_or_the_decisions(status, questions):
    out = asked(r"""
      if (!__QUESTIONS__) taskView = taskOf("submitted", 1);
      broken(__STATUS__);
      const root = await launchFirst({ mode: "advanced" });
      await waitFor(() => Boolean(named(root, "chat_questions.try_again")), "the button");
      const late = slow();
      const before = reads();
      click(named(root, "chat_questions.try_again"));
      click(named(root, "chat_questions.try_again"));
      await waitFor(() => late.open.length > 0, "the new read");
      const checking = words(root).includes(t("chat_questions.checking", { app: "Codex" }));
      const asked = reads() - before;
      late.release();
      await waitFor(() => (__QUESTIONS__ ? Boolean(cards(root)) : decisions(root) === 2), "what the read brought");
      console.log(JSON.stringify({ asked, checking, line: words(root).includes(t("chat_questions.unread", { app: "Codex" })),
        decisions: decisions(root), pollers: pollers(), console: consoleProblems }));
      render(null, root);
    """.replace("__STATUS__", str(status)).replace("__QUESTIONS__", json.dumps(questions)))
    assert out["asked"] == 1 and out["checking"] and not out["line"]
    assert out["decisions"] == (0 if questions else 2) and out["pollers"] == (1 if questions else 0) and out["console"] == [], out


@needs_node
@pytest.mark.parametrize("status", [0, 500, 404])
def test_a_failure_after_the_questions_were_read_does_not_take_them_away(status):
    out = asked(r"""
      const root = await asks();
      await pick(root, 1);
      broken(__STATUS__);
      await advance(9000);
      console.log(JSON.stringify({ picked: picked(root), cards: Boolean(cards(root)), line: words(root).includes(t("chat_questions.unread", { app: "Codex" })),
        console: consoleProblems }));
      render(null, root);
    """.replace("__STATUS__", str(status)))
    assert out == {"picked": 1, "cards": True, "line": False, "console": []}


# -------- one message, by the usual follow-up --------

@needs_node
@pytest.mark.parametrize("app", APPS)
def test_answers_go_in_one_follow_up_and_a_double_submit_starts_one_turn(app):
    out = asked(r"""
      REQUEST.executor_id = __APP__;
      const root = await asks();
      await pick(root);
      const gate = hold();
      sendCards(root); sendCards(root);
      await waitFor(() => Boolean(gate.release), "one follow-up");
      await pause(60);
      const during = { cards: Boolean(cards(root)), posts: follows().length, bubble: words(root).includes("Tone: Plain") };
      gate.release(next());
      await waitFor(() => words(root).includes("Added a test."), "the next answer");
      await pause(60);
      console.log(JSON.stringify({ during, posts: follows().length, body: follows()[0].body, questions: Boolean(byClass(root, "question-cards")),
        box: sendBox(root).disabled, console: consoleProblems }));
      render(null, root);
    """.replace("__APP__", json.dumps(app)))
    assert out["during"] == {"cards": False, "posts": 1, "bubble": True}
    assert out["posts"] == 1 and out["body"]["follow_up_of"].startswith("gui-executor-") and "follow_up_mode" not in out["body"]
    assert out["body"]["executor_id"] == app and "Tone: Plain" in out["body"]["task"]
    assert not out["questions"] and out["box"] is False and out["console"] == []


@needs_node
def test_answering_with_a_message_closes_the_cards_and_opens_the_box():
    out = asked(r"""
      const root = await asks({ mode: "advanced" });
      click(named(root, "chat_questions.write"));
      await waitFor(() => !cards(root), "the cards closed");
      const boxNow = sendBox(root);
      const undecided = decisions(root);
      const text = words(root);
      click(named(root, "chat_questions.back"));
      await waitFor(() => Boolean(cards(root)), "the cards again");
      const back = { box: sendBox(root), list: Boolean(named(root, "chat_questions.back")) };
      click(named(root, "chat_questions.write"));
      await waitFor(() => !cards(root), "the cards closed again");
      took();
      await sendFollow(root, "Plain and short");
      await waitFor(() => decisions(root) === 2, "the decisions about the next answer");
      console.log(JSON.stringify({ box: boxNow, undecided, text, back, after: words(root), body: follows()[0].body, posts: follows().length, console: consoleProblems }));
      render(null, root);
    """)
    assert out["box"]["disabled"] is False and "to continue with" in out["box"]["placeholder"] and out["undecided"] == 0 and out["posts"] == 1
    assert "Which tone?" in out["text"] and "Plain · Warm" in out["text"], "the questions stay readable while the person writes"
    assert out["back"]["box"]["disabled"] and "Answer the questions above" in out["back"]["box"]["placeholder"] and not out["back"]["list"]
    assert "Which tone?" not in out["after"]
    assert out["body"]["task"] == "Plain and short" and out["body"]["executor_id"] == "codex_cli" and out["console"] == []


@needs_node
def test_questions_that_arrive_while_the_person_writes_do_not_take_the_box_away():
    out = asked(r"""
      const late = slow();
      const root = await launchFirst();
      const early = sendBox(root).disabled;
      type(root, "Also check the footer");
      await pause(30);
      late.release();
      await waitFor(() => Boolean(cards(root)), "the question");
      const during = sendBox(root);
      type(root, "");
      await pause(30);
      const empty = sendBox(root).disabled;
      type(root, "Also check the footer");
      await pick(root);
      api.routes["POST /gui/api/executors/launch"] = () => conflict("follow_up_busy");
      sendCards(root);
      await waitFor(() => words(root).includes(t("question_cards.send_failed")), "the refusal");
      console.log(JSON.stringify({ early, during, empty, after: sendBox(root), picked: picked(root), console: consoleProblems }));
      render(null, root);
    """)
    assert out["early"] is False and out["during"]["disabled"] is False and out["during"]["value"] == "Also check the footer"
    assert out["empty"] is False and out["after"]["value"] == "Also check the footer" and out["picked"] == 0 and out["console"] == [], out


@needs_node
@pytest.mark.parametrize("refusal", ['refused(409, "quota_exhausted", {})', 'refused(409, "follow_up_busy")', 'refused(500, "http_500")'])
def test_a_refused_message_keeps_the_card_open_with_what_was_answered(refusal):
    out = asked(r"""
      const root = await asks();
      await pick(root, 1);
      api.routes["POST /gui/api/executors/launch"] = () => __REFUSAL__;
      sendCards(root);
      await waitFor(() => words(root).includes(t("question_cards.send_failed")), "the card says it was not sent");
      const kept = { cards: Boolean(cards(root)), picked: picked(root), box: sendBox(root).value, bubble: words(root).includes("Tone: Warm") };
      took();
      sendCards(root);
      await waitFor(() => !byClass(root, "question-cards"), "the second try");
      console.log(JSON.stringify({ kept, posts: follows().map((call) => call.body.task), console: consoleProblems }));
      render(null, root);
    """.replace("__REFUSAL__", refusal))
    assert out["kept"] == {"cards": True, "picked": 1, "box": "", "bubble": False}, out
    assert len(out["posts"]) == 2 and out["posts"][0] == out["posts"][1] and "Tone: Warm" in out["posts"][0] and out["console"] == []


# -------- point 2: the app cannot go on with its session --------

REFUSALS = [
    ("409 resume_unavailable", 409, "resume_unavailable", {"reason": "session_retired"}),
    ("409 resume_not_supported", 409, "resume_not_supported", {}),
    ("422 agy", 422, "invalid_request", {"field": "request", "executor_id": "antigravity_cli", "code": "resume_not_supported"}),
    ("422 copilot", 422, "invalid_request", {"field": "request", "executor_id": "copilot_cli", "code": "session_not_created_by_framework"}),
    ("409 no session", 409, "invalid_state", {"reason": "no_stored_session"}),
    ("409 retired", 409, "invalid_state", {"reason": "session_retired"}),
    ("409 open in the app", 409, "invalid_state", {"reason": "session_open_in_app"}),
]


@needs_node
@pytest.mark.parametrize("status, code, details", [row[1:] for row in REFUSALS], ids=[row[0] for row in REFUSALS])
def test_a_session_that_cannot_go_on_keeps_the_answers_as_not_sent_and_offers_another_one(status, code, details):
    out = asked(r"""
      REQUEST.executor_id = "antigravity_cli";
      const root = await asks({ mode: "advanced" });
      await pick(root);
      api.routes["POST /gui/api/executors/launch"] = () => { taskView = { ...taskView, state: "needs_changes" };
        api.routes["GET " + STATUS_PATH] = () => reply(statusOf("needs_changes", [...FIRST, { by: "person", text: follows()[0].body.task }]));
        return refused(__STATUS__, __CODE__, __DETAILS__); };
      sendCards(root);
      await waitFor(() => Boolean(byClass(root, "ns-follow-resume")), "the other conversation is offered");
      await pause(80);
      const mark = "did not get this message";      // the page of the launch still calls the app by the name it was launched with
      const state = (node) => ({ track: Boolean(byClass(node, "ns-track")), cards: Boolean(cards(node)), mark: words(node).split(mark).length - 1, write: Boolean(named(node, "chat_questions.write")),
        offer: Boolean(named(node, "new_session.follow_up_new_session")), decisions: decisions(node), text: words(node).includes("Tone: Plain") });
      const says = (node) => byClass(node, "ns-follow-resume").textContent;
      const now = { ...state(root), picked: picked(root), locked: allElements(root).some((node) => node.localName === "fieldset" && node.disabled),
        reason: says(root), error: allElements(root).some((node) => node.textContent === "Server message") };
      render(null, root);
      const again = await reopen();
      await waitFor(() => words(again).includes(mark), "the mark after a reload");
      const reloaded = state(again);
      const later = says(again);
      const gate = hold();
      click(named(again, "new_session.follow_up_new_session"));
      click(named(again, "new_session.follow_up_new_session"));
      await waitFor(() => Boolean(gate.release), "the new session");
      await pause(40);
      const during = state(again);
      gate.release(next());
      await waitFor(() => words(again).includes("Added a test."), "its answer");
      await pause(60);
      const posts = launches().slice(1).map((call) => call.body);
      console.log(JSON.stringify({ now, reloaded, later, during, after: state(again), posts, console: consoleProblems }));
      render(null, again);
    """.replace("__STATUS__", str(status)).replace("__CODE__", json.dumps(code)).replace("__DETAILS__", json.dumps(details)))
    now = out["now"]
    assert now["cards"] and now["picked"] == 0 and now["locked"] and now["mark"] == 1 and now["offer"], now
    assert not now["write"] and now["decisions"] == 0 and not now["error"] and not now["track"], now
    assert ("cannot go on with this conversation" in now["reason"]) == (code == "resume_not_supported" or "code" in details), now
    assert "did not go on with this conversation" in out["later"] and "yet" not in out["later"]
    assert out["reloaded"] == {"track": False, "cards": False, "mark": 1, "write": False, "offer": True, "decisions": 0, "text": True}
    assert out["during"]["mark"] == 0 and out["after"]["mark"] == 0 and not out["after"]["cards"]
    first, second = out["posts"]
    assert "Tone: Plain" in first["task"] and second["task"] == first["task"] and second["follow_up_mode"] == "new_session"
    assert first["executor_id"] == second["executor_id"] == "antigravity_cli" and out["console"] == []


@needs_node
def test_a_message_that_was_not_sent_has_no_line_of_the_earlier_delivery_under_it():
    out = asked(r"""
      const root = await asks({ mode: "simple" });
      await pick(root);
      api.routes["POST /gui/api/executors/launch"] = () => { taskView = { ...taskView, state: "needs_changes" };
        api.routes["GET " + STATUS_PATH] = () => reply(statusOf("needs_changes", [...FIRST, { by: "person", text: follows()[0].body.task }]));
        return refused(409, "invalid_state", { reason: "no_stored_session" }); };
      sendCards(root);
      await waitFor(() => Boolean(byClass(root, "ns-follow-resume")), "the other conversation is offered");
      await pause(80);
      console.log(JSON.stringify({ track: Boolean(byClass(root, "ns-track")), detail: Boolean(byClass(root, "ns-track-detail")),
        mark: words(root).includes("did not get this message"), last: words(root).includes(t("new_session.last_attempt")), console: consoleProblems }));
      render(null, root);
    """)
    assert out == {"track": False, "detail": False, "mark": True, "last": False, "console": []}, out


@needs_node
@pytest.mark.parametrize("warned", [True, False])
def test_the_new_conversation_takes_the_quota_warning_the_person_accepted_for_that_message(warned):
    out = asked(r"""
      REQUEST.executor_id = "antigravity_cli";
      api.routes["GET " + STATUS_PATH] = () => reply(statusOf("submitted", FIRST));
      thaw();
      const agy = { ...codex(50), id: "antigravity_cli", ...(__WARNED__ ? { warning: "quota_near_floor" } : {}) };
      api.connections = [agy]; api.executors = codexOptions();
      const root = await reopen();
      await waitFor(() => Boolean(cards(root)), "the question");
      await pick(root);
      api.routes["POST /gui/api/executors/launch"] = () => { taskView = { ...taskView, state: "needs_changes" };
        api.routes["GET " + STATUS_PATH] = () => reply(statusOf("needs_changes", [...FIRST, { by: "person", text: launches()[0].body.task }]));
        return refused(422, "invalid_request", { code: "resume_not_supported" }); };
      sendCards(root);
      if (__WARNED__) { await waitFor(() => Boolean(card(root)), "the warning"); click(buttonNamed(card(root), t("new_session.approve_and_launch"))); }
      await waitFor(() => Boolean(named(root, "new_session.follow_up_new_session")), "the other conversation");
      const off = named(root, "new_session.follow_up_new_session").disabled;     // the focus goes to it as soon as it is there
      took();
      click(named(root, "new_session.follow_up_new_session"));
      await waitFor(() => words(root).includes("Added a test."), "its answer");
      console.log(JSON.stringify({ accepted: launches().map((call) => Boolean(call.body.accept_quota_warning)), modes: launches().map((call) => call.body.follow_up_mode || "resume"),
        off, console: consoleProblems }));
      render(null, root);
    """.replace("__WARNED__", json.dumps(warned)))
    assert out == {"accepted": [warned, warned], "modes": ["resume", "new_session"], "off": False, "console": []}, out


@needs_node
def test_a_refusal_goes_away_when_another_window_went_on():
    out = asked(r"""
      const root = await asks({ mode: "advanced" });
      await pick(root);
      api.routes["POST /gui/api/executors/launch"] = () => { taskView = { ...taskView, state: "needs_changes" };
        api.routes["GET " + STATUS_PATH] = () => reply(statusOf("needs_changes", [...FIRST, { by: "person", text: follows()[0].body.task }]));
        return refused(422, "invalid_request", { code: "resume_not_supported" }); };
      sendCards(root);
      await waitFor(() => Boolean(byClass(root, "ns-follow-resume")), "the refusal");
      taskView = taskOf("submitted", 2, { questions: [{ ...TONE, question: "Which colour?" }] });
      api.routes["GET " + STATUS_PATH] = () => reply(statusOf("submitted", SECOND));
      await advance(8000);
      await waitFor(() => Boolean(cards(root)) && words(root).includes("Which colour?"), "the question of the next answer");
      const locked = allElements(root).some((node) => node.localName === "fieldset" && node.disabled);
      console.log(JSON.stringify({ offer: Boolean(byClass(root, "ns-follow-resume")), locked, console: consoleProblems }));
      render(null, root);
    """)
    assert out == {"offer": False, "locked": False, "console": []}, out


@needs_node
def test_a_refused_new_session_keeps_its_button_and_never_copies_the_answers_into_the_box():
    out = asked(r"""
      taskView = { ...taskView, state: "needs_changes" };
      api.routes["GET " + STATUS_PATH] = () => reply(statusOf("needs_changes", [...FIRST, { by: "person", text: SAVED }]));
      thaw();
      api.connections = [codex(50)]; api.executors = codexOptions();
      const root = await reopen();
      api.routes["POST /gui/api/executors/launch"] = () => refused(409, "invalid_state", { reason: "executor_paused" });
      click(named(root, "new_session.follow_up_new_session"));
      await waitFor(() => launches().length === 1, "the new session");
      await pause(80);
      await waitFor(() => Boolean(named(root, "new_session.follow_up_new_session")), "the button is back");
      took();
      click(named(root, "new_session.follow_up_new_session"));
      await waitFor(() => words(root).includes("Added a test.") && !sendBox(root).disabled, "the box of the next turn");
      console.log(JSON.stringify({ box: sendBox(root).value, console: consoleProblems }));
      render(null, root);
    """)
    assert out == {"box": "", "console": []}


@needs_node
@pytest.mark.parametrize("cut", [False, True])
def test_a_new_session_that_does_not_start_gives_its_offer_back_with_the_card(cut):
    """Refused, or the connection was cut and the server never got it: the reason, the button and the answers stay; the box is empty."""
    out = asked(r"""
      const root = await asks({ mode: "advanced" });
      await pick(root);
      api.routes["POST /gui/api/executors/launch"] = () => { taskView = { ...taskView, state: "needs_changes" };
        api.routes["GET " + STATUS_PATH] = () => reply(statusOf("needs_changes", FIRST));
        return refused(422, "invalid_request", { code: "resume_not_supported" }); };
      sendCards(root);
      await waitFor(() => Boolean(named(root, "new_session.follow_up_new_session")), "the other conversation");
      await pause(60);
      const look = () => ({ offer: Boolean(named(root, "new_session.follow_up_new_session")), reason: byClass(root, "ns-follow-resume")?.textContent || "",
        cards: Boolean(cards(root)), picked: cards(root) ? picked(root) : null });
      const before = look();
      api.routes["POST /gui/api/approvals/apr-1/challenge"] = () => reply({ code: "code-1", sha256: "same" });
      api.routes["POST /gui/api/approvals/apr-1/decision"] = () => reply({ state: "approved" });
      api.routes["POST /gui/api/executors/launch"] = (body) => {
        if (!__CUT__) return refused(409, "invalid_state", { reason: "executor_paused" });
        if (!body.approval_id) return reply({ detail: { code: "invalid_state", message: "click", details: { reason: "user_click_required",
          cause: "executor_launch_click", approval_id: "apr-1", sha256: "same" } } }, 409);
        throw new TypeError("Failed to fetch");
      };
      const sent = () => follows().filter((call) => call.body.follow_up_mode === "new_session" && (!__CUT__ || call.body.approval_id)).length;
      click(named(root, "new_session.follow_up_new_session"));
      await waitFor(() => sent() === 1, "the new session");
      await waitUntil(() => !byClass(root, "ns-cut-status") && look().offer, 9000, "what the server says");
      await pause(60);
      console.log(JSON.stringify({ before, after: look(), box: sendBox(root)?.value ?? "", sent: sent(), console: consoleProblems }));
      render(null, root);
    """.replace("__CUT__", json.dumps(cut)))
    assert out["before"]["offer"] and out["before"]["cards"] and out["before"]["picked"] == 0, out
    assert out["after"] == out["before"] and out["box"] == "" and out["sent"] == 1 and out["console"] == [], out


@needs_node
def test_without_questions_a_refused_resume_looks_as_before():
    out = asked(r"""
      taskView = taskOf("submitted", 1);
      const root = await launchFirst();
      await pause(60);
      api.routes["POST /gui/api/executors/launch"] = () => { taskView = taskOf("needs_changes", 1);
        api.routes["GET " + STATUS_PATH] = () => reply(statusOf("needs_changes", [...FIRST, { by: "person", text: "Add a test" }]));
        return conflict("resume_unavailable", { reason: "session_retired" }); };
      await sendFollow(root, "Add a test");
      await waitFor(() => Boolean(byClass(root, "ns-follow-resume")), "the offer");
      await pause(60);
      console.log(JSON.stringify({ said: allByClass(root, "ns-user").map((node) => node.textContent), notes: allByClass(root, "ns-round-note").length,
        reason: byClass(root, "ns-follow-resume").textContent.includes(t("new_session.resume_no_session")), console: consoleProblems }));
      render(null, root);
    """)
    assert out["notes"] == 0 and out["reason"] and out["said"][-1].endswith("Add a test") and out["console"] == []


RESUME_CASES = ["antigravity_cli", "copilot_cli", "no_session", "retired"]


@needs_node
@pytest.mark.parametrize("case", RESUME_CASES)
def test_the_page_recognises_what_the_real_route_answers_when_a_session_cannot_go_on(world, case):  # noqa: F811
    """The study had only inferred it. The route answers with the envelope of the adapter or of the store, not with its own code."""
    questions = [{"id": "tone", "question": "Which tone?", "options": [{"label": "Plain"}, {"label": "Warm"}]}]
    app = case if case.endswith("_cli") else "claude_cli"
    world.configure({app})
    if app == "antigravity_cli":
        world.fake_agy.set(usage={"stdout": usage(100)}, run=service_run({**result(), "questions": questions}))
    body = launch_body(app, model={"antigravity_cli": MODEL, "copilot_cli": "gpt-6-luna"}.get(app))
    body = {key: value for key, value in body.items() if value is not None}
    first = post_launch(world, body)
    assert first.status_code == 200 and first.json()["launch"]["outcome"] == "submitted", first.text
    task_id = first.json()["task_id"]
    if case == "antigravity_cli":      # the questions of the app reach the page by the address that the chat reads
        found = world.client.get("/gui/api/tasks/" + task_id, headers=world.auth).json()["result"]["questions"]
        assert [item["question"] for item in found] == ["Which tone?"]
    if case == "copilot_cli":
        for adapter in world.adapters:
            if isinstance(adapter, CopilotAdapter):
                adapter._created, adapter._session_guard = set(), lambda *_: False
    if case == "no_session":
        world.services.executors._stored_session = lambda *_: None
    if case == "retired":
        session = first.json()["status"]["task"]["sessions"][-1]["session_id"]
        with world.services.executors._store.transaction() as conn:
            world.services.executors._retire_in(conn, session, "relaunch", "user:operator")
    answers = {**body, "task": "Answers to your questions:\n- Tone: Plain", "follow_up_of": task_id}
    second = post_launch(world, answers)
    detail = second.json()["detail"]
    assert second.status_code in (409, 422) and world.services.tasks.get_task(task_id)["state"] == "needs_changes"
    reason = run_node("const { resumeRefused, resumeReasonKey } = await import(%s);\nconst reason = resumeRefused(%s);\n"
                      "console.log(JSON.stringify([reason, resumeReasonKey(reason)]));"
                      % (json.dumps((JS / "new-session-model.js").as_uri()), json.dumps({"status": second.status_code, **detail})))
    assert reason == {"antigravity_cli": ["resume_not_supported", "new_session.resume_not_supported"],
                      "copilot_cli": ["session_not_created_by_framework", "new_session.resume_not_supported"],
                      "no_session": ["no_stored_session", "new_session.resume_no_session"],
                      "retired": ["session_retired", "new_session.resume_no_session"]}[case], detail
    # The way out: the same app in another session, with what was asked and what was answered.
    third = post_launch(world, {**answers, "follow_up_mode": "new_session"})
    assert third.status_code == 200 and third.json()["launch"]["outcome"] == "submitted", third.text
    if case == "antigravity_cli":
        prompt = world.fake_agy.runs()[-1]["prompt_text"]
        assert body["task"] in prompt and "Tone: Plain" in prompt


@needs_node
def test_any_other_refusal_is_no_reason_to_leave_the_session():
    found = run_node("const { resumeRefused } = await import(%s);\nconsole.log(JSON.stringify([%s].map(resumeRefused)));" % (
        json.dumps((JS / "new-session-model.js").as_uri()),
        "null, {}, { code: 'invalid_state', details: { reason: 'executor_paused' } }, { code: 'follow_up_busy', details: {} },"
        " { code: 'invalid_request', details: { field: 'model', code: 'unknown_model' } }, { code: 'network_error', status: 0 }"))
    assert found == ["", "", "", "", "", ""]


@needs_node
@pytest.mark.parametrize("end", ["ready", "write", "moved", "leave"])
def test_answers_sent_before_the_chat_is_ready_wait_for_it_and_go_once(end):
    """The questions may arrive before the page has read the app and the folder: found in Edge, where the card said «not sent»."""
    out = asked(r"""
      const first = await asks();
      render(null, first);
      const open = [];
      api.routes["GET /gui/api/connections"] = () => new Promise((resolve) => { open.push(() => resolve(reply({ connections: [codex(50)] }))); });
      const root = await reopen();
      await waitFor(() => Boolean(cards(root)), "the question");
      took();
      await pick(root);
      sendCards(root); sendCards(root);
      await pause(60);
      const waiting = { said: words(root).includes(t("question_cards.send_failed")), sending: words(root).includes(t("question_cards.sending")), posts: follows().length };
      const end = "END";
      if (end === "write") { click(named(root, "chat_questions.write")); await pause(40); }
      if (end === "moved") { taskView = taskOf("submitted", 2); api.routes["GET " + STATUS_PATH] = () => reply(statusOf("submitted", SECOND)); await advance(4000); await pause(60); }
      if (end === "leave") { render(null, root); await pause(30); }
      open.splice(0).forEach((answer) => answer());
      if (end === "ready") await waitFor(() => follows().length > 0, "the answers");     // an effect sends them, and Preact runs it in the next frame
      await pause(120);
      console.log(JSON.stringify({ waiting, posts: follows().map((call) => call.body.task), console: consoleProblems }));
      if (end !== "leave") render(null, root);
    """.replace("END", end))
    assert out["waiting"] == {"said": False, "sending": True, "posts": 0}, out
    assert out["posts"] == (["Answers to your questions:\n- Tone: Plain"] if end == "ready" else []) and out["console"] == [], out


@needs_node
@pytest.mark.parametrize("arrived", [True, False])
def test_a_cut_connection_is_checked_and_only_answers_that_did_not_arrive_wait_in_the_card(arrived):
    out = asked(r"""
      const root = await asks();
      await pick(root);
      api.routes["POST /gui/api/approvals/apr-1/challenge"] = () => reply({ code: "code-1", sha256: "same" });
      api.routes["POST /gui/api/approvals/apr-1/decision"] = () => reply({ state: "approved" });
      api.routes["POST /gui/api/executors/launch"] = (body) => {          // only the POST that carries the approval may have started the app
        if (!body.approval_id) return reply({ detail: { code: "invalid_state", message: "click", details: { reason: "user_click_required",
          cause: "executor_launch_click", approval_id: "apr-1", sha256: "same" } } }, 409);
        if (__ARRIVED__) next();
        throw new TypeError("Failed to fetch");
      };
      const sent = () => follows().filter((call) => call.body.approval_id).length;
      sendCards(root);
      await waitFor(() => sent() === 1, "the send");
      await pause(60);
      const checking = { cards: Boolean(cards(root)), said: words(root).includes(t("question_cards.send_failed")) };
      await waitUntil(() => !byClass(root, "ns-cut-status") && Boolean(cards(root)) !== __ARRIVED__, 9000, "what the server says");   // two reads, 4 s apart
      console.log(JSON.stringify({ checking, cards: Boolean(cards(root)), picked: cards(root) ? picked(root) : null, box: sendBox(root).value,
        posts: sent(), console: consoleProblems }));
      render(null, root);
    """.replace("__ARRIVED__", json.dumps(arrived)))
    assert out["checking"] == {"cards": False, "said": False} and out["box"] == "" and out["posts"] == 1 and out["console"] == [], out
    assert (out["cards"], out["picked"]) == ((False, None) if arrived else (True, 0)), out


# -------- the confirmation before a message --------

CONFIRM = r"""
  REQUEST.folder_id = "fld-1";
  const confirmed = async () => {
    thaw();
    api.connections = [codex(50)]; api.executors = codexOptions(); firstPost();
    const root = await mount("en");
    await openExecutor(root, "codex_cli", "gpt-test");
    api.folders = [folder("fld-1", "site-web", { permission: "write" })];
    await chooseRow(root, 1, "site-web"); await ready(root, "Fix the page title"); submit(root);
    await waitFor(() => Boolean(card(root)), "the first confirmation");
    click(buttonNamed(root, t("new_session.approve_and_launch")));
    await waitFor(() => launches().length === 1 && Boolean(cards(root)), "the question");
    await pick(root);
    sendCards(root);
    await waitFor(() => Boolean(card(root)), "the confirmation of the answers");
    return root;
  };
"""


@needs_node
def test_cancelling_the_confirmation_sends_nothing_and_the_answers_wait_in_the_card():
    out = asked(CONFIRM + r"""
      const root = await confirmed();
      const asking = { cards: Boolean(cards(root)), task: card(root).textContent.includes("Tone: Plain"), posts: follows().length };
      click(buttonNamed(card(root), t("new_session.edit")));
      await waitFor(() => !card(root) && Boolean(cards(root)), "the card is back");
      await waitFor(() => words(root).includes(t("question_cards.send_failed")), "it says it was not sent");
      const cancelled = { posts: follows().length, picked: picked(root), box: sendBox(root).value };
      sendCards(root);
      await waitFor(() => Boolean(card(root)), "the second confirmation");
      took();
      const approve = buttonNamed(card(root), t("new_session.approve_and_launch"));
      click(approve); click(approve);
      await waitFor(() => words(root).includes("Added a test."), "the next answer");
      await pause(60);
      console.log(JSON.stringify({ asking, cancelled, posts: follows().map((call) => call.body.task), console: consoleProblems }));
      render(null, root);
    """)
    assert out["asking"] == {"cards": False, "task": True, "posts": 0} and out["cancelled"] == {"posts": 0, "picked": 0, "box": ""}, out
    assert len(out["posts"]) == 1 and "Tone: Plain" in out["posts"][0] and out["console"] == []


@needs_node
def test_an_open_confirmation_closes_when_another_window_answered_first():
    out = asked(CONFIRM + r"""
      const root = await confirmed();
      taskView = taskOf("submitted", 2);
      api.routes["GET " + STATUS_PATH] = () => reply(statusOf("submitted", SECOND));
      await advance(8000);
      await waitFor(() => words(root).includes("Added a test."), "the answer to the other window");
      await pause(60);
      console.log(JSON.stringify({ confirm: Boolean(card(root)), cards: Boolean(cards(root)), box: sendBox(root), posts: follows().length, console: consoleProblems }));
      render(null, root);
    """)
    assert not out["confirm"] and not out["cards"] and out["posts"] == 0 and out["box"]["value"] == "" and not out["box"]["disabled"], out
    assert out["console"] == []


@needs_node
def test_a_confirmed_message_the_server_refuses_comes_back_to_the_card_and_can_be_sent_again():
    out = asked(CONFIRM + r"""
      const root = await confirmed();
      const gate = hold();
      const approve = buttonNamed(card(root), t("new_session.approve_and_launch"));
      click(approve); click(approve);
      await waitFor(() => Boolean(gate.release), "the send");
      await pause(60);
      const during = { failed: byClass(root, "question-cards").textContent.includes(t("question_cards.send_failed")), posts: follows().length };
      gate.release(refused(409, "quota_exhausted"));
      await waitFor(() => Boolean(cards(root)) && words(root).includes(t("question_cards.send_failed")), "the refusal");
      const kept = { picked: picked(root), box: sendBox(root).value, confirm: Boolean(card(root)) };
      sendCards(root);
      await waitFor(() => Boolean(card(root)), "it asks again");
      took();
      click(buttonNamed(card(root), t("new_session.approve_and_launch")));
      await waitFor(() => words(root).includes("Added a test."), "the next answer");
      console.log(JSON.stringify({ during, kept, posts: follows().length, console: consoleProblems }));
      render(null, root);
    """)
    assert out["during"] == {"failed": False, "posts": 1} and out["kept"] == {"picked": 0, "box": "", "confirm": False}, out
    assert out["posts"] == 2 and out["console"] == []


@needs_node
def test_starting_over_with_a_confirmation_open_leaves_no_half_sent_answer_behind():
    out = asked(CONFIRM + r"""
      const root = await confirmed();
      click(startOver(root));
      await waitFor(() => !byClass(root, "ns-executor-tracking"), "the empty chat");
      firstPost();
      const before = launches().length;
      await ready(root, "Fix the page title"); submit(root);
      await waitFor(() => Boolean(card(root)), "the confirmation of the new chat");
      click(buttonNamed(root, t("new_session.approve_and_launch")));
      await waitFor(() => launches().length === before + 1 && Boolean(cards(root)), "the question of the new chat");
      const blank = picked(root);
      await pick(root, 1);
      sendCards(root);
      await waitFor(() => Boolean(card(root)), "its answers ask too");
      took();
      click(buttonNamed(card(root), t("new_session.approve_and_launch")));
      await waitFor(() => launches().length === before + 2, "its one message");
      console.log(JSON.stringify({ blank, last: launches().slice(-1)[0].body.task, console: consoleProblems }));
      render(null, root);
    """)
    assert out["blank"] == -1 and "Tone: Warm" in out["last"] and out["console"] == [], out


# -------- reload, two windows and leaving --------

@needs_node
@pytest.mark.parametrize("state, turns", [("running", "other"), ("accepted", "same"), ("needs_changes", "other")])
def test_a_reload_keeps_the_questions_and_what_another_window_does_takes_the_old_cards_away(state, turns):
    out = asked(r"""
      const first = await asks();
      await pick(first);
      render(null, first);
      const root = await reopen();
      await waitFor(() => Boolean(cards(root)), "the reopened question");
      const reloaded = { words: words(root), picked: picked(root) };
      await pick(root, 1);
      const other = [...FIRST, { by: "person", text: "Other reply" }];
      taskView = { ...taskView, state: __STATE__, attempt: __STATE__ === "running" ? 2 : 1 };
      let fail = true;
      api.routes["GET " + STATUS_PATH] = () => { if (fail) { fail = false; return reply({ detail: "busy" }, 503); }
        return reply(statusOf(__STATE__, __TURNS__ === "other" ? other : FIRST)); };
      await advance(5000);
      const missed = { cards: Boolean(cards(root)), alert: allElements(root).some((node) => node.getAttribute?.("role") === "alert") };
      await advance(4000);
      await pause(80);
      console.log(JSON.stringify({ reloaded, missed, cards: Boolean(cards(root)), other: words(root).includes("Other reply"),
        posts: launches().length, pollers: pollers(), console: consoleProblems }));
      render(null, root);
    """.replace("__STATE__", json.dumps(state)).replace("__TURNS__", json.dumps(turns)))
    assert "Which tone?" in out["reloaded"]["words"] and "may be lost" in out["reloaded"]["words"] and out["reloaded"]["picked"] == -1
    assert out["missed"] == {"cards": True, "alert": False}, out
    assert not out["cards"] and out["other"] == (turns == "other") and out["posts"] == 1 and out["pollers"] <= 1 and out["console"] == [], out


@needs_node
def test_a_task_that_never_matches_the_status_does_not_hold_the_decisions_for_ever():
    """The two reads may tell another attempt. The status is read again; once it says the same, the task is taken as it is."""
    out = asked(r"""
      const first = await launchFirst();
      render(null, first);
      let down = false;
      const status = () => calls.filter((call) => call.method === "GET" && call.path === STATUS_PATH).length;
      taskView = taskOf("submitted", 2);
      api.routes["GET " + STATUS_PATH] = () => { const answer = down ? reply({ detail: "no" }, 500) : reply(statusOf("submitted", FIRST)); down = true; return answer; };
      const root = await reopen();
      const unread = decisions(root);
      api.routes["GET " + STATUS_PATH] = () => reply(statusOf("submitted", FIRST));
      await advance(4000);
      await waitFor(() => decisions(root) === 2, "the decisions");
      const before = status();
      await advance(4000); await advance(4000); await pause(40);
      console.log(JSON.stringify({ unread, more: status() - before, pollers: pollers(), console: consoleProblems }));
      render(null, root);
    """)
    assert out == {"unread": 0, "more": 0, "pollers": 0, "console": []}, out


@needs_node
def test_a_later_change_of_another_window_is_seen_after_a_first_disagreement():
    out = asked(r"""
      const root = await asks();
      taskView = taskOf("accepted", 1, { questions: [TONE] });           // the status does not tell it yet
      await advance(4000); await pause(40);
      const first = Boolean(cards(root));
      taskView = taskOf("submitted", 2);
      api.routes["GET " + STATUS_PATH] = () => reply(statusOf("submitted", SECOND));
      await advance(4000);
      await waitFor(() => !cards(root), "the next answer");
      console.log(JSON.stringify({ first, answer: words(root).includes("Added a test."), console: consoleProblems }));
      render(null, root);
    """)
    assert out == {"first": True, "answer": True, "console": []}, out


@needs_node
def test_going_back_from_the_review_of_the_answers_puts_the_focus_on_its_title():
    source = (JS / "chat-questions.js").read_text(encoding="utf-8")
    assert "focusFirst(`#${id} legend`, `#${id} .question-cards-title`)" in source
    assert "question-cards-title" in (JS / "question-cards.js").read_text(encoding="utf-8")


@needs_node
def test_leaving_the_chat_with_a_read_open_paints_nothing_and_leaves_no_timer():
    out = asked(r"""
      const late = slow();
      const root = await launchFirst();
      await waitFor(() => late.open.length === 2, "the reads");
      click(startOver(root));
      await waitFor(() => !byClass(root, "ns-executor-tracking"), "the empty chat");
      late.release();
      await pause(80);
      const fresh = { cards: Boolean(byClass(root, "question-cards")), box: sendBox(root).disabled, pollers: pollers() };
      render(null, root);
      await pause(40);
      console.log(JSON.stringify({ fresh, left: [timers.size, windowListeners.get("focus")?.size ?? 0], console: consoleProblems }));
    """)
    assert out["fresh"] == {"cards": False, "box": False, "pollers": 0} and out["left"] == [0, 0] and out["console"] == [], out


@needs_node
def test_a_review_that_stopped_because_the_author_asked_keeps_its_line_next_to_the_questions():
    out = asked(r"""
      const chain = { stop: "author_questions", step: "waiting_person", round: 1, rounds: 2, reviewer_task_id: "" };
      const root = await launchFirst({ mode: "advanced" });
      render(null, root);
      api.routes["GET " + STATUS_PATH] = () => reply(statusOf("submitted", FIRST, { chain }));
      const again = await reopen();
      await waitFor(() => Boolean(cards(again)), "the question");
      const asking = { words: again.textContent, decisions: decisions(again) };
      await pick(again);
      const second = statusOf("submitted", SECOND, { chain });
      taskView = taskOf("submitted", 2);
      api.routes["POST /gui/api/executors/launch"] = () => { api.routes["GET " + STATUS_PATH] = () => reply(second);
        return reply({ task_id: TID, launch: { outcome: "submitted" }, status: second }); };
      sendCards(again);
      await waitFor(() => words(again).includes("Added a test.") && decisions(again) > 0, "the answer without questions");
      console.log(JSON.stringify({ asking, after: again.textContent, console: consoleProblems }));
      render(null, again);
    """)
    assert "Answer its questions." in out["asking"]["words"] and out["asking"]["decisions"] == 0, out
    assert "Answer its questions." not in out["after"] and out["console"] == [], out
    assert "asked you something." in out["after"], out                # why there is no review of this answer


# -------- the texts --------

@needs_node
def test_the_help_of_the_buttons_is_in_both_languages_and_the_texts_name_no_code():
    found = run_node("""
      const { localizedHelp } = await import(%s);
      const { setLanguage } = await import(%s);
      const texts = (await Promise.all(["en", "es"].map((lang) => import(%s + lang + "/new-session.js")))).map((module) => module.default);
      const help = {};
      for (const lang of ["en", "es"]) { setLanguage(lang); help[lang] = ["chat.questions_write", "chat.questions_back", "chat.questions_retry"].map(localizedHelp); }
      console.log(JSON.stringify({ help, texts: texts.map((all) => Object.fromEntries(Object.entries(all).filter(([key]) =>
        key.startsWith("chat_questions.") || ["new_session.resume_not_supported", "new_session.resume_waiting"].includes(key)))) }));
    """ % tuple(json.dumps(value) for value in ((JS / "help-text.js").as_uri(), (JS / "i18n.js").as_uri(), (STATIC_DIR / "i18n").as_uri() + "/")))
    en, es = found["texts"]
    assert set(en) == set(es) and all(isinstance(text, str) for text in [*en.values(), *es.values()])
    assert es["chat_questions.unread"] == "No se pudo comprobar si {app} te hizo preguntas."
    assert es["chat_questions.try_again"] == "Intentar otra vez"
    for lang, texts in (("en", en), ("es", es)):
        titles = [topic["title"] for topic in found["help"][lang]]
        assert titles == [texts["chat_questions.write"], texts["chat_questions.back"], texts["chat_questions.try_again"]]
        assert all(2 <= len(topic["more"]) <= 4 and len(topic["hint"]) <= 110 for topic in found["help"][lang])
    assert not re.search(r"_|\bid\b|\b\d{3}\b|executor|elicit|resume|attempt", " ".join(re.sub(r"\{\w+\}", "", text) for text in en.values()))


# -------- the real page in Edge, the real server and fake apps (MAF_EDGE=1) --------

ASKS = [{"id": "tone", "header": "Tone", "question": "Which tone should the page have?",
         "options": [{"label": "Plain", "description": "Short sentences, no slogans"}, {"label": "Warm", "description": "Closer to the reader"}],
         "recommended": 0},
        {"id": "photo", "header": "Photo", "question": "Which photo goes first?",
         "options": [{"label": "The team at work"}, {"label": "The front of the shop"}]}]
CARDS = ".chat-questions .question-cards"
SEND = CARDS + " button[type=submit]"
BOX = "#ns-composer-input"
PRESSED = ".chat-questions button.btn, .chat-questions .question-cards-option, .ns-follow-resume button.btn"
FOCUS = "document.activeElement === document.querySelector(%s)"
OFFERS = "person.text('.ns-thread').includes(%s) || Boolean(document.querySelector('.ns-suggestion-hint'))"      # the decision about the answer


def asked_by(world, executor_id: str, questions: list | None) -> None:  # noqa: F811
    """What the next turn of a fake app answers: its questions, or none."""
    answer = {**result(), **({"questions": questions} if questions is not None else {})}
    if executor_id == "antigravity_cli":
        world.fake_agy.set(usage={"stdout": usage(100)}, run=service_run(answer))
    else:
        out = {"codex_cli": lambda: codex_out(answer), "claude_cli": lambda: claude_out(json.dumps(answer)), "copilot_cli": lambda: copilot_out(answer)}
        world.fake_cli.set(executor_id.split("_")[0], stdout=out[executor_id]())


def photo(page, folder, name: str, selector: str) -> None:
    """The page at 1280 and at 375 px, light and dark: it fits, what is pressed is 44 px or more, and there is a picture of each."""
    for width, height in ((1280, 800), (375, 812)):
        for scheme in ("light", "dark"):
            page.look(width, height, scheme)
            page.until(f"innerWidth === {width} && matchMedia('(prefers-color-scheme: dark)').matches === {json.dumps(scheme == 'dark')}")
            page.until("!document.getAnimations().some((item) => item instanceof CSSTransition)")
            page.get(f"document.querySelector({json.dumps(selector)}).scrollIntoView({{ block: 'center', behavior: 'instant' }})")
            seen = page.get(f"""(() => {{ const nodes = [...document.querySelectorAll({json.dumps(PRESSED)})].filter(person.shown);
              const box = (node) => node.getBoundingClientRect();
              return {{ over: document.documentElement.scrollWidth - innerWidth, count: nodes.length,
                out: nodes.filter((node) => box(node).left < 0 || box(node).right > innerWidth).map((node) => node.className),
                small: nodes.filter((node) => box(node).height < 44 || box(node).width < 44).map((node) => [node.className, box(node).height, box(node).width]) }}; }})()""")
            png = base64.b64decode(page.cdp("Page.captureScreenshot", format="png")["data"])
            (folder / f"{name}-{width}-{scheme}.png").write_bytes(png)
            assert seen["count"] > 0 and seen["over"] <= 0 and seen["out"] == [] and seen["small"] == [], (name, width, scheme, seen)
    page.look(1280, 800, "light")


@pytest.fixture
def shots(tmp_path):
    folder = Path(os.environ.get("MAF_EDGE_SHOTS") or tmp_path / "shots")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def answer_both(page, first: int = 0, second: int = 1) -> None:
    """The two questions, up to the review of the card."""
    for at in (first, second):
        page.press(f'{CARDS} input[type=radio][value="{at}"]')
        page.press(SEND)
    page.until(f"person.shown(document.querySelector('{CARDS} .question-cards-rows'))")


@needs_edge
@needs_node
def test_in_edge_the_answers_reach_the_app_as_one_message(agy, live, person, shots):  # noqa: F811
    asked_by(agy, "codex_cli", ASKS)
    server = live()
    page, other = person(server, "es"), person(server, "es")
    for window in (page, other):
        window.chat(AUTHOR)
        window.until(f"person.shown(document.querySelector('{CARDS}'))")
    assert page.get("person.text('.chat-questions > p')") == "Codex pregunta:"
    assert page.get(f"document.querySelector('{BOX}').disabled")
    assert not page.get(OFFERS % json.dumps("¿Lo aceptas?"))
    photo(page, shots, "questions", CARDS)
    page.choose(*AGY)                                                            # half way to another app, the person answers this one
    answer_both(page)
    asked_by(agy, "codex_cli", None)
    before = len(prompts(agy, "codex_cli"))
    page.get(f"(() => {{ const send = document.querySelector('{SEND}'); send.focus(); send.click(); send.click(); }})()")      # two clicks
    page.until(OFFERS % json.dumps("¿Lo aceptas?"))
    assert not page.get(f"person.shown(document.querySelector('{CARDS}')) || Boolean(document.querySelector('.ns-switch-card'))")
    assert prompts(agy, "antigravity_cli") == []
    page.until(f"!document.querySelector('{BOX}').disabled")
    sent = prompts(agy, "codex_cli")[before:]
    message = "Respuestas a tus preguntas:\n- Tone: Plain\n- Photo: The front of the shop"
    assert len(sent) == 1 and sent[0].count(json.dumps(message)[1:-1]) == 1, sent       # inside the envelope
    assert page.get("person.said()")[-1] == message
    other.until(f"!person.shown(document.querySelector('{CARDS}')) && person.said().length === 2")               # the other window follows by itself
    assert page.problems() == []
    assert [entry for entry in other.problems() if "/approvals/session" not in entry[2]] == []      # the code of the address works once


@needs_edge
@needs_node
@pytest.mark.parametrize("app", ["claude_cli", "copilot_cli"])
def test_in_edge_the_other_apps_that_go_on_get_their_answers_once(agy, live, person, app):  # noqa: F811
    server = with_copilot(live())
    asked_by(agy, app, ASKS[:1])
    body = launch_body(app, **({"model": "gpt-6-luna"} if app == "copilot_cli" else {}))
    task_id = post_launch(agy, body).json()["task_id"]
    page = person(server)
    page.get("location.hash = " + json.dumps("#new/exec/" + task_id))
    page.press(f'{CARDS} input[type=radio][value="1"]')
    asked_by(agy, app, None)
    before = len(prompts(agy, app))
    page.press(SEND)
    page.until(OFFERS % json.dumps("Do you accept it?"))
    assert len(prompts(agy, app)) == before + 1 and page.get("person.said()")[-1] == "Answers to your questions:\n- Tone: Warm"
    assert page.problems() == []


@needs_edge
@needs_node
def test_in_edge_a_failed_read_says_so_and_the_person_can_write(agy, live, person, shots):  # noqa: F811
    asked_by(agy, "codex_cli", ASKS)
    server = live()
    page = person(server, "es")
    page.cdp("Network.enable")
    page.cdp("Network.setBlockedURLs", urls=["*/gui/api/tasks/gui-executor-*"])
    page.chat(AUTHOR)
    page.until("person.shown(document.querySelector('.chat-questions'))")
    assert page.get("person.text('.chat-questions > p')") == "No se pudo comprobar si Codex te hizo preguntas."
    assert not page.get(OFFERS % json.dumps("¿Lo aceptas?"))
    page.write(BOX, "Sigue con el pie")                                       # never locked in
    assert not page.get("document.querySelector('.ns-send').disabled")
    page.write(BOX, "")
    photo(page, shots, "unread", ".chat-questions")
    page.button(".chat-questions", "Intentar otra vez")                           # it fails again: the line and the button stay
    page.until("person.text('.chat-questions > p') === 'No se pudo comprobar si Codex te hizo preguntas.'")
    assert page.get("document.activeElement.innerText") == "Intentar otra vez"
    page.cdp("Network.setBlockedURLs", urls=[])
    page.button(".chat-questions", "Intentar otra vez")
    page.until(f"person.shown(document.querySelector('{CARDS}'))")
    page.until(FOCUS % json.dumps(CARDS + " legend"))
    page.press(f'{CARDS} input[type=radio][value="0"]')
    page.button(".chat-questions", "Contestar con un mensaje")
    page.until(f"!person.shown(document.querySelector('{CARDS}'))")
    page.until(FOCUS % json.dumps(BOX))
    page.write(BOX, "Mejor tú decides")
    assert [entry for entry in page.problems() if "/gui/api/tasks/" not in entry[2]] == []


@needs_edge
@needs_node
def test_in_edge_an_app_that_cannot_go_on_keeps_the_answers_and_offers_another_conversation(agy, live, person, shots):  # noqa: F811
    server = live()
    asked_by(agy, "antigravity_cli", ASKS)
    body = launch_body("antigravity_cli", model=MODEL)
    task_id = post_launch(agy, body).json()["task_id"]
    page = person(server, "es")
    page.chat(task_id)
    answer_both(page)
    asked_by(agy, "antigravity_cli", None)
    before = len(prompts(agy, "antigravity_cli"))
    page.press(SEND)
    page.until("person.shown(document.querySelector('.ns-follow-resume'))")
    page.until(FOCUS % json.dumps(".ns-follow-resume button"))
    assert len(prompts(agy, "antigravity_cli")) == before and page.get("person.all('.ns-round-note')") == [
        "No enviado: Antigravity no recibió este mensaje."]
    assert page.get(f"document.querySelector('{BOX}').value") == ""
    photo(page, shots, "refused", ".ns-follow-resume")
    page.press(".ns-follow-resume button")
    page.until(OFFERS % json.dumps("¿Lo aceptas?"))
    sent = prompts(agy, "antigravity_cli")[before:]
    assert len(sent) == 1 and body["task"] in sent[0] and "- Tone: Plain" in sent[0] and "- Photo: The front of the shop" in sent[0]
    asked_status = re.compile(r"status of (409|422) .*\|.*/gui/api/executors/launch$")
    assert [entry for entry in page.problems() if not asked_status.search("|".join(entry[1:]))] == []


@needs_edge
@needs_node
def test_in_edge_a_cancelled_confirmation_gives_the_card_back_with_its_answers(agy, live, person, tmp_path):  # noqa: F811
    server = live()
    folder = register_folder(agy, tmp_path / "site")
    allow_write(agy, folder)
    asked_by(agy, "codex_cli", ASKS)
    task_id = post_launch(agy, launch_body("codex_cli", model=AUTHOR_MODEL, folder_id=folder)).json()["task_id"]
    page = person(server)
    page.chat(task_id)
    answer_both(page)
    asked_by(agy, "codex_cli", None)
    before = len(prompts(agy, "codex_cli"))
    page.press(SEND)
    page.until(FOCUS % json.dumps(".ns-confirm .ns-confirm-title"))
    assert page.get("person.text('.ns-confirm')").count("- Tone: Plain") == 1 and not page.get(f"person.shown(document.querySelector('{CARDS}'))")
    page.button(".ns-confirm", "Edit")
    page.until(FOCUS % json.dumps(SEND))
    assert page.get(f"person.text('{CARDS} .question-cards-rows')").count("Plain") == 1 and page.get("person.said().length") == 1
    assert page.get(f"document.querySelector('{BOX}').value") == "" and len(prompts(agy, "codex_cli")) == before
    page.press(SEND)
    page.button(".ns-confirm", "Approve and launch")
    page.until(OFFERS % json.dumps("Do you accept it?"))
    assert len(prompts(agy, "codex_cli")) == before + 1 and page.get("person.said().length") == 2
    assert page.problems() == []
