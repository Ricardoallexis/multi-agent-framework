// Copyright 2026 contributors
// SPDX-License-Identifier: Apache-2.0
// OFA-T19A: a job of an office that an app writes, on its own screen. startAppStep() sends the work with the person's click and
// keeps the request in this module, so it goes on when the page changes; the rest draws the chat of that run in simple mode.
import { html, useState, useEffect, useRef } from "../vendor/htm-preact-standalone.module.js";
import { ApiError, apiGet, apiPost, runPath } from "./api.js";
import { loadToken } from "./auth.js";
import { ComposerSendButton } from "./composer-send.js";
import { DocumentCard } from "./document-card.js";
import { Help, helpFor } from "./help.js";
import { Confirm, HumanActions } from "./human-actions.js";
import { launchWithClick } from "./launch-click.js";
import { CHANGE_LIMIT, OFFICE_IDLE_MS, OFFICE_POLL_MS, appIdOf, awaitsNews, chatItems, elapsedText, endsUntold, isAt, isExample, knownApp, lastExecutor,
  momentOf, officeOf, phaseOf, reasonView, signature } from "./office-step-model.js";
import { appName } from "./app-names.js";
import { navigate, officeHref } from "./route.js";
import { approveWithClick } from "./run-click.js";
import { errorText } from "./text.js";
import { speakerName } from "./thread-cards.js";
import { isTerminal, saveFollowUpDraft } from "./thread-model.js";
import { t } from "./i18n.js";

// --- The store -----------------------------------------------------------------------------------------------------------
// One record per run: which app, and how its last request went. It also stays in this tab's storage (never the texts), because
// the server forgets what it refused before starting, and everything when it restarts.
const STORAGE_KEY = "multiagent.gui.office_step";
const KEPT = 20;
const TURN_WAIT_MS = 60000;   // a new run needs a moment until it reaches the step; so does one that got a change
const TURN_POLL_MS = 500;
const calls = new Map();
const listeners = new Set();
let records = null;

function readRecords() {
  if (records) return records;
  records = new Map();
  try {
    for (const [runId, record] of JSON.parse(sessionStorage.getItem(STORAGE_KEY)) || []) {
      if (typeof runId === "string" && typeof record?.executorId === "string") records.set(runId, record);
    }
  } catch (_) { /* nothing kept, or storage blocked */ }
  return records;
}

function keep(runId, record) {
  const all = readRecords();
  all.delete(runId);
  all.set(runId, record);
  while (all.size > KEPT) all.delete(all.keys().next().value);
  try { sessionStorage.setItem(STORAGE_KEY, JSON.stringify([...all])); } catch (_) { /* storage blocked: this page still knows */ }
  for (const listener of [...listeners]) listener(runId);
}

export const appStepRecord = (runId) => readRecords().get(runId) || null;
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
      if (failure.status) throw failure;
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
// while one is open gets that one. `minAttempt`: after a change was asked for, the attempt that change opens.
export function startAppStep({ runId, executorId, model = null, token = loadToken(), minAttempt = 1 }) {
  if (calls.has(runId)) return calls.get(runId);
  const started = { executorId, model: model || null, phase: "sending", attempt: null, minAttempt, at: Date.now() };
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
        const answer = await launchWithClick(runPath(runId, "app-step"), token, { executor_id: executorId, model: started.model }, post);
        end = { reason: answer.reason || "", needsInfo: Boolean(answer.needs_info), ...(answer.limit ? { limit: answer.limit } : {}) };
      }
    } catch (error) { end = failureOf(error); }
    calls.delete(runId);
    if (leaving) return { reason: end.reason, needsInfo: false };
    // Cut after the click was spent: only the server knows how it goes, so it stays "asked".
    const asked = end.reason === "connection_lost" && appStepRecord(runId)?.phase === "asked" ? appStepRecord(runId) : null;
    keep(runId, asked || { ...started, ...end, ...at, phase: end.reason ? "failed" : "done", at: Date.now() });
    return { reason: end.reason, needsInfo: Boolean(end.needsInfo) };
  };
  const call = Promise.resolve().then(launch);
  calls.set(runId, call);
  keep(runId, started);
  return call;
}

// --- The state of the screen ---------------------------------------------------------------------------------------------
const IDLE = { state: "idle" };
const RETRIES = 3;
const forRun = (held, runId) => held && held.runId === runId ? held : null;

// `on`: this run reads as a chat. Only in simple mode, in an office and with an app; anything else keeps the usual screen, except
// that while `checking` the manual form waits for the first answer about the app, so it does not appear and vanish.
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
  const app = office ? knownApp({ server, record, entries: thread.entries }) : null;
  const on = Boolean(app);
  const phase = phaseOf({ status, waiting, view, server, record, sending, hand: forRun(heldHand, runId) });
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
      let answer = IDLE;
      try { answer = await apiGet(runPath(runId, "app-step"), token); failures = 0; }
      catch (failure) {
        failures += 1;
        if (!failure.status && (worked || failures < RETRIES)) { if (!stopped) timer = setTimeout(read, OFFICE_POLL_MS); return; }
      }
      if (stopped) return;
      // The server only says it while the run waits; this tab remembers which app it was. An app at work makes an older refusal old news.
      const kept = appStepRecord(runId);
      if (answer.executor_id && !appStepInFlight(runId) && (answer.executor_id !== kept?.executorId || (answer.state === "working" && kept.phase === "failed"))) {
        keep(runId, { executorId: answer.executor_id, model: answer.model || null, phase: "known", ...momentOf(answer), at: Date.now() });
      }
      // A refusal from before any step was known belongs to the moment it is read in, not to the next try.
      if (kept?.phase === "failed" && kept.attempt == null && waiting.reason === "execute_step" && !appStepInFlight(runId)) keep(runId, { ...appStepRecord(runId), ...momentOf(waiting) });
      setHeldServer({ key: waitKey, answer });
      const works = answer.state === "working";
      if (worked && !works) reloadRef.current();
      worked = works;
      if (works || appStepInFlight(runId) || awaitsNews(appStepRecord(runId), waiting, answer)) timer = setTimeout(read, OFFICE_POLL_MS);
      else if (waiting.reason === "execute_step" && answer !== IDLE) timer = setTimeout(read, OFFICE_IDLE_MS);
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
      if (active && answer.executor_id) keep(runId, { executorId: answer.executor_id, model: answer.model || null,
        phase: answer.state === "delivered" ? "done" : "known", needsInfo: Boolean(answer.needs_info), ...momentOf(answer), at: Date.now() });
    }, () => {});
    return () => { active = false; };
  }, [over, runId, token]);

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
      reloadRef.current();
      return true;
    } catch (failure) {
      setMessage(errorText(failure));
      if (failure.status === 409 || failure.status === 404) reloadRef.current();
      return false;
    } finally { setBusy(false); }
  }
  const start = (minAttempt) => { setHeldHand(null); startAppStep({ runId, executorId: app.executorId, model: app.model, token, minAttempt }); };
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
  const untold = phase.name === "ended" && status === "completed" && byApp && Boolean(text) && endsUntold({ record, entry: text.entry, entries: thread.entries });
  return {
    on, checking: office && !on && phase.name === "checking", phase: unsure ? { ...phase, name: "checking" } : phase, items, text, view, server, busy, message, byApp, runId, token,
    app: app ? appName(app.executorId) : "", appId: app?.executorId || "", area: launched?.area_title || "", ...place,
    since: Date.parse(server?.started_at),
    needsInfo: untold || (phase.name === "review" && byApp && Boolean(server?.state === "delivered" ? server.needs_info : answered && record.needsInfo)),
    tail: on ? phase.name + "|" + items.length : "",
    refresh: () => setAgain((n) => n + 1), reload: () => reloadRef.current(),
    start: () => { start(phase.attempt || 1); return true; },
    byHand: () => setHeldHand({ runId, ...momentOf(waiting) }), backToApp: () => setHeldHand(null), apply,
    use: () => decide(() => approveWithClick(runPath(runId, "approve"), token, {}), "approve"),
    discard: () => decide(() => apiPost(runPath(runId, "reject"), token, { feedback: "" })),
    cancel: () => decide(() => apiPost(runPath(runId, "cancel"), token, {})),
    // The change goes to the run and, when an app wrote the text, that app gets it with this same click.
    async change(feedback) {
      const done = await decide(() => apiPost(runPath(runId, "changes"), token, { feedback }), "changes");
      if (done && byApp) start(phase.attempt + 1);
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

function ChatItem({ item }) {
  if (item.type === "handover") return html`<li class="thread-card thread-msg thread-msg-agent">
    <div class="thread-card-head"><strong>${t("thread.office.coordinator")}</strong></div>
    <p>${t("thread.office.handover", { area: item.area })}</p></li>`;
  if (item.type === "change") return html`<li class="thread-card thread-msg thread-msg-user">
    <div class="thread-card-head"><strong>${t("thread.speaker.you")}</strong></div><p>${item.text}</p></li>`;
  return html`<li class="thread-card thread-msg thread-msg-agent office-step-text">
    <div class="thread-card-head"><strong>${speakerName(item.entry, t("thread.office.coordinator"))}</strong>
      ${isExample(item.entry.executor) && html`<span class="badge mock office-step-example">${t("thread.office.example")}</span>`}
      ${item.version > 0 && html`<span class="muted small">${t("thread.office.version", { count: item.version })}</span>`}</div>
    <p class="office-step-title">${item.title}</p>
    <p class="office-step-content">${item.content}</p></li>`;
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
      ${office.items.map((item) => item.type === "entry" ? drawEntry(item.entry) : html`<${ChatItem} key=${item.key} item=${item} />`)}
    </ol>
    <${OfficeNow} office=${office} />
    <p class="sr-only office-step-status" role="status">${statusLine(office)}</p>`;
}

// A button that is disabled while its request goes loses the focus: then nobody has it.
const focusLost = () => { const at = document.activeElement; return !at || at === document.body || at.disabled; };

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
    try { await navigator.clipboard.writeText(office.text.title + "\n\n" + office.text.content); setOpen({ key, copied: "done" }); }
    catch (_) { setOpen({ key, copied: "failed" }); }
  };
  const who = signature(area, office.appId);
  const problem = office.message && html`<p class="message error" role="alert">${office.message}</p>`;
  const cancelBox = asked === "cancel" && html`<${Confirm} title=${t("thread.office.cancel_title")} confirmLabel=${t("thread.office.cancel_yes")}
    keepLabel=${t(phase.name === "working" ? "thread.office.keep_waiting" : "thread.office.keep")} danger=${true} busy=${office.busy}
    onConfirm=${() => press(office.cancel)} onKeep=${keepIt}><p>${t(office.text ? "thread.office.cancel_text_versions" : "thread.office.cancel_text", { app })}</p><//>`;
  const cancelButton = html`<button type="button" ref=${quiet} class=${"btn " + (phase.name === "working" ? "secondary" : "text")} disabled=${office.busy}
      ...${helpFor("thread.office_cancel")} onClick=${() => ask("cancel")}>${t("thread.office.cancel")}</button>
    <${Help} topic="thread.office_cancel" compact=${true} />`;
  const manualButton = html`<button type="button" class="btn secondary" ...${helpFor("thread.office_manual")}
      onClick=${() => press(office.byHand)}>${t("thread.office.manual")}</button>
    <${Help} topic="thread.office_manual" compact=${true} />`;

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
  if (phase.name === "failed") {
    const { text, link } = reasonView(phase.failure.reason, { app, area, officeId: office.officeId, limit: phase.failure.limit, cause: phase.failure.cause });
    return html`<div class="thread-list office-step-now" ref=${panel} tabindex="-1">
      <${Said} who=${who} className="thread-failure">
        <p class="office-step-reason" role="alert">${text}</p>
        ${link && html`<p class="office-step-way"><a class="office-step-link" href=${link.href} ...${helpFor("thread.office_link")}>${link.label}</a>
          <${Help} topic="thread.office_link" compact=${true} /></p>`}
        ${problem}
        ${cancelBox || html`<div class="office-step-actions">
          <button type="button" class="btn" ...${helpFor("thread.office_retry")} onClick=${() => press(office.start)}>${t("thread.office.retry")}</button>
          <${Help} topic="thread.office_retry" compact=${true} />
          ${manualButton}${cancelButton}</div>`}
      <//></div>`;
  }
  if (phase.name === "ready") return html`<div class="thread-list office-step-now" ref=${panel} tabindex="-1">
    <${Said} who=${who}>
      <p>${t("thread.office.ready", { app })}</p>
      ${problem}
      ${cancelBox || html`<div class="office-step-actions">
        <button type="button" class="btn" ...${helpFor("thread.office_start")} onClick=${() => press(office.start)}>${t("thread.office.start")}</button>
        <${Help} topic="thread.office_start" compact=${true} />
        ${manualButton}${cancelButton}</div>`}
    <//></div>`;
  if (phase.name === "manual") return html`<div class="office-step-now office-step-form" ref=${panel} tabindex="-1">
    <div class="office-step-actions"><button type="button" class="btn secondary" ...${helpFor("thread.office_app")}
        onClick=${() => press(office.backToApp)}>${t("thread.office.back_to_app", { app })}</button>
      <${Help} topic="thread.office_app" compact=${true} /></div>
    <${HumanActions} token=${office.token} view=${office.view} onUpdate=${(updated) => { office.apply(updated); office.reload(); }} onStale=${() => office.reload()} /></div>`;
  if (phase.name === "review") {
    const use = html`<button type="button" class=${"btn" + (office.needsInfo ? " secondary" : "")} disabled=${office.busy} ...${helpFor("thread.office_use")}
        onClick=${() => press(office.use)}>${t("thread.office.use")}</button>
      <${Help} topic="thread.office_use" compact=${true} />`;
    const change = html`<button type="button" class=${"btn" + (office.needsInfo ? "" : " secondary")} disabled=${office.busy} ...${helpFor("thread.office_change")}
        onClick=${() => document.getElementById("thread-inbox-text")?.focus()}>${t("thread.office.change")}</button>
      <${Help} topic="thread.office_change" compact=${true} />`;
    return html`<div class="office-step-now" ref=${panel} tabindex="-1">
      ${office.needsInfo && html`<p class="office-step-needs"><strong>${t("thread.office.needs", { app })}</strong> ${t("thread.office.needs_how")}</p>`}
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
