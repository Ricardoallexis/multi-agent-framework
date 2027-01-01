# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T40: ask another app to review an app's result from its chat, read the verdict there and decide with one click.

The person asks for the review; nothing starts by itself when the author ends. The panel proposes the first active app other
than the author's (or the same app with another model), the person may change it, and «Start review» sends one POST. The
reviewer's line counts its time under the author's answer, its answer comes with the report card, and the two decisions
(«Accept with this review», «Ask for changes with this») ask for a confirmation once. The network and the clock are fakes."""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from edge_gate import EDGE, needs_edge
from multiagent.gui import STATIC_DIR
from tests.test_gui5_t16 import EDGE_BOOT, EDGE_END
from tests.test_gui_executor_chat_tracking import CLOCK
from tests.test_gui_executor_reopen import REOPEN, REF, TASK_ID
from tests.test_gui_executor_send_approves import EXECUTOR
from tests.test_gui_project_folders import run_folder_scene


NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
JS = STATIC_DIR / "js"


def run_model(body: str) -> dict:
    script = body.replace("__MODEL__", json.dumps((JS / "new-session-model.js").as_uri())) \
        .replace("__I18N__", json.dumps((JS / "i18n.js").as_uri()))
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", timeout=60, cwd=STATIC_DIR)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


# --- the pure model --------------------------------------------------------------------------------------------------

@needs_node
def test_default_reviewer_is_the_first_other_active_app_then_the_same_app_with_another_model():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const app = (id, models, extra = {}) => ({ id, label: id, models, available: true, ...extra });
      const codex = app("codex_cli", ["gpt-test", "gpt-other"]);
      const copilot = app("copilot_cli", ["gpt-6-luna", "gpt-6-mini"]);
      const claude = app("claude_cli", ["claude-m"]);
      console.log(JSON.stringify({
        other: m.defaultReviewer([codex, copilot], { executorId: "codex_cli", model: "gpt-test" }),
        order: m.defaultReviewer([codex, claude, copilot], { executorId: "codex_cli", model: "gpt-test" }),
        authorLater: m.defaultReviewer([claude, codex], { executorId: "claude_cli", model: "claude-m" }),
        same: m.defaultReviewer([codex], { executorId: "codex_cli", model: "gpt-test" }),
        sameLast: m.defaultReviewer([codex], { executorId: "codex_cli", model: "gpt-other" }),
        noOtherModel: m.defaultReviewer([app("codex_cli", ["gpt-test"])], { executorId: "codex_cli", model: "gpt-test" }),
        none: m.defaultReviewer([], { executorId: "codex_cli", model: "gpt-test" }),
        off: m.defaultReviewer([codex, app("copilot_cli", ["gpt-6-luna"], { available: false })], { executorId: "codex_cli", model: "gpt-test" }),
        copilotNeedsAModel: m.defaultReviewer([codex, app("copilot_cli", [])], { executorId: "codex_cli", model: "gpt-test" }),
        noModelList: m.defaultReviewer([codex, app("claude_cli", [])], { executorId: "codex_cli", model: "gpt-test" }),
        bad: m.defaultReviewer(null, null),
        choices: m.reviewChoices([codex, copilot], { executorId: "codex_cli", model: "gpt-test" }).map((c) => [c.id, c.models]),
      }));
    """)
    assert out["other"] == {"executorId": "copilot_cli", "model": "gpt-6-luna"}
    assert out["order"] == {"executorId": "claude_cli", "model": "claude-m"}          # the order of «Apps» decides
    assert out["authorLater"] == {"executorId": "codex_cli", "model": "gpt-test"}
    assert out["same"] == {"executorId": "codex_cli", "model": "gpt-other"}
    assert out["sameLast"] == {"executorId": "codex_cli", "model": "gpt-test"}
    assert out["noOtherModel"] is None and out["none"] is None and out["bad"] is None
    assert out["off"] == {"executorId": "codex_cli", "model": "gpt-other"}            # an app that is off never reviews
    assert out["copilotNeedsAModel"] == {"executorId": "codex_cli", "model": "gpt-other"}
    assert out["noModelList"] == {"executorId": "claude_cli", "model": ""}            # no list: the app's own default
    assert out["choices"] == [["codex_cli", ["gpt-other"]], ["copilot_cli", ["gpt-6-luna", "gpt-6-mini"]]]


@needs_node
def test_review_offer_follows_the_task_label_and_the_reviewer_state():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const task = (state = "submitted", key = "review") => ({ state, label: { key } });
      const flags = (task, review) => { const o = m.reviewOffer(task, review); return [o.ask, o.running, o.decide, o.line, o.failed]; };
      console.log(JSON.stringify({
        fresh: flags(task(), null),
        notReview: flags(task("submitted", "done"), null),
        working: flags(task("running"), null),
        accepted: flags(task("accepted"), null),
        open: flags(task(), { state: "open" }),
        running: flags(task(), { state: "running" }),
        claimed: flags(task(), { state: "claimed" }),
        submitted: flags(task(), { state: "submitted" }),
        reviewerAccepted: flags(task(), { state: "accepted" }),
        failed: flags(task(), { state: "failed" }),
        cancelled: flags(task(), { state: "cancelled" }),
        reviewer: flags(task(), { reviews: "gui-executor-x" }),
        decidedAuthor: flags(task("accepted"), { state: "accepted" }),
        nothing: flags(null, null),
      }));
    """)
    # [ask, running, decide, line, failed]
    assert out["fresh"] == [True, False, False, False, False]
    assert out["notReview"] == [False] * 5 and out["working"] == [False] * 5 and out["nothing"] == [False] * 5
    assert out["accepted"] == [False] * 5
    assert out["open"] == [True, False, False, False, False]                     # made but never started: it can be asked again
    assert out["running"] == [False, True, False, True, False] and out["claimed"] == [False, True, False, True, False]
    assert out["submitted"] == [False, False, True, True, False] and out["reviewerAccepted"] == [False, False, True, True, False]
    assert out["failed"] == [False, False, False, True, True]
    assert out["cancelled"] == [True, False, False, False, False]                # a cancelled one may be asked again
    assert out["reviewer"] == [False] * 5                                        # the reviewer's own chat has no review of its own
    assert out["decidedAuthor"] == [False, False, False, True, False]            # the line stays once the author is closed


@needs_node
def test_review_line_names_the_app_with_its_model_only_in_advanced_mode():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      const result = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        const base = { app: "Copilot", model: "gpt-6-luna" };
        result[lang] = {
          running: [m.reviewLine({ ...base, state: "running" }, true), m.reviewLine({ ...base, state: "running" }, false)],
          done: [m.reviewLine({ ...base, state: "submitted", verdict: "needs_changes" }, true),
            m.reviewLine({ ...base, state: "accepted" }, false)],
          failed: m.reviewLine({ ...base, state: "failed" }, true), none: m.reviewLine(null, true),
        };
      }
      console.log(JSON.stringify(result));
    """)
    en, es = out["en"], out["es"]
    assert [item["text"] for item in en["running"]] == ["Copilot is reviewing…", "Copilot (gpt-6-luna) is reviewing…"]
    assert en["running"][0]["phase"] == "running"
    assert es["running"][0]["text"] == "Copilot está revisando…"
    assert en["done"][0] == {"phase": "done", "text": "Copilot finished its review · Verdict: Needs changes"}
    assert es["done"][0]["text"].startswith("Copilot terminó su revisión · Veredicto: ")
    assert "gpt-6-luna" in en["done"][1]["text"] and en["done"][1]["phase"] == "done"
    assert en["failed"]["phase"] == "failed" and en["failed"]["text"] and es["failed"]["text"] != en["failed"]["text"]
    assert en["none"] is None and es["none"] is None


# --- the chat --------------------------------------------------------------------------------------------------------

SCENE = REOPEN.replace("__REF__", json.dumps(REF)) + r"""
  const REVIEWER = TASK_ID + "-review-1";
  const REVIEWER_PATH = "/gui/api/executors/launch/" + REVIEWER;
  const TASK_PATH = "/gui/api/tasks/" + TASK_ID;
  const T0 = Date.now() - 600000;
  let author = { id: TASK_ID, state: "submitted", label: { key: "review" }, revision: 7 };
  let review = null;
  let reviewerState = "running";
  let reviewerAt = Date.now();
  let askError = 0;
  let decisionError = 0;
  let gate = null;
  const codexRow = { id: "codex_cli", enabled: true, available: true };
  const copilotRow = { id: "copilot_cli", enabled: true, available: true };
  const options = (...apps) => apps.map((id) => ({ executor_id: id, available: true, efforts: [],
    models: id === "codex_cli" ? ["gpt-test", "gpt-other"] : ["gpt-6-luna", "gpt-6-mini"] }));
  const authorStatus = () => {
    const status = doneOf(T0, 250, { review });
    status.task.state = author.state;
    return status;
  };
  const reviewerStatus = () => ({ executors: [], request: { executor_id: "copilot_cli", model: "gpt-6-luna" },
    task: { task_id: REVIEWER, state: reviewerState, status: reviewerState, attempt: 1, sessions: [], attempts: reviewerState === "submitted"
      ? [{ outcome: "submitted", created_at: iso(reviewerAt + 90000), usage: { total_tokens: 900 } }] : [],
      routings: [{ seq: 1, created_at: iso(reviewerAt), executor_id: "copilot_cli", model: "gpt-6-luna" }], continuity: { mode: "manual" } },
    latest_result: reviewerState === "submitted" ? { summary: "The page title is fine.", verdict: "needs_changes", attempt: 1,
      ref: "result://" + REVIEWER + "/1", risks: ["Footer not checked"] } : null });
  const reviewOf = () => ({ task_id: REVIEWER, state: reviewerState, executor_id: "copilot_cli",
    verdict: reviewerState === "submitted" ? "needs_changes" : null });
  api.routes["GET " + STATUS_PATH] = () => reply(authorStatus());
  api.routes["GET " + REVIEWER_PATH] = () => reply(reviewerStatus());
  api.routes["GET " + TASK_PATH] = () => reply({ ...author });
  api.routes["POST " + STATUS_PATH + "/review"] = async (body) => {
    if (gate) await gate;
    if (askError) return reply({ detail: { code: "invalid_state", message: "Server refusal", details: { reason: "executor_unavailable" } } }, askError);
    reviewerAt = Date.now();
    reviewerState = "running";
    review = reviewOf();
    return reply({ task_id: REVIEWER, author_task_id: TASK_ID, created: true, launch: { outcome: "running" },
      status: reviewerStatus(), limit: null }, 202);
  };
  api.routes["POST " + STATUS_PATH + "/review/decision"] = (body) => {
    if (decisionError) return reply({ detail: { code: "invalid_state", message: "Changed", details: { reason: "stale_revision" } } }, decisionError);
    author = { ...author, state: body.action === "accept" ? "accepted" : "needs_changes", revision: author.revision + 1,
      label: { key: body.action === "accept" ? "done" : "needs_changes" } };
    return reply({ task_id: TASK_ID, review_task_id: REVIEWER, action: body.action, status: authorStatus() });
  };
  const askPosts = () => calls.filter((call) => call.method === "POST" && call.path === STATUS_PATH + "/review");
  const decisionPosts = () => calls.filter((call) => call.method === "POST" && call.path === STATUS_PATH + "/review/decision");
  const writesOf = () => calls.filter((call) => call.method !== "GET");
  const radio = (root, kind, value) => allElements(root).find((node) => node.localName === "input"
    && node.getAttribute("data-kind") === kind && node.getAttribute("data-value") === value);
  const ask = (root) => buttonNamed(root, ES ? "Pedir revisión a otra app" : "Ask another app to review");
  const panel = (root) => byClass(root, "ns-review-panel");
  const line = (root) => byClass(root, "ns-review-line");
  const rvAnswer = (root) => byClass(root, "ns-review-answer");
  const decision = (root) => byClass(root, "ns-review-decision");
  const confirmBox = (root) => byClass(root, "ns-review-confirm");
  // The words the review itself shows: the shared «?» helps of the page are left out (they are their own, older text).
  const plain = (node) => (node.nodeType === 3 ? node.data : hasClass(node, "help-block") ? "" : node.childNodes.map(plain).join(" "));
  const reviewText = (root) => (byClass(root, "ns-review") ? plain(byClass(root, "ns-review")) : "");
  const open = async (opts = { lang: "es" }) => {
    ES = opts.lang === "es";
    const root = await reopen("#new/exec/" + TASK_ID, { mode: MODE, ...opts });
    await waitUntil(() => Boolean(byClass(root, "ns-executor-response")), 5000, "the answer");
    return root;
  };
  let ES = true;
  // GUI5-T49: the buttons these scenes press are in the bubble in advanced mode; simple mode has them in «＋» and answers in the box.
  let MODE = "advanced";
  const openPlusMenu = async (root) => {
    click(byClass(root, "ns-plus"));
    await waitUntil(() => Boolean(byClass(root, "ns-plus-menu")), 5000, "the + menu");
  };
"""


def scene(steps: str, clock: str = CLOCK) -> dict:
    return run_folder_scene(EXECUTOR + clock + SCENE + steps)


@needs_node
def test_nothing_starts_by_itself_and_the_offer_needs_a_submitted_result_with_the_review_label():
    out = scene(r"""
      api.connections = [codexRow, copilotRow];
      api.executors = options("codex_cli", "copilot_cli");
      const root = await open();
      await waitUntil(() => Boolean(ask(root)), 5000, "the ask button");
      await pause(80);
      const first = { button: Boolean(ask(root)), panel: Boolean(panel(root)), writes: writesOf().length };
      render(null, root);
      author = { ...author, label: { key: "done" } };
      const other = await open();
      await pause(120);
      const hidden = { button: Boolean(ask(other)), text: reviewText(other) };
      render(null, other);
      author = { ...author, label: { key: "review" }, state: "running" };
      const midRun = await open();
      await pause(120);
      console.log(JSON.stringify({ first, hidden, running: Boolean(ask(midRun)) }));
      render(null, midRun);
    """)
    assert out["first"] == {"button": True, "panel": False, "writes": 0}
    assert out["hidden"] == {"button": False, "text": ""}
    assert out["running"] is False


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_panel_proposes_copilot_to_a_codex_author_and_the_person_can_change_it(mode):
    out = scene(r"""
      api.connections = [codexRow, copilotRow];
      api.executors = options("codex_cli", "copilot_cli");
      const root = await open({ lang: "es", mode: __MODE__ });
      if (__MODE__ === "simple") await openPlusMenu(root);
      await waitUntil(() => Boolean(ask(root)), 5000, "the ask button");
      click(ask(root));
      await waitUntil(() => Boolean(panel(root)) && Boolean(radio(root, "review-app", "copilot_cli")), 5000, "the panel");
      const proposed = { app: radio(root, "review-app", "copilot_cli").checked, codex: radio(root, "review-app", "codex_cli")?.checked ?? null,
        model: radio(root, "review-model", "gpt-6-luna")?.checked ?? null, posts: askPosts().length,
        // GUI5-T56: the choice is the fieldsets of the panel; the box of the confirmation names every role's model in both modes.
        text: allByClass(panel(root), "ns-review-choices").map((node) => node.textContent).join(" "),
        confirm: byClass(panel(root), "ns-chain-confirm")?.textContent ?? "" };
      click(radio(root, "review-app", "codex_cli"));
      await pause(60);
      const changed = { app: radio(root, "review-app", "codex_cli").checked,
        models: allElements(root).filter((n) => n.getAttribute?.("data-kind") === "review-model").map((n) => n.getAttribute("data-value")),
        launch: buttonNamed(root, "Lanzar revisión")?.disabled };
      console.log(JSON.stringify({ proposed, changed }));
      render(null, root);
    """.replace("__MODE__", json.dumps(mode)))
    assert out["proposed"]["app"] is True and out["proposed"]["codex"] is False and out["proposed"]["posts"] == 0
    assert "gpt-6-luna" in out["proposed"]["confirm"] and "gpt-test" in out["proposed"]["confirm"]
    # The same app as the author is offered only with a model other than the author's.
    assert out["changed"]["app"] is True and out["changed"]["launch"] is False
    if mode == "advanced":
        assert out["proposed"]["model"] is True
        assert out["changed"]["models"] == ["gpt-other"]
    else:
        assert out["proposed"]["model"] is None and out["changed"]["models"] == []
        assert "gpt" not in out["proposed"]["text"] and "executor" not in out["proposed"]["text"].lower()
        assert "codex_cli" not in out["proposed"]["text"] and "_cli" not in out["proposed"]["text"]


@needs_node
def test_with_only_the_authors_app_the_panel_proposes_another_model_or_says_there_is_none():
    out = scene(r"""
      api.connections = [codexRow];
      api.executors = options("codex_cli");
      const root = await open({ lang: "es", mode: "advanced" });
      await waitUntil(() => Boolean(ask(root)), 5000, "the ask button");
      click(ask(root));
      await waitUntil(() => Boolean(radio(root, "review-model", "gpt-other")), 5000, "the same app, another model");
      const same = { app: radio(root, "review-app", "codex_cli").checked, model: radio(root, "review-model", "gpt-other").checked,
        author: radio(root, "review-model", "gpt-test") === undefined };
      render(null, root);
      api.executors = [{ executor_id: "codex_cli", available: true, efforts: [], models: ["gpt-test"] }];
      const alone = await open({ lang: "es" });
      await waitUntil(() => Boolean(ask(alone)), 5000, "the ask button");
      click(ask(alone));
      await waitUntil(() => Boolean(byClass(alone, "ns-review-none")), 5000, "the line that says where to turn an app on");
      console.log(JSON.stringify({ same, none: byClass(alone, "ns-review-none").textContent,
        launch: Boolean(buttonNamed(alone, "Lanzar revisión")), posts: askPosts().length }));
      render(null, alone);
    """)
    assert out["same"] == {"app": True, "model": True, "author": True}
    assert out["none"] == "Para pedir una revisión, activa otra app en Apps y modelos"      # GUI5-T49: a line with the link, no empty panel
    assert out["launch"] is False and out["posts"] == 0


@needs_node
def test_start_review_sends_one_post_even_with_a_double_click_and_the_line_counts_the_time():
    out = scene(r"""
      freeze();
      api.connections = [codexRow, copilotRow];
      api.executors = options("codex_cli", "copilot_cli");
      const root = await open({ lang: "es", mode: "advanced" });
      await waitUntil(() => Boolean(ask(root)), 5000, "the ask button");
      click(ask(root));
      await waitUntil(() => Boolean(buttonNamed(root, "Lanzar revisión")), 5000, "the launch button");
      let release;
      gate = new Promise((resolve) => { release = resolve; });
      const button = buttonNamed(root, "Lanzar revisión");
      click(button);
      click(button);
      await pause(40);
      const during = { posts: askPosts().length, disabled: buttonNamed(root, "Lanzar revisión")?.disabled ?? null };
      release();
      await waitUntil(() => Boolean(line(root)), 5000, "the review line");
      await pause(60);
      const body = askPosts()[0].body;
      const shown = { text: line(root).textContent, clock: Boolean(byClass(line(root), "ns-track-clock")), panel: Boolean(panel(root)),
        ask: Boolean(ask(root)) };
      await advance(80000);
      const later = { text: line(root).textContent, posts: askPosts().length };
      console.log(JSON.stringify({ during, body, shown, later }));
      render(null, root);
    """)
    assert out["during"]["posts"] == 1
    # GUI5-T49: the panel's click also asks for the author's analysis (no rounds), as a typed request does.
    assert out["body"] == {"confirmed": True, "executor_id": "copilot_cli", "model": "gpt-6-luna", "analyze": True, "rounds": 0}
    assert "Copilot (gpt-6-luna) está revisando…" in out["shown"]["text"] and out["shown"]["clock"] is True
    assert out["shown"]["panel"] is False and out["shown"]["ask"] is False
    assert "1 min 20 s" in out["later"]["text"] and out["later"]["posts"] == 1


@needs_node
def test_a_refused_review_shows_the_servers_sentence_and_may_be_asked_again_with_a_new_click():
    out = scene(r"""
      api.connections = [codexRow, copilotRow];
      api.executors = options("codex_cli", "copilot_cli");
      const root = await open({ lang: "es" });
      await waitUntil(() => Boolean(ask(root)), 5000, "the ask button");
      click(ask(root));
      await waitUntil(() => Boolean(buttonNamed(root, "Lanzar revisión")), 5000, "the launch button");
      askError = 409;
      click(buttonNamed(root, "Lanzar revisión"));
      await waitUntil(() => Boolean(byClass(root, "ns-review-error")), 5000, "the error");
      const refused = { error: byClass(root, "ns-review-error").textContent, posts: askPosts().length,
        again: Boolean(buttonNamed(root, "Lanzar revisión")), line: Boolean(line(root)) };
      askError = 0;
      click(buttonNamed(root, "Lanzar revisión"));
      await waitUntil(() => Boolean(line(root)), 5000, "the review line");
      console.log(JSON.stringify({ refused, posts: askPosts().length, error: Boolean(byClass(root, "ns-review-error")) }));
      render(null, root);
    """)
    assert out["refused"]["posts"] == 1 and out["refused"]["again"] is True and out["refused"]["line"] is False
    assert out["refused"]["error"]
    assert out["posts"] == 2 and out["error"] is False


@needs_node
@pytest.mark.parametrize("steps", ["steps of 20 ms", "steps shorter than a frame"])
def test_the_reviewers_answer_arrives_with_its_report_card_and_then_the_decision_is_offered(steps):
    # CI-T20: with the short steps the next tick comes before the page cleans up after the draw of the end (GUI5-T49), so only
    # the read that saw the end can stop the reads, as in test_gui_executor_reopen.py.
    short = CLOCK.replace("await pause(20);", "await new Promise(setImmediate);").replace("await pageEffects();\n", "if (!shift) await pageEffects();\n")
    assert "setImmediate" in short and "if (!shift)" in short
    out = scene(r"""
      freeze();
      api.connections = [codexRow, copilotRow];
      api.executors = options("codex_cli", "copilot_cli");
      const root = await open({ lang: "es" });
      await waitUntil(() => Boolean(ask(root)), 5000, "the ask button");
      click(ask(root));
      await waitUntil(() => Boolean(buttonNamed(root, "Lanzar revisión")), 5000, "the launch button");
      click(buttonNamed(root, "Lanzar revisión"));
      await waitUntil(() => Boolean(line(root)), 5000, "the review line");
      // GUI5-T49: the poll's timer starts in an effect, a moment after the line is drawn. Without this wait a fast machine
      // (Linux: exact short timers) moved the fake clock first, so the timer was set late and ticked once more after the end.
      await pause(150);
      const working = { answer: Boolean(rvAnswer(root)), decision: Boolean(decision(root)), reads: calls.filter((c) => c.path === REVIEWER_PATH).length };
      reviewerState = "submitted";
      await advance(8000);
      await waitUntil(() => Boolean(rvAnswer(root)), 5000, "the reviewer's answer");
      const done = { line: line(root).textContent, answer: rvAnswer(root).textContent,
        card: Boolean(byClass(rvAnswer(root), "ns-executor-report")), accept: Boolean(buttonNamed(root, "Dar por bueno con esta revisión")),
        changes: Boolean(buttonNamed(root, "Pedir cambios con esto")), clock: Boolean(byClass(line(root), "ns-track-clock")),
        decisions: decisionPosts().length };
      await advance(12000);
      console.log(JSON.stringify({ working, done, reads: calls.filter((c) => c.path === REVIEWER_PATH).length }));
      render(null, root);
    """, short if "frame" in steps else CLOCK)
    assert out["working"]["answer"] is False and out["working"]["decision"] is False
    assert "terminó su revisión" in out["done"]["line"] and "Veredicto: " in out["done"]["line"]
    assert "The page title is fine." in out["done"]["answer"] and out["done"]["card"] is True
    assert out["done"]["accept"] is True and out["done"]["changes"] is True and out["done"]["clock"] is False
    assert out["done"]["decisions"] == 0
    assert out["reads"] == out["working"]["reads"] + 1                         # the read that saw the end is the last one


@needs_node
@pytest.mark.parametrize("action,button,expected", [
    ("request_changes", "Pedir cambios con esto", "needs_changes"), ("accept", "Dar por bueno con esta revisión", "accepted")])
def test_a_decision_asks_once_and_posts_once_with_the_fresh_revision(action, button, expected):
    out = scene(r"""
      review = { task_id: REVIEWER, state: "submitted", executor_id: "copilot_cli", verdict: "needs_changes" };
      reviewerState = "submitted";
      const root = await open({ lang: "es" });
      await waitUntil(() => Boolean(buttonNamed(root, __BUTTON__)), 5000, "the decision");
      const before = { posts: decisionPosts().length, writes: writesOf().length };
      click(buttonNamed(root, __BUTTON__));
      await waitUntil(() => Boolean(confirmBox(root)), 5000, "the confirmation");
      const opened = { posts: decisionPosts().length, text: confirmBox(root).textContent };
      author.revision = 9;
      const yes = buttonNamed(root, "Sí, confirmar");
      click(yes);
      click(yes);
      await waitUntil(() => decisionPosts().length > 0, 5000, "the decision post");
      await pause(120);
      const after = { posts: decisionPosts().length, body: decisionPosts()[0].body, confirm: Boolean(confirmBox(root)),
        buttons: Boolean(buttonNamed(root, __BUTTON__)), state: author.state, ask: Boolean(ask(root)) };
      console.log(JSON.stringify({ before, opened, after }));
      render(null, root);
    """.replace("__BUTTON__", json.dumps(button)))
    assert out["before"]["posts"] == 0 and out["before"]["writes"] == 0
    assert out["opened"]["posts"] == 0 and "No se puede deshacer" in out["opened"]["text"]
    after = out["after"]
    assert after["posts"] == 1 and after["state"] == expected
    assert after["body"]["action"] == action and after["body"]["expected_revision"] == 9
    if action == "request_changes":                    # the reviewer's result goes along on its own; the cause is a short line
        assert 0 < len(after["body"]["cause"]) <= 500 and set(after["body"]) == {"action", "expected_revision", "cause"}
    else:
        assert set(after["body"]) == {"action", "expected_revision"}
    assert after["confirm"] is False and after["buttons"] is False and after["ask"] is False


@needs_node
def test_cancelling_a_decision_posts_nothing_and_a_conflict_is_not_retried():
    out = scene(r"""
      review = { task_id: REVIEWER, state: "submitted", executor_id: "copilot_cli", verdict: "ready" };
      reviewerState = "submitted";
      const root = await open({ lang: "es" });
      await waitUntil(() => Boolean(buttonNamed(root, "Pedir cambios con esto")), 5000, "the decision");
      click(buttonNamed(root, "Pedir cambios con esto"));
      await waitUntil(() => Boolean(confirmBox(root)), 5000, "the confirmation");
      click(buttonNamed(root, "Cancelar"));
      await waitUntil(() => !confirmBox(root), 5000, "closed confirmation");
      const cancelled = decisionPosts().length;
      decisionError = 409;
      click(buttonNamed(root, "Dar por bueno con esta revisión"));
      await waitUntil(() => Boolean(confirmBox(root)), 5000, "the second confirmation");
      click(buttonNamed(root, "Sí, confirmar"));
      await waitUntil(() => Boolean(byClass(root, "ns-review-error")), 5000, "the conflict");
      await pause(80);
      console.log(JSON.stringify({ cancelled, posts: decisionPosts().length, error: byClass(root, "ns-review-error").textContent,
        confirm: Boolean(confirmBox(root)), buttons: Boolean(buttonNamed(root, "Pedir cambios con esto")) }));
      render(null, root);
    """)
    assert out["cancelled"] == 0 and out["posts"] == 1 and out["confirm"] is False and out["buttons"] is True
    assert out["error"]


@needs_node
@pytest.mark.parametrize("state", ["running", "submitted"])
def test_a_reopened_chat_shows_the_review_with_its_state(state):
    out = scene(r"""
      freeze();
      review = { task_id: REVIEWER, state: __STATE__, executor_id: "copilot_cli", verdict: __STATE__ === "submitted" ? "needs_changes" : null };
      reviewerState = __STATE__;
      reviewerAt = Date.now() - 125000;
      const root = await open({ lang: "es", mode: __STATE__ === "running" ? "simple" : "advanced" });   // GUI5-T49: the decision's button is in the bubble in advanced
      await waitUntil(() => Boolean(line(root)), 5000, "the review line");
      if (__STATE__ === "submitted") await waitUntil(() => Boolean(rvAnswer(root)), 5000, "the answer");
      await pause(60);
      console.log(JSON.stringify({ line: line(root).textContent, clock: Boolean(byClass(line(root), "ns-track-clock")),
        answer: Boolean(rvAnswer(root)), ask: Boolean(ask(root)), accept: Boolean(buttonNamed(root, "Dar por bueno con esta revisión")),
        writes: writesOf().length }));
      render(null, root);
    """.replace("__STATE__", json.dumps(state)))
    assert out["ask"] is False and out["writes"] == 0
    if state == "running":
        assert "Copilot está revisando…" in out["line"] and "2 min 5 s" in out["line"]
        assert out["clock"] is True and out["answer"] is False and out["accept"] is False
    else:
        assert "terminó su revisión" in out["line"] and out["answer"] is True and out["accept"] is True and out["clock"] is False


@needs_node
def test_the_reviewers_own_chat_offers_no_review_and_no_decision():
    out = scene(r"""
      review = { reviews: TASK_ID };
      const root = await open({ lang: "es" });
      await pause(150);
      console.log(JSON.stringify({ ask: Boolean(ask(root)), review: Boolean(byClass(root, "ns-review")), line: Boolean(line(root)),
        decision: Boolean(decision(root)) }));
      render(null, root);
    """)
    assert out == {"ask": False, "review": False, "line": False, "decision": False}


@needs_node
@pytest.mark.parametrize("mode,model_shown", [("simple", False), ("advanced", True)])
def test_basic_mode_shows_no_ids_models_or_the_word_executor_and_advanced_shows_each_apps_model(mode, model_shown):
    out = scene(r"""
      api.connections = [codexRow, copilotRow];
      api.executors = options("codex_cli", "copilot_cli");
      const root = await open({ lang: "en", mode: __MODE__ });
      if (__MODE__ === "simple") await openPlusMenu(root);
      await waitUntil(() => Boolean(ask(root)), 5000, "the ask button");
      click(ask(root));
      await waitUntil(() => Boolean(buttonNamed(root, "Start review")), 5000, "the panel");
      // GUI5-T56: the panel without the box of the confirmation, which names every role's model in both modes.
      const outsideConfirm = (node) => (node.nodeType === 3 ? node.data
        : hasClass(node, "help-block") || hasClass(node, "ns-chain-confirm") ? "" : node.childNodes.map(outsideConfirm).join(" "));
      const panelText = outsideConfirm(panel(root));
      const confirmText = plain(byClass(panel(root), "ns-chain-confirm"));
      click(buttonNamed(root, "Start review"));
      await waitUntil(() => Boolean(line(root)), 5000, "the review line");
      reviewerState = "submitted";
      await advance(8000);
      await waitUntil(() => Boolean(rvAnswer(root)), 5000, "the answer");
      console.log(JSON.stringify({ panel: panelText, confirm: confirmText, all: reviewText(root) }));
      render(null, root);
    """.replace("__MODE__", json.dumps(mode)))
    for text in (out["panel"], out["all"]):
        assert "_cli" not in text and "executor" not in text.lower() and "gui-executor" not in text
        assert ("gpt-6-luna" in text) is model_shown
        assert ("gpt-test" in text) is False
    assert "Copilot" in out["panel"]
    confirm = out["confirm"]
    assert "gpt-6-luna" in confirm and "gpt-test" in confirm
    assert "_cli" not in confirm and "executor" not in confirm.lower() and "gui-executor" not in confirm


# --- geometry --------------------------------------------------------------------------------------------------------

@needs_node
@needs_edge
def test_review_controls_fit_at_390_pixels(tmp_path):
    markup = """<main class="content"><div class="ns"><div class="ns-thread"><div class="ns-msg ns-bot ns-executor-response">
      <p>Result</p><div class="ns-review"><div class="ns-review-actions"><button class="btn secondary">Pedir revisión a otra app</button></div>
      <section class="ns-review-panel" aria-label="Revisión por otra app"><div class="ns-review-choices">
      <label class="ns-executor-choice"><input type="radio" /><span>Antigravity (agy) con un nombre largo</span></label>
      <label class="ns-executor-choice"><input type="radio" /><span>gemini-pro-orchestrator-g1-pro-extra-long-model-name</span></label></div>
      <p class="ns-review-hint">Elige otra app u otro modelo.</p>
      <div class="ns-review-actions"><button class="btn">Lanzar revisión</button><button class="btn secondary">Cancelar</button></div></section>
      <p class="ns-review-line">Copilot (gpt-6-luna-with-a-very-long-model-name) está revisando… <span class="ns-track-clock"> · 1 min 20 s</span></p>
      <div class="ns-review-answer"><p>The page title is fine and the footer was checked in every page of the site.</p></div>
      <div class="ns-review-decision"><div class="ns-review-actions"><button class="btn">Dar por bueno con esta revisión</button>
      <button class="btn secondary">Pedir cambios con esto</button></div>
      <div class="ns-review-confirm"><p>Se envía tu decisión a la tarea. No se puede deshacer.</p>
      <div class="ns-review-actions"><button class="btn">Sí, confirmar</button><button class="btn secondary">Cancelar</button></div></div></div>
      </div></div></div></div></main>"""
    body = f"""
      await resize(390, 844);
      await load({json.dumps(markup)}, ".ns-review");
      cases.push(await evaluate(`(() => {{
        const review = document.querySelector('.ns-review');
        const buttons = [...review.querySelectorAll('button')];
        const parts = [...review.querySelectorAll('.ns-review-panel, .ns-review-line, .ns-review-answer, .ns-review-decision, .ns-review-confirm, .ns-review-actions')];
        return {{ pageOverflow: document.documentElement.scrollWidth - innerWidth,
          reviewOverflow: review.scrollWidth - review.clientWidth,
          partOverflow: Math.max(...parts.map(p => p.scrollWidth - p.clientWidth)),
          outside: Math.max(...parts.map(p => p.getBoundingClientRect().right - review.getBoundingClientRect().right)),
          minTarget: Math.min(...buttons.map(b => Math.min(b.getBoundingClientRect().width, b.getBoundingClientRect().height))) }};
      }})()`));
    """
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END, str(STATIC_DIR / "app.css"),
         str(STATIC_DIR / "new-session.css"), str(EDGE), str(tmp_path / "edge-profile")],
        capture_output=True, text=True, encoding="utf-8", timeout=120, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    measured = json.loads(result.stdout)[0]
    assert measured["pageOverflow"] <= 0 and measured["reviewOverflow"] <= 0 and measured["partOverflow"] <= 0
    assert measured["outside"] <= 0.5
    assert measured["minTarget"] >= 44


@needs_node
@pytest.mark.parametrize("state,hidden", [
    (None, False), ("cancelled", False), ("running", True), ("submitted", True), ("accepted", True)])
def test_the_plain_accept_hides_while_a_review_is_not_cancelled(state, hidden):
    out = scene(r"""
      const state = __STATE__;
      if (state) {
        review = { task_id: REVIEWER, state, executor_id: "copilot_cli", verdict: state === "running" ? null : "needs_changes" };
        reviewerState = state;
      }
      const root = await open({ lang: "es" });
      await waitUntil(() => Boolean(buttonNamed(root, "Dar por bueno")) || Boolean(line(root)) || Boolean(ask(root)), 5000, "the bubble");
      await pause(250);
      console.log(JSON.stringify({ plain: Boolean(buttonNamed(root, "Dar por bueno")), ask: Boolean(ask(root)),
        decide: Boolean(buttonNamed(root, "Dar por bueno con esta revisión")),
        question: root.textContent.includes("¿Lo aceptas?") }));
      render(null, root);
    """.replace("__STATE__", json.dumps(state)))
    assert out["plain"] is (not hidden)
    assert out["question"] is (not hidden)               # the plain accept's question goes with its button
    if state == "submitted":                           # only the review's decision remains
        assert out["decide"] is True


@needs_node
def test_the_plain_accept_hides_as_soon_as_this_chat_starts_a_review():
    out = scene(r"""
      freeze();
      api.connections = [codexRow, copilotRow];
      api.executors = options("codex_cli", "copilot_cli");
      const root = await open({ lang: "es" });
      await waitUntil(() => Boolean(ask(root)), 5000, "the ask button");
      const before = Boolean(buttonNamed(root, "Dar por bueno"));
      click(ask(root));
      await waitUntil(() => Boolean(buttonNamed(root, "Lanzar revisión")), 5000, "the launch button");
      const panelOpen = Boolean(buttonNamed(root, "Dar por bueno"));
      click(buttonNamed(root, "Lanzar revisión"));
      await waitUntil(() => Boolean(line(root)), 5000, "the review line");
      await pause(120);
      console.log(JSON.stringify({ before, panelOpen, after: Boolean(buttonNamed(root, "Dar por bueno")) }));
      render(null, root);
    """)
    assert out == {"before": True, "panelOpen": True, "after": False}
