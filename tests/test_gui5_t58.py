# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T58: «Accept the warning and go on» accepts only the warning on the screen, and no false line stays after it.

A stopped chain is not read again by itself, so another tab may have accepted that warning and the chain may wait for
another one. Before the click is sent, the chat reads the author's status and compares it with the warning shown at the
click; if it changed, or the read failed, nothing is sent. «Stop» never waits for a read. The rest covers what stayed on the
screen after a warning or after a 409 of the review: an old limit error, a panel whose button did nothing, an old «no longer
current», a button open again too early and a typed «yes» that vanished. The network and the clock are fakes; no app runs."""
from __future__ import annotations

import json
import shutil

import pytest

from multiagent.gui import STATIC_DIR
from tests.test_gui5_t49 import run_model, texts
from tests.test_orq_t73b import chat

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
JS = STATIC_DIR / "js"
CHANGED = {"es": "Este aviso ya no está vigente.", "en": "This warning is no longer current."}
# GUI5-T71: both posts also name the warning that was on the screen (`seen`, SEC-T14).
SEEN = {"task_id": "gui-executor-0123456789abcdef0123456789abcdef-review-1", "attempt_seq": 2, "pause_seq": None, "round": 0,
        "remaining_percent": None}


def sent(drop=(), **changes):
    seen = {key: value for key, value in {**SEEN, **changes}.items() if key not in drop}
    return [{"confirmed": True, "seen": seen}, {"confirmed": True, "approval_id": "apr-continue-0001", "seen": seen}]


HELPERS = r"""
  // GUI5-T58: the errors and the state of the review on the screen, and reads of the author's status that can be held or fail.
  threeApps();
  const errorsOf = (root) => allByClass(root, "ns-review-error").map((node) => node.textContent);
  const accept = (root) => buttonNamed(root, __ACCEPT__);
  const stop = (root) => buttonNamed(root, __STOP__);
  const snap = (root) => ({ errors: errorsOf(root), chain: chainRow(root)?.textContent ?? null, panel: Boolean(panel(root)),
    start: Boolean(launchButton(root)), plan: Boolean(plan(root)), accept: accept(root) ? !accept(root).disabled : null,
    stop: stop(root) ? !stop(root).disabled : null });
  const readStatus = api.routes["GET " + STATUS_PATH];
  let holdRead = null;
  let failRead = false;
  api.routes["GET " + STATUS_PATH] = async () => {
    if (holdRead) await holdRead.promise;
    if (failRead) return reply({ detail: { code: "internal", message: "Boom", details: {} } }, 500);
    return readStatus();
  };
  const waiting = (band = "launch_floor", extra = {}, more = {}) => {
    pausedReviewer();
    chain = chainOf({ step: "waiting_person", stop: "quota_warning", round: 0, rounds: 2,
      quota_warning: { ...warningOf(band), ...extra }, ...more });
  };
  const goesOn = () => {
    chain = chainOf({ step: "reviewing", round: 0, rounds: 2 });
    reviewerState = "running";
    review = { task_id: REVIEWER, state: "running", executor_id: "antigravity_cli", verdict: null };
  };
  const warned = async () => {
    const root = await open({ lang: __LANG__ });
    await waitUntil(() => Boolean(accept(root)), 5000, "the warning and its button");
    await pause(80);
    return root;
  };
  // agy has less than 10 % left: the review route answers the limit and the chain waits for the person.
  const refusedReview = () => {
    api.routes["POST " + STATUS_PATH + "/review"] = async (body) => {
      waiting("pause_floor", {}, { rounds: body.rounds || 0 });
      return reply({ detail: { code: "limit_reached", message: "Executor limit reached.",
        details: { task_id: REVIEWER, limit: { code: "limit_reached", target: "antigravity_cli", suggestions: [] } } } }, 409);
    };
  };
  const toConfirm = async (text) => {
    const root = await open({ lang: "es" });
    await waitGhost(root, "Sí, lo acepto");
    await say(root, text);
    await waitUntil(() => Boolean(confirmButton(root)) && !confirmButton(root).disabled, 5000, "the line to confirm");
    return root;
  };
"""


def t58(steps: str, lang: str = "es") -> dict:
    return chat(HELPERS + steps, lang)


# --- only the warning on the screen ----------------------------------------------------------------------------------

@needs_node
def test_two_warnings_are_the_same_only_when_every_field_they_carry_is():
    out = run_model(r"""
      const m = await import(__NEW_SESSION__);
      const warning = { step: "reviewing", task_id: "t-1", attempt_seq: 2, band: "pause_floor", pause_seq: 4, executor_id: "antigravity_cli" };
      const chain = (extra = {}, more = {}) => ({ stop: "quota_warning", round: 1, quota_warning: { ...warning, ...extra }, ...more });
      const same = (fresh, shown = chain()) => m.sameQuotaWarning(shown, fresh);
      const old = { stop: "quota_warning", round: 1, quota_warning: { task_id: "t-1", band: "pause_floor" } };
      console.log(JSON.stringify({ same: same(chain()), old: same({ ...old }, old), bare: same({ stop: "quota_warning" }, { stop: "quota_warning" }),
        differ: [chain({ task_id: "t-2" }), chain({ attempt_seq: 3 }), chain({ pause_seq: 5 }), chain({ pause_seq: null }),
          chain({ executor_id: "other_cli" }), chain({ band: "launch_floor" }), chain({}, { round: 2 }), chain({}, { stop: null }),
          chain({}, { stop: "quota" }), null, undefined].map((fresh) => same(fresh)) }));
    """.replace("__NEW_SESSION__", json.dumps((JS / "new-session.js").as_uri())))
    assert out["same"] is True and out["old"] is True and out["bare"] is True
    assert out["differ"] == [False] * 11


MOVES = {
    "another-warning": 'waiting("pause_floor", { step: "analyzing", task_id: ANALYSIS, attempt_seq: 1 });',
    "another-round": 'waiting("launch_floor", {}, { round: 1 });',
    "running": "goesOn();",
    "stopped": 'chain = { ...chain, step: "stopped", stop: "stopped_by_person", quota_warning: null };',
}


@needs_node
@pytest.mark.parametrize("move, lang", [("another-warning", "es"), ("another-round", "en"), ("running", "es"), ("stopped", "es")])
def test_a_warning_that_changed_elsewhere_sends_nothing_says_so_and_shows_where_the_chain_is(move, lang):
    out = t58(r"""
      waiting();
      const root = await warned();
      const before = chainRow(root).textContent;
      __MOVE__
      const reads = authorReads();
      click(accept(root));
      await waitUntil(() => errorsOf(root).length > 0, 5000, "the line");
      await pause(150);
      const after = { ...snap(root), posts: continuePosts().length, writes: writesOf().length, reads: authorReads() - reads,
        moved: chainRow(root)?.textContent !== before };
      if (accept(root)) {                                     // the new warning is on the screen now: its own click is sent
        click(accept(root));
        await waitUntil(() => continuePosts().length === 2, 5000, "the click and the continue");
        await waitUntil(() => !accept(root), 5000, "the step again");
        await pause(80);
        after.again = { posts: continuePosts().map((call) => call.body), errors: errorsOf(root) };
      }
      console.log(JSON.stringify(after));
      render(null, root);
    """.replace("__MOVE__", MOVES[move]), lang)
    assert out["posts"] == 0 and out["writes"] == 0
    assert len(out["errors"]) == 1 and out["errors"][0].startswith(CHANGED[lang])
    assert out["reads"] == 1                                    # what that read brought is what the screen shows
    if move in ("another-warning", "another-round"):
        assert out["accept"] is True and out["stop"] is True
        seen = {"task_id": SEEN["task_id"].replace("-review-1", "-analysis-1"), "attempt_seq": 1, "pause_seq": 4} \
            if move == "another-warning" else {"round": 1}
        assert out["again"] == {"posts": sent(**seen), "errors": []}      # the new warning, not the old one
    else:
        assert out["accept"] is None
    if move != "another-round":                                 # the stop line does not name the round
        assert out["moved"] is True


@needs_node
@pytest.mark.parametrize("extra", ["{}", "{ attempt_seq: undefined, pause_seq: undefined, executor_id: undefined }"],
                         ids=["whole", "older-server"])
def test_the_same_warning_is_read_once_and_a_double_click_sends_todays_body_once(extra):
    out = t58(r"""
      waiting("launch_floor", __EXTRA__);
      const root = await warned();
      const from = calls.length;
      holdRead = gated();
      click(accept(root));
      click(accept(root));
      await pause(120);
      const held = { reads: calls.slice(from).filter((call) => call.path === STATUS_PATH).length, posts: continuePosts().length, ...snap(root) };
      if (accept(root)) click(accept(root));
      const gate58 = holdRead;
      holdRead = null;
      gate58.open();
      await waitUntil(() => !accept(root), 5000, "the step again");
      await pause(150);
      const order = calls.slice(from).filter((call) => call.path === STATUS_PATH || call.path === STATUS_PATH + "/chain/continue")
        .map((call) => call.method);
      console.log(JSON.stringify({ held, order, posts: continuePosts().map((call) => call.body), writes: writesOf().length,
        errors: errorsOf(root) }));
      render(null, root);
    """.replace("__EXTRA__", extra))
    held = out["held"]
    assert held["reads"] == 1 and held["posts"] == 0 and held["accept"] is False and held["stop"] is True
    assert out["posts"] == sent(drop=() if extra == "{}" else ("attempt_seq",))
    assert out["writes"] == 4 and out["errors"] == []
    assert out["order"][:3] == ["GET", "POST", "POST"]          # one read before the click is sent; the next one shows the step


@needs_node
def test_a_read_that_fails_sends_nothing_shows_the_error_and_the_button_works_again():
    out = t58(r"""
      waiting();
      const root = await warned();
      failRead = true;
      click(accept(root));
      await waitUntil(() => errorsOf(root).length > 0, 5000, "the error");
      await pause(120);
      const failed = { ...snap(root), posts: continuePosts().length, writes: writesOf().length };
      failRead = false;
      click(accept(root));
      await waitUntil(() => !accept(root), 5000, "the step again");
      await pause(120);
      console.log(JSON.stringify({ failed, posts: continuePosts().map((call) => call.body), errors: errorsOf(root) }));
      render(null, root);
    """)
    failed = out["failed"]
    assert failed["posts"] == 0 and failed["writes"] == 0 and failed["accept"] is True and failed["stop"] is True
    assert len(failed["errors"]) == 1 and failed["errors"][0].strip() and not failed["errors"][0].startswith(CHANGED["es"])
    assert out["posts"] == sent() and out["errors"] == []


@needs_node
def test_stop_does_not_wait_for_the_read_of_accept_and_that_accept_is_never_sent():
    out = t58(r"""
      waiting();
      const root = await warned();
      holdRead = gated();
      click(accept(root));
      await pause(80);
      click(stop(root));
      await waitUntil(() => stopPosts().length > 0, 5000, "the stop");
      const gate58 = holdRead;
      holdRead = null;
      gate58.open();
      await waitUntil(() => !accept(root), 5000, "the stopped chain");
      await pause(150);
      console.log(JSON.stringify({ stops: stopPosts().length, continues: continuePosts().length, ...snap(root) }));
      render(null, root);
    """)
    assert out["stops"] == 1 and out["continues"] == 0 and out["errors"] == []
    assert out["chain"].startswith("Se detuvo.")


# --- a 409 of the review ---------------------------------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize("how", ["typed", "panel"])
def test_a_409_of_the_review_reads_the_authors_status_once_and_the_chat_goes_on(how):
    out = t58(r"""
      let root;
      if (__HOW__ === "typed") root = await toConfirm("que lo revise Copilot hasta 2 vueltas");
      else {
        MODE = "advanced";
        root = await open({ lang: "es" });
        await waitUntil(() => Boolean(ask(root)), 5000, "the ask button");
        click(ask(root));
        await waitUntil(() => Boolean(launchButton(root)) && !launchButton(root).disabled, 5000, "the panel");
      }
      askError = 409;
      const reads = authorReads();
      click(__HOW__ === "typed" ? confirmButton(root) : launchButton(root));
      await waitUntil(() => errorsOf(root).length > 0, 5000, "the error");
      await pause(120);
      const refused = { ...snap(root), reads: authorReads() - reads, posts: askPosts().length };
      askError = 0;
      if (__HOW__ === "typed") {
        await say(root, "que lo revise Copilot");
        await waitUntil(() => Boolean(confirmButton(root)) && !confirmButton(root).disabled, 5000, "the line again");
        click(confirmButton(root));
      } else click(launchButton(root));
      await waitUntil(() => askPosts().length === 2 && Boolean(line(root)), 5000, "the review");
      await pause(120);
      console.log(JSON.stringify({ refused, errors: errorsOf(root) }));
      render(null, root);
    """.replace("__HOW__", json.dumps(how)))
    refused = out["refused"]
    assert refused["reads"] == 1 and refused["posts"] == 1 and len(refused["errors"]) == 1 and refused["plan"] is False
    assert out["errors"] == []


@needs_node
def test_a_409_that_brings_a_chain_already_running_leaves_no_review_to_ask():
    out = t58(r"""
      const root = await toConfirm("que lo revise Copilot");
      askError = 409;
      goesOn();                                               // another tab started it
      click(confirmButton(root));
      await waitUntil(() => errorsOf(root).length > 0, 5000, "the error");
      await pause(120);
      console.log(JSON.stringify({ ...snap(root), line: line(root)?.textContent ?? null }));
      render(null, root);
    """)
    assert out["line"] and out["plan"] is False and out["start"] is False


@needs_node
def test_a_click_that_failed_reads_the_status_once_and_keeps_the_review_that_waits():
    out = t58(r"""
      const root = await toConfirm("que lo revise Copilot hasta 2 vueltas");
      api.routes["POST " + STATUS_PATH + "/review"] = () => refuse(409, "user_click_required", { cause: "invalid_or_expired_code" });
      const reads = authorReads();
      click(confirmButton(root));
      await waitUntil(() => errorsOf(root).length > 0, 5000, "the error");
      await pause(120);
      console.log(JSON.stringify({ ...snap(root), reads: authorReads() - reads, disabled: confirmButton(root)?.disabled ?? null }));
      render(null, root);
    """)
    assert out["reads"] == 1 and out["plan"] is True and out["disabled"] is False and len(out["errors"]) == 1


# --- D1: no old limit error after the click --------------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize("answer", ["limit", "launch_refused", "failed"])   # 409, and the two outcomes of a 202
def test_after_accepting_the_warning_no_limit_error_is_left_while_it_reviews_nor_at_the_end(answer):
    out = t58(r"""
      refusedReview();
      if (__ANSWER__ !== "limit") api.routes["POST " + STATUS_PATH + "/review"] = async (body) => {
        waiting("launch_floor", {}, { rounds: body.rounds || 0 });
        return reply({ task_id: REVIEWER, author_task_id: TASK_ID, created: true, launch: { outcome: __ANSWER__ },
          status: reviewerStatus(), limit: null }, 202);
      };
      const root = await toConfirm("que lo revise agy");
      click(confirmButton(root));
      await waitUntil(() => Boolean(accept(root)) && !accept(root).disabled, 5000, "the warning");
      await pause(120);
      const seen = [];
      const look = () => seen.push(...errorsOf(root));
      look();
      click(accept(root));
      for (let turn = 0; turn < 12; turn += 1) { await pause(15); look(); }
      await waitUntil(() => continuePosts().length === 2 && !accept(root), 5000, "the review goes on");
      await pause(120);
      look();
      const going = { ...snap(root), line: line(root)?.textContent ?? null };
      reviewBack("ready");
      chain = chainOf({ step: "waiting_person", stop: null, analysis_task_id: ANALYSIS, analysis_result: analysisOf("ready") });
      await advance(9000);
      await waitUntil(() => Boolean(byClass(root, "ns-decision-prompt")), 15000, "the decision");
      await pause(120);
      look();
      console.log(JSON.stringify({ seen, going, text: reviewText(root) }));
      render(null, root);
    """.replace("__ANSWER__", json.dumps(answer)))
    assert out["seen"] == [] and out["going"]["line"]
    assert "Límite alcanzado" not in out["text"] and "No terminó" not in out["text"]


@needs_node
@pytest.mark.parametrize("answer", ["limit", "launch_refused", "failed"])   # 409, and the two outcomes of a 202
def test_after_stopping_at_the_warning_no_error_of_the_refused_start_comes_back(answer):
    out = t58(r"""
      refusedReview();
      if (__ANSWER__ !== "limit") api.routes["POST " + STATUS_PATH + "/review"] = async (body) => {
        waiting("launch_floor", {}, { rounds: body.rounds || 0 });
        return reply({ task_id: REVIEWER, author_task_id: TASK_ID, created: true, launch: { outcome: __ANSWER__ },
          status: reviewerStatus(), limit: null }, 202);
      };
      const root = await toConfirm("que lo revise agy");
      click(confirmButton(root));
      await waitUntil(() => Boolean(stop(root)) && !stop(root).disabled, 5000, "the warning");
      await pause(120);
      const seen = [...errorsOf(root)];
      click(stop(root));
      for (let turn = 0; turn < 12; turn += 1) { await pause(15); seen.push(...errorsOf(root)); }
      await waitUntil(() => stopPosts().length === 1 && !stop(root), 5000, "the stopped chain");
      await advance(9000);
      await pause(120);
      seen.push(...errorsOf(root));
      console.log(JSON.stringify({ seen, chain: chainRow(root).textContent, text: reviewText(root) }));
      render(null, root);
    """.replace("__ANSWER__", json.dumps(answer)))
    assert out["seen"] == [] and out["chain"].startswith("Se detuvo.")
    assert "Límite alcanzado" not in out["text"] and "No terminó" not in out["text"]


@needs_node
def test_a_launch_refused_for_another_reason_than_the_warning_is_still_shown():
    out = t58(r"""
      api.routes["POST " + STATUS_PATH + "/review"] = async () => {
        reviewerState = "cancelled";
        review = { task_id: REVIEWER, state: "cancelled", executor_id: "copilot_cli", verdict: null };
        chain = chainOf({ step: "stopped", stop: "start_refused", round: 0, rounds: 0 });
        return reply({ task_id: REVIEWER, author_task_id: TASK_ID, created: true, launch: { outcome: "launch_refused" },
          status: reviewerStatus(), limit: null }, 202);
      };
      const root = await toConfirm("que lo revise Copilot");
      click(confirmButton(root));
      await waitUntil(() => errorsOf(root).length > 0, 5000, "the refusal");
      await pause(200);
      console.log(JSON.stringify(snap(root)));
      render(null, root);
    """)
    assert len(out["errors"]) == 1 and out["errors"][0].strip() and out["accept"] is None


@needs_node
def test_a_real_failure_after_the_click_is_still_shown():
    out = t58(r"""
      waiting();
      api.routes["POST " + STATUS_PATH + "/chain/continue"] = () => reply({ detail: { code: "internal", message: "Boom", details: {} } }, 500);
      const root = await warned();
      click(accept(root));
      await waitUntil(() => errorsOf(root).length > 0, 5000, "the failure");
      await pause(120);
      console.log(JSON.stringify(snap(root)));
      render(null, root);
    """)
    assert len(out["errors"]) == 1 and out["accept"] is True and not out["errors"][0].startswith(CHANGED["es"])


@needs_node
@pytest.mark.parametrize("lang", ["es", "en"])
@pytest.mark.parametrize("reason, key", [("executor_paused", "new_session.chain_quota_app_paused"),
                                         ("executor_disabled", "new_session.chain_quota_app_off")])
def test_an_app_that_cannot_start_now_says_why_and_the_warning_keeps_its_two_buttons(reason, key, lang):
    """ORQ-T75: the chain keeps waiting at the same warning, so the click can be made again."""
    out = t58(r"""
      waiting();
      const go = api.routes["POST " + STATUS_PATH + "/chain/continue"];
      api.routes["POST " + STATUS_PATH + "/chain/continue"] = () => reply({ detail: { code: "invalid_state", message: "x",
        details: { reason: __REASON__, executor_id: "antigravity_cli" } } }, 409);
      const root = await warned();
      const before = chainRow(root).textContent;
      click(accept(root));
      await waitUntil(() => errorsOf(root).length > 0 && !accept(root)?.disabled, 5000, "the cause");
      await pause(120);
      const refused = { ...snap(root), same: chainRow(root).textContent === before };
      api.routes["POST " + STATUS_PATH + "/chain/continue"] = go;
      click(accept(root));
      await waitUntil(() => !accept(root), 5000, "the step again");
      await pause(120);
      console.log(JSON.stringify({ refused, errors: errorsOf(root) }));
      render(null, root);
    """.replace("__REASON__", json.dumps(reason)), lang)
    refused = out["refused"]
    assert refused["errors"] == [texts(lang)[key].replace("{app}", "Antigravity (agy)")]
    assert refused["accept"] is True and refused["stop"] is True and refused["same"] is True
    assert out["errors"] == []


@needs_node
@pytest.mark.parametrize("at_once", [True, False])
def test_a_step_that_found_no_place_after_the_click_shows_the_warning_and_its_buttons_again(at_once):
    """ORQ-T75: the click was taken (202), but the step did not start and the chain waits at the same warning."""
    out = t58(r"""
      waiting();
      const go = api.routes["POST " + STATUS_PATH + "/chain/continue"];
      api.routes["POST " + STATUS_PATH + "/chain/continue"] = async (body) => {
        const answer = await go(body);
        if (body.approval_id && __AT_ONCE__) waiting();
        return answer;
      };
      const root = await warned();
      click(accept(root));
      await waitUntil(() => continuePosts().length === 2, 5000, "the click and the continue");
      if (!__AT_ONCE__) {
        await waitUntil(() => !accept(root), 5000, "the step");
        waiting();
        await advance(9000);
      }
      await waitUntil(() => accept(root) && !accept(root).disabled, 15000, "the warning again");
      await pause(120);
      const back = snap(root);
      click(accept(root));
      await waitUntil(() => continuePosts().length === 4, 5000, "another click");
      await pause(120);
      console.log(JSON.stringify({ back, errors: errorsOf(root) }));
      render(null, root);
    """.replace("__AT_ONCE__", json.dumps(at_once)))
    assert out["back"]["errors"] == [] and out["back"]["accept"] is True and out["back"]["stop"] is True
    assert out["errors"] == []


# --- D2: no panel whose button does nothing --------------------------------------------------------------------------

@needs_node
def test_the_panel_closes_with_the_warning_and_does_not_come_back_with_the_chain_running():
    out = t58(r"""
      MODE = "advanced";
      refusedReview();
      const root = await open({ lang: "es" });
      await waitUntil(() => Boolean(ask(root)), 5000, "the ask button");
      click(ask(root));
      await waitUntil(() => Boolean(radio(root, "review-app", "antigravity_cli")), 5000, "agy in the panel");
      click(radio(root, "review-app", "antigravity_cli"));
      await waitUntil(() => Boolean(launchButton(root)) && !launchButton(root).disabled, 5000, "Start review");
      click(launchButton(root));
      await waitUntil(() => Boolean(accept(root)), 5000, "the warning");
      await pause(120);
      const held = snap(root);
      click(accept(root));
      await waitUntil(() => !accept(root), 5000, "the review goes on");
      await pause(120);
      console.log(JSON.stringify({ held, going: snap(root), ask: Boolean(ask(root)), posts: askPosts().map((call) => call.body.executor_id) }));
      render(null, root);
    """)
    assert out["posts"] == ["antigravity_cli"]
    for seen in (out["held"], out["going"]):
        assert seen["panel"] is False and seen["start"] is False and seen["errors"] == []
    assert out["held"]["accept"] is True and out["ask"] is False


# --- D4: the line of an old warning ----------------------------------------------------------------------------------

@needs_node
def test_the_line_of_an_old_warning_is_gone_when_a_new_warning_comes():
    out = t58(r"""
      waiting();
      api.routes["POST " + STATUS_PATH + "/chain/continue"] = async () => {
        goesOn();                                             // the last milliseconds: it moved between the read and the click
        return reply({ detail: { code: "chain_not_waiting", message: "x", details: { stop: null } } }, 409);
      };
      const root = await warned();
      click(accept(root));
      await waitUntil(() => !accept(root), 5000, "the chain moved on");
      await pause(120);
      const moved = snap(root);
      reviewBack("needs_changes");
      waiting("launch_floor", { step: "analyzing", task_id: ANALYSIS, attempt_seq: 1 });
      await advance(9000);
      await waitUntil(() => Boolean(accept(root)), 15000, "a new warning");
      await pause(120);
      console.log(JSON.stringify({ moved, fresh: snap(root) }));
      render(null, root);
    """)
    assert len(out["moved"]["errors"]) == 1 and out["moved"]["errors"][0].startswith(CHANGED["es"])
    assert out["fresh"]["errors"] == [] and out["fresh"]["accept"] is True


@needs_node
@pytest.mark.parametrize("field, value", [("band", "pause_floor"), ("executor_id", "other_cli")])
def test_the_line_of_an_old_warning_is_gone_when_only_its_band_or_its_app_changes(field, value):
    out = t58(r"""
      waiting();
      api.routes["POST " + STATUS_PATH + "/chain/continue"] = async () => {
        waiting("launch_floor", { [__FIELD__]: __VALUE__ });
        return reply({ detail: { code: "internal", message: "Boom", details: {} } }, 500);
      };
      const root = await warned();
      const reads = authorReads();
      click(accept(root));
      await waitUntil(() => authorReads() - reads === 2 && accept(root) && !accept(root).disabled, 5000, "the other warning");
      await pause(120);
      console.log(JSON.stringify(snap(root)));
      render(null, root);
    """.replace("__FIELD__", json.dumps(field)).replace("__VALUE__", json.dumps(value)))
    assert out["errors"] == [] and out["accept"] is True


# --- D5: the button waits for the read after its click ---------------------------------------------------------------

@needs_node
@pytest.mark.parametrize("fails", [False, True])
def test_the_button_stays_closed_until_the_read_after_the_click_ends_even_if_it_fails(fails):
    out = t58(r"""
      waiting();
      const root = await warned();
      const go = api.routes["POST " + STATUS_PATH + "/chain/continue"];
      api.routes["POST " + STATUS_PATH + "/chain/continue"] = async (body) => {
        const answer = await go(body);
        if (body.approval_id) holdRead = gated();
        return answer;
      };
      click(accept(root));
      await waitUntil(() => continuePosts().length === 2, 5000, "the click and the continue");
      await pause(120);
      const between = snap(root);
      if (accept(root)) click(accept(root));
      await pause(120);
      const again = { posts: continuePosts().length, errors: errorsOf(root) };
      const gate58 = holdRead;
      holdRead = null;
      failRead = __FAILS__;
      gate58.open();
      await pause(200);
      console.log(JSON.stringify({ between, again, end: snap(root), posts: continuePosts().length }));
      render(null, root);
    """.replace("__FAILS__", json.dumps(fails)))
    assert out["between"]["accept"] is False and out["between"]["stop"] is True
    assert out["again"] == {"posts": 2, "errors": []} and out["posts"] == 2
    assert out["end"]["accept"] is (True if fails else None)    # with no answer the button is offered again, and it reads first


@needs_node
@pytest.mark.parametrize("lang", ["es", "en"])
def test_a_second_click_after_a_launch_whose_read_failed_only_speaks_of_that_click(lang):
    out = t58(r"""
      waiting();
      const root = await warned();
      const go = api.routes["POST " + STATUS_PATH + "/chain/continue"];
      api.routes["POST " + STATUS_PATH + "/chain/continue"] = async (body) => {
        const answer = await go(body);
        if (body.approval_id) failRead = true;                // it started; the read after it fails, so the old warning stays
        return answer;
      };
      click(accept(root));
      await waitUntil(() => continuePosts().length === 2 && accept(root) && !accept(root).disabled, 5000, "the button again");
      await pause(120);
      failRead = false;
      click(accept(root));
      await waitUntil(() => errorsOf(root).length > 0, 5000, "the line");
      await pause(120);
      console.log(JSON.stringify({ ...snap(root), posts: continuePosts().length }));
      render(null, root);
    """, lang)
    assert out["posts"] == 2 and out["accept"] is None          # the first click launched, once
    said = {"es": "Este clic no lanzó nada;", "en": "This click started nothing;"}
    assert len(out["errors"]) == 1 and out["errors"][0].startswith(CHANGED[lang] + " " + said[lang])


@needs_node
def test_stop_is_sent_while_the_read_after_accept_never_answers():
    out = t58(r"""
      waiting();
      const root = await warned();
      const go = api.routes["POST " + STATUS_PATH + "/chain/continue"];
      api.routes["POST " + STATUS_PATH + "/chain/continue"] = async (body) => {
        const answer = await go(body);
        if (body.approval_id) holdRead = gated();             // never opened
        return answer;
      };
      click(accept(root));
      await waitUntil(() => continuePosts().length === 2, 5000, "the click and the continue");
      await pause(120);
      click(stop(root));
      await waitUntil(() => stopPosts().length > 0, 5000, "the stop");
      await pause(120);
      console.log(JSON.stringify({ stops: stopPosts().length, posts: continuePosts().length }));
      render(null, root);
    """)
    assert out == {"stops": 1, "posts": 2}


# --- D7: a typed «yes» that cannot confirm yet -----------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize("lang, ask_text, yes, button", [("es", "que lo revise Copilot", "sí", "Confirmar"),
                                                         ("en", "have Copilot review it", "yes", "Confirm")])
def test_a_yes_that_cannot_confirm_yet_stays_in_the_box_and_a_line_says_why(lang, ask_text, yes, button):
    out = t58(r"""
      scope = "broken";
      const root = await open({ lang: __LANG__ });
      await waitGhost(root, __LANG__ === "es" ? "Sí, lo acepto" : "Yes, I accept it");
      await say(root, __ASK__);
      await waitUntil(() => Boolean(rereadButton(root)), 5000, "the line, held");
      await waitGhost(root, __BUTTON__);
      enter(root);
      await pause(80);
      const empty = note(root)?.textContent ?? null;
      await say(root, __YES__);
      await pause(120);
      const held = { box: box(root).value, note: note(root)?.textContent ?? null, role: note(root)?.getAttribute("role") ?? null,
        plan: Boolean(plan(root)), posts: askPosts().length };
      scope = "one_step";
      click(rereadButton(root));
      await waitUntil(() => !confirmButton(root).disabled, 5000, "the settings, read again");
      await pause(80);
      const readable = { box: box(root).value, note: note(root)?.textContent ?? null };
      enter(root);
      await waitUntil(() => askPosts().length > 0, 5000, "the review");
      await pause(120);
      console.log(JSON.stringify({ empty, held, readable, posts: askPosts().length, box: box(root).value }));
      render(null, root);
    """.replace("__ASK__", json.dumps(ask_text)).replace("__YES__", json.dumps(yes, ensure_ascii=False))
       .replace("__BUTTON__", json.dumps(button)), lang)
    assert out["held"]["box"] == yes and out["held"]["posts"] == 0
    found = texts(lang)
    reason = found["new_session.decision_not_ready"] + " " + found["new_session.chain_confirm_settings_failed"]
    assert out["empty"] == reason
    assert out["held"] == {"box": yes, "note": reason, "role": "status", "plan": True, "posts": 0}
    assert out["readable"] == {"box": yes, "note": None}           # the line goes with its reason; the text is still the person's
    assert out["posts"] == 1 and out["box"] == ""


def test_the_new_text_sits_with_the_confirmation_texts_in_both_languages():
    found = {lang: texts(lang) for lang in ("en", "es")}
    for lang in found:
        keys = list(found[lang])
        assert keys.index("new_session.decision_not_ready") == keys.index("new_session.decision_confirm_hint") + 1, lang
    assert found["en"]["new_session.decision_not_ready"] != found["es"]["new_session.decision_not_ready"]
    source = (JS / "new-session.js").read_text(encoding="utf-8")
    assert "innerHTML" not in source and " style=" not in source
