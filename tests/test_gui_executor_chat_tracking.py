# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T39a: the chat is the tracking («Working · 3 min 12 s»), with no trip to «Sessions».

The page names its launch (``launch_ref``, 32 lowercase hex) and, while the launch POST is still open (it lasts the whole
run), reads ``GET /gui/api/executors/launch/gui-executor-<ref>`` every 4 s; a 404 before the task exists is left alone.
Under the person's bubble a bubble of the app says «Working · <time>», the attention when there is one, then
«Done · <time> · 18.5 k tokens» or today's failure sentence; the answer follows as another bubble. The clock moves every
second on the page alone (no network) inside an ``aria-hidden`` span; a change of state is a new node in the log, so it is
announced. In simple mode there is no tracking card, no link to «Sessions» and no «waiting for the session»; in advanced
mode they stay under «Technical details». The clock and the network are fakes here: no real time passes and no server runs."""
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
from tests.test_gui_executor_send_approves import EXECUTOR, SERIALIZE
from tests.test_gui_project_folders import run_folder_scene

JS = STATIC_DIR / "js"
I18N = STATIC_DIR / "i18n"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
REF = "0123456789abcdef0123456789abcdef"


def run_model(body: str) -> dict:
    script = body.replace("__MODEL__", json.dumps((JS / "new-session-model.js").as_uri())) \
        .replace("__I18N__", json.dumps((JS / "i18n.js").as_uri()))
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", timeout=60, cwd=STATIC_DIR)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


# --- the pure model --------------------------------------------------------------------------------------------------

@needs_node
def test_attempt_tokens_reads_the_three_counters_and_never_invents_a_zero():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      const cases = {
        all: m.attemptTokens({ total_tokens: 18500, input_tokens: 12000, output_tokens: 6500, cached_input_tokens: 4000 }),
        pair: m.attemptTokens({ input_tokens: 1200, output_tokens: 300 }),
        output: m.attemptTokens({ output_tokens: 300 }),
        none: m.attemptTokens(null), nothing: m.attemptTokens(undefined), empty: m.attemptTokens({}),
        other: m.attemptTokens({ tokens: 42 }), zeros: m.attemptTokens({ total_tokens: 0, input_tokens: 0, output_tokens: 0 }),
        text: m.attemptTokens({ total_tokens: "18500" }), list: m.attemptTokens([18500]),
        nan: m.attemptTokens({ total_tokens: NaN }), negative: m.attemptTokens({ total_tokens: -3 }),
      };
      const texts = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        texts[lang] = [m.attemptTokensText({ total_tokens: 18500 }), m.attemptTokensText({ input_tokens: 1200, output_tokens: 300 }),
          m.attemptTokensText({ total_tokens: 900 }), m.attemptTokensText({}), m.attemptTokensText(null),
          m.attemptTokensText({ total_tokens: 0 })];
      }
      console.log(JSON.stringify({ cases, texts }));
    """)
    cases = out["cases"]
    assert cases["all"] == {"total": 18500, "input": 12000, "output": 6500}
    assert cases["pair"] == {"total": None, "input": 1200, "output": 300}
    assert cases["output"] == {"total": None, "input": None, "output": 300}
    for key in ("none", "nothing", "empty", "other", "zeros", "text", "list", "nan", "negative"):
        assert cases[key] is None, key
    assert out["texts"]["en"] == ["18.5 k tokens", "1.5 k tokens", "900 tokens", "", "", ""]
    assert out["texts"]["es"] == ["18,5 k tokens", "1,5 k tokens", "900 tokens", "", "", ""]


@needs_node
def test_the_clock_reads_seconds_minutes_and_hours_and_never_goes_below_zero():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const values = [0, 5400, 59999, 60000, 192000, 250000, 3599000, 3723000, -5000, NaN, undefined];
      console.log(JSON.stringify(values.map((value) => m.elapsedClock(value))));
    """)
    assert out == ["0 s", "5 s", "59 s", "1 min 0 s", "3 min 12 s", "4 min 10 s", "59 min 59 s", "1 h 2 min",
                   "0 s", "0 s", "0 s"]


@needs_node
def test_the_bubble_line_says_working_attention_done_or_the_failure():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      const T0 = Date.parse("2026-12-09T20:00:00.000000+00:00");
      const iso = (seconds) => new Date(T0 + seconds * 1000).toISOString().replace("Z", "000+00:00");
      const task = (extra = {}) => ({ task_id: "gui-executor-x", state: "running", status: "running", attempts: [],
        sessions: [], routings: [{ created_at: iso(2) }], continuity: null, ...extra });
      const attention = (kind, extra = {}) => ({ continuity: { mode: "manual", attention: { kind, since: iso(900), source: "stdout", ...extra } } });
      const finished = (extra = {}) => task({ state: "submitted", status: "submitted",
        attempts: [{ outcome: "submitted", created_at: iso(252), usage: { total_tokens: 18500 } }], ...extra });
      const out = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        out[lang] = {
          noTask: m.executorTrackLine({ task: null, clickedAt: T0, now: T0 + 5400 }),
          created: m.executorTrackLine({ task: task({ state: "open", status: "ready", routings: [] }), clickedAt: T0, now: T0 + 1200 }),
          routing: m.executorTrackLine({ task: task(), clickedAt: T0, now: T0 + 194000 }),
          hour: m.executorTrackLine({ task: task(), clickedAt: T0, now: T0 + 2000 + 3723000 }),
          skew: m.executorTrackLine({ task: task(), clickedAt: T0, now: T0 }),
          noClock: m.executorTrackLine({ task: null, clickedAt: null, now: T0 }),
          stalled: m.executorTrackLine({ task: task(attention("stalled", { last_output_at: iso(2) })), clickedAt: T0,
            now: T0 + 2000 + 16.5 * 60000 }),
          stalledFromStart: m.executorTrackLine({ task: task(attention("stalled", { last_output_at: null })), clickedAt: T0,
            now: T0 + 2000 + 15 * 60000 + 10000 }),
          approval: m.executorTrackLine({ task: task(attention("approval_pending")), clickedAt: T0, now: T0 + 60000 }),
          attentionDone: m.executorTrackLine({ task: finished(attention("stalled")), clickedAt: T0, now: T0 + 999999 }),
          done: m.executorTrackLine({ task: finished(), clickedAt: T0, now: T0 + 999999 }),
          doneNoUsage: m.executorTrackLine({ task: finished({ attempts: [{ outcome: "submitted", created_at: iso(252) }] }),
            clickedAt: T0, now: T0 + 999999 }),
          doneResultUsage: m.executorTrackLine({ task: finished({ attempts: [{ outcome: "submitted", created_at: iso(252) }] }),
            clickedAt: T0, now: T0 + 999999, usage: { input_tokens: 1200, output_tokens: 300 } }),
          doneNoTimes: m.executorTrackLine({ task: finished({ routings: [], attempts: [{ outcome: "submitted" }] }),
            clickedAt: null, now: T0 }),
          accepted: m.executorTrackLine({ task: finished({ state: "accepted", status: "accepted" }), clickedAt: T0, now: T0 }),
          failed: m.executorTrackLine({ task: task({ state: "paused", status: "paused" }), failed: "The run failed.", clickedAt: T0, now: T0 }),
          paused: m.executorTrackLine({ task: task({ state: "paused", status: "paused" }), clickedAt: T0, now: T0 + 50000 }),
          pausedText: m.executorTaskStateText({ state: "paused", status: "paused" }),
        };
      }
      console.log(JSON.stringify(out));
    """)
    en, es = out["en"], out["es"]
    assert en["noTask"] == {"phase": "working", "text": "Working", "clock": "5 s"}        # from the click, before the task
    assert en["created"] == {"phase": "working", "text": "Working", "clock": "1 s"}
    assert en["routing"] == {"phase": "working", "text": "Working", "clock": "3 min 12 s"}  # from the attempt's start
    assert en["hour"]["clock"] == "1 h 2 min" and en["skew"]["clock"] == "0 s"
    assert en["noClock"] == {"phase": "working", "text": "Working", "clock": ""}
    assert en["stalled"] == {"phase": "stalled", "text": "No activity for 16 min", "clock": ""}
    assert en["stalledFromStart"]["text"] == "No activity for 15 min"
    assert en["approval"] == {"phase": "approval", "text": "The app is waiting for an approval in its window", "clock": ""}
    assert en["attentionDone"]["phase"] == "done"                                          # an old flag does not outlive the run
    assert en["done"] == {"phase": "done", "text": "Done · 4 min 10 s · 18.5 k tokens", "clock": ""}
    assert en["doneNoUsage"]["text"] == "Done · 4 min 10 s"                               # no figure: no «0 tokens»
    assert en["doneResultUsage"]["text"] == "Done · 4 min 10 s · 1.5 k tokens"
    assert en["doneNoTimes"]["text"] == "Done" and en["accepted"]["phase"] == "done"
    assert en["failed"] == {"phase": "failed", "text": "The run failed.", "clock": ""}
    assert en["paused"] == {"phase": "other", "text": en["pausedText"], "clock": ""}
    assert es["noTask"]["text"] == "Trabajando" and es["routing"]["clock"] == "3 min 12 s"
    assert es["stalled"]["text"] == "Sin actividad desde hace 16 min"
    assert es["approval"]["text"] == "La app espera una aprobación en su ventana"
    assert es["done"]["text"] == "Listo · 4 min 10 s · 18,5 k tokens"


@needs_node
def test_the_launch_ref_is_32_lowercase_hex_and_goes_in_the_body_only_when_there_is_one():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const refs = [m.newLaunchRef(), m.newLaunchRef()];
      console.log(JSON.stringify({ refs, none: m.newLaunchRef({}), missing: m.newLaunchRef(null),
        task: m.launchTaskId(__REF__),
        body: m.executorLaunchBody("Fix it", "codex_cli", "gpt-5", "", false, "fld-1", __REF__),
        plain: m.executorLaunchBody("Fix it", "codex_cli", "gpt-5", "", false, "fld-1"),
        poll: m.TRACK_POLL_MS, tick: m.TRACK_TICK_MS, final: m.TRACK_FINAL_STATES }));
    """.replace("__REF__", json.dumps(REF)))
    for ref in out["refs"]:
        assert re.fullmatch(r"[0-9a-f]{32}", ref), ref
    assert out["refs"][0] != out["refs"][1]
    assert out["none"] == "" and out["missing"] == ""                     # no random source: launch as before, unnamed
    assert out["task"] == "gui-executor-" + REF
    assert out["body"] == {"task": "Fix it", "executor_id": "codex_cli", "model": "gpt-5", "effort": None, "confirmed": True,
                           "folder_id": "fld-1", "launch_ref": REF}
    assert "launch_ref" not in out["plain"]
    assert out["poll"] >= 4000 and out["tick"] == 1000
    assert out["final"] == ["submitted", "accepted", "failed", "cancelled"]


# --- the screen in a fake DOM, with a fake clock ---------------------------------------------------------------------

CLOCK = r"""
  // A fake clock for the page's own timers: an interval fires only when the test moves the time. From the click on, the
  // time stands still except when the test moves it, so the figures do not depend on the machine's speed. Preact's
  // scheduling (microtasks and setTimeout) keeps the real time, and the waits end by performance.now, which no scene moves.
  const realNow = Date.now.bind(Date);
  let shift = 0;
  let frozenAt = null;
  Date.now = () => (frozenAt === null ? realNow() : frozenAt) + shift;
  const freeze = () => { frozenAt = realNow(); shift = 0; };
  const thaw = () => { frozenAt = null; shift = 0; };
  const waitFor = async (predicate, label) => {
    for (const end = performance.now() + 30000; performance.now() < end; await pause(10)) if (predicate()) return;
    throw new Error("Timed out waiting for " + label);
  };
  const timers = new Map();
  let timerSeq = 0;
  globalThis.setInterval = (fn, ms) => { timerSeq += 1; timers.set(timerSeq, { fn, ms, due: Date.now() + ms }); return timerSeq; };
  globalThis.clearInterval = (id) => { timers.delete(id); };
  // CI-T16: the page sets its timers in effects, which Preact runs a moment after the draw (in the next frame). A timer about to be
  // replaced would take the moves made before that, and the new one would never be due. The effects run in the order of their
  // draws, so once this empty component has run its own, everything drawn before it has its timers.
  const { useEffect } = await import(__PREACT__);
  const pageEffects = () => new Promise((resolve) => {
    const Last = () => { useEffect(resolve, []); return null; };
    render(html`<${Last} />`, document.createElement("div"));
  });
  const advance = async (ms, step = 1000) => {
    await pageEffects();
    for (let moved = 0; moved < ms; moved += step) {
      shift += Math.min(step, ms - moved);
      for (const [id, timer] of [...timers]) {
        while (timers.get(id) === timer && timer.due <= Date.now()) { timer.due += timer.ms; timer.fn(); }
      }
      await pause(20);
    }
  };
  const iso = (ms) => new Date(ms).toISOString();
  const trackBubble = (root) => byClass(root, "ns-track");
  const stateNode = (root) => byClass(root, "ns-track-state");
  const stateText = (root) => stateNode(root)?.textContent ?? null;
  const clockNode = (root) => byClass(root, "ns-track-clock");
  const seconds = (root) => { const found = /(\d+) s$/.exec(clockNode(root)?.textContent || ""); return found ? Number(found[1]) : null; };
  const alerts = (root) => allElements(root).filter((node) => node.getAttribute?.("role") === "alert").map((node) => node.textContent);
  const statuses = (root) => allElements(root).filter((node) => node.getAttribute?.("role") === "status").map((node) => node.textContent);
  const thread = (root) => byClass(root, "ns-thread");
  const bubbles = (root) => (thread(root)?.childNodes || []).filter((node) => node.nodeType === 1 && node.getAttribute("class")?.includes("ns-msg"))
    .map((node) => node.getAttribute("class"));
  const sessionLinks = (root) => allElements(root).filter((node) => node.localName === "a"
    && (node.getAttribute("href") || "").startsWith("#sessions"));
  const insideDetails = (node) => { for (let item = node; item; item = item.parentNode) if (item.localName === "details") return true; return false; };
  const launchAndHold = async ({ lang = "en", mode = "simple", appearsAt = 6000 } = {}) => {
    thaw();
    calls.length = 0;
    api.connections = [codex(50)];
    api.executors = codexOptions();
    const root = await mount(lang, mode);
    await openExecutor(root, "codex_cli", "gpt-test");
    await ready(root, "Fix the page title");
    const run = { root, hashChanges: 0, hashBefore: location.hash, release: null, gets: [] };
    window.addEventListener("hashchange", () => { run.hashChanges += 1; });
    api.routes["POST /gui/api/executors/launch"] = () => new Promise((resolve) => { run.release = resolve; });
    freeze();
    run.clicked = Date.now();
    submit(root);
    await waitFor(() => launches().length === 1 && Boolean(run.release), "the launch POST");
    run.ref = launches()[0].body.launch_ref;
    run.taskId = "gui-executor-" + run.ref;
    run.running = (extra = {}) => ({ task_id: run.taskId, state: "running", status: "running", sessions: [], attempts: [],
      routings: [{ created_at: iso(run.clicked + 1000) }], continuity: null, ...extra });
    run.status = { task: run.running(), latest_result: null };
    api.routes["GET /gui/api/executors/launch/" + run.taskId] = () => {
      run.gets.push(Date.now());
      return Date.now() - run.clicked < appearsAt ? refuse(404, "not_found") : reply(run.status);
    };
    api.routes["GET /gui/api/tasks/" + run.taskId] = () => reply({ task_id: run.taskId, attempt: 1,   // GUI5-T80: it asks nothing
      state: (run.answered || run.status).task.state, result: { attempt: 1 } });
    await pause(150);                                     // the poll and the clock are in place
    return run;
  };
  const finished = (run, { usage = { total_tokens: 18500 }, sessions = [], summary = "Checked 28 pages." } = {}) => ({
    task: run.running({ state: "submitted", status: "submitted", sessions,
      attempts: [{ outcome: "submitted", created_at: iso(run.clicked + 10000), ...(usage ? { usage } : {}) }] }),
    latest_result: summary ? { summary, attempt: 1, ref: "result://" + run.taskId + "/1" } : null });
  const answer = async (run, status, outcome = "submitted") => {
    run.answered = status;
    run.release(reply({ task_id: run.taskId, launch: { outcome }, status }));
    await waitFor(() => Boolean(byClass(run.root, "ns-executor-tracking")), "the POST's answer");
    await pause(150);
  };
  const gaps = (stamps) => stamps.slice(1).map((stamp, index) => stamp - stamps[index]);
"""


def scene(steps: str) -> dict:
    return run_folder_scene(EXECUTOR + CLOCK + steps)


@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_the_chat_shows_working_and_the_time_while_the_post_is_open_then_done_with_the_tokens(lang):
    out = scene(r"""
      const run = await launchAndHold({ lang: __LANG__ });
      const root = run.root;
      const seen = { ref: run.ref };
      await advance(5000);
      seen.at5 = { state: stateText(root), seconds: seconds(root), gets: run.gets.length, alerts: alerts(root),
        statuses: statuses(root), answered: Boolean(byClass(root, "ns-executor-tracking")), box: box(root).value,
        typing: box(root).disabled, you: bubble(root), clockHidden: clockNode(root)?.getAttribute("aria-hidden") ?? null,
        stateHidden: stateNode(root)?.getAttribute("aria-hidden") ?? null, log: thread(root)?.getAttribute("role"),
        role: trackBubble(root)?.getAttribute("role") ?? null, bubbles: bubbles(root) };
      const working = stateNode(root);
      await advance(5000);
      seen.at10 = { state: stateText(root), seconds: seconds(root), gets: run.gets.length };
      await answer(run, finished(run));
      seen.done = { state: stateText(root), clock: Boolean(clockNode(root)), bubbles: bubbles(root),
        answer: byClass(root, "ns-executor-response")?.textContent ?? null, renewed: working !== stateNode(root),
        oldGone: !allElements(root).includes(working), alerts: alerts(root) };
      const gets = run.gets.length;
      await advance(8000);
      seen.later = { state: stateText(root), gets: run.gets.length - gets };
      seen.gaps = gaps(run.gets);
      seen.hash = { changes: run.hashChanges, same: location.hash === run.hashBefore };
      seen.words = { working: t("new_session.track_working"), you: t("new_session.you_prefix"), launching: t("new_session.launching") };
      console.log(JSON.stringify(seen));
      render(null, root);
    """.replace("__LANG__", json.dumps(lang)))
    words = out["words"]
    assert re.fullmatch(r"[0-9a-f]{32}", out["ref"])
    at5 = out["at5"]
    # Criterion 1: at 5 s, before the POST returns, the chat already says «Working» with 4 to 6 s.
    assert at5["state"] == words["working"] and 4 <= at5["seconds"] <= 6, at5
    assert at5["answered"] is False and at5["alerts"] == [] and words["launching"] not in at5["statuses"]
    assert at5["box"] == "" and at5["typing"] is True and at5["you"] == words["you"] + "Fix the page title"
    assert at5["clockHidden"] == "true" and at5["stateHidden"] is None          # the second is never read aloud
    assert at5["log"] == "log" and at5["role"] is None                          # the log announces; no nested live region
    assert at5["bubbles"] == ["ns-msg ns-user", "ns-msg ns-bot ns-track"]
    # Criterion 2: at most one read every 4 s; the first ones (404, no task yet) changed nothing on the screen.
    assert 1 <= out["at10"]["gets"] <= 3 and at5["gets"] >= 1
    assert all(gap >= 4000 for gap in out["gaps"]), out["gaps"]
    assert out["at10"]["state"] == words["working"] and 8 <= out["at10"]["seconds"] <= 10    # now from the attempt's start
    done = out["done"]
    # Criterion 4: the answer of the POST closes the line with the time and the tokens in the language of the page.
    expected = "Done · 9 s · 18.5 k tokens" if lang == "en" else "Listo · 9 s · 18,5 k tokens"
    assert done["state"] == expected and done["clock"] is False and done["alerts"] == []
    assert done["bubbles"] == ["ns-msg ns-user", "ns-msg ns-bot ns-track", "ns-msg ns-bot ns-executor-response"]
    assert "Checked 28 pages." in done["answer"]
    assert done["renewed"] is True and done["oldGone"] is True                 # a new node: the change of state is announced
    assert out["later"] == {"state": expected, "gets": 0}                       # it ended: nothing more is read, the time stands
    assert out["hash"] == {"changes": 0, "same": True}                         # criterion 8: never sent elsewhere


@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_an_app_with_no_output_for_minutes_or_waiting_for_an_approval_says_so_in_the_bubble(lang):
    out = scene(r"""
      const result = {};
      for (const kind of ["stalled", "approval_pending"]) {
        const run = await launchAndHold({ lang: __LANG__, appearsAt: 0 });
        run.status = { task: run.running({ continuity: { mode: "manual", attention: { kind, since: iso(run.clicked + 900000),
          last_output_at: iso(run.clicked + 1000), source: "stdout" } } }), latest_result: null };
        if (kind === "stalled") await advance(16 * 60000 + 30000, 30000);
        else await advance(4000);
        result[kind] = { state: stateText(run.root), clock: Boolean(clockNode(run.root)), alerts: alerts(run.root) };
        render(null, run.root);
      }
      result.words = { approval: t("new_session.track_approval") };
      console.log(JSON.stringify(result));
    """.replace("__LANG__", json.dumps(lang)))
    stalled = "No activity for 16 min" if lang == "en" else "Sin actividad desde hace 16 min"
    assert out["stalled"] == {"state": stalled, "clock": False, "alerts": []}           # criterion 3
    assert out["approval_pending"] == {"state": out["words"]["approval"], "clock": False, "alerts": []}


@needs_node
def test_without_token_figures_the_done_line_shows_no_number_and_a_failure_shows_todays_sentence_in_the_bubble():
    out = scene(r"""
      const plain = await launchAndHold();
      await advance(10000);
      await answer(plain, finished(plain, { usage: null, summary: "" }));
      const noTokens = { state: stateText(plain.root), bubbles: bubbles(plain.root) };
      render(null, plain.root);
      const broken = await launchAndHold();
      await advance(3000);
      await answer(broken, { task: broken.running({ state: "paused", status: "paused",
        attempts: [{ outcome: "failed", failure_kind: "other", created_at: iso(broken.clicked + 3000) }] }), latest_result: null }, "failed");
      const failed = { state: stateText(broken.root), cls: trackBubble(broken.root)?.getAttribute("class"),
        clock: Boolean(clockNode(broken.root)), sentence: t("new_session.executor_failure_other"),
        bubbles: bubbles(broken.root), detail: byClass(broken.root, "ns-track-detail")?.textContent ?? null,
        words: [t("new_session.status"), t("new_session.last_attempt")], links: sessionLinks(broken.root).length };
      render(null, broken.root);
      console.log(JSON.stringify({ noTokens, failed }));
    """)
    assert out["noTokens"] == {"state": "Done · 9 s", "bubbles": ["ns-msg ns-user", "ns-msg ns-bot ns-track"]}
    failed = out["failed"]
    assert failed["state"] == failed["sentence"] == "The run failed."
    assert "ns-track-failed" in failed["cls"] and failed["clock"] is False
    # Simple mode keeps what a failed run showed before this card («Status» and «Last attempt»), now under the bubble.
    assert failed["bubbles"] == ["ns-msg ns-user", "ns-msg ns-bot ns-track ns-track-failed", "ns-msg ns-bot ns-track-detail"]
    assert all(word in failed["detail"] for word in failed["words"]) and failed["links"] == 0


@needs_node
def test_the_one_second_clock_is_its_own_timer_and_stops_when_the_run_ends():
    out = scene(r"""
      const run = await launchAndHold();
      const count = (ms) => [...timers.values()].filter((timer) => timer.ms === ms).length;
      await advance(5000);
      const working = { tick: count(1000), poll: count(4000) };
      await answer(run, finished(run));
      const done = { tick: count(1000), poll: count(4000) };
      render(null, run.root);
      const gone = { tick: count(1000), poll: count(4000) };
      const again = await launchAndHold();
      await advance(2000);
      const second = { tick: count(1000), poll: count(4000) };
      render(null, again.root);
      console.log(JSON.stringify({ working, done, gone, second, after: { tick: count(1000), poll: count(4000) } }));
    """)
    assert out["working"] == {"tick": 1, "poll": 1}
    assert out["done"] == {"tick": 0, "poll": 0}                  # the end states stop both timers
    assert out["gone"] == {"tick": 0, "poll": 0}
    assert out["second"]["tick"] == 1 and out["after"] == {"tick": 0, "poll": 0}   # unmounting clears them too


@needs_node
def test_a_launch_refused_while_the_chat_follows_it_takes_the_bubble_away_and_gives_the_text_back():
    out = scene(r"""
      const run = await launchAndHold();
      await advance(5000);
      const before = { state: stateText(run.root) };
      run.release(refuse(409, "executor_busy"));
      await waitFor(() => alerts(run.root).length > 0, "the error");
      await pause(150);
      const gets = run.gets.length;
      await advance(8000);
      const after = { track: Boolean(trackBubble(run.root)), you: bubble(run.root), box: box(run.root).value,
        typing: box(run.root).disabled, gets: run.gets.length - gets, tracking: Boolean(byClass(run.root, "ns-executor-tracking")) };
      console.log(JSON.stringify({ before, after, working: t("new_session.track_working") }));
      render(null, run.root);
    """)
    assert out["before"]["state"] == out["working"]
    assert out["after"] == {"track": False, "you": None, "box": "Fix the page title", "typing": False, "gets": 0,
                            "tracking": False}


@needs_node
def test_after_a_post_that_returns_while_the_app_still_runs_the_chat_keeps_reading_every_4_s_and_never_faster():
    out = scene(r"""
      const run = await launchAndHold({ appearsAt: 0 });
      await advance(10000);
      await answer(run, { task: run.running(), latest_result: null }, "running");
      const atAnswer = run.gets.length;
      await advance(12000);
      const seen = { state: stateText(run.root), seconds: seconds(run.root), reads: run.gets.length - atAnswer, gaps: gaps(run.gets),
        working: t("new_session.track_working") };
      console.log(JSON.stringify(seen));
      render(null, run.root);
    """)
    assert out["state"] == out["working"] and 20 <= out["seconds"] <= 22
    assert 2 <= out["reads"] <= 3
    assert all(gap >= 4000 for gap in out["gaps"]), out["gaps"]


@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_simple_mode_has_no_tracking_card_and_no_sessions_link_and_advanced_keeps_them_under_technical_details(lang):
    out = scene(r"""
      const result = {};
      for (const mode of ["simple", "advanced"]) {
        for (const sessions of [[{ executor_id: "codex_cli", session_id: "s-1", readable: true }], []]) {
          const run = await launchAndHold({ lang: __LANG__, mode });
          await advance(10000);
          await answer(run, finished(run, { sessions }));
          const root = run.root;
          const details = allElements(root).find((node) => node.localName === "details");
          const waiting = t("new_session.waiting_for_session");
          const waitingNodes = allElements(root).filter((node) => node.nodeType === 3 && node.data.includes(waiting));
          result[mode + (sessions.length ? "-linked" : "-waiting")] = {
            links: sessionLinks(root).length, linksInside: sessionLinks(root).every(insideDetails),
            title: root.textContent.includes(t("new_session.task_tracking")),
            waiting: waitingNodes.length, waitingInside: waitingNodes.every(insideDetails),
            details: Boolean(details), open: Boolean(details?.hasAttribute("open")),
            raw: details ? details.textContent.includes("submitted · submitted") : false,
            state: stateText(root), hash: run.hashChanges,
          };
          render(null, root);
        }
      }
      console.log(JSON.stringify(result));
    """.replace("__LANG__", json.dumps(lang)))
    done = "Done · 9 s · 18.5 k tokens" if lang == "en" else "Listo · 9 s · 18,5 k tokens"
    for key in ("simple-linked", "simple-waiting"):                      # criterion 5, simple mode
        simple = out[key]
        assert simple["links"] == 0 and simple["title"] is False and simple["waiting"] == 0, (key, simple)
        assert simple["details"] is True and simple["open"] is False and simple["raw"] is False
        assert simple["state"] == done and simple["hash"] == 0
    linked, waiting = out["advanced-linked"], out["advanced-waiting"]
    assert linked["links"] == 1 and linked["linksInside"] is True and linked["title"] is True and linked["open"] is False
    assert waiting["links"] == 0 and waiting["waiting"] == 0 and waiting["waitingInside"] is True
    assert linked["raw"] is False and waiting["raw"] is False
    assert linked["state"] == waiting["state"] == done and linked["hash"] == waiting["hash"] == 0


# --- static rules ----------------------------------------------------------------------------------------------------

def _keys(lang: str) -> dict[str, str]:
    source = (I18N / lang / "new-session.js").read_text(encoding="utf-8")
    return dict(re.findall(r'^\s*"([^"]+)":\s*"((?:[^"\\]|\\.)*)"', source, flags=re.M))


def test_the_new_texts_exist_in_english_and_spanish():
    en, es = _keys("en"), _keys("es")
    assert set(en) == set(es)
    expected = {
        "new_session.track_working": ("Working", "Trabajando"),
        "new_session.track_done": ("Done", "Listo"),
        "new_session.track_stalled": ("No activity for {minutes} min", "Sin actividad desde hace {minutes} min"),
        "new_session.track_approval": ("The app is waiting for an approval in its window",
                                       "La app espera una aprobación en su ventana"),
    }
    for key, (english, spanish) in expected.items():
        assert en[key] == english and es[key] == spanish, key


def test_the_clock_and_the_reads_use_the_named_intervals_and_the_clock_touches_no_network():
    source = (JS / "new-session.js").read_text(encoding="utf-8")
    executor = source[source.index("function SingleExecutorSession("):source.index("export function NewSession(")]
    clock = source[source.index("function TrackClock("):source.index("function Messages(")]
    calls = re.findall(r"setInterval\(([^;]*)\);", executor + clock)
    assert calls and all(re.search(r",\s*TRACK_(POLL|TICK)_MS\)?$", call) for call in calls), calls
    tick = [call for call in calls if "TRACK_TICK_MS" in call]
    assert tick == ["() => setNow(Date.now()), TRACK_TICK_MS"], tick           # the clock only reads the time
    # The one-second tick lives in its own component: the session holds no clock state, and the timer is cleared on unmount.
    assert "TRACK_TICK_MS" in clock and "TRACK_TICK_MS" not in executor and "setNow" not in executor
    assert "clearInterval(timer)" in clock and "useState(Date.now())" in clock
    for bad in ("innerHTML", "dangerouslySetInnerHTML", "style=", "location.hash ="):
        assert bad not in executor[executor.index("const trackLine"):executor.index("<${SessionBox}")], bad


HELP_EN = JS / "help-text-shell.js"
HELP_ES = I18N / "es" / "shell.js"


def test_the_executor_help_says_the_chat_is_the_tracking_in_english_and_spanish():
    en = HELP_EN.read_text(encoding="utf-8")
    es = HELP_ES.read_text(encoding="utf-8")
    assert "Tracking checks the task status and links to its session in Sessions." not in en
    assert "El seguimiento consulta el estado de la tarea y enlaza su sesión en Sesiones." not in es
    assert ('"The chat shows the time and the status while the app works; in advanced mode, the technical details link '
            'to its session."') in en
    assert ('"El chat muestra el tiempo y el estado mientras la app trabaja; en modo avanzado, los detalles técnicos '
            'enlazan su sesión."') in es


def test_the_server_takes_launch_ref_only_as_32_lowercase_hex():
    source = (STATIC_DIR.parent / "executor_launch_api.py").read_text(encoding="utf-8")
    assert 'launch_ref: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")' in source
    assert "launch_ref_used" in source


# --- real geometry in Edge (MAF_EDGE=1) ------------------------------------------------------------------------------

BUBBLES_MEASURE = r"""(() => {
  const thread = document.querySelector(".ns-thread");
  const track = thread.querySelector(".ns-track");
  const state = track.querySelector(".ns-track-state");
  const response = thread.querySelector(".ns-executor-response");
  const box = (node) => node.getBoundingClientRect();
  const line = parseFloat(getComputedStyle(state).lineHeight || "0") || 24;
  return {
    trackInside: box(track).left >= -0.5 && box(track).right <= innerWidth + 0.5,
    trackOneLine: box(state).height <= line * 1.5,
    responseInside: response ? box(response).left >= -0.5 && box(response).right <= innerWidth + 0.5 : null,
    pageScroll: document.documentElement.scrollWidth - innerWidth,
    clockDigits: track.querySelector(".ns-track-clock") ? getComputedStyle(track.querySelector(".ns-track-clock")).fontVariantNumeric : null,
  };
})()"""


@needs_node
@needs_edge
def test_the_status_bubble_stays_one_line_inside_the_page_at_390_and_1280_px_in_edge(tmp_path):
    markup = scene(SERIALIZE + r"""
      const run = await launchAndHold({ lang: "es", appearsAt: 0 });
      await advance(192000, 4000);
      const working = run.root.childNodes.map(toHtml).join("");
      await answer(run, finished(run, { summary: "Checked 28 pages: site-web/content/a-folder-with-a-very-long-name-and-no-spaces-at-all/index.html" }));
      const done = run.root.childNodes.map(toHtml).join("");
      console.log(JSON.stringify({ working, done }));
      render(null, run.root);
    """)
    page = tmp_path / "page.json"
    page.write_text(json.dumps(markup), encoding="utf-8")
    styles = tmp_path / "app-and-panels.css"
    styles.write_text((STATIC_DIR / "app.css").read_text(encoding="utf-8") + "\n"
                      + (STATIC_DIR / "panels.css").read_text(encoding="utf-8"), encoding="utf-8")
    body = f"""
      const page = JSON.parse(readFileSync({json.dumps(str(page))}, "utf8"));
      for (const [width, height] of [[390, 844], [1280, 800]]) {{
        await resize(width, height);
        for (const kind of ["working", "done"]) {{
          await load(`<main class="content">${{page[kind]}}</main>`, ".ns-track");
          cases.push({{ width, kind, ...(await evaluate({json.dumps(BUBBLES_MEASURE)})) }});
        }}
      }}
    """
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END, str(styles), str(STATIC_DIR / "new-session.css"),
         str(EDGE), str(tmp_path / "edge-profile")],
        capture_output=True, text=True, encoding="utf-8", timeout=120, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    cases = json.loads(result.stdout)
    assert len(cases) == 4
    for case in cases:
        assert case["trackInside"] and case["trackOneLine"] and case["pageScroll"] <= 0, case
        if case["kind"] == "done":
            assert case["responseInside"] is True, case
        else:
            assert case["clockDigits"] == "tabular-nums", case
