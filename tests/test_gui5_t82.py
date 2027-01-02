# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T82: «Fresh chat» takes along what was written in the card of another app, and a decision that another window made first
says why the click did nothing.

The real code of the page runs on the fake page; the runs are what the real server answers. Nothing here launches an app."""
from __future__ import annotations

import json

import pytest

from test_ofa_t15 import approved, waiting, world  # noqa: F401
from tests.test_chat_switch import SEND_AND_HOLD, switch_scene
from tests.test_gui5_t81 import RETURNED, review_scene
from tests.test_gui9_launch import needs_node
from tests.test_ux_t34 import STOPPED
from tests.test_ux_t39 import job_views, screens

# -------- «Fresh chat» with the card of another app open --------

# `clean`: the box of the new chat; `old`: what the chat that was left still has.
LEAVE = r"""
      const chat = location.hash;
      await freshChat(root);
      await pause(50);
      const clean = box(root).value;
      location.hash = chat;
      await waitUntil(() => location.hash === chat && Boolean(byClass(root, "ns-track")) && Boolean(box(root)), 5000, "the chat that was left");
      await pause(150);
      console.log(JSON.stringify({ clean, old: box(root).value, notice: Boolean(back(root)), posts: launches().length }));
      render(null, root);
      process.exit(0);
"""


@needs_node
@pytest.mark.parametrize("sent", [True, False], ids=["refused", "never-sent"])
@pytest.mark.parametrize("first", ["", "Finish the header"], ids=["empty-box", "from-the-box"])
def test_fresh_chat_takes_the_message_of_the_open_card_once(sent, first):
    """Opened with the text of the box, the card has the newer words: the older ones do not go too."""
    out = switch_scene(RETURNED + r"""
      api.routes["POST /gui/api/executors/launch"] = () => refuse(409, "executor_paused");
      const root = await open({ lang: "en", mode: "simple" });
      if (__FIRST__) await write(root, __FIRST__);
      await openCard(root);
      await put(root, "ns-switch-message", "Finish the footer");
      if (__SENT__) {
        click(sendCard(root));
        await waitUntil(() => problems(root).length > 0 && !sendCard(root).disabled, 5000, "the refusal in the card");
      }
    """.replace("__FIRST__", json.dumps(first)).replace("__SENT__", json.dumps(sent)) + LEAVE)
    assert out == {"clean": "Finish the footer", "old": "", "notice": False, "posts": int(sent)}


@needs_node
def test_fresh_chat_takes_the_message_of_the_box_that_the_card_did_not_change():
    out = switch_scene(RETURNED + r"""
      const root = await open({ lang: "en", mode: "simple" });
      await write(root, "Finish the header");
      await openCard(root);
    """ + LEAVE)
    assert out["clean"] == "Finish the header" and out["old"] == ""


@needs_node
@pytest.mark.parametrize("edit", [True, False], ids=["edited", "as-it-was"])
def test_fresh_chat_takes_a_long_message_of_a_card_opened_twice_and_the_other_words_of_the_box(edit):
    """Over the 500 characters of a follow-up, the card keeps its text when it is closed, and the box can have other words."""
    long = "Write the whole help page for the shop. " * 15
    out = switch_scene(RETURNED + r"""
      const root = await open({ lang: "en", mode: "simple" });
      await openCard(root);
      await put(root, "ns-switch-message", __LONG__);
      await escape(root);
      await write(root, "Other words");
      await openCard(root);
      if (__EDIT__) await put(root, "ns-switch-message", __LONG__ + "And the prices.");
    """.replace("__LONG__", json.dumps(long)).replace("__EDIT__", json.dumps(edit)) + LEAVE)
    assert out["clean"] == long + ("And the prices." if edit else "") + "\n\nOther words"


@needs_node
@pytest.mark.parametrize("own", ["", "Finish the footer"], ids=["only-the-page", "and-the-person"])
def test_fresh_chat_never_takes_the_request_that_the_page_wrote(own):
    out = switch_scene(RETURNED + r"""
      const root = await open({ lang: "en", mode: "advanced" });
      author.sessions = true;
      await openCard(root);
      if (__OWN__) await put(root, "ns-switch-message", __OWN__);
      click(buttonNamed(root, "Ask Codex for a better summary (uses one Codex turn)"));
      await waitUntil(() => !sw(root) && Boolean(box(root)), 5000, "the box");
      if (!box(root).value.startsWith("Summarize this chat")) throw new Error("the request is not in the box");
      await openCard(root);
    """.replace("__OWN__", json.dumps(own)) + LEAVE, before=r"""
      const readable = statusNow;
      api.routes["GET " + STATUS_PATH] = () => {
        const status = readable();
        status.task.sessions = [{ session_id: "s1", executor_id: "codex_cli", readable: true }];
        return reply(status);
      };
    """)
    assert out["clean"] == own


@needs_node
@pytest.mark.parametrize("edit", [True, False], ids=["edited", "as-it-was"])
def test_fresh_chat_takes_once_the_message_that_could_not_go_on_with_a_stopped_chat(edit):
    """The card opens with the text of the box without its outer spaces: it is the same message."""
    out = switch_scene(RETURNED + r"""
      onContext(() => reply(contextOf({ state: "paused", previous_chat_max: 24000 })), "codex_cli", "gpt-test");
      api.routes["POST /gui/api/executors/launch"] = () => refuse(409, "executor_busy");
      const root = await stoppedChat();
      await sendNext(root, "Now go on \n");
      await waitUntil(() => Boolean(sw(root)) && problems(root).length > 0, 5000, "the refusal in the card");
      if (__EDIT__) await put(root, "ns-switch-message", "Now go on, please");
      await waitUntil(() => !byClass(root, "ns-fresh-chat").disabled, 5000, "«Fresh chat»");
    """.replace("__EDIT__", json.dumps(edit)) + LEAVE, before=STOPPED)
    assert out["clean"].strip() == ("Now go on, please" if edit else "Now go on") and out["old"] == ""


@needs_node
def test_fresh_chat_still_leaves_the_message_that_the_card_is_sending():
    """It comes back by itself if it does not arrive, so it is never in two places."""
    out = switch_scene(RETURNED + SEND_AND_HOLD + r"""
      await freshChat(root);
      const clean = box(root).value;
      release(refuse(409, "executor_paused"));
      await soon(() => back(root));
      console.log(JSON.stringify({ clean, box: box(root).value, told: back_(root).text.includes("Finish the footer") }));
      render(null, root);
    """)
    assert out == {"clean": "", "box": "", "told": True}


@needs_node
@pytest.mark.parametrize("edit", [True, False], ids=["edited", "as-it-was"])
def test_fresh_chat_takes_the_words_of_an_open_card_while_the_chat_sends_something_else(edit):
    """Only the message that is being sent stays behind, and here the card is not what is being sent."""
    out = switch_scene(RETURNED + r"""
      onContext(() => reply(contextOf({ state: "needs_changes" })));
      const root = await open({ lang: "en", mode: "simple" });
      await waitUntil(() => Boolean(byClass(root, "ns-follow-resume")), 5000, "the offer of a new session");
      await openCard(root);
      const seed = message(root);
      if (__EDIT__) await put(root, "ns-switch-message", "Now check the links and write the footer");
      const held = hold();
      click(buttonNamed(root, t("new_session.follow_up_new_session")));
      await waitUntil(() => Boolean(held.free), 5000, "the message of the chat on its way");
      await freshChat(root);
      await pause(50);
      console.log(JSON.stringify({ seed, sent: launches().map((call) => call.body.task), clean: box(root).value }));
      render(null, root);
      process.exit(0);
    """.replace("__EDIT__", json.dumps(edit)), before=r"""
      const readable = statusNow;
      api.routes["GET " + STATUS_PATH] = () => {
        const status = readable();
        status.task.state = status.task.status = "needs_changes";
        status.turns = [{ by: "person", text: "Fix the page title" }, { by: "app", attempt: 1, outcome: "submitted", summary: "Done." },
          { by: "person", text: "Now check the links" }];
        return reply(status);
      };
    """)
    assert out["seed"] == "Now check the links" and out["sent"] == ["Now check the links"]
    assert out["clean"] == ("Now check the links and write the footer" if edit else "")


# -------- «Runs»: another window decided first --------

GONE = "This action is no longer available."
CLEARED = "The run moved on, so what you wrote here was cleared. Look at how it is now."

# `W.now` is the run as the other window left it.
LOOK = r"""
      const id = W.runs[0].id, changed = W.now;
      const button = (name) => allElements(page).find((node) => node.localName === "button" && words(node).trim() === name);
      const state = () => words(byClass(page, "status-line"));
      const alerts = () => allElements(page).filter((node) => node.getAttribute?.("role") === "alert")
        .map((node) => words(node).trim());
      const said = () => allByClass(page, "message").map((node) => words(node).trim());
      const at = (test) => allElements(page).findIndex(test);
      const cardFirst = () => at((node) => node.id === "human-actions-title")
        < at((node) => node.getAttribute?.("role") === "tablist");
      const moved = () => { W.runs = [changed[0], ...W.runs.slice(1)]; W.views[id] = changed[1]; };
"""

# `order`: whether the page sees the other window's decision after the refusal of the click or before.
DECIDE = LOOK + r"""
      let refusal = null;
      for (const action of ["approve", "reject", "changes", "cancel"]) {
        W.routes["POST /gui/api/runs/" + id + "/" + action] = () => new Promise((resolve) => {
          refusal = () => resolve(refuse(409, "invalid_state"));
        });
      }
      __BEFORE__
      const page = await runsPage(id);
      const before = { state: state(), said: said(), first: cardFirst() };
      const text = () => byId(page, "changes-feedback");
      if (__WRITTEN__) { put(text(), __WRITTEN__); await settled(); }
      for (const name of __CLICKS__) { click(button(name)); await settled(); }
      if (!refusal) { text().parentNode.emit("submit"); await settled(); }
      await waitUntil(() => Boolean(refusal), 5000, "the decision sent");
      moved();
      if (__ORDER__ === "page-first") {
        every(10000).forEach((item) => item.run());
        await waitUntil(() => state().includes(__STATE__), 5000, "the run seen before the answer");
      }
      refusal();
      await waitUntil(() => state().includes(__STATE__) && !said().includes("Sending…"), 5000, "the run as it is now");
      await settled();
      const after = { said: said(), alerts: alerts(), first: cardFirst(), approve: Boolean(button("Approve")) };
"""


def decided_first(world, now: str, *, clicks=("Approve",), written="", order="answer-first", before="",  # noqa: F811
                  then="", others=(), steps=DECIDE) -> dict:
    run_id = waiting(world)
    assert approved(world, run_id, {"executor_id": "claude_cli"})[0].json()["reason"] == ""
    row, view = job_views(world, run_id)
    if now == "finished":
        world.services.runs.approve(run_id)
    else:
        world.services.runs.request_changes(run_id, "Shorter")
        assert world.services.runs._bundle_runtime("pilot-office__writing").worker.process_once()
    steps = steps.replace("__BEFORE__", before)
    for name, value in {"WRITTEN": written, "CLICKS": list(clicks), "ORDER": order,
                        "STATE": "Complete" if now == "finished" else "Waiting for your decision"}.items():
        steps = steps.replace(f"__{name}__", json.dumps(value))
    return screens(steps + then + r"""
      console.log(JSON.stringify({ before, after, ...(typeof more === "undefined" ? {} : more) }));
      close(page);
    """, lang="en", runs=[row, *(item[0] for item in others)], now=job_views(world, run_id),
                   views={run_id: view, **{item[0]["id"]: item[1] for item in others}})


CLICKS = {"approve": {}, "reject": {"clicks": ("Reject", "Reject run")}, "changes": {"clicks": (), "written": "Name the source"}}


@needs_node
@pytest.mark.parametrize("order", ["answer-first", "page-first"])
@pytest.mark.parametrize("action", ["approve", "reject"])
def test_the_person_reads_why_the_click_did_nothing_when_another_window_finished_the_run(world, action, order):  # noqa: F811
    out = decided_first(world, "finished", order=order, **CLICKS[action])
    assert "Waiting for your review" in out["before"]["state"] and out["before"]["said"] == [] and out["before"]["first"] is True
    assert out["after"] == {"said": [GONE], "alerts": [GONE], "first": True, "approve": False}      # where the person was looking


@needs_node
@pytest.mark.parametrize("now", ["finished", "other-wait"])
def test_a_correction_refused_says_why_and_that_its_words_were_cleared(world, now):  # noqa: F811
    out = decided_first(world, now, **CLICKS["changes"])
    assert out["before"]["said"] == [] and out["after"]["said"] == out["after"]["alerts"] == [GONE + " " + CLEARED]


@needs_node
@pytest.mark.parametrize("action", ["approve", "reject"])
def test_the_reason_stays_when_the_run_waits_for_something_else(world, action):  # noqa: F811
    out = decided_first(world, "other-wait", **CLICKS[action])
    assert out["after"] == {"said": [GONE], "alerts": [GONE], "first": True, "approve": False}


@needs_node
def test_a_cancellation_refused_while_the_app_worked_says_why_too(world):  # noqa: F811
    """With nothing to decide the card is after the result, and the click does not move it."""
    out = decided_first(world, "finished", clicks=("Cancel run", "Cancel run"),
                        before="Object.assign(W.views[id], { status: 'running', waiting: null });")
    assert out["before"]["first"] is False
    assert out["after"] == {"said": [GONE], "alerts": [GONE], "first": False, "approve": False}


@needs_node
def test_the_reason_goes_with_its_run(world):  # noqa: F811
    other = waiting(world)
    world.services.runs.cancel(other)
    out = decided_first(world, "finished", others=[job_views(world, other)], then=r"""
      every(10000).forEach((item) => item.run()); await settled();
      const more = { later: said() };                  // the page read the run again: the reason is still there, once
      click(allElements(byClass(page, "run-list")).filter((node) => node.localName === "button")[1]);
      await waitUntil(() => Boolean(byId(page, "run-title")) && !state().includes("Complete"), 5000, "the other run");
      await settled();
      Object.assign(more, { other: said(), first: cardFirst() });
    """)
    assert out["later"] == [GONE]
    assert out["other"] == [] and out["first"] is False                    # nothing to decide there: its card goes after the result


@needs_node
@pytest.mark.parametrize("failure", ['Promise.reject(new TypeError("Failed to fetch"))', 'refuse(503, "database_busy")'],
                         ids=["no-answer", "busy"])
@pytest.mark.parametrize("written", ["", "Name the source"], ids=["approve", "changes"])
def test_a_click_that_failed_for_another_reason_says_so_only_while_the_run_still_waits(world, failure, written):  # noqa: F811
    """«The database is busy» explains nothing on top of a run that is already complete."""
    out = decided_first(world, "finished", written=written, steps=LOOK + r"""
      const look = () => ({ said: said(), first: cardFirst() });
      const poll = async () => { every(10000).forEach((item) => item.run()); await settled(); };
      for (const action of ["approve", "changes"]) W.routes["POST /gui/api/runs/" + id + "/" + action] = () => __FAILURE__;
      const page = await runsPage(id);
      if (__WRITTEN__) {
        put(byId(page, "changes-feedback"), __WRITTEN__); await settled();
        byId(page, "changes-feedback").parentNode.emit("submit");
      } else click(button("Approve"));
      await waitUntil(() => said().length > 0 && !said().includes("Sending…"), 5000, "the failure");
      const before = look();
      await poll();
      const more = { same: look() };                   // read again, and the run still waits
      moved();
      await poll();
      await waitUntil(() => state().includes("Complete"), 5000, "the run as it is now");
      await settled();
      const after = look();
    """.replace("__FAILURE__", failure))
    assert len(out["before"]["said"]) == 1 and out["before"]["first"] is True and out["same"] == out["before"]
    assert out["after"] == ({"said": [CLEARED], "first": True} if written else {"said": [], "first": False})


@needs_node
def test_the_next_action_takes_the_place_of_the_reason():
    """The reason is said once: with the next words cleared, only what happened to them is told."""
    out = review_scene(r"""
      const { root, show } = start("simple");
      const said = () => allElements(root).filter((node) => hasClass(node, "message"))
        .map((node) => [node.getAttribute("role"), node.textContent.trim()]);
      const submit = async () => { allElements(root).find((node) => node.localName === "form").emit("submit"); await drawn(); };
      api.routes["POST /gui/api/runs/run-1/changes"] = () => reply({ detail: { code: "invalid_state", message: "Server message" } }, 409);
      await show(review("outline"));
      await put(root, "changes-feedback", "Shorter");
      await submit();
      await waitUntil(() => said().length && said()[0][0] === "alert", 5000, "the refusal");
      await show(review("draft"));
      const first = said();
      await show(review("draft", 1, { updated_at: 2 }));
      const same = said();
      await put(root, "changes-feedback", "Half a thought");
      await show(review("draft", 2));
      const cleared = said();
      api.routes["POST /gui/api/runs/run-1/approve"] = () => reply(review("draft", 2));
      await press(root, "Approve");
      await waitUntil(() => said()[0][1] !== cleared[0][1] && !said()[0][1].startsWith("Sending"), 5000, "the next action");
      console.log(JSON.stringify({ first, same, cleared, next: said() }));
      render(null, root);
    """)
    assert out["first"] == out["same"] == [["alert", GONE + " " + CLEARED]]
    assert out["cleared"] == [["status", CLEARED]] and out["next"] == [["status", "The next step will start."]]
