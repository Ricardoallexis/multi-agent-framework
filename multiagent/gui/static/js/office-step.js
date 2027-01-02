// Copyright 2026 contributors
// SPDX-License-Identifier: Apache-2.0
// OFA-T19A: a job of an office that an app writes, on its own screen. startAppStep() sends the work with the person's click and
// keeps the request in this module, so it goes on when the page changes; the rest draws the chat of that run in simple mode. When
// nobody knows which app does it, the same chat asks.
import { html, useState, useEffect, useLayoutEffect, useRef } from "../vendor/htm-preact-standalone.module.js";
import { ApiError, apiGet, apiPost, runPath } from "./api.js";
import { loadToken } from "./auth.js";
import { ComposerSendButton } from "./composer-send.js";
import { DocumentCard } from "./document-card.js";
import { Help, helpFor } from "./help.js";
import { Confirm, HumanActions } from "./human-actions.js";
import { announceJob } from "./job-state.js";
import { launchWithClick } from "./launch-click.js";
import { appChoice, isApp, lowQuota, lowQuotaText, whoLabel, whoOf, whoRows } from "./office-chat-model.js";
import { CHANGE_LIMIT, OFFICE_IDLE_MS, OFFICE_POLL_MS, appIdOf, appOf, awaitsNews, byPerson, chatItems, copyOf, earlierBody, elapsedText, endsUntold, isAt, isExample, isPassing, knownApp,
  lastExecutor, momentOf, officeOf, phaseOf, reasonView, signature } from "./office-step-model.js";
import { appName } from "./app-names.js";
import { navigate, officeHref, routeHref } from "./route.js";
import { approveWithClick } from "./run-click.js";
import { answersMessage, back, change, choose, chooseOther, isReview, isSingle, missingText, next, reviewRows, skip, skipNote, startQuestions, stepText,
  write } from "./question-cards-model.js";
import { readEffort, readOfficeSteps, writeOfficeSteps } from "./shell-state.js";
import { errorText } from "./text.js";
import { speakerName } from "./thread-cards.js";
import { decidedWait, followUpProjectName, isTerminal, saveFollowUpDraft } from "./thread-model.js";
import { t } from "./i18n.js";

// --- The store -----------------------------------------------------------------------------------------------------------
// One record per run: which app, and how its last request went. This browser keeps it too, so another tab or another day knows it: the
// server forgets it when it restarts. Never the texts, neither what the app wrote nor what the person added: the run has those.
const KEPT = 20;
const KEPT_MS = 30 * 24 * 60 * 60 * 1000;
const TURN_WAIT_MS = 60000;   // a new run needs a moment until it reaches the step; so does one that got a change
const TURN_POLL_MS = 500;
const calls = new Map();
const listeners = new Set();
const records = new Map();    // what this page knows: it wins over what the browser keeps, and stays when that is forgotten or blocked

const stored = () => new Map(readOfficeSteps().filter((item) => typeof item?.[0] === "string" && typeof item[1]?.executorId === "string"
  && Date.now() - item[1].at < KEPT_MS));

function keep(runId, record) {
  records.set(runId, record);
  const all = stored();       // read again every time: another tab may have written
  all.delete(runId);
  writeOfficeSteps([...all, [runId, record]].slice(-KEPT));
  for (const listener of [...listeners]) listener(runId);
}

// The run ended: the browser keeps nothing of it, and this page still says how it went.
function forget(runId) {
  const all = stored();
  if (all.delete(runId)) writeOfficeSteps([...all]);
}

export function appStepRecord(runId) {
  if (!records.has(runId) && stored().has(runId)) records.set(runId, stored().get(runId));
  return records.get(runId) || null;
}
// The person said «by hand» when they started the job: its page opens the usual form, and does not ask again who does it.
export const keepByHand = (runId) => keep(runId, { executorId: "", model: null, phase: "hand", attempt: null, at: Date.now() });
export const appStepInFlight = (runId) => calls.has(runId);
export function subscribeAppStep(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

// A page that goes away (it is loaded again) cuts its own requests: that is no failure, and the page that comes next reads the record as it was.
let leaving = false;
globalThis.addEventListener?.("pagehide", () => { leaving = true; });
globalThis.addEventListener?.("pageshow", () => { leaving = false; });

const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// Waits until the run asks for the step (attempt `minAttempt` or later). Gives { stepId, attempt }, or { reason } when it will not.
async function waitForTurn(runId, token, minAttempt) {
  const deadline = Date.now() + TURN_WAIT_MS;
  let lost = false;
  do {
    try {
      const view = await apiGet(runPath(runId), token);
      lost = false;
      const waiting = view.status === "waiting_human" ? view.waiting : null;
      if (isTerminal(view.status)) return { reason: "run_changed" };
      if (waiting && waiting.attempt >= minAttempt) return waiting.reason === "execute_step" ? momentOf(waiting) : { reason: "run_changed" };
    } catch (failure) {
      if (!isPassing(failure)) throw failure;
      lost = true;
    }
    await pause(TURN_POLL_MS);
  } while (Date.now() < deadline);
  return { reason: lost ? "connection_lost" : "not_ready" };
}

const HOLDS = ["bundle_scan_pending", "bundle_scan_running", "bundle_scan_blocked"];   // the security check of the office: nothing was sent

function failureOf(error) {
  const details = (error instanceof ApiError && error.details) || {};
  if (error instanceof ApiError && HOLDS.includes(error.code)) return { reason: error.code };
  if (details.reason === "user_click_required") return { reason: "user_click_required", cause: String(details.cause || "") };
  return { reason: error instanceof ApiError && !error.status ? "connection_lost" : "other" };
}

// Asks the app for the text of the step this run waits for. It is one click of the person: call it from the button they press.
// It answers { reason, needsInfo }, with reason "" when the text was delivered, and never throws. A second call for the same run
// while one is open gets that one. `minAttempt`: after a change was asked for, the attempt that change opens. `acceptQuota`: the
// person read how little quota is left and said to start anyway, for this one time.
// `effort` (UX-T33): the level, when the model has levels to choose from.
export function startAppStep({ runId, executorId, model = null, effort = "", token = loadToken(), minAttempt = 1, acceptQuota = false }) {
  if (calls.has(runId)) return calls.get(runId);
  const level = effort ? { effort } : {};
  const started = { executorId, model: model || null, ...level, phase: "sending", attempt: null, minAttempt, at: Date.now() };
  const launch = async () => {
    let end, at = { attempt: null };
    // Only the request that carries the click can start the app: a page that is loaded again before it started nothing.
    const post = (path, by, body) => {
      if (body.approval_id) keep(runId, { ...started, phase: "asked", ...at, at: Date.now() });
      return apiPost(path, by, body);
    };
    try {
      const turn = await waitForTurn(runId, token, minAttempt);
      if (turn.reason) end = { reason: turn.reason };
      else {
        at = turn;
        const body = { executor_id: executorId, model: started.model, ...level, ...(acceptQuota ? { accept_quota_warning: true } : {}) };
        const answer = await launchWithClick(runPath(runId, "app-step"), token, body, post);
        end = { reason: answer.reason || "", needsInfo: Boolean(answer.needs_info), ...(answer.limit ? { limit: answer.limit } : {}) };
      }
    } catch (error) { end = failureOf(error); }
    calls.delete(runId);
    announceJob(runId, false);   // UX-T39: the open lists read again; no event of the stream says it
    if (leaving) return { reason: end.reason, needsInfo: false };
    // Cut after the click was spent: only the server knows how it goes, so it stays "asked".
    const asked = end.reason === "connection_lost" && appStepRecord(runId)?.phase === "asked" ? appStepRecord(runId) : null;
    keep(runId, asked || { ...started, ...end, ...at, phase: end.reason ? "failed" : "done", at: Date.now() });
    return { reason: end.reason, needsInfo: Boolean(end.needsInfo) };
  };
  const call = Promise.resolve().then(launch);
  calls.set(runId, call);
  keep(runId, started);
  announceJob(runId, true);
  return call;
}

// --- The state of the screen ---------------------------------------------------------------------------------------------
const IDLE = { state: "idle" };
const RETRIES = 3;
const forRun = (held, runId) => held && held.runId === runId ? held : null;

// `on`: this run reads as a chat. Only in simple mode, in an office and with an app, or when somebody has to say who does it; anything
// else keeps the usual screen, except that while `checking` the manual form waits for the first answer about the app, so it does not
// appear and vanish.
// `onDecide(stepId, choice)`: the person approved or asked for a change here, and the server took it.
export function useOfficeStep({ token, runId, thread, reviewView, simple, reload, onView, onDecide }) {
  const [, redraw] = useState(0);
  const [heldView, setHeldView] = useState(null);
  const [heldServer, setHeldServer] = useState(null);
  const [heldHand, setHeldHand] = useState(null);
  const [again, setAgain] = useState(0);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState(null);
  const reloadRef = useRef(reload);
  reloadRef.current = reload;

  const launched = thread.entries.find((entry) => entry.kind === "launched") || null;
  const office = Boolean(simple && thread.loaded && launched?.office_title);
  const record = appStepRecord(runId);
  const sending = appStepInFlight(runId);
  const current = reviewView && reviewView.id === runId ? reviewView : null;
  const held = forRun(heldView, runId);
  const view = current || held?.value || null;
  const status = isTerminal(thread.status) || !view || !isTerminal(view.status) ? thread.status : view.status;
  const waiting = thread.status === "waiting_human" && view ? view.waiting || null : null;
  const waitKey = waiting ? [runId, waiting.reason, waiting.step_id, waiting.attempt].join("|") : "";
  const server = heldServer && heldServer.key === waitKey ? heldServer.answer : null;
  const app = office ? knownApp({ server, record, entries: thread.entries, wanted: readEffort() }) : null;
  const now = phaseOf({ status, waiting, view, server, record, sending, hand: forRun(heldHand, runId) });
  // The step waits, the server knows of no app and neither does this browser: the launch was lost, or the job is opened somewhere else
  // after the program started again. A server that could not be asked (IDLE) says nothing about it.
  const nobody = office && !app && Boolean(server) && server !== IDLE && ["ready", "manual"].includes(now.name)
    && record?.phase !== "hand" && !byPerson(thread.entries);
  const phase = nobody && now.name === "ready" ? { ...now, name: "choose" } : now;
  const on = Boolean(app) || nobody;
  const asking = office && Boolean(waiting) && (waiting.reason === "execute_step" || (on && phase.name === "review"));

  useEffect(() => subscribeAppStep((id) => { if (id === runId) redraw((n) => n + 1); }), [runId]);
  useEffect(() => { setBusy(false); setMessage(null); }, [runId]);
  useEffect(() => { setMessage(null); }, [waitKey]);

  // The request of this tab ended: read the run again. The state of the app is read again below, then and when a request starts.
  const wasSending = useRef(false);
  useEffect(() => {
    if (wasSending.current && !sending) reloadRef.current();
    wasSending.current = sending;
  }, [sending]);

  // The run view has the texts and the changes. The thread reads it while the run waits; at any other moment this does.
  useEffect(() => { if (current) setHeldView({ runId, value: current }); }, [current]);
  useEffect(() => {
    if (!on || current) return undefined;
    let active = true;
    apiGet(runPath(runId), token).then((value) => { if (active) setHeldView({ runId, value }); },
      () => { if (active) setHeldView((before) => forRun(before, runId) || { runId, value: null, failed: true }); });
    return () => { active = false; };
  }, [on, runId, token, thread.status, thread.cursor, Boolean(current)]);

  // How the app is doing. It asks again only with the page in view, while the app works or while the run waits for a text that another
  // window may ask for (less often).
  useEffect(() => {
    if (!asking) return undefined;
    let stopped = false, timer = null, failures = 0, worked = false;
    const read = async () => {
      clearTimeout(timer);
      if (stopped || document.hidden) return;
      let answer = IDLE, passing = false;
      try { answer = await apiGet(runPath(runId, "app-step"), token); failures = 0; }
      catch (failure) {
        failures += 1;
        passing = isPassing(failure);
        if (passing && (worked || failures < RETRIES)) { if (!stopped) timer = setTimeout(read, OFFICE_POLL_MS); return; }
      }
      if (stopped) return;
      // The server only says it while the run waits; this tab remembers which app it was. An app at work makes an older refusal old news.
      const kept = appStepRecord(runId);
      if (answer.executor_id && !appStepInFlight(runId) && (answer.executor_id !== kept?.executorId || (answer.state === "working" && kept.phase === "failed"))) {
        keep(runId, { ...appOf(answer), phase: "known", ...momentOf(answer), at: Date.now() });
      }
      // A refusal from before any step was known belongs to the moment it is read in, not to the next try.
      if (kept?.phase === "failed" && kept.attempt == null && waiting.reason === "execute_step" && !appStepInFlight(runId)) keep(runId, { ...appStepRecord(runId), ...momentOf(waiting) });
      setHeldServer({ key: waitKey, answer });
      const works = answer.state === "working";
      if (worked && !works) reloadRef.current();
      worked = works;
      if (works || appStepInFlight(runId) || awaitsNews(appStepRecord(runId), waiting, answer)) timer = setTimeout(read, OFFICE_POLL_MS);
      else if (waiting.reason === "execute_step" && (passing || answer !== IDLE)) timer = setTimeout(read, OFFICE_IDLE_MS);
    };
    const visible = () => { if (!document.hidden) read(); };
    document.addEventListener("visibilitychange", visible);
    read();
    return () => { stopped = true; clearTimeout(timer); document.removeEventListener("visibilitychange", visible); };
  }, [asking, waitKey, runId, token, again, sending]);

  // The run ended and this tab did not see how (it was loaded again, or another one followed it): one question. The server forgets it
  // when the program starts again.
  const over = office && isTerminal(status) && !sending && record?.phase !== "done";
  useEffect(() => {
    if (!over) return undefined;
    let active = true;
    apiGet(runPath(runId, "app-step"), token).then((answer) => {
      if (active && answer.executor_id) keep(runId, { ...appOf(answer),
        phase: answer.state === "delivered" ? "done" : "known", needsInfo: Boolean(answer.needs_info), ...momentOf(answer), at: Date.now() });
    }, () => {});
    return () => { active = false; };
  }, [over, runId, token]);

  // An ended run needs no record, unless it is the only one that knows that something was missing.
  const done = isTerminal(status) && !sending && Boolean(record) && !record.needsInfo;
  useEffect(() => { if (done) forget(runId); }, [done, runId, record]);

  const apply = (updated) => { setHeldView({ runId, value: updated }); onView(updated); };
  // One decision about the run; the server answers with the run as it is now. True when it was taken.
  async function decide(send, choice = "") {
    if (busy) return false;
    const stepId = waiting?.step_id || "";
    setBusy(true); setMessage(null);
    try {
      const updated = await send();
      if (choice && stepId) onDecide(stepId, choice);
      apply(updated);
      announceJob(runId);
      reloadRef.current();
      return true;
    } catch (failure) {
      setMessage(errorText(failure));
      if (failure.status === 409 || failure.status === 404) reloadRef.current();
      return false;
    } finally { setBusy(false); }
  }
  const launch = (to, more = {}) => {
    setHeldHand(null);
    startAppStep({ runId, executorId: to.executorId, model: to.model, effort: to.effort, token, minAttempt: phase.attempt || 1, ...more });
    return true;
  };
  const executor = lastExecutor(thread.entries);
  const byApp = Boolean(appIdOf(executor));
  // Whether something is missing decides which button comes first: the buttons wait for that answer instead of trading places.
  const answered = record?.phase === "done" && isAt(record, phase);
  const unsure = phase.name === "review" && byApp && !server && !answered;
  const place = officeOf(view?.bundle);
  const items = on ? chatItems(thread.entries, held?.failed && !view ? {} : view) : [];
  // The text of the last step that ended: with a result of another shape there is none to use or to copy.
  const lastStep = items.filter((item) => item.type === "text" || item.entry?.kind === "step").at(-1);
  const text = lastStep?.type === "text" ? lastStep : null;
  // The app has to write this step again and has not: the text it had before is still good.
  const earlier = ["failed", "ready"].includes(phase.name) && text?.entry.step_id === phase.stepId ? text : null;
  const request = thread.entries.find((entry) => entry.kind === "user_message" && entry.message_kind === "initial")?.text || "";
  const untold = phase.name === "ended" && status === "completed" && byApp && Boolean(text) && endsUntold({ record, entry: text.entry, entries: thread.entries });
  return {
    on, checking: office && !on && phase.name === "checking", phase: unsure ? { ...phase, name: "checking" } : phase, items, text, earlier, view, server, busy, message, byApp, runId, token,
    app: app ? appName(app.executorId) : "", appId: app?.executorId || "", area: launched?.area_title || "", ...place,
    since: Date.parse(server?.started_at),
    needsInfo: untold || (phase.name === "review" && byApp && Boolean(server?.state === "delivered" ? server.needs_info : answered ? record.needsInfo : text?.appQuestions.length)),
    tail: on ? phase.name + "|" + items.length : "",
    refresh: () => setAgain((n) => n + 1), reload: () => reloadRef.current(),
    start: () => launch(app),
    startAnyway: () => launch(app, { acceptQuota: true }),
    choose: (row) => launch({ executorId: row.id, ...pickOf(row) }),
    useEarlier: () => decide(() => apiPost(runPath(runId, "human-submit"), token, { ...earlierBody(earlier), step_id: waiting?.step_id, attempt: waiting?.attempt })),
    // The office opens with what was asked here, as it does with what the box of an ended run says.
    askAgain: () => { if (request) saveFollowUpDraft({ fromRunId: runId, projectName: followUpProjectName(launched), followUpText: request, officeId: place.officeId, officeArea: place.areaId }); },
    byHand: () => setHeldHand({ runId, ...momentOf(waiting) }), backToApp: () => setHeldHand(null), apply,
    use: () => decide(() => approveWithClick(runPath(runId, "approve"), token, decidedWait(waiting)), "approve"),
    discard: () => decide(() => apiPost(runPath(runId, "reject"), token, { feedback: "", ...decidedWait(waiting) })),
    cancel: () => decide(() => apiPost(runPath(runId, "cancel"), token, {})),
    // The change goes to the run and, when an app wrote the text, that app gets it with this same click.
    async change(feedback) {
      const done = await decide(() => apiPost(runPath(runId, "changes"), token, { feedback, ...decidedWait(waiting) }), "changes");
      if (done && byApp) launch(app, { minAttempt: phase.attempt + 1 });
      return done;
    },
  };
}

// --- The drawing ---------------------------------------------------------------------------------------------------------
function Elapsed({ since }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => { const timer = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(timer); }, []);
  return html`<span class="office-step-elapsed muted">${elapsedText(now - since)}</span>`;
}

const Said = ({ who, children, className = "" }) => html`<div class=${"thread-card thread-msg thread-msg-agent " + className}>
  <div class="thread-card-head"><strong>${who}</strong></div>${children}</div>`;

// OFA-T29: what the app said apart from its text, folded under it. The server says how many notes it left out, and why.
function AppNotes({ item }) {
  const [open, setOpen] = useState(false);
  const notes = item.appNotes;
  if (!notes) return null;
  const left = (name, count) => count > 0 && html`<p class="muted">${t("thread.office.app_notes_" + name + (count === 1 ? "_one" : ""), { count })}</p>`;
  const scope = String(item.entry.seq);     // one for each version on the page
  return html`<div class="office-step-actions">
      <button type="button" class="btn secondary" aria-expanded=${open ? "true" : "false"} ...${helpFor("thread.office_notes", { scope })}
        onClick=${() => setOpen(!open)}>${t("thread.office.app_notes", { app: appName(appIdOf(item.entry.executor)) })}</button>
      <${Help} topic="thread.office_notes" compact=${true} scope=${scope} /></div>
    ${open && html`<div>${notes.items.map((note, index) => html`<p key=${index}>${note}</p>`)}
      ${left("omitted", notes.omitted)}${left("withheld", notes.withheld)}</div>`}`;
}

// What was answered in the cards of a text and was not sent, in the memory of this page only, like what is written in the box.
const cardDrafts = new Map();

// OFA-T27: the questions of the app while its text waits for the person, as in a chat (js/question-cards.js) but with the room of a change
// and with what sending them costs. The program forgets them when it starts again: the saved text of each one is still there, and the box.
function OfficeQuestions({ id, questions, onSend, busy }) {
  const [state, setState] = useState(() => cardDrafts.get(id) || startQuestions(questions));
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const posting = useRef(false), title = useRef(null), drawn = useRef(false);
  // Another question or the review: the focus goes to its title. The first time the cards only appear.
  useLayoutEffect(() => { if (drawn.current) title.current?.focus(); drawn.current = true; }, [state.at]);
  if (!state.questions.length) return null;
  const review = isReview(state), single = isSingle(state), sends = review || single, locked = sending || busy;
  const tooLong = (to) => Array.from(answersMessage(to)).length > CHANGE_LIMIT;
  const go = (to) => { cardDrafts.set(id, to); setError(""); setState(to); };
  const send = async (to) => {
    if (posting.current || busy || tooLong(to)) return;
    posting.current = true; setSending(true); setError("");
    let sent = false;
    try { sent = await onSend(answersMessage(to)); }
    finally { posting.current = false; setSending(false); }
    if (sent) cardDrafts.delete(id); else setError(t("question_cards.send_failed"));
    setTimeout(() => { if (focusLost()) (sent ? document.getElementById("thread-inbox-text") : title.current)?.focus(); }, 0);
  };
  const forward = (event) => {
    event.preventDefault();
    if (posting.current || busy) return;
    if (review) { send(state); return; }
    const missing = missingText(state);
    if (missing) { setError(missing); return; }
    go(next(state));
    if (single) send(state);
  };
  const pass = () => { const to = skip(state); go(to); if (single) send(to); };
  const question = state.questions[state.at], { kind, option, text } = state.answers[state.at] || {};
  const note = error || (tooLong(state) ? t("thread.office.question_limit", { limit: CHANGE_LIMIT }) : "");
  return html`<section class="panel question-cards" aria-label=${t("question_cards.label")} aria-busy=${locked ? "true" : null} aria-live="off">
    <p class="muted small">${t("thread.office.questions_quota")}</p>
    ${!single && html`<p class="question-cards-step" aria-live="polite" aria-atomic="true">${stepText(state)}</p>`}
    <form onSubmit=${forward}>
      ${review ? html`<p ref=${title} class="question-cards-title" tabindex="-1">${t("question_cards.review_title")}</p>
        <ul class="question-cards-rows">${reviewRows(state).map((row, index) => { const action = row.skipped ? t("question_cards.answer") : t("question_cards.change");
          return html`<li key=${index} class="question-cards-row"><span class=${row.skipped ? "muted" : ""}><small>${row.question}</small>${row.text}</span>
            <button type="button" class="btn secondary" disabled=${locked} aria-label=${t("question_cards.row_action", { action, question: row.question })}
              ...${helpFor("thread.office_questions")} onClick=${() => go(change(state, index))}>${action}</button></li>`; })}</ul>`
      : html`<fieldset key=${state.at} class="question-cards-options" disabled=${locked}>
          <legend ref=${title} tabindex="-1">${question.question}</legend>
          ${question.options.map((item, index) => html`<label key=${index} class="check-inline question-cards-option">
            <input type="radio" name="office-question" value=${index} checked=${kind === "option" && option === index}
              ...${helpFor("thread.office_questions", { also: "office-question-note" })} onChange=${() => go(choose(state, index))} />
            <span>${item.label}${index === question.recommended && html` <span class="badge question-cards-recommended">${t("question_cards.recommended")}</span>`}
              ${item.description && html`<small>${item.description}</small>`}
              ${index === question.recommended && question.why && html`<small>${t("question_cards.why", { why: question.why })}</small>`}</span></label>`)}
          <div class="question-cards-option">
            <label class="check-inline"><input type="radio" name="office-question" value="other" checked=${kind === "other"}
              ...${helpFor("thread.office_questions", { also: "office-question-note" })} onChange=${() => go(chooseOther(state))} />
              <span>${t("question_cards.other")}</span></label>
            <input type="text" value=${text} autocomplete="off" aria-label=${t("question_cards.other")} placeholder=${t("question_cards.other_placeholder")}
              ...${helpFor("thread.office_questions", { also: "office-question-note" })} onInput=${(event) => go(write(state, event.target.value))} /></div>
        </fieldset>`}
      <p id="office-question-note" class="field-error question-cards-note" role="status">${note}</p>
      ${!review && skipNote(state) && html`<p class="question-cards-hint muted small">${skipNote(state)}</p>`}
      <div class="actions question-cards-actions">
        ${(review || (state.at > 0 && !state.changing)) && html`<button type="button" class="btn secondary" disabled=${locked} ...${helpFor("thread.office_questions")}
          onClick=${() => go(back(state))}>${t("question_cards.back")}</button>`}
        <span class="question-cards-forward">
          ${!review && html`<button type="button" class="btn secondary" disabled=${locked} ...${helpFor("thread.office_questions")}
            onClick=${pass}>${t("question_cards.skip")}</button>`}
          <button type="submit" class="btn" disabled=${locked} ...${helpFor("thread.office_questions", { also: "office-question-note" })}>${sending ? t("question_cards.sending")
            : sends ? t("question_cards.send") : state.changing ? t("question_cards.done")
            : state.at === state.questions.length - 1 ? t("question_cards.to_review") : t("question_cards.next")}</button>
        </span>
        <${Help} topic="thread.office_questions" compact=${true} />
      </div>
    </form>
  </section>`;
}

function ChatItem({ item, office }) {
  if (item.type === "handover") return html`<li class="thread-card thread-msg thread-msg-agent">
    <div class="thread-card-head"><strong>${t("thread.office.coordinator")}</strong></div>
    <p>${t("thread.office.handover", { area: item.area })}</p></li>`;
  if (["change", "added"].includes(item.type)) return html`<li class="thread-card thread-msg thread-msg-user">
    <div class="thread-card-head"><strong>${t("thread.speaker.you")}</strong></div>
    <p>${item.type === "added" ? t("thread.office.texts_sent", { names: item.names }) : item.text}</p></li>`;
  const waits = office.phase.name === "review" && office.text?.key === item.key;     // this text, and not one of before
  const cards = waits && office.server?.questions?.length > 0;
  return html`<li class="thread-card thread-msg thread-msg-agent office-step-text">
    <div class="thread-card-head"><strong>${speakerName(item.entry, t("thread.office.coordinator"))}</strong>
      ${isExample(item.entry.executor) && html`<span class="badge mock office-step-example">${t("thread.office.example")}</span>`}
      ${item.version > 0 && html`<span class="muted small">${t("thread.office.version", { count: item.version })}</span>`}</div>
    ${item.title && html`<p class="office-step-title">${item.title}</p>`}
    ${(!cards || !item.questionsOnly) && html`<p class="office-step-content">${item.shown}</p>`}
    ${cards ? html`<${OfficeQuestions} key=${item.key} id=${office.runId + "|" + item.key} questions=${office.server.questions} busy=${office.busy} onSend=${office.change} />`
      : item.appQuestions.length > 0 && (waits || !item.questionsOnly) && html`<section aria-label=${t("thread.office.questions")}>
          ${!item.questionsOnly && html`<strong>${t("thread.office.questions")}</strong>
            ${item.appQuestions.map((question, index) => html`<p key=${index} class="office-step-content">${question}</p>`)}`}
          ${waits && html`<p class="muted small">${t("thread.office.questions_box")}</p>`}</section>`}
    <${AppNotes} item=${item} /></li>`;
}

// What only a screen reader hears: that the app works and that it finished. The clock and the buttons stay out of it.
function statusLine({ phase, app, byApp, needsInfo, text, view }) {
  if (phase.name === "working") return t(phase.preparing ? "thread.office.preparing" : "thread.office.working", { app });
  if (phase.name === "review") return needsInfo ? t("thread.office.needs", { app }) : byApp ? t("thread.office.said_ready", { app }) : t("thread.office.said_ready_hand");
  return phase.name === "ended" && text && view?.status === "completed" ? t(needsInfo ? "thread.office.needs" : "thread.office.done", { app }) : "";
}

// Everything between the request and the box. `drawEntry` draws what is not of this chat (another kind of stop, a closing) as usual.
export function OfficeChat({ office, drawEntry }) {
  return html`<ol class="thread-list" role="log" aria-label=${t("thread.messages.aria")}>
      ${office.items.map((item) => item.type === "entry" ? drawEntry(item.entry) : html`<${ChatItem} key=${item.key} item=${item} office=${office} />`)}
    </ol>
    <${OfficeNow} office=${office} />
    <p class="sr-only office-step-status" role="status">${statusLine(office)}</p>`;
}

// A button that is disabled while its request goes loses the focus: then nobody has it.
const focusLost = () => { const at = document.activeElement; return !at || at === document.body || at.disabled; };

// UX-T33: what a row of the question «who does it?» sends: its first model, with the level the person chose for everything.
// USO-T20: or the model that the button of the row names (`pick`).
const picked = (row) => row.pick ?? whoOf(row).model;
const pickOf = (row) => { const { model, effort } = appChoice(row, picked(row), readEffort()); return { model, effort }; };

// Why the model of a row cannot do the work now, or "": it has no quota, or so little that the server does not start it.
function shortText(row) {
  const { model, spent } = appChoice(row, picked(row), readEffort());
  const low = lowQuota(row, model);
  return spent || (low?.least ? lowQuotaText(low, row.id) : "");
}
// The buttons of an app: one with its first model. When that one has no quota, one for each model that does, with its name: the person
// is the one who changes it.
function offers(row) {
  if (!shortText(row)) return [row];
  return appChoice(row).panel.models.map((item) => ({ ...row, pick: item.value })).filter((item) => !shortText(item));
}

// Who can do this step, with the rules of the menu of the office: an app that is ready, with quota, in an area that lets the request out, and
// that the server says can work in this folder. { rows } to choose from, or { text, link } when no app can.
async function readWho({ token, view, officeId, areaId, area }) {
  const [options, privacy] = await Promise.all([apiGet("/gui/api/composer/options", token), apiGet("/gui/api/offices/" + encodeURIComponent(officeId) + "/privacy", token)]);
  const apps = whoRows({ options, privacy, areaId, areaName: area }).filter((row) => isApp(row.id));
  const free = apps.filter((row) => row.usable && offers(row).length);
  const answers = await Promise.all(free.map((row) => apiGet("/gui/api/app-step/support?"
    + new URLSearchParams({ bundle: view.bundle, workflow_id: view.workflow_id, executor_id: row.id }), token)));
  const rows = free.filter((_, index) => answers[index].supported);
  if (rows.length) return { rows: rows.flatMap(offers).map((row) => ({ ...row, label: appName(row.id) })) };
  if (free.length) return reasonView(answers[0].reason, { app: appName(free[0].id), area, officeId });
  const spent = apps.find((row) => row.usable);
  if (spent) return { text: shortText(spent), link: { href: routeHref("apps"), label: t("thread.office.link.apps") } };
  const kept = apps.find((row) => row.ready);   // a ready app that the level of the area keeps out: that is the reason
  return kept ? { text: kept.why, link: { href: routeHref("offices", officeId), label: t("thread.office.link.privacy") } }
    : { text: t("new_session.office_who_none"), link: { href: routeHref("apps"), label: t("thread.office.link.apps") } };
}

// Nobody is known for this step: the person says who does it. Touching an app is the click that sends it.
function ChooseWho({ office, press, onAgain, children }) {
  const [held, setHeld] = useState(null);
  const [again, setAgain] = useState(0);
  useEffect(() => {
    let active = true;
    setHeld(null);
    readWho(office).then((value) => { if (active) setHeld(value); }, () => { if (active) setHeld({ failed: true }); });
    return () => { active = false; };
  }, [again, office.runId, office.token]);
  const { rows = [], text = "", link = null, failed = false } = held || {};
  return html`<p><strong>${t("new_session.office_who_choose")}</strong></p>
    ${!held && html`<p class="muted" role="status">${t("new_session.office_who_reading")}</p>`}
    ${rows.length > 0 && html`<p>${t("thread.office.choose_app")}</p>`}
    ${(failed || text) && html`<p class="office-step-reason" role="alert">${failed ? t("new_session.office_who_failed") : text}</p>`}
    ${link && html`<p class="office-step-way"><a class="office-step-link" href=${link.href} ...${helpFor("thread.office_link")}>${link.label}</a>
      <${Help} topic="thread.office_link" compact=${true} /></p>`}
    <div class="office-step-actions">
      ${rows.map((row) => html`<button key=${row.id + "|" + picked(row)} type="button" class="btn secondary" ...${helpFor("thread.office_choose")}
        onClick=${() => press(() => office.choose(row))}>${whoLabel([row], { id: row.id, model: picked(row) }, readEffort())}</button>`)}
      ${failed && html`<button type="button" class="btn secondary" ...${helpFor("thread.office_choose")}
        onClick=${() => { setAgain((n) => n + 1); onAgain(); }}>${t("new_session.office_who_retry")}</button>`}
      ${(rows.length > 0 || failed) && html`<${Help} topic="thread.office_choose" compact=${true} />`}
      ${children}</div>`;
}

function OfficeNow({ office }) {
  const { phase, app, area } = office;
  const panel = useRef(null), main = useRef(null), quiet = useRef(null);
  const moveFocus = useRef("");   // where the person pressed a button that goes away: the focus goes to what takes its place
  const completed = office.view?.status === "completed";
  const key = [office.runId, phase.name, phase.stepId, phase.attempt, completed].join("|");
  const [open, setOpen] = useState(null);   // { key, asked, copied }: a question or a notice belongs to the moment it was opened in
  const asked = open?.key === key ? open.asked : "";   // the confirmation that is open: "cancel" or "discard"
  const copied = open?.key === key ? open.copied : "";
  const ask = (name) => setOpen({ key, asked: name });
  const held = useRef(false);
  held.current = Boolean(panel.current?.contains(document.activeElement));   // the focus is in the card that this drawing may take away
  useEffect(() => {
    if (moveFocus.current ? moveFocus.current === key : !(held.current && focusLost())) return;
    moveFocus.current = "";
    (main.current || panel.current || document.getElementById("thread-inbox-text"))?.focus();
  }, [key]);
  const press = async (action) => {
    const from = document.activeElement;
    moveFocus.current = key;
    if (await action() !== false) return;
    moveFocus.current = "";   // it was not done: the person stays on the button, which is enabled again after this drawing
    setTimeout(() => { if (focusLost()) (panel.current?.contains(from) ? from : panel.current)?.focus(); }, 0);
  };
  const keepIt = () => { setOpen(null); setTimeout(() => quiet.current?.focus(), 0); };
  const copy = async () => {
    try { await navigator.clipboard.writeText(copyOf(office.text)); setOpen({ key, copied: "done" }); }
    catch (_) { setOpen({ key, copied: "failed" }); }
  };
  const who = signature(area, office.appId);
  const problem = office.message && html`<p class="message error" role="alert">${office.message}</p>`;
  const cancelBox = asked === "cancel" && html`<${Confirm} title=${t("thread.office.cancel_title")} confirmLabel=${t("thread.office.cancel_yes")}
    keepLabel=${t(phase.name === "working" ? "thread.office.keep_waiting" : "thread.office.keep")} danger=${true} busy=${office.busy}
    onConfirm=${() => press(office.cancel)} onKeep=${keepIt}><p>${t("thread.office." + (office.text ? "cancel_text_versions" : app ? "cancel_text" : "cancel_text_nobody"), { app })}</p><//>`;
  const cancelButton = html`<button type="button" ref=${quiet} class=${"btn " + (phase.name === "working" ? "secondary" : "text")} disabled=${office.busy}
      ...${helpFor("thread.office_cancel")} onClick=${() => ask("cancel")}>${t("thread.office.cancel")}</button>
    <${Help} topic="thread.office_cancel" compact=${true} />`;
  const manualButton = html`<button type="button" class="btn secondary" ...${helpFor("thread.office_manual")}
      onClick=${() => press(office.byHand)}>${t("thread.office.manual")}</button>
    <${Help} topic="thread.office_manual" compact=${true} />`;
  // Asking for a change did not take the text of before away: it can still be used or copied.
  const earlierButtons = office.earlier && html`<button type="button" class="btn secondary" disabled=${office.busy} ...${helpFor("thread.office_earlier")}
      onClick=${() => press(office.useEarlier)}>${t("thread.office.earlier")}</button>
    <${Help} topic="thread.office_earlier" compact=${true} />
    <button type="button" class="btn secondary" ...${helpFor("thread.office_copy")} onClick=${copy}>${t("thread.office.copy")}</button>
    <${Help} topic="thread.office_copy" compact=${true} />
    <span role="status">${copied && t("thread.office.copy_" + copied)}</span>`;

  if (phase.name === "working") return html`<div class="thread-list office-step-now" ref=${panel} tabindex="-1">
    <${Said} who=${who}>
      <p><span class="office-step-busy" aria-hidden="true"></span>${phase.preparing ? t("thread.office.preparing", { app })
        : html`${t("thread.office.working", { app })} <${Elapsed} since=${office.since} />`}</p>
      ${!phase.preparing && html`<p class="muted small">${t("thread.office.leave")}</p>`}
      ${problem}
      ${cancelBox || html`<div class="office-step-actions">${cancelButton}</div>`}
    <//></div>`;
  if (phase.name === "queued" || phase.name === "checking") return html`<div class="thread-list office-step-now" ref=${panel} tabindex="-1">
    <p class="muted" aria-busy="true">${t("thread.office." + phase.name)}</p></div>`;
  if (phase.name === "choose") return html`<div class="thread-list office-step-now" ref=${panel} tabindex="-1">
    <${Said} who=${t("thread.office.coordinator")}>
      ${problem}
      ${cancelBox || html`<${ChooseWho} office=${office} press=${press} onAgain=${() => panel.current?.focus()}>${manualButton}${cancelButton}<//>`}
    <//></div>`;
  if (phase.name === "failed") {
    const { reason, limit, cause } = phase.failure;
    const { text, link } = reasonView(reason, { app, area, officeId: office.officeId, limit, cause, texts: Boolean(office.view?.office_texts?.length) });
    const anyway = reason === "low_quota" && limit?.reason === "quota_below_launch_floor";   // with less than that, it asks for another app
    const again = link && office.officeId && link.href === officeHref(office.officeId);
    return html`<div class="thread-list office-step-now" ref=${panel} tabindex="-1">
      <${Said} who=${who} className="thread-failure">
        <p class="office-step-reason" role="alert">${text}</p>
        ${link && html`<p class="office-step-way"><a class="office-step-link" href=${link.href} ...${helpFor("thread.office_link")}
            onClick=${(event) => { if (again && !(event.ctrlKey || event.metaKey || event.shiftKey || event.button)) office.askAgain(); }}>${link.label}</a>
          <${Help} topic="thread.office_link" compact=${true} /></p>`}
        ${problem}
        ${cancelBox || html`<div class="office-step-actions">
          ${anyway ? html`<button type="button" class="btn" ...${helpFor("thread.office_anyway")} onClick=${() => press(office.startAnyway)}>${t("thread.office.anyway")}</button>
            <${Help} topic="thread.office_anyway" compact=${true} />`
            : html`<button type="button" class="btn" ...${helpFor("thread.office_retry")} onClick=${() => press(office.start)}>${t("thread.office.retry")}</button>
            <${Help} topic="thread.office_retry" compact=${true} />`}
          ${manualButton}${earlierButtons}${cancelButton}</div>`}
      <//></div>`;
  }
  if (phase.name === "ready") return html`<div class="thread-list office-step-now" ref=${panel} tabindex="-1">
    <${Said} who=${who}>
      <p>${t("thread.office.ready", { app })}</p>
      ${problem}
      ${cancelBox || html`<div class="office-step-actions">
        <button type="button" class="btn" ...${helpFor("thread.office_start")} onClick=${() => press(office.start)}>${t("thread.office.start")}</button>
        <${Help} topic="thread.office_start" compact=${true} />
        ${manualButton}${earlierButtons}${cancelButton}</div>`}
    <//></div>`;
  if (phase.name === "manual") return html`<div class="office-step-now office-step-form" ref=${panel} tabindex="-1">
    <div class="office-step-actions">${app ? html`<button type="button" class="btn secondary" ...${helpFor("thread.office_app")}
        onClick=${() => press(office.backToApp)}>${t("thread.office.back_to_app", { app })}</button>
      <${Help} topic="thread.office_app" compact=${true} />`
      : html`<button type="button" class="btn secondary" ...${helpFor("thread.office_choose")}
        onClick=${() => press(office.backToApp)}>${t("new_session.office_who_change")}</button>
      <${Help} topic="thread.office_choose" compact=${true} />`}</div>
    <${HumanActions} token=${office.token} view=${office.view} onUpdate=${(updated) => { office.apply(updated); office.reload(); }} onStale=${() => office.reload()} /></div>`;
  if (phase.name === "review") {
    const use = html`<button type="button" class=${"btn" + (office.needsInfo ? " secondary" : "")} disabled=${office.busy} ...${helpFor("thread.office_use")}
        onClick=${() => press(office.use)}>${t("thread.office.use")}</button>
      <${Help} topic="thread.office_use" compact=${true} />`;
    const cards = office.server?.questions?.length > 0;      // then the main button is the one of the cards
    const change = html`<button type="button" class=${"btn" + (office.needsInfo && !cards ? "" : " secondary")} disabled=${office.busy} ...${helpFor("thread.office_change")}
        onClick=${() => document.getElementById("thread-inbox-text")?.focus()}>${t("thread.office.change")}</button>
      <${Help} topic="thread.office_change" compact=${true} />`;
    return html`<div class="office-step-now" ref=${panel} tabindex="-1">
      ${office.needsInfo && html`<p class="office-step-needs"><strong>${t("thread.office.needs", { app })}</strong>${
        " " + t(cards ? "thread.office.needs_cards" : "thread.office.needs_how")}</p>`}
      ${problem}
      ${asked === "discard" ? html`<${Confirm} title=${t("thread.office.discard_title")} confirmLabel=${t("thread.office.discard_yes")} keepLabel=${t("thread.office.keep")}
          danger=${true} busy=${office.busy} onConfirm=${() => press(office.discard)} onKeep=${keepIt}><p>${t("thread.office.discard_text")}</p><//>`
        : html`<div class="office-step-actions">${office.needsInfo ? [change, use] : [use, change]}
          <button type="button" ref=${quiet} class="btn text" disabled=${office.busy} ...${helpFor("thread.office_discard")}
            onClick=${() => ask("discard")}>${t("thread.office.discard")}</button>
          <${Help} topic="thread.office_discard" compact=${true} /></div>`}
    </div>`;
  }
  if (phase.name === "ended" && completed && office.text) return html`<div class="office-step-now" ref=${panel} tabindex="-1">
    <p>${t(office.needsInfo ? "thread.office.needs" : "thread.office.done", { app })}${office.needsInfo && " " + t("thread.office.needs_again")}</p>
    <div class="office-step-actions"><button type="button" ref=${main} class="btn" ...${helpFor("thread.office_copy")} onClick=${copy}>${t("thread.office.copy")}</button>
      <${Help} topic="thread.office_copy" compact=${true} />
      <span role="status">${copied && t("thread.office.copy_" + copied)}</span></div>
    <${DocumentCard} token=${office.token} runId=${office.runId} /></div>`;
  return problem ? html`<div class="office-step-now" ref=${panel} tabindex="-1">${problem}</div>` : null;
}

const boxDrafts = new Map();   // what is written in the box of each run and was not sent, in the memory of this page only

// The box is always at the bottom. With a text in review it asks for a change; when the run ended it asks the same office for
// something else; in between the person can write, and it says why it cannot be sent yet.
export function OfficeBox({ office, projectName }) {
  const [, redraw] = useState(0);
  const { phase, app } = office;
  const body = boxDrafts.get(office.runId) || "";
  const setBody = (value) => { if (value) boxDrafts.set(office.runId, value); else boxDrafts.delete(office.runId); redraw((n) => n + 1); };
  const text = body.trim();
  const mode = phase.name === "review" ? "change" : phase.name === "ended" ? "ask" : "hold";
  const long = mode === "change" && text.length > CHANGE_LIMIT;
  const note = long ? t("thread.office.box.too_long", { limit: CHANGE_LIMIT })
    : mode === "change" ? t(office.byApp ? "thread.office.box.change" : "thread.office.box.change_hand", { app })
    : phase.name === "checking" ? ""
    : mode === "ask" ? t(office.officeId ? "thread.office.box.ask" : "thread.office.box.ask_any")
      + (office.officeId && office.view?.office_texts?.length ? " " + t("thread.office.texts_again") : "")   // OFA-T26
    : t(["working", "queued"].includes(phase.name) ? "thread.office.box." + phase.name : "thread.office.box.stopped", { app });
  const held = mode === "hold" || !text || long || office.busy;
  const send = async () => {
    if (held) return;
    if (mode === "change") {
      const done = await office.change(text);
      if (done && boxDrafts.get(office.runId) === body) setBody("");   // what was written meanwhile was not sent: it stays
      if (focusLost()) document.getElementById("thread-inbox-text")?.focus();
      return;
    }
    if (!saveFollowUpDraft({ fromRunId: office.runId, projectName, followUpText: text, officeId: office.officeId, officeArea: office.areaId })) return;
    setBody("");
    if (office.officeId) location.hash = officeHref(office.officeId); else navigate("new");
  };
  return html`<div class="thread-composer">
    <section class="thread-inbox ns-composer office-step-box" aria-label=${t("thread.office.box.label")}>
      <label class="sr-only" for="thread-inbox-text">${t("thread.office.box.label")}</label>
      <textarea id="thread-inbox-text" rows="2" value=${body} placeholder=${t("thread.office.box.placeholder")}
        ...${helpFor("thread.office_box", { also: "office-step-box-note" })} onInput=${(event) => setBody(event.target.value)}
        onKeyDown=${(event) => {
          if (event.key !== "Enter" || event.shiftKey || event.isComposing) return;
          event.preventDefault();
          if (!event.repeat) send();
        }}></textarea>
      <${Help} topic="thread.office_box" compact=${true} />
      <div class="ns-box-controls thread-composer-row">
        <p id="office-step-box-note" class="muted small">${note}</p>
        <${ComposerSendButton} disabled=${held} label=${t(mode === "change" ? "thread.office.box.send_change" : mode === "ask" ? "thread.office.box.send_ask" : "thread.office.box.send")}
          topic="thread.office_send" onClick=${send} />
        <${Help} topic="thread.office_send" compact=${true} />
      </div>
    </section>
  </div>`;
}
