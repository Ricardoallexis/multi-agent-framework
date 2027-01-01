# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T34: what a person wrote waits in its chat while they look at another section, «Stop» is the round button of the box, a
stopped or failed chat takes the next message, and every chat has one button to start over. The network and the clock are fakes."""
from __future__ import annotations

import json

import pytest

from multiagent.gui import STATIC_DIR
from test_orq_t71b import world  # noqa: F401  (the fixture is used by name)
from tests.test_chat_clear import AFTER_CLEAR
from tests.test_chat_context import context, finished, set_task
from tests.test_chat_switch import switch_scene
from tests.test_exa_t22b import scene as stop_scene
from tests.test_gui5_t70 import FOCUS
from tests.test_gui_executor_chat_tracking import scene as launch_scene
from tests.test_gui_executor_reopen import needs_node, scene as reopen_scene
from tests.test_gui9_single_session import SINGLE_PREVIEW_API, run_dom_node
from tests.test_ofa_t17 import kit
from tests.test_ux_t08 import run_node

JS = STATIC_DIR / "js"


# --- the text that was not sent ----------------------------------------------------------------------------------------

@needs_node
def test_the_text_is_kept_by_box_and_an_empty_one_is_forgotten():
    out = run_node(r"""
      const { keepText, keptText, chatKey, newChatKey } = await import(__KEPT__);
      const seen = { none: keptText(newChatKey()) };
      keepText(newChatKey(), "  a draft\n"); keepText(newChatKey("bakery"), "bread"); keepText(chatKey("x"), "go on");
      seen.three = [keptText(newChatKey()), keptText(newChatKey("bakery")), keptText(chatKey("x"))];
      keepText(newChatKey(), "   "); keepText(chatKey("x"), undefined);
      seen.after = [keptText(newChatKey()), keptText(newChatKey("bakery")), keptText(chatKey("x"))];
      console.log(JSON.stringify(seen));
    """.replace("__KEPT__", json.dumps((JS / "kept-text.js").as_uri())))
    assert out == {"none": "", "three": ["  a draft\n", "bread", "go on"], "after": ["", "bread", ""]}
    source = (JS / "kept-text.js").read_text(encoding="utf-8")
    assert "localStorage" not in source and "sessionStorage" not in source and "fetch" not in source      # memory only


@needs_node
def test_each_box_gives_back_its_own_text_after_looking_at_another_section():
    out = reopen_scene(r"""
      api.connections = [codex(50)];
      api.executors = codexOptions();
      api.routes["GET " + STATUS_PATH] = () => reply(doneOf(Date.now() - 10000, 5));
      const at = async (hash) => {                             // another section takes the screen, then the person comes back
        const root = await reopen(hash);
        await waitFor(() => Boolean(box(root)) && !box(root).disabled, "the box of " + hash);
        await pause(150);
        return root;
      };
      const first = await at("#new"); type(first, "A new idea"); await pause(150); render(null, first);
      const chat = await at("#new/exec/" + TASK_ID); const own = box(chat).value; type(chat, "And the footer?"); await pause(150); render(null, chat);
      const back = await at("#new"); const fresh = box(back).value; render(null, back);
      const again = await at("#new/exec/" + TASK_ID); const kept = box(again).value;
      type(again, ""); await pause(150); render(null, again);
      const last = await at("#new/exec/" + TASK_ID);
      console.log(JSON.stringify({ own, fresh, kept, emptied: box(last).value, writes: writes().length, problems: consoleProblems }));
      render(null, last);
    """)
    assert out == {"own": "", "fresh": "A new idea", "kept": "And the footer?", "emptied": "", "writes": 0, "problems": []}


@needs_node
def test_a_message_that_was_sent_never_comes_back_to_the_box():
    out = launch_scene(r"""
      const run = await launchAndHold({ appearsAt: 0 });
      render(null, run.root);                                   // the person leaves while the message is on its way
      thaw();
      location._hash = "#new";
      const root = await mount("en", "simple");
      await waitFor(() => Boolean(box(root)), "the box");
      await pause(200);
      console.log(JSON.stringify({ box: box(root).value, posts: launches().length }));
      render(null, root);
    """)
    assert out == {"box": "", "posts": 1}


@needs_node
def test_a_first_message_whose_card_was_open_comes_back_to_the_box():
    out = reopen_scene(r"""
      api.connections = [codex(95)];                            // little quota: the card asks before it sends
      api.executors = codexOptions();
      const root = await mount("en", "simple");
      await openExecutor(root, "codex_cli", "gpt-test");
      await ready(root, "Fix the page title");
      submit(root);
      await waitFor(() => box(root).disabled || !box(root).value, "the card");
      await pause(150);
      render(null, root);
      const back = await mount("en", "simple");
      await waitFor(() => Boolean(box(back)) && box(back).value !== "", "the text");
      console.log(JSON.stringify({ box: box(back).value, posts: launches().length }));
      render(null, back);
    """)
    assert out == {"box": "Fix the page title", "posts": 0}


@needs_node
def test_the_text_of_an_open_card_moves_once_to_the_box_of_a_new_chat():
    out = run_node(r"""
      const { CARD_KEY, keepText, keptText, newChatKey, takeNewText } = await import(__KEPT__);
      keepText(CARD_KEY, "Fix the title"); keepText(newChatKey("bakery"), "bread");
      const seen = [takeNewText("bakery"), keptText(CARD_KEY), takeNewText(), keptText(CARD_KEY), takeNewText()];
      keepText(newChatKey(), "Newer"); keepText(CARD_KEY, "Older");
      seen.push(takeNewText(), keptText(CARD_KEY));
      console.log(JSON.stringify(seen));
    """.replace("__KEPT__", json.dumps((JS / "kept-text.js").as_uri())))
    assert out == ["bread", "Fix the title", "Fix the title", "", "Fix the title", "Newer", ""]


@needs_node
def test_a_card_left_open_gives_its_text_back_after_looking_at_a_run():
    out = reopen_scene(r"""
      api.connections = [codex(95)];
      api.executors = codexOptions();
      const root = await mount("en", "simple");
      await openExecutor(root, "codex_cli", "gpt-test");
      await ready(root, "Fix the page title");
      submit(root);
      await waitFor(() => box(root).disabled || !box(root).value, "the card");
      await pause(150);
      location.hash = "#new/run/run-1";                         // the same screen, which shows a run meanwhile
      await waitFor(() => !byClass(root, "ns-single"), "the run");
      location.hash = "#new";
      await waitFor(() => Boolean(box(root)) && box(root).value !== "", "the text");
      console.log(JSON.stringify({ box: box(root).value, posts: launches().length }));
      render(null, root);
    """)
    assert out == {"box": "Fix the page title", "posts": 0}


@needs_node
def test_a_session_with_a_model_empties_its_box_when_it_launches_and_takes_the_command():
    out = run_dom_node(r"""
      const { render, html, useState } = await import(__PREACT__);
      const { SingleSession } = await import(__NEW__);
      __API__
      const root = document.createElement("div");
      const connections = { connections: [{ id: "ollama", enabled: true, available: true }, { id: "gemini", enabled: true, available: true }] };
      let shown = "";
      const Page = () => {
        const [task, setTask] = useState("/");
        shown = task;
        return html`<${SingleSession} token="fake" mock=${true} connections=${connections} task=${task} onTaskChange=${setTask} project=""
          projects=${[]} onProject=${() => {}} onMode=${() => {}} onForm=${() => {}} initialProvider="gemini" />`;
      };
      render(html`<${Page} />`, root);
      const send = () => { const form = byClass(root, "ns-composer"); form.emit("submit", { target: form }); };
      const write = (value) => { const node = byId(root, "ns-composer-input"); node.value = value; node.emit("input", { target: node, currentTarget: node }); };
      const button = (text) => allElements(root).find((node) => node.localName === "button" && node.textContent.trim() === text);
      await waitUntil(() => byId(root, "ns-single-model")?.value === "cloud_fast", 5000, "the model");
      const seen = { command: byClass(root, "ns-slash").textContent, checks: calls.length };
      send(); await waitUntil(() => shown === "", 5000, "the empty box");
      write("/limpiar"); await pause(); send(); await waitUntil(() => shown === "", 5000, "the empty box again");
      seen.sent = calls.length - seen.checks;
      write("A real task"); await waitUntil(() => !byClass(root, "ns-send").disabled, 5000, "the arrow"); send();
      await waitUntil(() => Boolean(button("Lanzar")), 5000, "the review");
      const tick = allElements(byClass(root, "ns-confirm")).filter((node) => node.localName === "input" && node.type === "checkbox");
      for (const node of tick) { node.checked = true; node.emit("change", { target: node, currentTarget: node }); await pause(); }
      await waitUntil(() => !button("Lanzar").disabled, 5000, "the launch"); click(button("Lanzar"));
      await waitUntil(() => shown === "", 5000, "the box after the launch");
      seen.runs = calls.filter((call) => call.path === "/gui/api/runs").length;
      console.log(JSON.stringify(seen));
    """.replace("__PREACT__", json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri()))
       .replace("__NEW__", json.dumps((JS / "new-session.js").as_uri())).replace("__API__", SINGLE_PREVIEW_API))
    assert out["command"].startswith("/clear") and out["sent"] == 0 and out["runs"] == 1


@needs_node
def test_a_clean_chat_takes_the_text_with_it_and_the_old_chat_does_not_keep_a_copy():
    out = reopen_scene(AFTER_CLEAR + r"""
      api.connections = [codex(50)];
      api.executors = codexOptions();
      api.routes["GET " + STATUS_PATH] = () => reply(doneOf(Date.now() - 10000, 5));
      const root = await reopen("#new/exec/" + TASK_ID);
      await waitFor(() => Boolean(box(root)) && !box(root).disabled, "the chat");
      type(root, "An unsent text");
      await pause(150);
      await clearFromMenu(root);
      const clean = box(root).value;
      location.hash = "#new/exec/" + TASK_ID;
      await waitFor(() => Boolean(byClass(root, "ns-executor-response")) && !box(root).disabled, "the old chat");
      await pause(150);
      console.log(JSON.stringify({ clean, old: box(root).value }));
      render(null, root);
    """)
    assert out == {"clean": "An unsent text", "old": ""}


@needs_node
def test_the_text_of_a_new_chat_waits_while_the_person_looks_at_a_run():
    # The address of a run is the same section as «#new»: the screen stays mounted and only the run comes and goes.
    out = kit(r"""
      const before = answer;
      answer = (call, options) => (/run-1/.test(call.path) ? reply({ detail: { code: "not_found", message: "x", details: {} } }, 404) : before(call, options));
      mount("#new", { mode: "advanced" });
      await waitUntil(() => Boolean(box()) && !box().disabled, 5000, "the box");
      type("Una idea nueva"); await pause(60);
      location.hash = "#new/run/run-1"; await waitUntil(() => box()?.value !== "Una idea nueva", 5000, "the run"); await pause(60);
      location.hash = "#new"; await waitUntil(() => Boolean(box()), 5000, "the box again"); await pause(60);
      const back = box().value;
      mount("#new/run/run-1", { mode: "advanced" }); await pause(100);
      location.hash = "#new"; await waitUntil(() => Boolean(box()?.value), 5000, "the text after opening at a run");
      console.log(JSON.stringify({ back, again: box().value }));
    """)
    assert out == {"back": "Una idea nueva", "again": "Una idea nueva"}


@needs_node
def test_an_office_keeps_the_answer_that_was_not_sent_and_not_the_one_that_was():
    out = kit(r"""
      await open();
      await send("Hola"); await free(); await pause(60);
      mount("#apps"); mount("#new/office/bakery"); await waitUntil(() => Boolean(box()) && !box().disabled, 5000, "the office");
      const sent = box().value;
      await send("Hola"); await free(); await pause(60);
      type("Que sea sin gluten"); await pause(60);
      mount("#new/office/bakery"); await waitUntil(() => Boolean(box()) && !box().disabled, 5000, "the office again"); await pause(60);
      console.log(JSON.stringify({ sent, kept: box().value }));
    """)
    assert out == {"sent": "", "kept": "Que sea sin gluten"}


# --- «Stop» ------------------------------------------------------------------------------------------------------------

@needs_node
def test_stop_is_the_round_button_of_the_box_and_its_question_closes_with_esc():
    out = stop_scene(r"""
      const root = await reopen("#new/exec/" + TASK_ID, { lang: "en" });
      await waitFor(() => Boolean(stopButton(root, "Stop")), "the stop button");
      const button = stopButton(root, "Stop");
      const inside = (name) => { for (let at = button; at; at = at.parentNode) if (at.getAttribute && hasClass(at, name)) return true; return false; };
      const seen = { round: hasClass(button, "ns-send"), title: button.getAttribute("title"), composer: inside("ns-composer"), bubble: inside("ns-track"),
        arrows: allByClass(root, "ns-send").length, closed: button.getAttribute("aria-expanded"), mark: Boolean(byClass(button, "ns-stop-mark")) };
      click(button);
      await waitFor(() => Boolean(confirmBox(root)), "the question");
      seen.open = button.getAttribute("aria-expanded");
      byClass(root, "ns-stop-round").emit("keydown", { key: "Escape" });
      await waitFor(() => !confirmBox(root), "the question closed");
      seen.posts = stopPosts().length;
      seen.still = Boolean(stopButton(root, "Stop"));
      console.log(JSON.stringify(seen));
      render(null, root);
    """)
    assert out == {"round": True, "title": "Stop", "composer": True, "bubble": False, "arrows": 1, "closed": "false", "mark": True,
                   "open": "true", "posts": 0, "still": True}


@needs_node
def test_after_a_confirmed_stop_the_focus_ends_in_the_box():
    out = stop_scene(FOCUS + r"""
      const root = shownRoot = await reopen("#new/exec/" + TASK_ID, { lang: "en" });
      await waitFor(() => Boolean(stopButton(root, "Stop")), "the stop button");
      stopButton(root, "Stop").focus(); click(stopButton(root, "Stop"));
      await waitFor(() => Boolean(confirmBox(root)) && document.activeElement?.textContent === "Yes, stop", "the focus on the answer");
      api.routes["GET " + STATUS_PATH] = () => reply(statusOf(Date.now() - 60000, { state: "paused", status: "paused",
        attempts: [{ attempt: 1, outcome: "cancelled", created_at: iso(Date.now() - 1000) }] }));
      click(document.activeElement);
      await waitFor(() => !byClass(root, "ns-stop-round") && !box(root).disabled, "the open box");
      await waitFor(() => document.activeElement === box(root), "the focus in the box");     // an effect: Preact runs it up to 100 ms after the draw
      console.log(JSON.stringify({ box: document.activeElement === box(root), posts: stopPosts().length }));
      render(null, root);
    """)
    assert out == {"box": True, "posts": 1}


# --- the next message of a chat that was stopped or that failed --------------------------------------------------------

STOPPED = r"""
  const ended = (state, outcome) => statusOf(Date.now() - 60000, { state, status: state,
    attempts: [{ attempt: 1, outcome, created_at: iso(Date.now() - 30000) }] },
    { turns: [{ by: "person", text: "Fix the page title", at: iso(Date.now() - 60000) }] });
  const stoppedChat = async (state = "paused", outcome = "cancelled", mode = "simple") => {
    api.routes["GET " + STATUS_PATH] = () => reply(ended(state, outcome));
    const root = await reopen("#new/exec/" + TASK_ID, { lang: "en", mode });
    await waitUntil(() => Boolean(box(root)) && Boolean(byClass(root, "ns-track")), 5000, "the chat");
    await pause(150);
    return root;
  };
  const sendNext = async (root, text) => { type(root, text); await waitUntil(() => !byClass(root, "ns-send").disabled, 5000, "the arrow"); submit(root); };
"""


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
@pytest.mark.parametrize("state, outcome, line", [("paused", "cancelled", "Stopped"), ("failed", "failed", None)])
def test_the_next_message_goes_on_with_the_same_app_and_the_whole_chat(state, outcome, line, mode):
    out = switch_scene(r"""
      onContext(() => reply(contextOf({ state: __STATE__, previous_chat_max: 24000 })), "codex_cli", "gpt-test");
      const root = await stoppedChat(__STATE__, __OUTCOME__, __MODE__);
      const seen = { disabled: box(root).disabled, line: byClass(root, "ns-track").textContent, text: root.textContent };
      await sendNext(root, "Now go on");
      await waitUntil(() => launches().length === 1, 5000, "the launch");
      await pause(150);
      const body = launches()[0].body;
      console.log(JSON.stringify({ ...seen, body, hash: location.hash, id: "#new/exec/gui-executor-" + body.launch_ref, task: TASK_ID,
        card: Boolean(sw(root)), box: box(root)?.value ?? null }));
      render(null, root);
    """.replace("__STATE__", json.dumps(state)).replace("__OUTCOME__", json.dumps(outcome)).replace("__MODE__", json.dumps(mode)), before=STOPPED)
    assert out["disabled"] is False                              # the person can always write
    if line:
        assert line in out["line"] and "failed" not in out["text"].lower()
    body = out["body"]
    assert body["executor_id"] == "codex_cli" and body["model"] == "gpt-test" and body["effort"] == "high"
    assert body["task"] == "Now go on" and "follow_up_of" not in body
    assert body["previous_chat"] == {"task_id": out["task"], "mode": "full", "text": "Person: Fix the page title\nCodex: Done",
                                     "expected_revision": 7}
    assert out["hash"] == out["id"] and out["card"] is False and out["box"] in ("", None)


@needs_node
def test_two_presses_before_the_next_draw_are_one_message_and_the_fresh_chat_waits():
    out = switch_scene(r"""
      const late = gated(() => reply(contextOf({ state: "paused", previous_chat_max: 24000 })));
      onContext(late, "codex_cli", "gpt-test");
      const root = await stoppedChat();
      type(root, "Now go on"); await waitUntil(() => !byClass(root, "ns-send").disabled, 5000, "the arrow");
      submit(root); submit(root);
      await pause(100);
      const waiting = { fresh: byClass(root, "ns-fresh-chat").disabled, reads: contextReads().length, card: Boolean(sw(root)) };
      late.release();
      await waitUntil(() => launches().length > 0, 5000, "the launch");
      await pause(200);
      console.log(JSON.stringify({ ...waiting, posts: launches().length, mode: launches()[0].body.previous_chat.mode }));
      render(null, root);
    """, before=STOPPED)
    assert out == {"fresh": True, "reads": 1, "card": False, "posts": 1, "mode": "full"}


@needs_node
def test_a_limit_the_server_answers_with_says_when_it_ends_and_what_else_can_be_used():
    out = switch_scene(r"""
      onContext(() => reply(contextOf({ state: "paused", previous_chat_max: 24000 })), "codex_cli", "gpt-test");
      api.routes["POST /gui/api/executors/launch"] = () => reply({ detail: { code: "limit_reached", message: "Limit", details: {
        limit: { code: "limit_reached", target: "codex_cli", resets_at: new Date(Date.now() + 3600000).toISOString(), suggestions: [] } } } }, 409);
      const root = await stoppedChat();
      await sendNext(root, "Now go on");
      await waitUntil(() => Boolean(sw(root)) && Boolean(byClass(root, "ns-limit-actions")), 5000, "the notice of the limit");
      console.log(JSON.stringify({ message: message(root), notice: byClass(root, "ns-limit-actions").parentNode.textContent }));
      render(null, root);
    """, before=STOPPED)
    assert out["message"] == "Now go on" and out["notice"].startswith("Usage limit reached · resets at")


@needs_node
def test_a_chat_that_cannot_be_read_leaves_the_card_with_the_text_and_sends_nothing():
    out = switch_scene(r"""
      onContext(refuseWith("internal", 500), "codex_cli", "gpt-test");
      const root = await stoppedChat();
      await sendNext(root, "Now go on");
      await waitUntil(() => Boolean(sw(root)) && sw(root).getAttribute("aria-busy") === "false" && Boolean(byId(root, "ns-switch-message")), 5000, "the card");
      await pause(150);
      console.log(JSON.stringify({ message: message(root), posts: launches().length, again: Boolean(again(root)) }));
      render(null, root);
    """, before=STOPPED)
    assert out == {"message": "Now go on", "posts": 0, "again": True}


@needs_node
@pytest.mark.parametrize("app, shown, blocked", [
    ("refuseWith('internal', 500)", "It was not possible to read whether Codex can start", False),
    ("() => reply({ connections: [{ ...codexRow, available: false, reason: 'quota_paused' }] })", "Codex cannot start now. Usage limit reached", True),
    ("() => reply({ connections: [{ ...codexRow, enabled: false, available: false, reason: 'disabled' }] })", "Codex cannot start now.", True),
])
def test_an_app_that_cannot_start_or_was_not_read_leaves_the_card_and_sends_nothing(app, shown, blocked):
    out = switch_scene(r"""
      onContext(() => reply(contextOf({ state: "paused", previous_chat_max: 24000 })), "codex_cli", "gpt-test");
      const root = await stoppedChat();
      api.routes["GET /gui/api/connections"] = __APP__;
      await sendNext(root, "Now go on");
      await waitUntil(() => Boolean(sw(root)) && sw(root).getAttribute("aria-busy") === "false" && Boolean(byId(root, "ns-switch-message")), 5000, "the card");
      await pause(150);
      const shownCard = sw(root);
      const seen = { message: message(root), posts: launches().length, again: Boolean(again(root)), send: buttonNamed(root, "Send to Codex").disabled,
        problem: byClass(shownCard, "ns-switch-problem").textContent, title: byClass(shownCard, "ns-switch-title").textContent, text: shownCard.textContent };
      api.routes["GET /gui/api/connections"] = () => reply({ connections: [codexRow] });
      click(again(root));                                       // it can start again: the card sends with one press
      await waitUntil(() => sw(root)?.getAttribute("aria-busy") === "false" && !byClass(sw(root), "ns-switch-problem"), 5000, "the card read again");
      click(buttonNamed(root, "Send to Codex"));
      await waitUntil(() => launches().length === 1, 5000, "the launch");
      console.log(JSON.stringify({ ...seen, task: launches()[0].body.task }));
      render(null, root);
    """.replace("__APP__", app), before=STOPPED)
    assert out["message"] == "Now go on" and out["posts"] == 0 and out["again"] is True and out["task"] == "Now go on"
    assert out["problem"].startswith(shown) and out["send"] is blocked
    assert out["title"] == "Continue with Codex" and "another" not in out["title"]          # the same app and the same model
    assert "Codex goes on in a new chat" in out["text"] and "new model" not in out["text"]


@pytest.mark.parametrize("state", ["paused", "failed"])
def test_the_server_gives_the_whole_chat_of_a_work_that_ended_without_an_answer(world, state):  # noqa: F811
    finished(world, objective="Fix the page title")
    set_task(world, state=state)
    data = context(world, executor_id="codex_cli").json()
    assert data["can_switch"] == {"ok": True, "reason": None}
    assert "Fix the page title" in data["full"]["text"] and "Fix the page title" in data["summary"]["text"]


# --- «/clear» and «Fresh chat» -----------------------------------------------------------------------------------------

@needs_node
def test_a_slash_names_the_command_that_it_begins():
    out = run_node(r"""
      const { slashCommand } = await import(__MODEL__);
      console.log(JSON.stringify(["/", "/c", " /CLEAR ", "/lim", "/x", "and/or", "", "/clear now"].map((text) => slashCommand(text))));
    """.replace("__MODEL__", json.dumps((JS / "chat-switch-model.js").as_uri())))
    assert out == ["/clear", "/clear", "/clear", "/limpiar", "", "", "", ""]


@needs_node
@pytest.mark.parametrize("how", ["enter", "click"])
def test_the_command_shown_for_a_slash_empties_the_chat_with_the_app(how):
    out = reopen_scene(r"""
      api.connections = [codex(50)];
      api.executors = codexOptions();
      api.routes["GET " + STATUS_PATH] = () => reply(doneOf(Date.now() - 10000, 5));
      const root = await reopen("#new/exec/" + TASK_ID);
      await waitFor(() => Boolean(box(root)) && !box(root).disabled, "the chat");
      const none = Boolean(byClass(root, "ns-slash"));
      type(root, "/");
      await waitFor(() => Boolean(byClass(root, "ns-slash")), "the command");
      const shown = byClass(root, "ns-slash").textContent;
      if (__HOW__ === "enter") enter(root); else click(byClass(root, "ns-slash"));
      await waitFor(() => location.hash === "#new" && Boolean(byClass(root, "ns-cleared-notice")), "the clean chat");
      await pause(150);
      const clean = box(root).value;
      location.hash = "#new/exec/" + TASK_ID;                   // the command does not wait in the old chat
      await waitFor(() => Boolean(byClass(root, "ns-executor-response")) && !box(root).disabled, "the old chat");
      console.log(JSON.stringify({ none, shown, box: clean, old: box(root).value, writes: writes().length }));
      render(null, root);
    """.replace("__HOW__", json.dumps(how)))
    assert out["none"] is False and out["shown"].startswith("/clear")
    assert out["box"] == "" and out["old"] == "" and out["writes"] == 0


@needs_node
@pytest.mark.parametrize("how", ["button", "/clear", "/limpiar"])
def test_an_office_starts_over_from_its_button_or_the_command_and_asks_nobody(how):
    out = kit(r"""
      await open();
      await send("Hola"); await free(); await pause(60);
      const before = { asked: posts("/gui/api/new-session/interpret").length, said: said().length };
      if (__HOW__ === "button") { click(named(t("chat_switch.plus_clear"))); }
      else await send(__HOW__);
      await waitUntil(() => said().length < before.said, 5000, "the clean chat");
      await pause(120);
      console.log(JSON.stringify({ before, after: said().length, asked: posts("/gui/api/new-session/interpret").length, box: box().value,
        office: Boolean(byClass("ns-office-chat")) }));
    """.replace("__HOW__", json.dumps(how)))
    assert out["before"]["said"] >= 1 and out["after"] < out["before"]["said"]
    assert out["asked"] == out["before"]["asked"] and out["box"] == "" and out["office"] is True


# --- the words of the answer and of the working line -------------------------------------------------------------------

@needs_node
def test_without_a_folder_the_app_reads_your_message_and_with_one_it_reads_files():
    out = run_node(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      setLanguage("en");
      const now = Date.now();
      const line = (folder) => m.executorTrackLine({ task: { state: "running", attempts: [] }, clickedAt: now - 9000, now, folder,
        progress: { step: "reading", tokens_in: 0, tokens_out: 0, at: new Date(now - 1000).toISOString() } }).text;
      console.log(JSON.stringify([line(false), line(true), line(undefined)]));
    """.replace("__MODEL__", json.dumps((JS / "new-session-model.js").as_uri())))
    assert out == ["Working · Reading your message", "Working · Reading files", "Working · Reading files"]


def test_the_note_of_the_questions_forbids_invented_offers():
    from multiagent.executors import questions
    text = " ".join(value for name, value in vars(questions).items() if name.isupper() and isinstance(value, str)).lower()
    assert "price" in text and "promise" in text
