# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T68: the first turn and the first review tell the truth, and agy's quota warning is always asked.

The person's confirmation of a review accepts agy's warning only when the setting says so (C3); the chat follows the first
review while its ``POST /review`` is open (C2); the card «Context in this chat» is there in the first turn (C1); the line of
a warning under 10 % says what comes next, and a limit after a change says the change was not reviewed (C5); a typed request
reads the quota again (C6); and the hint of the box never offers Enter while it cannot confirm (C7).

C2 and C3 also run the chat's own code against the real GUI server, with fake apps: the reviewer waits at a file the script
removes, so nothing depends on the machine's speed. No real CLI is started and no quota is spent."""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
import uvicorn

import test_orq_t73a_backend as backend
from edge_gate import EDGE, needs_edge
from multiagent.api import create_app
from multiagent.gui import STATIC_DIR
from test_gui_executor_launch import launch_body, post_launch
from test_orq_t71b import AUTHOR_MODEL, world  # noqa: F401  (the fixture is used by name)
from test_orq_t72a import wait_chain
from test_orq_t73a_backend import LAUNCH_FLOOR, PAUSE_FLOOR, Script, agy, ask_chain, kind_of  # noqa: F401
from tests.test_gui5_t16 import EDGE_BOOT, EDGE_END
from tests.test_gui5_t49 import run_model, texts
from tests.test_gui_executor_chat_tracking import CLOCK, REF
from tests.test_gui_executor_send_approves import EXECUTOR
from tests.test_gui_project_folders import FOLDER_SCENE, run_folder_scene
from tests.test_orq_t73b import CHAT, chat

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
JS = STATIC_DIR / "js"
AUTHOR = "gui-executor-" + REF
WARNS = {"es": "se te pregunta en este chat", "en": "asks you in this chat"}

# The server's review route as it is: the first POST asks for the person's click, and the approved one stays open while the
# reviewer works. `hold` keeps it open; `creates` is what the server has done by then; `answers` is what it says at the end.
SLOW = r"""
  let hold = null;
  let creates = () => {};
  let answers = null;
  const approvedPosts = () => askPosts().filter((call) => call.body.approval_id);
  api.routes["POST " + STATUS_PATH + "/review"] = async (body) => {
    if (!body.approval_id) return reply({ detail: { code: "invalid_state", message: "Confirm this launch in the chat",
      details: { reason: "user_click_required", cause: "executor_launch_click", approval_id: "apr-review-0001", sha256: "same" } } }, 409);
    creates(body);
    if (hold) await hold.promise;
    return answers ? answers(body) : reply({ task_id: REVIEWER, author_task_id: TASK_ID, created: true,
      launch: { outcome: "submitted" }, status: reviewerStatus(), limit: null });
  };
  const startsChain = (app = "copilot_cli") => (body) => {
    reviewerAt = Date.now();
    reviewerState = "running";
    review = { task_id: REVIEWER, state: "running", executor_id: app, verdict: null };
    chain = chainOf({ rounds: body.rounds || 0 });
  };
  const seesReview = (root) => ({ line: line(root)?.textContent ?? null, stop: Boolean(buttonNamed(root, __STOP__)),
    panel: Boolean(panel(root)), plan: Boolean(plan(root)), ghost: ghost(root), hint: hint(root),
    accept: (byClass(root, "ns-accept-offer")?.textContent ?? ""), error: byClass(root, "ns-review-error")?.textContent ?? null });
  const confirmTyped = async (root, text, button) => {
    await say(root, text);
    await waitUntil(() => Boolean(plan(root)) && buttonNamed(root, button)?.disabled === false, 5000, "the line to confirm");
  };
"""


def slow_chat(steps: str, lang: str = "es") -> dict:
    return chat(SLOW + steps, lang)


# --------------------------------------------------------------------------- C3: the warning is never accepted in silence

@needs_node
@pytest.mark.parametrize("lang", ["es", "en"])
@pytest.mark.parametrize("policy", ["ask", "accept_on_confirm"])
def test_a_warning_the_page_already_shows_is_accepted_only_with_the_setting_that_says_so(policy, lang):
    """The typed request and the panel: the same words above the button and the same body."""
    out = slow_chat(r"""
      agyRow.warning = "Low quota";
      threeApps();
      policy = __POLICY__;
      const ES_ = __LANG__ === "es";
      const reasonsOf = (node) => (node ? allElements(node).filter((item) => item.localName === "li").map((item) => item.textContent) : []);
      const typed = await open({ lang: __LANG__ });
      await waitGhost(typed, ES_ ? "Sí, lo acepto" : "Yes, I accept it");
      await confirmTyped(typed, ES_ ? "que lo revise agy" : "have agy review it", ES_ ? "Confirmar" : "Confirm");
      const said = reasonsOf(plan(typed));
      click(buttonNamed(typed, ES_ ? "Confirmar" : "Confirm"));
      await waitUntil(() => approvedPosts().length === 1, 5000, "the approved review");
      await pause(100);
      const bodies = askPosts().map((call) => call.body);
      render(null, typed);
      chain = null;
      review = null;
      calls.length = 0;
      MODE = "advanced";
      const root = await open({ lang: __LANG__ });
      await waitUntil(() => Boolean(ask(root)), 5000, "the ask button");
      click(ask(root));
      await waitUntil(() => Boolean(radio(root, "review-app", "antigravity_cli")), 5000, "agy in the panel");
      click(radio(root, "review-app", "antigravity_cli"));
      await waitUntil(() => launchButton(root)?.disabled === false, 5000, "the panel, ready");
      const panelSaid = reasonsOf(panel(root));
      click(launchButton(root));
      await waitUntil(() => approvedPosts().length === 1, 5000, "the panel's review");
      console.log(JSON.stringify({ said, bodies, panelSaid, panelBodies: askPosts().map((call) => call.body) }));
      render(null, root);
    """.replace("__POLICY__", json.dumps(policy)), lang)
    for bodies in (out["bodies"], out["panelBodies"]):
        assert len(bodies) == 2 and bodies[1]["approval_id"]
        for body in bodies:
            assert body.get("accept_quota_warning") is (True if policy == "accept_on_confirm" else None), body
    for said in (out["said"], out["panelSaid"]):
        assert len(said) == 1 and "Antigravity" in said[0], said
        assert (WARNS[lang] in said[0]) is (policy == "ask"), said


# --------------------------------------------------------------------------- C2: the first review shows while it runs

@needs_node
def test_the_first_review_shows_while_its_post_is_open_and_nothing_accepts_the_work():
    out = slow_chat(r"""
      twoApps();
      hold = gated();
      creates = startsChain();
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      await confirmTyped(root, "que lo revise Copilot", "Confirmar");
      enter(root);
      enter(root);
      click(buttonNamed(root, "Confirmar"));
      await waitUntil(() => approvedPosts().length === 1, 5000, "the approved POST");
      await pause(80);
      const sent = seesReview(root);
      const before = authorReads();
      await advance(4000);
      await pause(60);
      const first = { ...seesReview(root), reads: authorReads() - before, context: byClass(root, "ns-chat-context-now")?.textContent };
      await advance(8000);
      first.later = authorReads() - before;
      await say(root, "Sí, lo acepto");
      await pause(80);
      const yes = { note: note(root)?.textContent ?? null, writes: writesOf().map((call) => call.path.split("/").pop()) };
      reviewBack("ready");
      chain = chainOf({ step: "waiting_person", analysis_result: analysisOf("ready") });
      hold.open();
      await waitUntil(() => Boolean(byClass(root, "ns-decision-prompt")), 5000, "the decision");
      await pause(80);
      const ended = seesReview(root);
      const quiet = authorReads();
      await advance(12000);
      console.log(JSON.stringify({ sent, first, yes, ended, after: authorReads() - quiet, posts: askPosts().length }));
      render(null, root);
    """)
    for seen in (out["sent"], out["first"]):
        assert seen["line"] and seen["line"].startswith("Copilot está revisando…"), seen
        assert seen["stop"] is True and seen["panel"] is False and seen["plan"] is False
        assert seen["ghost"] != "Sí, lo acepto" and "aceptas" not in seen["accept"] and seen["error"] is None
    assert out["first"]["reads"] == 1 and out["first"]["later"] == 3          # one poll, every 4 s
    assert "Copilot" in out["first"]["context"]
    assert "Hay una revisión en marcha" in out["yes"]["note"]
    assert out["yes"]["writes"] == ["review", "challenge", "decision", "review"]     # one launch, and no acceptance
    assert out["posts"] == 2 and out["after"] == 0
    assert out["ended"]["line"] is None and out["ended"]["stop"] is False and out["ended"]["error"] is None


@needs_node
@pytest.mark.parametrize("how", ["typed", "panel"])
def test_a_post_that_fails_before_creating_anything_leaves_the_chat_as_before(how):
    """A typed line closes with the error and a panel stays open, as they did; the poll ends with the POST."""
    out = slow_chat(r"""
      twoApps();
      hold = gated();
      answers = () => reply({ detail: { code: "invalid_state", message: "Server refusal", details: { reason: "executor_unavailable" } } }, 409);
      if (__HOW__ === "panel") MODE = "advanced";
      const root = await open({ lang: "es" });
      if (__HOW__ === "typed") {
        await waitGhost(root, "Sí, lo acepto");
        await confirmTyped(root, "que lo revise Copilot", "Confirmar");
        click(confirmButton(root));
      } else {
        await waitUntil(() => Boolean(ask(root)), 5000, "the ask button");
        click(ask(root));
        await waitUntil(() => launchButton(root)?.disabled === false, 5000, "the panel, ready");
        click(launchButton(root));
      }
      await waitUntil(() => approvedPosts().length === 1, 5000, "the approved POST");
      await pause(80);
      const open_ = seesReview(root);
      hold.open();
      await waitUntil(() => Boolean(byClass(root, "ns-review-error")), 5000, "the refusal");
      await waitUntil(() => (__HOW__ === "typed" ? ghost(root) === "Sí, lo acepto" : Boolean(panel(root))), 5000, "the chat as before");
      await pause(80);
      const after = seesReview(root);
      const quiet = authorReads();
      await advance(12000);
      console.log(JSON.stringify({ open: open_, after, reads: authorReads() - quiet }));
      render(null, root);
    """.replace("__HOW__", json.dumps(how)))
    who = "Copilot" if how == "typed" else "Copilot (gpt-6-luna)"
    assert out["open"]["line"].startswith(who + " está revisando…") and out["open"]["stop"] is True
    assert out["open"]["panel"] is False and out["open"]["plan"] is False
    after = out["after"]
    assert after["line"] is None and after["stop"] is False and after["error"] and out["reads"] == 0
    assert after["panel"] is (how == "panel") and after["plan"] is False
    assert "aceptas" in after["accept"] or how == "panel"


@needs_node
def test_a_click_that_fails_keeps_the_line_to_confirm():
    out = slow_chat(r"""
      twoApps();
      api.routes["POST /gui/api/approvals/apr-review-0001/challenge"] = () => reply({ detail: { code: "invalid_state",
        message: "No session", details: { reason: "user_click_required", cause: "missing_or_invalid_session" } } }, 409);
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      await confirmTyped(root, "que lo revise Copilot", "Confirmar");
      click(confirmButton(root));
      await waitUntil(() => Boolean(byClass(root, "ns-review-error")), 5000, "the failed click");
      await pause(80);
      console.log(JSON.stringify({ ...seesReview(root), posts: askPosts().length }));
      render(null, root);
    """)
    assert out["plan"] is True and out["line"] is None and out["stop"] is False and out["posts"] == 1


@needs_node
def test_stop_with_the_post_open_ends_the_chain_and_leaves_no_old_error():
    """Pressed before the server has the chain, it waits for it instead of failing."""
    out = slow_chat(r"""
      twoApps();
      hold = gated();
      let refusals = 1;
      answers = () => reply({ task_id: REVIEWER, author_task_id: TASK_ID, created: true, launch: { outcome: "cancelled" },
        status: reviewerStatus(), limit: null });
      const stops = api.routes["POST " + STATUS_PATH + "/chain/stop"];
      api.routes["POST " + STATUS_PATH + "/chain/stop"] = (body) => {
        if (refusals > 0) {
          refusals -= 1;
          startsChain()({ rounds: 0 });
          return reply({ detail: { code: "chain_not_found", message: "No chain", details: {} } }, 404);
        }
        reviewerState = "cancelled";
        review = { ...review, state: "cancelled" };
        return stops(body);
      };
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      await confirmTyped(root, "que lo revise Copilot", "Confirmar");
      click(confirmButton(root));
      await waitUntil(() => Boolean(buttonNamed(root, __STOP__)), 5000, "Stop");
      click(buttonNamed(root, __STOP__));
      await waitUntil(() => Boolean(buttonNamed(root, "Sí, detener")), 5000, "the question");
      click(buttonNamed(root, "Sí, detener"));
      await waitUntil(() => chainRow(root)?.textContent.startsWith("Se detuvo."), 5000, "the stopped line");
      const stopped = seesReview(root);
      hold.open();
      await pause(200);
      const quiet = authorReads();
      await advance(12000);
      console.log(JSON.stringify({ stopped, ended: seesReview(root), alerts: alerts(root), stops: stopPosts().length,
        row: chainRow(root)?.textContent ?? null, reads: authorReads() - quiet }));
      render(null, root);
    """)
    assert out["stopped"]["line"] is None and out["stopped"]["stop"] is False
    assert out["stops"] == 2 and out["alerts"] == [] and out["ended"]["error"] is None
    assert out["row"].startswith("Se detuvo.") and out["reads"] == 0


@needs_node
def test_leaving_the_chat_stops_the_poll_of_the_open_review():
    out = slow_chat(r"""
      twoApps();
      hold = gated();
      creates = startsChain();
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      await confirmTyped(root, "que lo revise Copilot", "Confirmar");
      click(confirmButton(root));
      await waitUntil(() => approvedPosts().length === 1, 5000, "the approved POST");
      await pause(80);
      await advance(4000);
      const during = authorReads();
      render(null, root);
      await pause(60);
      const left = calls.length;
      await advance(20000);
      console.log(JSON.stringify({ during, later: calls.length - left, timers: timers.size }));
    """)
    assert out["during"] >= 2 and out["later"] == 0 and out["timers"] == 0


@needs_node
def test_the_end_of_the_open_review_paints_nothing_in_the_chat_started_after_it():
    """«Fresh chat» leaves the chat while its review runs; that POST ends when another launch is already on the screen."""
    out = slow_chat(r"""
      twoApps();
      hold = gated();
      creates = startsChain();
      api.routes["POST /gui/api/executors/launch"] = () => reply({ task_id: TASK_ID, launch: { outcome: "submitted" }, status: statusNow() });
      const root = await mount("es", "simple");
      await openExecutor(root, "codex_cli", "gpt-test");
      await ready(root, "Fix the page title");
      submit(root);
      await waitGhost(root, "Sí, lo acepto");
      await confirmTyped(root, "que lo revise Copilot", "Confirmar");
      click(confirmButton(root));
      await waitUntil(() => approvedPosts().length === 1, 5000, "the approved POST");
      await pause(80);
      click(buttonNamed(root, "Chat limpio"));
      await waitUntil(() => !byClass(root, "ns-executor-response") && !box(root).disabled, 5000, "the clean screen");
      let launched = false;
      api.routes["POST /gui/api/executors/launch"] = () => { launched = true; return new Promise(() => {}); };
      await ready(root, "Second work");
      submit(root);
      await waitUntil(() => launched, 5000, "the second launch");
      await pause(80);
      const reads = authorReads();
      reviewBack("ready");
      chain = chainOf({ step: "waiting_person", analysis_result: analysisOf("ready") });
      hold.open();
      await waitUntil(() => authorReads() > reads, 5000, "the read at the end of the review");
      await pause(150);
      console.log(JSON.stringify({ text: byClass(root, "ns-thread").textContent, answer: Boolean(byClass(root, "ns-executor-response")),
        review: Boolean(byClass(root, "ns-review")), context: Boolean(byClass(root, "ns-chat-context-now")) }));
      render(null, root);
    """)
    assert "Second work" in out["text"] and "Trabajando" in out["text"], out
    assert out["answer"] is False and out["review"] is False and out["context"] is False, out


# --------------------------------------------------------------------------- C1: the context card in the first turn

@needs_node
def test_the_context_card_is_there_in_the_first_turn_as_soon_as_the_status_is_read():
    script = CLOCK + r"""
      const run = await launchAndHold({ lang: "es", appearsAt: 6000 });
      const context = () => byClass(run.root, "ns-chat-context-now")?.textContent ?? null;
      await advance(4000);
      const early = context();
      await advance(4000);
      await pause(60);
      const during = context();
      await answer(run, finished(run));
      console.log(JSON.stringify({ early, during, after: context(), cards: allByClass(run.root, "ns-chat-context").length }));
      render(null, run.root);
    """
    out = run_folder_scene(EXECUTOR + script)
    assert out["early"] is None                                     # the task does not exist yet: nothing is invented
    assert out["during"] == "Trabaja ahora: Codex"
    assert out["after"] == "Ninguna app trabaja ahora" and out["cards"] == 1


# --------------------------------------------------------------------------- C5: the words under 10 % and after a limit

@needs_node
def test_the_line_under_ten_percent_says_the_chain_will_stop_if_agy_has_to_work_again():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      const result = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        const of = (band) => m.chainStopText({ stop: "quota_warning", quota_warning: { band } }, {});
        const limit = (extra) => m.chainStopText({ stop: "quota", round: 1 }, { author: "Codex", reviewer: "Antigravity (agy)", ...extra });
        result[lang] = { low: of("pause_floor"), floor: of("launch_floor"), limit: limit({}), left: limit({ unreviewed: true }) };
      }
      console.log(JSON.stringify(result));
    """)
    for lang, words, today, left in (
            ("es", ("solo para este paso", "tiene que trabajar otra vez", "la revisión se detendrá", "0 %"),
             "el siguiente aviso vuelve a preguntar", "quedó sin revisar"),
            ("en", ("this step only", "has to work again", "the review will stop", "0 %"),
             "the next warning asks again", "was left unreviewed")):
        found = out[lang]
        assert all(word in found["low"] for word in words) and today not in found["low"], found["low"]
        assert today in found["floor"] and words[2] not in found["floor"]
        assert left not in found["limit"] and found["left"].startswith(found["limit"]) and left in found["left"]
        assert "Codex" in found["left"]


@needs_node
@pytest.mark.parametrize("last_review", ["cancelled", "paused", "submitted"])
def test_a_limit_after_a_change_says_the_last_change_was_not_reviewed(last_review):
    out = chat(r"""
      threeApps();
      reviewerState = __STATE__;
      review = { task_id: REVIEWER, state: __STATE__, executor_id: "antigravity_cli", verdict: __STATE__ === "submitted" ? "needs_changes" : null };
      chain = chainOf({ step: "waiting_person", stop: "quota", round: 1, rounds: 1 });
      const root = await open({ lang: "es" });
      await waitUntil(() => Boolean(chainRow(root)), 5000, "the stop");
      await pause(150);
      console.log(JSON.stringify({ text: chainRow(root).textContent }));
      render(null, root);
    """.replace("__STATE__", json.dumps(last_review)))
    assert out["text"].startswith("Límite alcanzado.")
    assert ("quedó sin revisar" in out["text"]) is (last_review != "submitted")


def test_the_server_leaves_the_facts_that_say_so_when_the_second_review_meets_the_limit(agy, monkeypatch):
    """The page reads «unreviewed» from these: the chain's round, its stop and the state of its newest reviewer."""
    author = post_launch(agy, launch_body("codex_cli", model=AUTHOR_MODEL)).json()["task_id"]
    Script(agy, monkeypatch, quota={"review": [100, 0]}, verdicts={"review": ["needs_changes"]})
    ask_chain(agy, author, rounds=1)
    status = agy.client.get(f"/gui/api/executors/launch/{author}", headers=agy.auth).json()
    assert (status["chain"]["stop"], status["chain"]["round"]) == ("quota", 1), status["chain"]
    assert status["review"]["task_id"] == status["chain"]["reviewer_task_id"]
    assert status["review"]["state"] not in ("submitted", "accepted")


# --------------------------------------------------------------------------- C6: fresh quota, C7: the hint

@needs_node
def test_each_typed_request_reads_the_quota_again_and_an_old_answer_never_covers_a_new_one():
    out = chat(r"""
      chainApps();
      const reads = () => calls.filter((call) => call.path === "/gui/api/connections").length;
      const quotaIn = (root) => (facts(root) || []).filter((row) => row[0] === "Cuota de Copilot").map((row) => row.slice(1).join(" "))[0] ?? null;
      const withCopilot = (used) => ({ connections: [api.connections[0], measured(copilotRow, [{ window: "monthly", used_percent: used }], agoIso(1))] });
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      const start = reads();
      await confirmTyped_(root, "que lo revise Copilot");
      const first = { quota: quotaIn(root), reads: reads() - start };
      api.connections = withCopilot(88).connections;
      await confirmTyped_(root, "que lo revise Copilot");
      const second = { quota: quotaIn(root), reads: reads() - start };
      // Two requests in a row: the first read answers last, with an older figure.
      const old = gated();
      let asked = 0;
      api.routes["GET /gui/api/connections"] = async () => {
        asked += 1;
        if (asked > 1) return reply(withCopilot(91));
        await old.promise;
        return reply(withCopilot(12));
      };
      await say(root, "que lo revise Copilot");
      await pause(60);
      const reading = { says: root.textContent.includes("Leyendo la cuota…"), plan: Boolean(plan(root)) };
      await say(root, "que lo revise Copilot");
      await waitUntil(() => (quotaIn(root) || "").includes("91 %"), 5000, "the new figure");
      old.open();
      await pause(150);
      const last = { quota: quotaIn(root), posts: askPosts().length, note: note(root)?.textContent ?? null };
      console.log(JSON.stringify({ first, second, reading, last }));
      render(null, root);
      async function confirmTyped_(where, text) {
        const before = reads();
        await say(where, text);
        await waitUntil(() => reads() > before && Boolean(plan(where)) && confirmButton(where)?.disabled === false, 5000, "the line, with a new read");
      }
    """)
    assert "40 %" in out["first"]["quota"] and out["first"]["reads"] >= 1
    assert "88 %" in out["second"]["quota"] and out["second"]["reads"] > out["first"]["reads"]
    assert out["reading"]["plan"] is False and out["reading"]["says"] is True
    assert "91 %" in out["last"]["quota"] and out["last"]["posts"] == 0 and out["last"]["note"] is None


@needs_node
def test_text_for_the_app_while_the_apps_are_read_leaves_no_late_line_to_confirm():
    out = chat(r"""
      chainApps();
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      const old = gated();
      api.routes["GET /gui/api/connections"] = async () => { await old.promise; return reply({ connections: api.connections }); };
      await say(root, "que lo revise Copilot");
      await pause(40);
      await say(root, "Sí, lo acepto");
      await waitUntil(() => plainPosts().length === 1, 5000, "the acceptance");
      old.open();
      await pause(150);
      console.log(JSON.stringify({ plan: Boolean(plan(root)), posts: askPosts().length }));
      render(null, root);
    """)
    assert out == {"plan": False, "posts": 0}


@needs_node
@pytest.mark.parametrize("lang", ["es", "en"])
def test_the_hint_of_the_box_says_what_is_missing_until_enter_can_confirm(lang):
    out = chat(r"""
      chainApps();
      scope = "broken";
      const ES_ = __LANG__ === "es";
      const root = await open({ lang: __LANG__ });
      await waitGhost(root, ES_ ? "Sí, lo acepto" : "Yes, I accept it");
      await say(root, ES_ ? "que lo revise Copilot" : "have Copilot review it");
      await waitUntil(() => Boolean(rereadButton(root)), 5000, "the held line");
      await waitGhost(root, ES_ ? "Confirmar" : "Confirm");
      const held = hint(root);
      scope = "one_step";
      click(rereadButton(root));
      await waitUntil(() => confirmButton(root)?.disabled === false, 5000, "ready");
      await pause(60);
      console.log(JSON.stringify({ held, ready: hint(root) }));
      render(null, root);
    """, lang)
    enter = {"es": "Pulsa Enter para confirmar", "en": "Press Enter to confirm"}[lang]
    missing = texts(lang)["new_session.chain_confirm_settings_failed"]
    assert enter not in out["held"] and missing in out["held"]
    assert enter in out["ready"]


def test_the_texts_are_in_both_languages_and_name_nothing_internal():
    en, es = texts("en"), texts("es")
    assert list(en) == list(es)
    for key, after in (("new_session.confirm_reason_warning_ask", "new_session.confirm_reason_warning"),
                       ("new_session.chain_stop.quota_unreviewed", "new_session.chain_stop.sensitive_path_unnamed"),
                       ("new_session.chain_quota_once_paused", "new_session.chain_quota_scope_note")):
        for found in (en, es):
            keys = list(found)
            assert keys.index(key) == keys.index(after) + 1, key
            assert not re.search(r"chain|cadena|executor|ejecutor|_floor", found[key], re.I), found[key]
        assert en[key] != es[key]


# --------------------------------------------------------------------------- the real server

def _detector(**_kwargs):
    apps = [{"app": app, "detection": "detected", "version": "1.2.3", "session": {"state": "signed_in"}}
            for app in ("claude", "codex", "copilot", "agy")]
    return {"contexts": {"packaged_process": {"apps": apps}}}


def _plans(left: int):
    """The usage reading the page's connections come from: Codex at rest and agy with ``left`` % of its quota."""
    def read():
        now = datetime.now(timezone.utc)
        source = {"kind": "test", "observed_at": (now - timedelta(minutes=5)).isoformat()}
        week, soon = (now + timedelta(days=3)).isoformat(), (now + timedelta(hours=3)).isoformat()
        windows = [{"window": name, "group": group, "used_percent": 100 - left, "resets_at": resets}
                   for group in ("Gemini Models", "Claude and GPT models")
                   for name, resets in (("weekly", week), ("five_hour", soon))]
        return {"generated_at": now.isoformat(), "apps": [
            {"app": "codex", "status": "ok", "windows": [{"window": "weekly", "used_percent": 20, "resets_at": week}],
             "source": source},
            {"app": "antigravity", "status": "ok", "windows": windows, "source": source}]}
    return read


class Live:
    """The GUI server of a fake world on a free port, with an author's finished chat and a reviewer that waits at a file."""

    def __init__(self, world, left: int = 100):
        self.world = world
        world.services.connections.detector = _detector
        world.services.usage.plans = _plans(left)
        response = post_launch(world, launch_body("codex_cli", model=AUTHOR_MODEL, launch_ref=REF))
        assert response.status_code == 200 and response.json()["task_id"] == AUTHOR, response.text
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        app = create_app(services=world.services)
        self.code = app.state.approval_sessions.bootstrap_code = "live-approval-code"
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning", timeout_graceful_shutdown=3))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        deadline = time.monotonic() + 20
        while not self.server.started:
            assert time.monotonic() < deadline, "the GUI server did not start"
            time.sleep(0.02)

    def hold(self, path):
        """agy's run waits while ``path`` exists (a minute at most), so it stays open for as long as the test needs."""
        path.write_text("wait", encoding="utf-8")
        script = self.world.fake_agy.script
        source = script.read_text(encoding="utf-8")
        mark = 'out = part.get("stdout", [])\n'
        assert source.count(mark) == 1
        script.write_text(source.replace(mark, "for _turn in range(1200):\n    if usage_call or not os.path.exists("
                                         + repr(str(path)) + "):\n        break\n    time.sleep(0.05)\n" + mark),
                          encoding="utf-8")

    def close(self):
        self.server.should_exit = True
        self.thread.join(20)
        assert not self.thread.is_alive(), "the GUI server did not stop"


@pytest.fixture
def live(world, tmp_path):
    servers = []

    def start(left: int = 100):
        servers.append(Live(world, left))
        return servers[-1]

    yield start
    (tmp_path / "hold").unlink(missing_ok=True)
    for server in servers:
        server.close()
    wait_chain()


# The chat's own code against the server: every request goes over the network, with the browser's approval cookie.
NETWORK = r"""
  const { unlinkSync } = await import("node:fs");
  const base = "http://127.0.0.1:" + __PORT__;
  const session = await nativeFetch(base + "/gui/api/approvals/session", { method: "POST",
    headers: { Authorization: "Bearer " + __TOKEN__, "Content-Type": "application/json" }, body: JSON.stringify({ code: __CODE__ }) });
  const cookie = (session.headers.get("set-cookie") || "").split(";")[0];
  if (!cookie) throw new Error("no approval session: " + session.status);
  globalThis.fetch = async (path, options = {}) => {
    const call = { method: options.method || "GET", path, body: options.body ? JSON.parse(options.body) : undefined };
    calls.push(call);
    const answer = await nativeFetch(base + path, { ...options, headers: { ...options.headers, Authorization: "Bearer " + __TOKEN__,
      ...(path.startsWith("/gui/api/approvals/") ? { Cookie: cookie } : {}) } });
    call.status = answer.status;
    return answer;
  };
  const release = () => unlinkSync(__HOLD__);
  const serverStatus = async (id = TASK_ID) => (await nativeFetch(base + "/gui/api/executors/launch/" + id,
    { headers: { Authorization: "Bearer " + __TOKEN__ } })).json();
  const waitServer = async (predicate, label) => {
    for (const end = performance.now() + 60000; performance.now() < end; await pause(20)) if (predicate(await serverStatus())) return;
    throw new Error("Timed out waiting for the server: " + label + " " + JSON.stringify((await serverStatus()).chain));
  };
  const waitPage = async (predicate, label) => {
    for (const end = performance.now() + 60000; performance.now() < end; await pause(20)) if (predicate()) return;
    throw new Error("Timed out waiting for " + label + ": " + JSON.stringify((await serverStatus()).chain));
  };
  const ready = (root) => waitPage(() => confirmButton(root)?.disabled === false, "the line to confirm");
"""


def live_chat(server: Live, steps: str, tmp_path) -> dict:
    script = ("const nativeFetch = globalThis.fetch.bind(globalThis);\n" + FOLDER_SCENE
              + EXECUTOR.replace("const ready =", "const typedReady =") + CLOCK + CHAT + NETWORK + steps)
    for name, value in (("__PORT__", server.port), ("__TOKEN__", server.world.token), ("__CODE__", server.code),
                        ("__HOLD__", str(tmp_path / "hold")), ("__GUI_MODE__", (JS / "gui-mode.js").as_uri()),
                        ("__I18N__", (JS / "i18n.js").as_uri()), ("__NEW_SESSION__", (JS / "new-session.js").as_uri()),
                        ("__PREACT__", (STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())):
        script = script.replace(name, json.dumps(value))
    done = subprocess.run([NODE, "--input-type=module", "-"], input=script, capture_output=True, text=True,
                          encoding="utf-8", timeout=150, env=os.environ.copy())
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@needs_node
def test_on_the_real_server_the_first_review_shows_and_is_followed_while_it_runs(agy, live, tmp_path):
    server = live()
    server.hold(tmp_path / "hold")
    out = live_chat(server, r"""
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      await say(root, "que lo revise agy");
      await ready(root);
      enter(root);
      enter(root);
      click(confirmButton(root));
      await waitServer((status) => status.review?.state === "running", "the reviewer runs");
      const seen = () => ({ line: line(root)?.textContent ?? null, stop: Boolean(buttonNamed(root, "Detener")), plan: Boolean(plan(root)),
        accept: byClass(root, "ns-accept-offer")?.textContent ?? "", error: byClass(root, "ns-review-error")?.textContent ?? null });
      await waitPage(() => line(root) && !byClass(root, "ns-accept-offer")?.textContent.includes("aceptas"), "the review takes the place of the question");
      const sent = seen();
      const reads = authorReads();
      await advance(4000);
      await waitPage(() => byClass(root, "ns-chat-context-now")?.textContent.includes("Antigravity"), "the step read from the server");
      const first = { ...seen(), reads: authorReads() - reads };
      await say(root, "Sí, lo acepto");
      await pause(150);
      const yes = { state: (await serverStatus()).task.state, note: note(root)?.textContent ?? null };
      release();
      await waitServer((status) => status.chain?.step === "waiting_person", "the chain ends");
      for (let turn = 0; turn < 5 && !byClass(root, "ns-decision-prompt"); turn += 1) { await advance(4000); await pause(200); }
      await waitPage(() => Boolean(byClass(root, "ns-decision-prompt")), "the decision");
      console.log(JSON.stringify({ sent, first, yes, ended: seen(), reviews: askPosts().map((call) => [call.status, Boolean(call.body.approval_id)]),
        accepts: plainPosts().length + decisionPosts().length }));
      render(null, root);
    """, tmp_path)
    for seen in (out["sent"], out["first"]):
        assert seen["line"] and seen["line"].startswith("Antigravity está revisando…"), seen
        assert seen["stop"] is True and seen["plan"] is False and "aceptas" not in seen["accept"] and seen["error"] is None
    assert out["first"]["reads"] == 1
    assert out["yes"]["state"] == "submitted" and "Hay una revisión en marcha" in out["yes"]["note"]
    assert out["accepts"] == 0 and out["reviews"] == [[409, False], [200, True]]
    assert out["ended"]["stop"] is False and out["ended"]["error"] is None
    assert len(agy.fake_agy.runs()) == 1


@needs_node
def test_on_the_real_server_stop_works_with_the_post_open(agy, live, tmp_path):
    server = live()
    server.hold(tmp_path / "hold")
    out = live_chat(server, r"""
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      await say(root, "que lo revise agy");
      await ready(root);
      click(confirmButton(root));
      await waitServer((status) => status.review?.state === "running", "the reviewer runs");
      const open_ = askPosts().filter((call) => call.body.approval_id && call.status === undefined).length;
      click(buttonNamed(root, "Detener"));
      await waitPage(() => Boolean(buttonNamed(root, "Sí, detener")), "the question");
      click(buttonNamed(root, "Sí, detener"));
      await waitPage(() => chainRow(root)?.textContent.startsWith("Se detuvo."), "the stopped line");
      await waitPage(() => askPosts().every((call) => call.status !== undefined), "the end of the POST");
      await pause(250);
      console.log(JSON.stringify({ open: open_, alerts: alerts(root), row: chainRow(root).textContent, stop: Boolean(buttonNamed(root, "Detener")),
        line: line(root)?.textContent ?? null, accept: byClass(root, "ns-accept-offer")?.textContent ?? "",
        chain: (await serverStatus()).chain.stop }));
      render(null, root);
    """, tmp_path)
    assert out["open"] == 1 and out["chain"] == "stopped_by_person"
    assert out["alerts"] == [] and out["stop"] is False and out["line"] is None
    assert "aceptas" in out["accept"]                                # the work is the person's to decide again


@needs_node
@pytest.mark.parametrize("left, policy", [(LAUNCH_FLOOR, "ask"), (PAUSE_FLOOR, "ask"), (LAUNCH_FLOOR, "accept_on_confirm")])
def test_on_the_real_server_a_warning_already_there_stops_and_asks_unless_the_setting_accepts_it(
        agy, live, monkeypatch, tmp_path, left, policy):
    if policy != "ask":
        agy.services.gui_settings.set_chain_quota_warning(policy)
    server = live(left)
    real_usage = backend.usage                       # both agy pools, whatever model the page proposes
    monkeypatch.setattr(backend, "usage", lambda percent: real_usage(percent).replace("\t100%", f"\t{percent}%"))
    script = Script(agy, monkeypatch, quota={"review": [left, left]})
    out = live_chat(server, r"""
      const ASKS = __ASKS__;
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      await say(root, "que lo revise agy");
      await ready(root);
      const said = allElements(plan(root)).filter((node) => node.localName === "li").map((node) => node.textContent).join(" ");
      const note_ = Boolean(quotaNote(root));
      click(confirmButton(root));
      let warned = null;
      if (ASKS) {
        await waitPage(() => buttonNamed(root, "Aceptar el aviso y seguir")?.disabled === false, "the question");
        await pause(150);
        const stop = (await serverStatus()).chain;
        warned = { text: chainRow(root).textContent, alerts: alerts(root), band: stop.quota_warning.band, step: stop.step };
        click(buttonNamed(root, "Aceptar el aviso y seguir"));
      }
      await waitServer((status) => status.chain?.step === "waiting_person" && !status.chain.stop, "the chain ends");
      console.log(JSON.stringify({ said, note: note_, warned, bodies: askPosts().map((call) => call.body) }));
      render(null, root);
    """.replace("__ASKS__", json.dumps(policy == "ask")), tmp_path)
    wait_chain()
    flags = [kwargs.get("accept_quota_warning") is True for task, kwargs in script.calls if kind_of(task) == "review"]
    assert "Antigravity" in out["said"]
    if policy == "ask":
        assert WARNS["es"] in out["said"] and out["note"] is False
        assert all("accept_quota_warning" not in body for body in out["bodies"])
        assert flags == [False, True]                    # it stopped, and only the person's click on the warning went on
        assert out["warned"]["alerts"] == [] and out["warned"]["step"] == "waiting_person"
        assert out["warned"]["band"] == ("launch_floor" if left == LAUNCH_FLOOR else "pause_floor")
        assert ("la revisión se detendrá" in out["warned"]["text"]) is (left == PAUSE_FLOOR)
    else:
        assert WARNS["es"] not in out["said"] and out["note"] is True and out["warned"] is None
        assert out["bodies"][-1]["accept_quota_warning"] is True and flags == [True]


@needs_node
@needs_edge
def test_stop_is_visible_and_44_pixels_high_while_the_first_review_runs(agy, live, tmp_path):
    """The real page in Edge, at 390 and 1280 pixels, with the POST of the first review open."""
    server = live()
    server.hold(tmp_path / "hold")
    measure = r"""(() => {
        const visible = (node) => { const box = node.getBoundingClientRect(); return box.width > 0 && box.height > 0; };
        const stop = [...document.querySelectorAll(".ns-review button")].find((node) => node.innerText.trim() === "Detener" && visible(node));
        stop?.scrollIntoView({ block: "center" });
        const box = stop?.getBoundingClientRect();
        const hit = box && document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
        return { stop: box ? [box.width, box.height, box.left, innerWidth - box.right] : null, onTop: Boolean(hit && stop.contains(hit)),
          overflow: document.documentElement.scrollWidth - innerWidth, panel: Boolean(document.querySelector(".ns-review-panel, .ns-chain-plan")),
          line: document.querySelector(".ns-review-line")?.innerText ?? null,
          accept: document.querySelector(".ns-accept-offer")?.innerText ?? "" };
      })()"""
    body = f"""
      const until = async (expression, label) => {{
        for (let tries = 0; tries < 400; tries += 1) {{
          if (await evaluate(`Boolean(${{expression}})`)) return;
          await new Promise((resolve) => setTimeout(resolve, 50));
        }}
        throw new Error("Timed out waiting for " + label + ": " + await evaluate("document.body.innerText"));
      }};
      const write = async (text) => {{
        await evaluate(`document.querySelector("#ns-composer-input").focus()`);
        await send("Input.insertText", {{ text }});
        await until(`document.querySelector("#ns-composer-input").value === ${{JSON.stringify(text)}}`, "the text");
        await send("Input.dispatchKeyEvent", {{ type: "keyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, text: "\\r" }});
        await send("Input.dispatchKeyEvent", {{ type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 }});
      }};
      await resize(390, 844);
      await send("Page.addScriptToEvaluateOnNewDocument", {{ source: `try {{ localStorage.setItem("multiagent.gui.language", "es"); }} catch (_) {{}}` }});
      await send("Page.navigate", {{ url: {json.dumps(f"http://127.0.0.1:{server.port}/gui/#token={agy.token}&approval={server.code}")} }});
      await until(`document.querySelector("#ns-composer-input")`, "the page");
      await evaluate(`location.hash = "#new/exec/{AUTHOR}"`);
      await until(`document.querySelector("#ns-composer-input")?.getAttribute("placeholder") === "Sí, lo acepto"`, "the chat");
      await write("que lo revise agy");
      const confirm = `[...document.querySelectorAll(".ns-chain-plan button")].find((node) => node.innerText.trim() === "Confirmar" && !node.disabled)`;
      await until(confirm, "the line to confirm");
      await evaluate(`(() => {{ const button = ${{confirm}}; button.click(); button.click(); }})()`);
      await until(`document.querySelector(".ns-review-line")`, "the review");
      cases.push(await evaluate({json.dumps(measure)}));
      await resize(1280, 800);
      await new Promise((resolve) => setTimeout(resolve, 300));
      cases.push(await evaluate({json.dumps(measure)}));
    """
    done = subprocess.run(
        [NODE, "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END, str(STATIC_DIR / "app.css"),
         str(STATIC_DIR / "new-session.css"), str(EDGE), str(tmp_path / "edge-profile")],
        capture_output=True, text=True, encoding="utf-8", timeout=120, env=os.environ.copy())
    assert done.returncode == 0, done.stderr
    for seen in json.loads(done.stdout):
        assert seen["line"].startswith("Antigravity está revisando…") and seen["panel"] is False, seen
        assert "aceptas" not in seen["accept"], seen
        width, height, left, right = seen["stop"]
        assert width >= 44 and height >= 44 and left >= 0 and right >= 0 and seen["onTop"] is True, seen
        assert seen["overflow"] <= 0, seen
    assert len(agy.fake_agy.runs()) == 1
