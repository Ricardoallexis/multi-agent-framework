# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T55: the context of the chain and its quota inside the app chat.

A card that folds, under the chat's heading, names the apps this chat used (the author and, when there is one, the reviewer
and the author's analysis), what each one does now in a closed list of words, and each app's quota only when it was measured,
with the age of that measurement (``quota.observed_at``, never ``checked_at``). Opening it reads the connections once;
nothing is posted, and no app is launched, tested or switched. The network and the clock are fakes; no real app runs."""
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
from tests.test_gui5_t49 import run_model, scene, texts


NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
JS = STATIC_DIR / "js"
I18N = STATIC_DIR / "i18n"


# --- the pure model --------------------------------------------------------------------------------------------------

@needs_node
def test_rows_name_only_the_apps_of_this_chat_with_their_role_and_state_in_closed_words():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      const { appName } = await import(__MODEL__.replace("new-session-model.js", "app-names.js"));
      setLanguage("en");
      const plan = (extra = {}) => ({ reviewer: { executor_id: "copilot_cli", model: "gpt-6-luna", task_id: "a-review-1" },
        author: { executor_id: "codex_cli", model: "gpt-test" }, analyze: true, rounds: 0, ...extra });
      const chainOf = (extra = {}, planned = {}) => ({ plan: plan(planned), step: "reviewing", stop: null, round: 0, rounds: 0,
        reviewer_task_id: "a-review-1", analysis_task_id: null, analysis_result: null, ...extra });
      const author = { appId: "codex_cli", appName: "Codex", nameOf: appName };   // the view passes the one map of names
      const review = (state, extra = {}) => ({ task_id: "a-review-1", state, executor_id: "copilot_cli", verdict: null, ...extra });
      const view = (facts) => m.chatContext({ ...author, ...facts });
      const roles = (facts) => view(facts).rows.map((row) => [row.appId, row.name, row.roles.map((item) => item.role + ":" + item.state)]);
      console.log(JSON.stringify({
        alone: roles({ task: { state: "running" } }),
        aloneStates: ["open", "claimed", "running", "needs_changes", "paused", "submitted", "accepted", "failed", "cancelled", "odd"]
          .map((state) => view({ task: { state } }).rows[0].roles[0].state),
        stopped: roles({ task: { state: "paused" }, stopped: true }),
        confirmed: roles({ task: { state: "submitted" }, chain: chainOf(), review: null }),
        neverStarted: roles({ task: { state: "submitted" }, chain: chainOf(), review: review("open") }),
        reviewing: roles({ task: { state: "submitted" }, chain: chainOf(), review: review("running") }),
        analyzing: roles({ task: { state: "submitted" }, chain: chainOf({ step: "analyzing", analysis_task_id: "a-analysis-1" }),
          review: review("submitted") }),
        applying: roles({ task: { state: "running" }, chain: chainOf({ step: "applying", round: 1, rounds: 2 }), review: review("submitted") }),
        nextRound: roles({ task: { state: "submitted" }, chain: chainOf({ step: "reviewing", round: 1, rounds: 2,
          reviewer_task_id: "a-review-1-2" }), review: review("submitted") }),
        waiting: roles({ task: { state: "submitted" }, chain: chainOf({ step: "waiting_person", analysis_task_id: "a-analysis-1",
          analysis_result: { verdict: "ready" } }), review: review("submitted") }),
        halted: roles({ task: { state: "submitted" }, chain: chainOf({ step: "waiting_person", stop: "quota" }), review: review("running") }),
        personStopped: roles({ task: { state: "submitted" }, chain: chainOf({ step: "stopped", stop: "stopped_by_person" }),
          review: review("running") }),
        stoppedNoReason: roles({ task: { state: "submitted" }, chain: chainOf({ step: "stopped" }), review: review("cancelled") }),
        stoppedInAnalysis: roles({ task: { state: "submitted" }, chain: chainOf({ step: "stopped", stop: "stopped_by_person",
          analysis_task_id: "a-analysis-1" }), review: review("submitted") }),
        stoppedAfterAnalysis: roles({ task: { state: "submitted" }, chain: chainOf({ step: "stopped", stop: "stopped_by_person",
          analysis_task_id: "a-analysis-1", analysis_result: { verdict: "ready" } }), review: review("submitted") }),
        stoppedApplying: roles({ task: { state: "cancelled" }, chain: chainOf({ step: "stopped", stop: "stopped_by_person",
          round: 1, rounds: 2 }), review: review("submitted") }),
        stoppedSummary: view({ task: { state: "submitted" }, chain: chainOf({ step: "stopped", stop: "stopped_by_person" }),
          review: review("running") }).summary,
        sameApp: roles({ task: { state: "submitted" }, chain: chainOf({}, { reviewer: { executor_id: "codex_cli", model: "gpt-other",
          task_id: "a-review-1" } }), review: review("running", { executor_id: "codex_cli" }) }),
        movedReviewer: roles({ task: { state: "submitted" }, chain: chainOf(), review: review("running", { executor_id: "claude_cli" }) }),
        noAnalysis: roles({ task: { state: "submitted" }, chain: chainOf({}, { analyze: false }), review: review("running") }),
        unnamedPlan: roles({ task: { state: "submitted" }, chain: chainOf({}, { author: {}, reviewer: { task_id: "a-review-1" } }),
          review: review("running", { executor_id: null }) }),
        plainReview: roles({ task: { state: "submitted" }, review: review("submitted") }),
        unnamedReview: roles({ task: { state: "submitted" }, review: review("running", { executor_id: null }) }),
        reviewersChat: m.chatContext({ appId: "copilot_cli", appName: "Copilot", nameOf: appName, task: { state: "submitted" }, review: { reviews: "a" } })
          .rows.map((row) => [row.name, row.roles.map((item) => item.role + ":" + item.state)]),
        analysisChat: m.chatContext({ appId: "codex_cli", appName: "Codex", task: { state: "running" },
          review: { analyzes: "a", review: "a-review-1" } }).rows.map((row) => row.roles.map((item) => item.role + ":" + item.state)),
        noApp: m.chatContext({ appId: "", task: { state: "running" } }).rows,
        noTask: view({ task: null }).rows,
        nothing: m.chatContext().rows,
        summaries: [view({ task: { state: "running" } }).summary,
          view({ task: { state: "submitted" }, chain: chainOf(), review: review("running") }).summary,
          view({ task: { state: "submitted" }, chain: chainOf(), review: null }).summary,
          view({ task: { state: "submitted" }, chain: chainOf({}, { reviewer: { executor_id: "codex_cli", model: "gpt-other",
            task_id: "a-review-1" } }), review: review("running", { executor_id: "codex_cli" }) }).summary],
        texts: view({ task: { state: "submitted" }, chain: chainOf({ step: "analyzing", analysis_task_id: "x" }), review: review("submitted") })
          .rows.map((row) => row.roles.map((item) => item.text)),
        colors: view({ task: { state: "submitted" }, chain: chainOf(), review: review("running") }).rows.map((row) => row.colorKey),
        unknownName: m.chatContext({ appId: "recipe-x", appName: "", nameOf: appName, task: { state: "running" } }).rows.map((row) => row.name),
        noNames: m.chatContext({ appId: "codex_cli", appName: "", task: { state: "submitted" }, review: { task_id: "r", state: "running",
          executor_id: "copilot_cli" } }).rows.map((row) => row.name),
      }));
    """)
    assert out["alone"] == [["codex_cli", "Codex", ["work:working"]]]
    assert out["aloneStates"] == ["planned", "working", "working", "waiting", "waiting", "done", "done", "stopped", "stopped", "waiting"]
    assert out["stopped"] == [["codex_cli", "Codex", ["work:stopped"]]]
    # Criterion 1: a confirmed plan whose step has not started is «planned», never «working».
    assert out["confirmed"] == [["codex_cli", "Codex", ["work:done", "analysis:planned"]], ["copilot_cli", "Copilot", ["review:planned"]]]
    assert out["neverStarted"] == out["confirmed"]
    assert out["reviewing"] == [["codex_cli", "Codex", ["work:done", "analysis:planned"]], ["copilot_cli", "Copilot", ["review:working"]]]
    assert out["analyzing"] == [["codex_cli", "Codex", ["work:done", "analysis:working"]], ["copilot_cli", "Copilot", ["review:done"]]]
    assert out["applying"] == [["codex_cli", "Codex", ["work:working", "analysis:planned"]], ["copilot_cli", "Copilot", ["review:planned"]]]
    assert out["nextRound"] == [["codex_cli", "Codex", ["work:done", "analysis:planned"]], ["copilot_cli", "Copilot", ["review:planned"]]]
    assert out["waiting"] == [["codex_cli", "Codex", ["work:done", "analysis:done"]], ["copilot_cli", "Copilot", ["review:done"]]]
    assert out["halted"] == [["codex_cli", "Codex", ["work:done", "analysis:stopped"]], ["copilot_cli", "Copilot", ["review:stopped"]]]
    # A chain the person stopped (step «stopped», with or without a reason): what was left is stopped, what ended stays finished.
    assert out["personStopped"] == out["halted"] and out["stoppedNoReason"] == out["halted"]
    assert out["stoppedInAnalysis"] == [["codex_cli", "Codex", ["work:done", "analysis:stopped"]], ["copilot_cli", "Copilot", ["review:done"]]]
    assert out["stoppedAfterAnalysis"] == [["codex_cli", "Codex", ["work:done", "analysis:done"]], ["copilot_cli", "Copilot", ["review:done"]]]
    assert out["stoppedApplying"] == [["codex_cli", "Codex", ["work:stopped", "analysis:stopped"]], ["copilot_cli", "Copilot", ["review:done"]]]
    assert out["stoppedSummary"] == "No app is working now"
    # The same app twice is one row with both roles, in the order they happen.
    assert out["sameApp"] == [["codex_cli", "Codex", ["work:done", "review:working", "analysis:planned"]]]
    # The app the review really runs on wins over the plan (a quota fallback); with no name at all no identity is invented.
    assert out["movedReviewer"] == [["codex_cli", "Codex", ["work:done", "analysis:planned"]], ["claude_cli", "Claude", ["review:working"]]]
    assert out["noAnalysis"] == [["codex_cli", "Codex", ["work:done"]], ["copilot_cli", "Copilot", ["review:working"]]]
    assert out["unnamedPlan"] == [["codex_cli", "Codex", ["work:done"]]]
    assert out["plainReview"] == [["codex_cli", "Codex", ["work:done"]], ["copilot_cli", "Copilot", ["review:done"]]]
    assert out["unnamedReview"] == [["codex_cli", "Codex", ["work:done"]]]
    assert out["reviewersChat"] == [["Copilot", ["review:done"]]]
    assert out["analysisChat"] == [["analysis:working"]]
    assert out["noApp"] == [] and out["noTask"] == [] and out["nothing"] == []
    assert out["summaries"] == ["Working now: Codex", "Working now: Copilot", "No app is working now", "Working now: Codex"]
    assert out["texts"] == [["Work: finished", "Analysis: in progress"], ["Review: finished"]]
    assert out["colors"] == ["codex", "copilot"]
    assert out["unknownName"] and out["unknownName"][0] != "recipe-x"          # a raw id is never a name
    assert out["noNames"] == ["Another app", "Another app"]                    # without the map of names, still no raw id


@needs_node
def test_quota_shows_only_a_measured_figure_with_the_age_of_its_measurement_and_never_zero_or_the_check_time():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      const { relativeTime } = await import(__MODEL__.replace("new-session-model.js", "session-text.js"));
      const NOW = Date.parse("2026-12-14T12:00:00Z");
      const ago = (minutes) => new Date(NOW - minutes * 60000).toISOString();
      const row = (id, quota, extra = {}) => ({ id, checked_at: ago(0), ...extra, ...(quota === undefined ? {} : { quota }) });
      const weekly = (used, extra = {}) => ({ window: "weekly", used_percent: used, resets_at: null, ...extra });
      const result = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        const q = (connection) => { const v = m.chatContextQuota(connection, NOW, relativeTime); return [v.available, v.text, v.age]; };
        result[lang] = {
          measured: q(row("codex_cli", { status: "ok", windows: [weekly(62)], observed_at: ago(180) })),
          fresh: q(row("codex_cli", { status: "ok", windows: [weekly(62)], observed_at: ago(2) })),
          future: q(row("codex_cli", { status: "ok", windows: [weekly(62)], observed_at: ago(-30) })),
          noAge: q(row("codex_cli", { status: "ok", windows: [weekly(62)], observed_at: null })),
          noAgeField: q(row("codex_cli", { status: "ok", windows: [weekly(62)] })),
          badAge: q(row("codex_cli", { status: "ok", windows: [weekly(62)], observed_at: "yesterday" })),
          unknownPercent: q(row("codex_cli", { status: "partial", windows: [weekly(null, { state: "window_reset" })], observed_at: ago(1) })),
          empty: q(row("codex_cli", { status: "not_available", windows: [], observed_at: null })),
          noQuota: q(row("codex_cli", undefined)),
          missing: q(null),
          twoWindows: q(row("claude_cli", { status: "ok", windows: [{ window: "five_hour", used_percent: 20 }, weekly(null), weekly(70)],
            observed_at: ago(10) })),
          noWording: (() => { const v = m.chatContextQuota(row("codex_cli", { status: "ok", windows: [weekly(62)], observed_at: ago(2) }), NOW);
            return [v.available, v.text, v.age]; })(),
        };
      }
      setLanguage("en");
      const connections = { connections: [row("codex_cli", { status: "ok", windows: [weekly(62)], observed_at: ago(180) }),
        row("claude_cli", { status: "ok", windows: [weekly(10)], observed_at: ago(1) })] };
      const facts = { appId: "codex_cli", appName: "Codex", task: { state: "running" }, now: NOW, since: relativeTime };
      result.rows = m.chatContext({ ...facts, connections }).rows.map((item) => [item.appId, item.quota && item.quota.text]);
      result.unread = m.chatContext({ ...facts, connections: null }).rows.map((item) => item.quota);
      result.absent = m.chatContext({ ...facts, connections: { connections: [] } }).rows.map((item) => item.quota.text);
      console.log(JSON.stringify(result));
    """)
    en, es = out["en"], out["es"]
    assert en["measured"] == [True, "Week: 62 % used (38 % left)", "Measured 3 hours ago: it may be out of date"]
    assert en["fresh"] == [True, "Week: 62 % used (38 % left)", "Measured 2 minutes ago"]
    assert en["future"] == [True, "Week: 62 % used (38 % left)", "Measured just now"]          # a clock ahead is never «in 30 min»
    unknown = "Age unknown: it may be out of date"
    assert en["noAge"] == en["noAgeField"] == en["badAge"] == [True, "Week: 62 % used (38 % left)", unknown]
    for name in ("unknownPercent", "empty", "noQuota", "missing"):                             # never «0 %»
        assert en[name] == [False, "Not available", ""], name
        assert es[name] == [False, "No disponible", ""], name
    assert en["twoWindows"] == [True, "Five hours: 20 % used (80 % left) · Week: 70 % used (30 % left)", "Measured 10 minutes ago"]
    assert es["measured"] == [True, "Semana: 62 % usado (queda 38 %)", "Medida hace 3 horas: puede no estar al día"]
    assert es["noAge"][2] == "Edad desconocida: puede no estar al día"
    assert en["noWording"] == [True, "Week: 62 % used (38 % left)", unknown]   # an age it cannot word is unknown, never guessed
    # Criterion 2: only the apps of this chat carry a quota; connections never read are no quota at all.
    assert out["rows"] == [["codex_cli", "Week: 62 % used (38 % left)"]]
    assert out["unread"] == [None] and out["absent"] == ["Not available"]


# --- the chat --------------------------------------------------------------------------------------------------------

CARD = r"""
  const ctxCard = (root) => byClass(root, "ns-chat-context");
  const ctxToggle = (root) => byClass(root, "ns-chat-context-toggle");
  const ctxRows = (root) => allByClass(root, "ns-chat-context-row").map((node) => node.textContent);
  const ctxReads = () => calls.filter((call) => call.method === "GET" && call.path === "/gui/api/connections").length;
  const ctxAgo = (minutes) => new Date(Date.now() - minutes * 60000).toISOString();
  const ctxWait = (root) => waitUntil(() => Boolean(ctxToggle(root)), 5000, "the context card");
  const ctxOpen = async (root, count) => {
    click(ctxToggle(root));
    await waitUntil(() => ctxRows(root).length === count && !byClass(root, "ns-chat-context-reading"), 5000, count + " rows of the card");
  };
"""


@needs_node
def test_a_reopened_chain_chat_rebuilds_the_card_and_opening_it_reads_the_connections_once_and_posts_nothing():
    out = scene(CARD + r"""
      twoApps();
      api.connections = [
        { ...codexRow, checked_at: ctxAgo(0), quota: { status: "ok", windows: [{ window: "weekly", used_percent: 62 }], observed_at: ctxAgo(180) } },
        { ...copilotRow, checked_at: ctxAgo(0), quota: { status: "not_available", windows: [], observed_at: null } },
        { id: "claude_cli", enabled: true, available: true, checked_at: ctxAgo(0),
          quota: { status: "ok", windows: [{ window: "weekly", used_percent: 5 }], observed_at: ctxAgo(1) } },
      ];
      reviewBack("needs_changes");
      chain = chainOf({ step: "analyzing", analysis_task_id: ANALYSIS });
      const root = await open({ lang: "es" });
      await ctxWait(root);
      await pause(150);                                    // the chat's own reads are done
      const before = ctxReads();
      const closed = { expanded: ctxToggle(root).getAttribute("aria-expanded"), text: ctxCard(root).textContent, rows: ctxRows(root).length,
        controls: ctxToggle(root).getAttribute("aria-controls"), described: ctxToggle(root).getAttribute("aria-describedby") || "",
        tag: ctxToggle(root).localName,
        beforeLog: allElements(root).indexOf(ctxCard(root)) < allElements(root).indexOf(byClass(root, "ns-chat-log")) };
      await ctxOpen(root, 2);
      const opened = { expanded: ctxToggle(root).getAttribute("aria-expanded"), rows: ctxRows(root), reads: ctxReads() - before,
        text: ctxCard(root).textContent, body: byId(root, ctxToggle(root).getAttribute("aria-controls"))?.hidden,
        links: linksIn(ctxCard(root)) };
      click(ctxToggle(root));
      await pause(60);
      const shut = { expanded: ctxToggle(root).getAttribute("aria-expanded"), rows: ctxRows(root).length, reads: ctxReads() - before,
        body: byId(root, ctxToggle(root).getAttribute("aria-controls"))?.hidden };
      await ctxOpen(root, 2);
      console.log(JSON.stringify({ closed, opened, shut, again: ctxReads() - before, writes: writesOf().length,
        chat: Boolean(byClass(root, "ns-executor-response")), console: consoleProblems }));
      render(null, root);
    """)
    closed, opened = out["closed"], out["opened"]
    assert closed["expanded"] == "false" and closed["rows"] == 0 and closed["tag"] == "button"
    assert "Contexto de este chat" in closed["text"] and "Trabaja ahora: Codex" in closed["text"]
    assert closed["controls"] and "help-chat-context-card-hint" in closed["described"].split()
    assert closed["beforeLog"] is True                                     # near the heading, above the conversation
    assert opened["expanded"] == "true" and opened["body"] is False and opened["reads"] == 1
    codex, copilot = opened["rows"]
    assert "Codex" in codex and "Trabajo: terminó" in codex and "Análisis: en curso" in codex
    assert "Semana: 62 % usado (queda 38 %)" in codex and "Medida hace 3 horas: puede no estar al día" in codex
    assert "Copilot" in copilot and "Revisión: terminó" in copilot and "No disponible" in copilot and "0 %" not in copilot
    assert "Claude" not in opened["text"]                                   # only the apps of this chain
    for hidden in ("gpt-test", "gpt-6-luna", "gui-executor", "-analysis-", "D:\\"):   # simple mode: no ids, paths or models
        assert hidden not in opened["text"], hidden
    assert {"href": "#usage", "text": "Ver uso"} in opened["links"]
    assert out["shut"] == {"expanded": "false", "rows": 0, "reads": 1, "body": True}
    assert out["again"] == 2                                                # one read per opening, never a timer
    assert out["writes"] == 0 and out["chat"] is True and out["console"] == []


@needs_node
def test_the_card_follows_the_chain_and_never_announces_a_future_step_as_working():
    out = scene(CARD + r"""
      twoApps();
      review = { task_id: REVIEWER, state: "open", executor_id: "copilot_cli", verdict: null };
      chain = chainOf({ step: "reviewing" });
      const root = await open({ lang: "en" });
      await ctxWait(root);
      await ctxOpen(root, 2);
      const now = () => byClass(root, "ns-chat-context-now").textContent;
      const planned = { rows: ctxRows(root), now: now() };
      review = { ...review, state: "running" };
      await advance(4000);
      await waitUntil(() => ctxRows(root)[1]?.includes("Review: in progress"), 5000, "the review in progress");
      const reviewing = { rows: ctxRows(root), now: now() };
      reviewBack("needs_changes");
      chain = chainOf({ step: "analyzing", analysis_task_id: ANALYSIS });
      await advance(4000);
      await waitUntil(() => ctxRows(root)[0]?.includes("Analysis: in progress"), 5000, "the analysis in progress");
      const analyzing = { rows: ctxRows(root), now: now() };
      console.log(JSON.stringify({ planned, reviewing, analyzing, writes: writesOf().length }));
      render(null, root);
    """)
    planned, reviewing, analyzing = out["planned"], out["reviewing"], out["analyzing"]
    assert "Work: finished" in planned["rows"][0] and "Analysis: planned" in planned["rows"][0]
    assert "Review: planned" in planned["rows"][1] and planned["now"] == "No app is working now"
    assert "Review: in progress" in reviewing["rows"][1] and "Analysis: planned" in reviewing["rows"][0]
    assert reviewing["now"] == "Working now: Copilot"
    assert "Analysis: in progress" in analyzing["rows"][0] and "Review: finished" in analyzing["rows"][1]
    assert analyzing["now"] == "Working now: Codex"
    for row in planned["rows"] + reviewing["rows"] + analyzing["rows"]:
        assert "Quota" in row and "Not available" in row and "0 %" not in row   # the rows of twoApps() carry no quota
    assert out["writes"] == 0


@needs_node
def test_another_chat_has_its_own_rows_and_the_card_of_a_reviews_chat_adds_no_decision():
    out = scene(CARD + r"""
      twoApps();
      reviewBack("ready");
      chain = chainOf({ step: "waiting_person", analysis_task_id: ANALYSIS, analysis_result: analysisOf("ready") });
      const first = await open({ lang: "en" });
      await ctxWait(first);
      await ctxOpen(first, 2);
      const before = ctxRows(first);
      render(null, first);
      const PARENT = "gui-executor-" + "f".repeat(32);
      api.routes["GET /gui/api/executors/launch/" + PARENT] = () => reply({ ...doneOf(T0, 250), request: { ...REQUEST, title: "Fix the page title" } });
      chain = null;
      review = { reviews: PARENT };
      api.routes["GET " + STATUS_PATH] = () => { const status = statusNow();
        return reply({ ...status, request: { ...status.request, executor_id: "copilot_cli", model: "gpt-6-luna", executor_label: "Copilot" } }); };
      const second = await open({ lang: "en" });
      await waitUntil(() => Boolean(byClass(second, "ns-review-parent")), 5000, "the line of the review's chat");
      await ctxWait(second);
      await ctxOpen(second, 1);
      const buttons = allElements(ctxCard(second)).filter((node) => node.localName === "button").map((node) => node.getAttribute("class"));
      console.log(JSON.stringify({ before, after: ctxRows(second), buttons, parent: linksIn(byClass(second, "ns-review-parent")),
        writes: writesOf().length }));
      render(null, second);
    """)
    assert len(out["before"]) == 2
    assert "Work: finished" in out["before"][0] and "Analysis: finished" in out["before"][0] and "Review: finished" in out["before"][1]
    assert len(out["after"]) == 1 and "Copilot" in out["after"][0] and "Review: finished" in out["after"][0]
    assert "Codex" not in out["after"][0] and "Work:" not in out["after"][0]
    assert out["buttons"] == ["ns-chat-context-toggle", "help-toggle"]     # the card decides nothing
    assert out["parent"] == [{"href": "#new/exec/gui-executor-" + "f" * 32, "text": "Go back to that chat to decide"}]
    assert out["writes"] == 0


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_an_app_alone_has_one_row_and_a_quota_without_its_measurement_time_says_its_age_is_unknown(mode):
    out = scene(CARD + r"""
      api.connections = [{ id: "codex_cli", enabled: true, available: true, checked_at: ctxAgo(0),
        quota: { status: "ok", windows: [{ window: "weekly", used_percent: 40 }] } }];
      api.routes["GET " + STATUS_PATH] = () => reply(statusOf(T0));
      const root = await reopen("#new/exec/" + TASK_ID, { lang: "en", mode: __MODE__ });
      await ctxWait(root);
      const now = byClass(root, "ns-chat-context-now").textContent;
      await ctxOpen(root, 1);
      console.log(JSON.stringify({ now, rows: ctxRows(root), card: ctxCard(root).textContent,
        details: Boolean(byClass(root, "ns-executor-details")), writes: writesOf().length }));
      render(null, root);
    """.replace("__MODE__", json.dumps(mode)))
    assert out["now"] == "Working now: Codex"
    assert len(out["rows"]) == 1
    row = out["rows"][0]
    assert "Codex" in row and "Work: in progress" in row and "Week: 40 % used (60 % left)" in row
    assert "Age unknown: it may be out of date" in row and "just now" not in row   # checked_at is not the age of the quota
    assert "gpt-test" not in out["card"] and "gui-executor" not in out["card"]
    assert out["details"] is True                                           # the technical details stay where they were
    assert out["writes"] == 0


@needs_node
def test_a_failed_read_says_so_in_the_card_and_keeps_the_chat():
    out = scene(CARD + r"""
      twoApps();
      api.routes["GET /gui/api/connections"] = () => reply({ detail: { code: "internal", message: "Server message", details: {} } }, 500);
      const root = await open({ lang: "es" });
      await ctxWait(root);
      click(ctxToggle(root));
      await waitUntil(() => Boolean(byClass(root, "ns-chat-context-failed")), 5000, "the failed read");
      const failed = byClass(root, "ns-chat-context-failed");
      console.log(JSON.stringify({ text: failed.textContent, role: failed.getAttribute("role"), rows: ctxRows(root).length,
        chat: Boolean(byClass(root, "ns-executor-response")), box: Boolean(box(root)), writes: writesOf().length }));
      render(null, root);
    """)
    assert out["text"] == "No se pudo leer la cuota ahora. El chat sigue igual."
    assert out["role"] == "status" and out["rows"] == 1
    assert out["chat"] is True and out["box"] is True and out["writes"] == 0


def test_the_card_texts_exist_in_both_languages_next_to_the_chat_texts_and_the_control_has_its_help():
    en_texts, es_texts = texts("en"), texts("es")
    new = [key for key in en_texts if key.startswith("new_session.chat_context")]
    assert len(new) >= 15
    for key in new:
        assert key in es_texts and en_texts[key] and es_texts[key] and en_texts[key] != es_texts[key], key
        assert sorted(re.findall(r"\{(\w+)\}", en_texts[key])) == sorted(re.findall(r"\{(\w+)\}", es_texts[key])), key
    for found in (en_texts, es_texts):
        keys = list(found)
        first = keys.index("new_session.chat_context")
        assert keys[first - 1] == "new_session.chat_changes_topic"          # next to the chat's own texts (GUI5-T52)
        assert max(keys.index(key) for key in new) < len(keys) - 1          # never at the end of the file
    shell_help = (JS / "help-text-shell.js").read_text(encoding="utf-8")
    spanish_help = (I18N / "es" / "shell.js").read_text(encoding="utf-8")
    assert '"chat.context_card": {' in shell_help and '"help.chat.context_card": {' in spanish_help
    view = (JS / "new-session.js").read_text(encoding="utf-8")
    model = (JS / "new-session-model.js").read_text(encoding="utf-8")
    assert 'helpFor("chat.context_card")' in view and '<${Help} topic="chat.context_card"' in view
    assert "aria-expanded=${open" in view and "aria-controls=" in view
    assert '<button type="button" class="ns-chat-context-toggle"' in view        # a plain button: it submits nothing
    for source in (view, model):
        assert "innerHTML" not in source and " style=" not in source
    assert "checked_at" not in model.split("export function chatContextQuota", 1)[1].split("\nexport ", 1)[0]
    css = (STATIC_DIR / "new-session.css").read_text(encoding="utf-8")
    toggle = re.search(r"\.ns-chat-context-toggle \{([^}]*)\}", css)
    assert toggle and "min-height: var(--target)" in toggle[1]
    assert re.search(r"\.ns-chat-context \{[^}]*min-width: 0", css) and "overflow-wrap: anywhere" in css.split(".ns-chat-context", 1)[1]


# --- geometry --------------------------------------------------------------------------------------------------------

@needs_node
@needs_edge
def test_the_open_card_wraps_at_390_pixels_takes_the_keyboard_and_leaves_the_composer_visible(tmp_path):
    rows = "".join(f"""<li class="ns-chat-context-row" data-app="{app}"><span class="ns-chat-context-app">{name}</span>
      <span class="ns-chat-context-roles">Trabajo: terminó · Revisión: en curso · Análisis: pendiente</span>
      <span class="ns-chat-context-quota"><span class="ns-chat-context-label">Cuota</span> Cinco horas: 20 % usado (queda 80 %) · Vuelve el
      14 dic, 18:00 · Semana: 70 % usado (queda 30 %) · Vuelve el 20 dic, 07:00 · Semana de un modelo con un nombre muy largo: 12 % usado</span>
      <span class="ns-chat-context-age">Medida hace 3 horas: puede no estar al día</span></li>"""
                   for app, name in (("codex", "Codex"), ("agy", "Antigravity (agy) con un nombre de receta larguísimo_sin_espacios_que_debe_partirse")))
    markup = f"""<main class="content"><div class="ns ns-single"><div class="ns-intro"><h2 class="ns-title">Fix the page title</h2></div>
      <section class="ns-chat-context" aria-label="Contexto de este chat"><div class="ns-chat-context-head">
      <button type="button" class="ns-chat-context-toggle" aria-expanded="true" aria-controls="ns-chat-context-body">
      <span class="ns-chat-context-title">Contexto de este chat</span>
      <span class="ns-chat-context-now">Trabaja ahora: Codex, Antigravity (agy) con un nombre de receta larguísimo</span></button>
      <div class="help-block compact"><div class="hint-row"><span class="hint-text" hidden>Hint.</span>
      <button type="button" class="help-toggle">?</button></div><div class="help-more" hidden>More.</div></div></div>
      <div id="ns-chat-context-body" class="ns-chat-context-body"><ul class="ns-chat-context-rows">{rows}</ul>
      <p class="ns-chat-context-reading muted small" role="status">Leyendo la cuota…</p>
      <a class="ns-chat-context-usage" href="#usage">Ver uso</a></div></section>
      <div class="ns-chat-log"><div class="ns-thread">""" + "<div class=\"ns-msg ns-bot\">Work</div>" * 30 + """</div></div>
      <div class="ns-composer-shell"><form class="ns-composer"><textarea rows="2"></textarea></form></div></div></main>"""
    body = f"""
      await resize(390, 844);
      await load({json.dumps(markup)}, ".ns-chat-context");
      await evaluate("window.scrollTo(0, 0)");
      await send("Input.dispatchKeyEvent", {{ type: "keyDown", key: "Tab", code: "Tab", windowsVirtualKeyCode: 9 }});
      await send("Input.dispatchKeyEvent", {{ type: "keyUp", key: "Tab", code: "Tab", windowsVirtualKeyCode: 9 }});
      cases.push(await evaluate(`(() => {{
        const card = document.querySelector('.ns-chat-context');
        const toggle = document.querySelector('.ns-chat-context-toggle');
        const composer = document.querySelector('.ns-composer-shell').getBoundingClientRect();
        // The «?» keeps its 44 px touch area in a pseudo-element wider than its circle (app.css): it is measured by its room.
        const parts = [...card.querySelectorAll('li, span, p, a, .ns-chat-context-toggle')];
        const targets = [toggle, document.querySelector('.ns-chat-context-usage')];
        return {{ pageOverflow: document.documentElement.scrollWidth - innerWidth,
          cardOverflow: card.scrollWidth - card.clientWidth,
          partOverflow: Math.max(...parts.map((p) => p.scrollWidth - p.clientWidth)),
          outside: Math.max(...parts.map((p) => p.getBoundingClientRect().right - card.getBoundingClientRect().right)),
          minTarget: Math.min(...targets.map((b) => b.getBoundingClientRect().height)),
          minWidth: Math.min(...targets.map((b) => b.getBoundingClientRect().width)),
          focused: document.activeElement === toggle, outline: getComputedStyle(toggle).outlineStyle,
          composerTop: composer.top, composerBottom: composer.bottom, height: innerHeight,
          cardBottom: card.getBoundingClientRect().bottom }};
      }})()`));
    """
    run = subprocess.run([NODE, "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END, str(STATIC_DIR / "app.css"),
                          str(STATIC_DIR / "new-session.css"), str(EDGE), str(tmp_path / "edge-profile")],
                         capture_output=True, text=True, encoding="utf-8", timeout=120, env=os.environ.copy())
    assert run.returncode == 0, run.stderr
    measured = json.loads(run.stdout)[0]
    assert measured["pageOverflow"] <= 0 and measured["cardOverflow"] <= 0 and measured["partOverflow"] <= 0
    assert measured["outside"] <= 0.5
    assert measured["minTarget"] >= 44 and measured["minWidth"] >= 44
    assert measured["focused"] is True and measured["outline"] != "none"   # Tab reaches the card first and its ring shows
    # The composer stays on screen under the open card, and the card does not cover it.
    assert 0 <= measured["composerTop"] and measured["composerBottom"] <= measured["height"] + 0.5
    assert measured["cardBottom"] <= measured["composerTop"]
