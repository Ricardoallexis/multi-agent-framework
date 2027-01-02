// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// The run conversation in Nueva sesión. Reads only while this view is mounted and visible.
import { html, useState, useEffect, useLayoutEffect, useRef } from "../vendor/htm-preact-standalone.module.js";
import { ApiError, apiGet, apiPost, runPath } from "./api.js";
import { HumanActions, LateAnswers } from "./human-actions.js";
import { approveWithClick } from "./run-click.js";
import { Help, helpFor } from "./help.js";
import { keepText, keptText } from "./kept-text.js";   // UX-T34
import { ComposerSendButton } from "./composer-send.js";
import { errorText } from "./text.js";
import { AcpCard, ThreadCard } from "./thread-cards.js";
import { authHeaders } from "./auth.js";
import { parseBlock, startStream } from "./stream.js";
import { SegmentBar } from "./segment-bar.js";   // AVZ-T04
import { acpStartHref, acpThreadHref, navigate, officeHref, routeHref } from "./route.js";
import { currentMode, modeKey } from "./gui-mode.js";   // SIM-T03
import { folderName } from "./context-where.js";   // GUI5-T31b
import { POLL_MS, THREAD_WAKE_MS, threadWakeDelay, composerState, createThread, earlierReviewLabel, entryKey, followUpProjectName, groupThread, isNearEnd, isTerminal, mergeThread, pollAfter, streamAfter,
  nextFollowing, shouldFollow, SMOOTH_MS, tailKey, projectOf, saveFollowUpDraft, shortcutsFor, detailHref, conversationTitle,
  ACP_AGENTS_PATH, ACP_LIST_PATH, ACP_START_PATH, acpBundleOf, acpConsentReadPath, acpDeletePath, acpHistoryWarningKey, acpStartBody, acpStartFailure,
  acpStartedId, acpText, acpWho, acpComposerState, acpNeedsConsentNotice, acpPath, acpStreamPath, applyAcpStreamBlock, createAcpThread, groupAcpEvents,
  isAcpLost, mergeAcpPage, stepBar, waitSeqOf, acpApprovalOf, acpDecidedSecret, acpHeldSecret, acpHeldView } from "./thread-model.js";
import { MESSAGE_KINDS, NEEDS_CONFIRMATION, messageError, messageId, messagePath } from "./inbox-model.js";
import { OfficeBox, OfficeChat, useOfficeStep } from "./office-step.js";   // OFA-T19A
import { isExample, lastExecutor, officeOf } from "./office-step-model.js";
import { t } from "./i18n.js";

// EJC-T01: the nearest ancestor that scrolls (the page itself when none does).
function scrollerOf(node) {
  for (let parent = node && node.parentElement; parent; parent = parent.parentElement) {
    const overflow = getComputedStyle(parent).overflowY;
    if ((overflow === "auto" || overflow === "scroll") && parent.scrollHeight > parent.clientHeight) return parent;
  }
  return document.scrollingElement || document.documentElement;
}
const readPosition = (scroller) => ({ top: scroller.scrollTop, height: scroller.clientHeight, total: scroller.scrollHeight });

// GUI4-T14: the session, run and ACP headers share one keyboard-accessible actions menu.
export function Shortcuts({ mode, sessionId, workers = null, project = null, scope = "main", onRefresh = null, busy = false, runId = "" }) {
  const [open, setOpen] = useState(false);
  const toggle = useRef(null);
  const menu = useRef(null);
  const listId = "shortcuts-list-" + scope;   // two headers mounted together must not repeat the id
  const found = shortcutsFor({ mode, sessionId, workers, project });
  const link = (id) => found.find((item) => item.id === id);
  const label = (item) => t(item.label, item.data);
  const [tree, projectLink, usage, map] = ["tree", "project", "usage", "map"].map(link);
  const close = () => setOpen(false);
  useEffect(() => {
    if (!open) return;
    const outside = (event) => {
      if (!toggle.current?.contains(event.target) && !menu.current?.contains(event.target)) close();
    };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [open]);
  const onKeyDown = (event) => {
    if (event.key === "Escape" && open) { close(); toggle.current?.focus(); event.preventDefault(); }
    if (open && ["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) {
      const items = [...(menu.current?.querySelectorAll('[role="menuitem"]:not(:disabled)') || [])];
      if (!items.length) return;
      const current = items.indexOf(document.activeElement);
      const next = event.key === "Home" ? 0 : event.key === "End" ? items.length - 1
        : event.key === "ArrowDown" ? (current + 1) % items.length : (current - 1 + items.length) % items.length;
      items[next].focus(); event.preventDefault();
    }
  };
  // Tabbing out of the open menu closes it, since Escape is only heard inside the nav.
  const onFocusOut = (event) => {
    if (open && event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) close();
  };
  return html`<nav class="shortcuts" aria-label=${t("thread.shortcuts.aria")} onKeyDown=${onKeyDown} onFocusOut=${onFocusOut}>
    <div class="shortcuts-toggle">
      <button ref=${toggle} type="button" class="btn secondary small shortcuts-menu-button" aria-haspopup="menu"
        aria-label=${t("thread.shortcuts.more")} aria-expanded=${open ? "true" : "false"}
        aria-controls=${listId} ...${helpFor("session.shortcuts_more")} onClick=${() => setOpen(!open)}>⋯</button>
      <${Help} topic="session.shortcuts_more" compact=${true} />
    </div>
    <div ref=${menu} id=${listId} role="menu" class=${"shortcuts-list" + (open ? " open" : "")}>
      ${onRefresh && html`<button type="button" role="menuitem" class="btn secondary small" disabled=${busy}
        ...${helpFor("thread.refresh")} onClick=${() => { close(); toggle.current?.focus(); onRefresh(); }}>${t(modeKey("thread.refresh"))}</button>
        <${Help} topic="thread.refresh" compact=${true} />`}
      ${tree && html`<a role="menuitem" class="btn secondary small" href=${tree.href} onClick=${close} ...${helpFor("agent_tree.open")}>${label(tree)}</a>
        <${Help} topic="agent_tree.open" compact=${true} />`}
      ${projectLink && html`<a role="menuitem" class="btn secondary small" href=${projectLink.href} onClick=${close} ...${helpFor("session.shortcut_project")}>${label(projectLink)}</a>
        <${Help} topic="session.shortcut_project" compact=${true} />`}
      ${usage && html`<a role="menuitem" class="btn secondary small" href=${usage.href} onClick=${close} ...${helpFor("session.shortcut_usage")}>${label(usage)}</a>
        <${Help} topic="session.shortcut_usage" compact=${true} />`}
      ${map && html`<a role="menuitem" class="btn secondary small" href=${map.href} onClick=${close} ...${helpFor("session.shortcut_map")}>${label(map)}</a>
        <${Help} topic="session.shortcut_map" compact=${true} />`}
      ${runId && mode !== "simple" && html`<a role="menuitem" class="btn secondary small" href=${detailHref(runId)} onClick=${close}
        ...${helpFor("thread.detail")}>${t("thread.detail")}</a><${Help} topic="thread.detail" compact=${true} />`}
    </div>
  </nav>`;
}

// UX-T41: simple mode never shows the server's words, and promises another try only while the page keeps asking.
const simpleReadError = (error, status) => t(error.status === 404 ? "thread.refresh.error_gone"
  : isTerminal(status) ? "thread.refresh.error_partial" : "thread.refresh.error_simple");

export function RunThread({ token, runId }) {
  const [thread, setThread] = useState(createThread);
  const endRef = useRef(null);
  const following = useRef(true);   // the person is at the end (or has not scrolled yet)
  const lastTail = useRef("");
  const guardUntil = useRef(0);   // programmatic smooth scroll in progress until this time
  const settle = useRef(null);
  const [error, setError] = useState(null);
  const [reviewView, setReviewView] = useState(null);
  const [runLimit, setRunLimit] = useState(null);
  const [decisions, setDecisions] = useState({});   // AVZ-T04: what this person decided in this thread, by step id
  const [runSteps, setRunSteps] = useState(null);   // AVZ-T04: the last list of steps the thread read (the run view, while it waits or fails)
  const [busy, setBusy] = useState(false);
  const current = useRef(createThread());
  const ticket = useRef(0);
  const inFlight = useRef(false);
  const wakeControl = useRef(null);

  async function load(full = false) {
    if (document.hidden) return;
    if (inFlight.current && !full) return;
    inFlight.current = true;
    wakeControl.current?.markRead(Date.now());
    const request = ++ticket.current;
    try {
      const after = full ? 0 : pollAfter(current.current);
      const page = await apiGet("/gui/api/threads/runs/" + encodeURIComponent(runId) + "?after=" + after, token);
      let view = null;
      let reviewFailure = null;
      if (page.status === "waiting_human" || page.status === "failed") {
        try { view = await apiGet(runPath(runId), token); }
        catch (failure) { reviewFailure = failure; }
      }
      if (request !== ticket.current) return;
      current.current = mergeThread(full ? createThread() : current.current, page);
      if (isTerminal(current.current.status)) wakeControl.current?.stop();
      setThread(current.current);
      setReviewView(page.status === "waiting_human" ? view : null);
      setRunLimit(view ? view.limit || null : null);
      if (view && Array.isArray(view.steps)) setRunSteps(view.steps);
      if (Array.isArray(page.steps)) setRunSteps(page.steps);   // AVZ-T05: the page's own list wins; it comes from the same read as the messages
      setError(reviewFailure);
    } catch (failure) {
      if (request === ticket.current) setError(failure);
    } finally {
      if (request === ticket.current) inFlight.current = false;
    }
  }

  useEffect(() => {
    let stopped = false;
    let wakeTimer = null;
    let quietTimer = null;
    let lastReadAt = null;
    let stopStream = () => {};
    let timer = null;
    const stop = () => {
      stopped = true;
      clearTimeout(wakeTimer);
      clearTimeout(quietTimer);
      clearInterval(timer);
      stopStream();
    };
    const wake = () => {
      if (stopped || document.hidden || isTerminal(current.current.status)) return false;
      const delay = threadWakeDelay(lastReadAt, Date.now());
      if (delay || inFlight.current) {
        clearTimeout(wakeTimer);
        wakeTimer = setTimeout(wake, delay || 100);
        return false;
      }
      clearTimeout(wakeTimer);
      wakeTimer = null;
      clearTimeout(quietTimer);
      quietTimer = null;
      load();
      return true;
    };
    wakeControl.current = { markRead: (now) => { lastReadAt = now; }, stop };
    current.current = createThread(); setThread(current.current); setReviewView(null); setRunLimit(null); setRunSteps(null); setDecisions({}); setError(null);
    load(true).then(() => {
      if (stopped || isTerminal(current.current.status)) return;
      // RND-T10: the page's stream_cursor is the store-wide SSE id; the per-run cursor is only a lower bound for an older server.
      stopStream = startStream({
        token, session: "framework:" + runId, after: streamAfter(current.current), onStatus: () => {},
        onEvent: () => {
          if (stopped || document.hidden || isTerminal(current.current.status)) return;
          const readNow = wake();
          clearTimeout(quietTimer);
          if (!readNow) quietTimer = setTimeout(wake, THREAD_WAKE_MS);
        },
      });
    });
    timer = setInterval(() => { if (!isTerminal(current.current.status)) wake(); }, POLL_MS);
    const visible = () => { if (!document.hidden && !isTerminal(current.current.status)) load(); };
    document.addEventListener("visibilitychange", visible);
    return () => { stop(); wakeControl.current = null; ticket.current += 1; inFlight.current = false; clearInterval(timer); document.removeEventListener("visibilitychange", visible); };
  }, [runId, token]);

  // Remember whether the person is reading the end; a scroll anywhere in the page updates it.
  useEffect(() => {
    const onScroll = () => {
      if (endRef.current) following.current = nextFollowing(following.current, guardUntil.current, Date.now(), readPosition(scrollerOf(endRef.current)));
    };
    document.addEventListener("scroll", onScroll, true);
    return () => { document.removeEventListener("scroll", onScroll, true); clearTimeout(settle.current); };
  }, []);
  useEffect(() => { following.current = true; lastTail.current = ""; }, [runId]);
  // OFA-T19A: in simple mode, a run of an office that an app does reads as a chat (office-step.js).
  const simple = currentMode() === "simple";
  const office = useOfficeStep({ token, runId, thread, reviewView, simple, reload: () => load(true),
    onView: (updated) => setReviewView(updated.status === "waiting_human" ? updated : null),
    onDecide: (stepId, choice) => {   // as act() does: the bar of steps needs to know who decided that wait
      const waitSeq = waitSeqOf(thread.entries, stepId);
      if (waitSeq !== null) setDecisions((previous) => ({ ...previous, [stepId]: { wait_seq: waitSeq, choice } }));
    } });
  // A new message brings the end into view only for a person who was already there; a reader above is not moved.
  useEffect(() => {
    const tail = tailKey(thread.entries) + "|" + office.tail;
    const before = lastTail.current;
    lastTail.current = tail;
    if (!before || !shouldFollow(following.current, before, tail) || !endRef.current) return;
    let reduced = false;
    try { reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches; } catch (_) { reduced = false; }
    guardUntil.current = Date.now() + (reduced ? 0 : SMOOTH_MS);
    endRef.current.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "end" });
    clearTimeout(settle.current);   // once it ends, measure again
    settle.current = setTimeout(() => { if (endRef.current) following.current = isNearEnd(readPosition(scrollerOf(endRef.current))); }, SMOOTH_MS + 50);
  }, [thread.entries, office.tail]);

  async function act(action, body, where = null) {
    if (busy) return;
    setBusy(true); setError(null);
    try {
      const stepId = (where && where.stepId) || reviewView?.waiting?.step_id || "";   // the card that decided, or the view of the wait
      const waitSeq = where && Number.isFinite(where.waitSeq) ? where.waitSeq : waitSeqOf(thread.entries, stepId);
      // SEC-T06: approving goes through the person's click when the run asks for it; every other decision as before.
      if (action === "approve") await approveWithClick(runPath(runId, action), token, body);
      else await apiPost(runPath(runId, action), token, body);
      if (stepId && waitSeq !== null && (action === "approve" || action === "changes")) {
        setDecisions((previous) => ({ ...previous, [stepId]: { wait_seq: waitSeq, choice: action } }));   // tied to that wait
      }
      await load(true);
    } catch (failure) {
      setError(failure);
      if (failure.status === 409 || failure.status === 404) await load(true);
    } finally { setBusy(false); }
  }

  // AVZ-T04: the card that decides says which wait it decides (its step and its seq), so the decision is tied to it
  const actFor = (entry) => (action, body) => act(action, body, { stepId: entry.step_id || entry.decision?.step_id || "", waitSeq: Number(entry.seq) });
  const bar = stepBar(runSteps, thread.entries, thread.status, decisions);
  const launched = thread.entries.find((entry) => entry.kind === "launched");
  const currentFinal = thread.status === "completed"
    ? [...thread.entries].reverse().find((entry) => entry.kind === "final") || null
    : null;
  // OFA-T19A: a text of the test mode says so where it is read, in an office and in simple mode.
  const example = simple && Boolean(launched?.office_title) && isExample(lastExecutor(thread.entries));
  const showsText = (entry) => entry.kind === "waiting" ? Boolean(entry.decision) && ["review", "content_review"].includes(entry.reason)
    : entry.kind === "final" && entry.output != null;
  const card = (entry) => html`<${ThreadCard} key=${entryKey(entry)} entry=${entry} status=${thread.status}
    runId=${runId} token=${token} reviewView=${reviewView} busy=${busy} onAction=${actFor(entry)} limit=${runLimit}
    mode=${currentMode()} showDocument=${entry === currentFinal} example=${example && showsText(entry)}
    coordinator=${office.on ? t("thread.office.coordinator") : ""} />`;
  const byHand = !office.on && !office.checking && reviewView?.waiting?.reason === "execute_step";   // the form of the run without an app
  const entries = office.checking ? thread.entries.filter((entry) => !entry.decision) : thread.entries;
  if (simple && !thread.loaded) return html`<section class="ns thread-view" aria-label=${t(modeKey("thread.title"))}>
    ${error ? html`<p class="message error" role="alert">${simpleReadError(error, thread.status)}</p>`
      : html`<p class="muted" aria-busy="true">${t("thread.loading_simple")}</p>`}
  </section>`;
  return html`<section class="ns thread-view" aria-label=${t(modeKey("thread.title"))}>
    <div class="thread-head"><h3>${currentMode() === "simple" ? conversationTitle(launched) : t("thread.title")}</h3>
      ${currentMode() === "advanced" && html`<span class="muted">${runId}</span>`}
      <${Shortcuts} mode=${currentMode()} sessionId=${"framework:" + runId} project=${projectOf(reviewView) || projectOf(launched)}
        scope="run" runId=${runId} onRefresh=${() => { load(true); office.refresh(); }} busy=${busy} /></div>
    <${Help} topic="thread.section" />
    ${bar && !(office.on && bar.segments.length < 2) && html`<div class="thread-progress">
      <${SegmentBar} segments=${bar.segments} summary=${bar.summary} className="thread-segbar" />
      <p class="thread-progress-line muted small">${bar.line}</p></div>`}
    ${error && html`<p class="message error" role="alert">${simple ? simpleReadError(error, thread.status) : t("thread.refresh.error", { message: errorText(error) })}</p>`}
    ${!thread.loaded && !error && html`<p class="muted" aria-busy="true">${t(modeKey("thread.loading"))}</p>`}
    ${office.on ? html`<${OfficeChat} office=${office} drawEntry=${card} />` : html`<ol class="thread-list" role="log" aria-label=${t("thread.messages.aria")}>
      ${groupThread(entries, thread.status).map((item) => item.type === "entry"
        ? card(item.entry)
        : html`<li key=${item.key} class="thread-fold"><details class="thread-earlier-reviews">
          <summary>${earlierReviewLabel(item)}</summary>
          <ol class="thread-list">${item.entries.map((entry) => html`<${ThreadCard} key=${entryKey(entry)} entry=${entry}
            status=${thread.status} runId=${runId} token=${token} reviewView=${null} busy=${busy} onAction=${actFor(entry)}
            mode=${currentMode()} showDocument=${false} />`)}</ol></details></li>`)}
    </ol>`}
    ${simple && byHand && html`
      <${HumanActions} token=${token} view=${reviewView} onUpdate=${(updated) => { setReviewView(updated); load(true); }}
        onStale=${() => load(true)} />`}
    ${simple && !byHand && !(office.on && office.phase.name === "manual") && (thread.status !== "waiting_human" || reviewView) && html`
      <${LateAnswers} runId=${runId} pending=${reviewView?.pending_human} />`}
    <div ref=${endRef} class="thread-end" aria-hidden="true"></div>
    ${office.on ? html`<${OfficeBox} office=${office} projectName=${followUpProjectName(launched)} />`
      : html`<${RunInbox} hidden=${office.checking} runId=${runId} token=${token} status=${thread.status} projectName=${followUpProjectName(launched)} onSent=${() => load(true)}
      mode=${currentMode()} fromOffice=${Boolean(launched?.office_title)} />`}
  </section>`;
}

// AVA-T05: the message box belongs to the run thread and never calls a decision route.
const KIND_LABELS = {
  cancel: "thread.inbox.kind.cancel",
  interrupt: "thread.inbox.kind.interrupt",
  adjust: "thread.inbox.kind.adjust",
  note: "thread.inbox.kind.note",
};

// `hidden`: while the page finds out whether an app does this run it is not drawn, unless the person already has it in view.
// OFA-T19: `fromOffice` says that this run is a job of an office, so what comes next goes back to it.
function RunInbox({ runId, token, status, projectName = "", onSent, mode = "advanced", hidden = false, fromOffice = false }) {
  const [policy, setPolicy] = useState(null);       // EJC-T01: null while it loads; «disabled» and «failed to read» differ
  const [policyError, setPolicyError] = useState(null);
  const [kind, setKind] = useState("note");
  const [body, setBody] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const draftId = useRef(null);
  const shownRun = useRef(runId);
  shownRun.current = runId;
  const boxRun = useRef(runId);                      // the run that what is written in the box belongs to
  useEffect(() => () => { shownRun.current = null; }, []);

  useEffect(() => {
    let active = true;
    // Only another run empties the box: this effect runs after the first drawing, when somebody may already be writing in it.
    if (boxRun.current !== runId) { boxRun.current = runId; setKind("note"); setBody(""); setConfirming(false); setNotice(""); draftId.current = null; }
    setPolicy(null); setPolicyError(null);
    apiGet("/gui/api/inbox/policy", token).then((value) => { if (active) setPolicy(value); },
      (error) => { if (active) setPolicyError(error); });
    return () => { active = false; };
  }, [token, runId]);

  const unavailable = isTerminal(status);
  const shown = composerState({ policy, error: policyError, status });
  const policyOn = Boolean(policy && policy.enabled);
  const reason = unavailable ? t("thread.inbox.policy.ended") : (policy && policy.reason) || "";
  const simple = mode === "simple";
  // The GUI's own words; the server's reason is free English text. UX-T10: simple mode says what happens and what to do,
  // without naming the availability policy; advanced mode keeps the policy sentence and the placeholder.
  const disabledNotice = simple ? t("thread.inbox.plain_disabled") : t("thread.inbox.policy.disabled_server");
  const problem = messageError(kind, body, policyOn && !unavailable, reason);
  const changeKind = (event) => { setKind(event.target.value); setConfirming(false); draftId.current = null; };
  const changeBody = (event) => { setBody(event.target.value); setConfirming(false); draftId.current = null; };
  const send = async () => {
    if (busy || problem) return;
    setBusy(true); setNotice("");
    if (!draftId.current) draftId.current = messageId();
    try {
      await apiPost(messagePath("runs", runId), token, { message_id: draftId.current, kind, text: body.trim() });
      draftId.current = null; setBody(""); setConfirming(false); setNotice(t("thread.inbox.saved"));
      onSent();
    } catch (error) {
      setNotice(error?.details?.reason === "availability_disabled" ? disabledNotice : errorText(error));
      setConfirming(false);
    } finally { setBusy(false); }
  };
  const start = () => {
    if (problem || busy) return;
    if (NEEDS_CONFIRMATION.includes(kind)) setConfirming(true);
    else send();
  };
  const startFollowUp = async () => {
    if (busy || shown !== "followup" || !body.trim()) return;
    let office = { officeId: "", areaId: "" };
    if (fromOffice) {                              // OFA-T19: only the run knows its office; without an answer the text goes on as out of one
      setBusy(true);
      try { office = officeOf((await apiGet(runPath(runId), token))?.bundle); } catch (_) { /* the text is not lost: it goes to a new chat */ }
      if (shownRun.current !== runId) return;      // the person went to another page meanwhile
      setBusy(false);
    }
    const saved = saveFollowUpDraft({ fromRunId: runId, projectName, followUpText: body, officeId: office.officeId, officeArea: office.areaId });
    if (!saved) return;
    setBody(""); setConfirming(false); setNotice("");
    if (office.officeId) location.hash = officeHref(office.officeId);
    else navigate("new");
  };

  const drawn = useRef("");
  if (hidden && drawn.current !== runId) return null;
  if (status) drawn.current = runId;
  if (shown === "error") return html`<div class="thread-composer">
    <section class="thread-inbox ns-composer" aria-label=${t("thread.inbox.title")}>
      <p class="message error" role="alert">${t("thread.inbox.policy.error", { message: errorText(policyError) })}</p>
    </section>
  </div>`;
  if (shown === "loading") return html`<div class="thread-composer">
    <section class="thread-inbox ns-composer" aria-label=${t("thread.inbox.title")}>
      <p class="muted" aria-busy="true">${t("thread.inbox.policy.loading")}</p>
    </section>
  </div>`;
  if (shown === "followup") return html`<div class="thread-composer">
    <section class="thread-inbox ns-composer thread-followup"
      aria-label=${t("thread.followup.title") + " · " + t("thread.followup.hint")}>
      <${Help} topic="inbox.follow_up" compact=${true} />
      <label class="sr-only" for="thread-inbox-text">${t("thread.followup.label")}</label>
      <textarea id="thread-inbox-text" rows="2" value=${body} disabled=${busy}
        placeholder=${t("thread.followup.placeholder")} ...${helpFor("inbox.follow_up")}
        onInput=${changeBody} onKeyDown=${(event) => {
          if (event.key === "Enter" && !event.shiftKey && !event.isComposing && !event.repeat) {
            event.preventDefault();
            startFollowUp();
          }
        }}></textarea>
      <div class="ns-box-controls thread-composer-row">
        <${ComposerSendButton} disabled=${busy || !body.trim()} label=${t("thread.followup.send")}
          topic="inbox.follow_up_send" onClick=${startFollowUp} />
        <${Help} topic="inbox.follow_up_send" compact=${true} />
      </div>
    </section>
  </div>`;
  if (shown === "disabled") return html`<div class="thread-composer">
    <section class="thread-inbox ns-composer thread-inbox-disabled"
      aria-label=${t("thread.inbox.title") + " · " + t(modeKey("thread.inbox.to_coordinator"))}>
      <${Help} topic="inbox.section" compact=${true} />
      <label class="sr-only" for="thread-inbox-text">${t("thread.inbox.message")}</label>
      <textarea id="thread-inbox-text" rows="2" value=${body} disabled=${true}
        placeholder=${simple ? undefined : t("thread.inbox.disabled_placeholder")} ...${helpFor("inbox.text")}></textarea>
      <${Help} topic="inbox.text" compact=${true} />
      <div class="ns-box-controls thread-composer-row">
        <p class="muted small" role="status">${disabledNotice}</p>
        ${!simple && html`<a class="btn text" href=${routeHref("apps")} ...${helpFor("inbox.apps")}>${t("thread.inbox.apps")}</a>
        <${Help} topic="inbox.apps" compact=${true} />`}
        <${ComposerSendButton} disabled=${true} label=${t("thread.inbox.send")} topic="inbox.send" />
        <${Help} topic="inbox.send" compact=${true} />
      </div>
    </section>
  </div>`;
  return html`<div class="thread-composer">
    <section class="thread-inbox ns-composer" aria-label=${t("thread.inbox.title") + " · " +
      t(modeKey("thread.inbox.to_coordinator")) + " · " + t("thread.inbox.next_boundary")}>
      <${Help} topic="inbox.section" compact=${true} />
      <label class="sr-only" for="thread-inbox-text">${t("thread.inbox.message")}</label>
      <textarea id="thread-inbox-text" rows="2" value=${body} disabled=${busy}
        placeholder=${t("thread.inbox.placeholder")} ...${helpFor("inbox.text")} onInput=${changeBody}></textarea>
      <${Help} topic="inbox.text" compact=${true} />
      ${notice && html`<p role="status">${notice}</p>`}
      <div class="ns-box-controls thread-composer-row">
        <label class="sr-only" for="thread-inbox-kind">${t("thread.inbox.action")}</label>
        <select id="thread-inbox-kind" value=${kind} disabled=${busy}
          ...${helpFor("inbox.kind")} onChange=${changeKind}>
          ${MESSAGE_KINDS.map((value) => html`<option value=${value}>${t(KIND_LABELS[value])}</option>`)}
        </select>
        <${Help} topic="inbox.kind" compact=${true} />
        ${!confirming && html`<${ComposerSendButton} disabled=${Boolean(problem) || busy}
          label=${t("thread.inbox.send")} topic="inbox.send" onClick=${start} />`}
        <${Help} topic="inbox.send" compact=${true} />
      </div>
      ${confirming && html`<div class="thread-inbox-confirm">
        <p>${t("thread.inbox.confirm.question", { action: t(KIND_LABELS[kind]) })}</p>
        <button type="button" class="btn danger" disabled=${busy} ...${helpFor("inbox.confirm")}
          onClick=${send}>${t("thread.inbox.confirm.send")}</button>
        <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("inbox.back")}
          onClick=${() => setConfirming(false)}>${t("thread.inbox.back")}</button>
      </div>`}
      <${Help} topic="inbox.confirm" compact=${true} />
      <${Help} topic="inbox.back" compact=${true} />
    </section>
  </div>`;
}

// ACP-T04: the live conversation with Codex ACP (#new/acp/<id>). It reads the events from the first one, follows the stream from
// the last cursor it holds and, when the stream ends, reads the page again (that is where `active` comes from). A live session
// lives in the memory of the app; a conversation that is not live is read from its saved file, read only (ACP-T05). A 404, or an
// `error` block of the stream, ends the conversation here (deleted, expired, or never saved) and nothing is retried.
const ACP_RECONNECT_MS = 1000;

// SEC-T22: a message that waits for a person is remembered while they visit «Aprobaciones» and come back, by the key of its box.
// Like the text of the box (kept-text.js), it lives in the memory of this page only. Nothing is sent by itself when it is approved.
const heldSecrets = new Map();
const APPROVAL_DECIDED = "multiagent:approval-decided";
if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
  window.addEventListener(APPROVAL_DECIDED, (event) => {
    for (const [key, held] of heldSecrets) heldSecrets.set(key, acpDecidedSecret(held, event && event.detail));
  });
}
function useHeldSecret(key) {
  const [, redraw] = useState(0);
  const again = () => redraw((value) => value + 1);
  useEffect(() => {   // decided while this view is on the screen
    window.addEventListener(APPROVAL_DECIDED, again);
    return () => window.removeEventListener(APPROVAL_DECIDED, again);
  }, []);
  return [heldSecrets.get(key) || null, (held) => { if (held) heldSecrets.set(key, held); else heldSecrets.delete(key); again(); }];
}

export function AcpThread({ token, threadId, agent = "" }) {
  const [thread, setThread] = useState(createAcpThread);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [text, setText] = useState(() => keptText("acp:" + threadId));   // UX-T34
  const [epoch, setEpoch] = useState(0);   // another turn started: follow again
  const [bundle, setBundle] = useState("");   // the package of a saved conversation, for the link that starts another one
  const [confirming, setConfirming] = useState(false);   // «Borrar esta conversación» asks once before it deletes
  const [deleted, setDeleted] = useState(false);
  const [agents, setAgents] = useState(null);   // EXA-T06: the person's own agents, read once when the route names one
  const [held, setHeld] = useHeldSecret("acp:" + threadId);   // SEC-T22
  const current = useRef(createAcpThread());
  const endRef = useRef(null);
  const commit = (next) => { current.current = next; setThread(next); };

  async function readPage() {
    try {
      commit(mergeAcpPage(current.current, await apiGet(acpPath(threadId, "?after=" + current.current.cursor), token)));
      if (current.current.reload) return readPage();   // a live conversation turned out to be a saved file: read it from its first event
      return true;
    } catch (failure) {
      if (isAcpLost(failure)) commit({ ...current.current, lost: true, active: false, loaded: true });
      else setError(failure);
      return false;
    }
  }

  useEffect(() => {   // a new conversation starts from nothing, before it reads
    current.current = createAcpThread(); setThread(current.current); setError(null); setText(keptText("acp:" + threadId));
    setBundle(""); setConfirming(false); setDeleted(false);
  }, [threadId]);
  const write = (value) => { setText(value); keepText("acp:" + threadId, value); };
  useEffect(() => {   // a saved conversation names its package only in the list; read it once
    if (!thread.saved) return undefined;
    let active = true;
    apiGet(ACP_LIST_PATH, token).then((answer) => { if (active) setBundle(acpBundleOf(answer, threadId)); }, () => {});
    return () => { active = false; };
  }, [thread.saved, threadId, token]);
  useEffect(() => {   // the route carries only an agent id: the name comes from the server, and a failed read leaves a generic title
    setAgents(null);
    if (!agent) return undefined;
    let active = true;
    apiGet(ACP_AGENTS_PATH, token).then((answer) => { if (active) setAgents(answer); }, () => {});
    return () => { active = false; };
  }, [agent, token]);
  useEffect(() => {
    let stopped = false;
    let controller = null;
    async function follow() {
      setError(null);
      if (!(await readPage())) return;
      while (!stopped && !current.current.lost && current.current.active) {
        controller = new AbortController();
        try {
          const response = await fetch(acpStreamPath(threadId, current.current.cursor), {
            headers: { ...authHeaders(token), Accept: "text/event-stream", "Last-Event-ID": String(current.current.cursor) },
            cache: "no-store", signal: controller.signal });
          if (response.status === 404) { commit({ ...current.current, lost: true, active: false }); return; }
          if (!response.ok || !response.body) throw new Error("HTTP " + response.status);
          const reader = response.body.getReader();
          const decoder = new TextDecoder();
          let buffer = "";
          for (;;) {
            const { done, value } = await reader.read();
            if (done) break;
            buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
            let end;
            while ((end = buffer.indexOf("\n\n")) >= 0) {
              const block = parseBlock(buffer.slice(0, end));
              buffer = buffer.slice(end + 2);
              if (block) commit(applyAcpStreamBlock(current.current, block));
            }
            if (current.current.lost) return;
          }
        } catch (_) {
          if (stopped) return;
        }
        if (stopped || current.current.lost) return;
        if (!(await readPage())) return;
        if (current.current.active) await new Promise((resolve) => setTimeout(resolve, ACP_RECONNECT_MS));
      }
    }
    follow();
    return () => { stopped = true; if (controller) controller.abort(); };
  }, [threadId, token, epoch]);

  useEffect(() => { if (endRef.current && thread.active) endRef.current.scrollIntoView({ block: "end" }); }, [thread.events.length]);

  async function act(path, body, then, approvalId = "") {
    if (busy) return;
    if (approvalId) body = { ...body, approval_id: approvalId };
    setBusy(true); setError(null);
    try {
      await apiPost(acpPath(threadId, path), token, body);
      then();
      setEpoch((value) => value + 1);
    } catch (failure) {
      const waits = acpHeldSecret(failure, body.text);   // SEC-T22: it was not sent; the text stays in its box
      if (waits) setHeld(waits);
      else if (isAcpLost(failure)) commit({ ...current.current, lost: true, active: false });
      else setError(failure);
    } finally { setBusy(false); }
  }
  const send = () => { if (text.trim()) act("/prompts", { text: text.trim() }, () => { write(""); setHeld(null); }, acpApprovalOf(held, text)); };
  const cancel = () => act("/cancel", {}, () => {});
  async function remove() {   // only the person presses it: it deletes the file, and closes the session when it is live
    if (busy) return;
    setBusy(true); setError(null);
    try {
      await apiPost(acpDeletePath(threadId), token, {});
      setDeleted(true); setConfirming(false); setHeld(null);
      commit({ ...createAcpThread(), loaded: true, lost: true });   // nothing is left to follow
    } catch (failure) {
      if (isAcpLost(failure)) commit({ ...current.current, lost: true, active: false });
      else setError(failure);
      setConfirming(false);
    } finally { setBusy(false); }
  }

  const state = acpComposerState(thread);
  const groups = groupAcpEvents(thread.events);
  const who = acpWho(agent, agents);   // EXA-T06: Codex ACP when the route names no agent
  const agentLabel = who.mode === "named" ? who.name : who.mode === "generic" ? t("thread.acp.kind.message_generic") : "";
  const title = acpText("thread.acp.title", who);
  if (deleted) {   // the conversation is gone: nothing is left to read, follow or send
    return html`<section class="ns thread-view acp-thread" aria-label=${title}>
      <div class="thread-head"><h3>${title}</h3></div>
      <p class="message ok" role="status">${t("thread.acp.deleted")}</p>
      <p><a class="acp-consent-link" href="#apps">${t("thread.acp.consent_link")}</a></p>
    </section>`;
  }
  return html`<section class="ns thread-view acp-thread" aria-label=${title}>
    <div class="thread-head"><h3>${title}</h3>${currentMode() === "advanced" && html`<span class="muted">${threadId}</span>`}
      <${Shortcuts} mode=${currentMode()} sessionId="" project=${null} scope="acp"
        onRefresh=${() => setEpoch((value) => value + 1)} busy=${busy} /></div>
    <${Help} topic="acp_thread.section" />
    ${state === "lost" && html`<p class="message error" role="alert">${t("thread.acp.lost")}</p>`}
    ${state === "saved" && html`<div class="acp-saved">
      <p class="message acp-saved-note" role="status">${t("thread.acp.saved")}</p>
      ${thread.redacted && html`<p class="message acp-saved-note" role="status">${t("thread.acp.saved.redacted")}</p>`}
      ${thread.incomplete && html`<p class="message acp-saved-note" role="status">${t("thread.acp.saved.incomplete")}</p>`}
      <p><a class="acp-consent-link" href=${bundle ? acpStartHref(bundle, agent) : "#apps"}>${bundle ? t("thread.acp.saved.new") : t("thread.acp.consent_link")}</a></p>
    </div>`}
    ${acpHistoryWarningKey(thread) && state !== "lost" && html`<p class="message acp-history-note" role="status">${t(acpHistoryWarningKey(thread))}</p>`}
    ${error && html`<p class="message error" role="alert">${currentMode() === "simple" ? t("thread.acp.refresh_error", { message: errorText(error) }) : t("thread.refresh.error", { message: errorText(error) })}</p>`}
    ${acpNeedsConsentNotice(thread) && state !== "lost" && html`<p class="message acp-consent-note" role="status">${t("thread.acp.consent_missing")}
      <a class="acp-consent-link" href="#apps">${t("thread.acp.consent_link")}</a></p>`}
    ${thread.modeWarning && state !== "lost" && html`<p class="message acp-consent-note" role="status">${t("thread.acp.mode_warning")}</p>`}
    ${state === "loading" && !error && html`<p class="muted" aria-busy="true">${currentMode() === "simple" ? t("thread.acp.loading") : t("thread.loading")}</p>`}
    <ol class="thread-list" role="log" aria-label=${acpText("thread.acp.messages.aria", who)}>
      ${groups.map((item) => html`<${AcpCard} key=${item.key} item=${item} agentLabel=${agentLabel} />`)}
    </ol>
    <div ref=${endRef} class="thread-end" aria-hidden="true"></div>
    ${state === "active" && html`<div class="acp-controls">
      <p class="muted" role="status" aria-live="polite">${acpText("thread.acp.running", who)}</p>
      <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("acp_thread.cancel")}
        onClick=${cancel}>${t("thread.acp.cancel")}</button><${Help} topic="acp_thread.cancel" compact=${true} />
    </div>`}
    ${state === "idle" && html`<div class="acp-controls">
      <label for="acp-thread-text">${t("thread.acp.message")}</label>
      <textarea id="acp-thread-text" rows="3" value=${text} disabled=${busy} ...${helpFor("acp_thread.text")}
        onInput=${(event) => write(event.target.value)}></textarea>
      <${Help} topic="acp_thread.text" compact=${true} />
      <button type="button" class="btn" disabled=${busy || !text.trim()} ...${helpFor("acp_thread.send")}
        onClick=${send}>${t("thread.acp.send")}</button><${Help} topic="acp_thread.send" compact=${true} />
      <${HeldSecret} view=${acpHeldView(held, text, who, t("thread.acp.send"))} />
    </div>`}
    ${(state === "saved" || state === "active" || state === "idle") && html`<div class="acp-controls acp-delete">
      ${!confirming && html`<button type="button" class="btn secondary" disabled=${busy} ...${helpFor("acp_thread.delete")}
        onClick=${() => setConfirming(true)}>${t("thread.acp.delete")}</button><${Help} topic="acp_thread.delete" compact=${true} />`}
      ${confirming && html`<div class="acp-confirm" role="group" aria-label=${t("thread.acp.delete")}>
        <p class="message error" role="alert">${t("thread.acp.delete.confirm")}</p>
        <button type="button" class="btn" disabled=${busy} data-help-exempt="confirm" onClick=${remove}>${busy ? t("thread.acp.deleting") : t("thread.acp.delete.yes")}</button>
        <button type="button" class="btn secondary" disabled=${busy} data-help-exempt="confirm" onClick=${() => setConfirming(false)}>${t("thread.acp.delete.keep")}</button>
      </div>`}
    </div>`}
  </section>`;
}

// SEC-T22: why a message was not sent, and the way to its approval. The text it speaks of is in the box above.
function HeldSecret({ view }) {
  if (!view) return null;
  return html`<div class="acp-unavailable acp-held" role="alert">
    <p class=${"message" + view.tone}>${view.text}</p>
    ${view.found && html`<p class="muted">${view.found}</p>`}
    ${view.approvalId && html`<p><a class="acp-consent-link" href=${routeHref("approvals", view.approvalId)}
      ...${helpFor("acp_thread.approvals")}>${t("new_session.go_to_approvals")}</a></p>
      <${Help} topic="acp_thread.approvals" compact=${true} />`}
  </div>`;
}

// ACP-T04: the first message of a Codex ACP conversation. The route carries the package; Apps only navigated here. Sending opens the
// live thread in place of this entry, so Back does not return to an empty form. EXA-T06: `agent` is the id of an own agent of the person.
export function AcpStart({ token, bundle, agent = "" }) {
  const keptKey = "acp-start:" + bundle + ":" + agent;
  const [text, setText] = useState(() => keptText(keptKey));   // UX-T34
  useLayoutEffect(() => { keepText(keptKey, text); }, [keptKey, text]);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState(null);
  const [consent, setConsent] = useState(null);   // null while it loads, else the answer of the server
  const [agents, setAgents] = useState(null);   // EXA-T06: for the title, read once when the route names an agent
  const [held, setHeld] = useHeldSecret(keptKey);   // SEC-T22
  const body = acpStartBody(bundle, text, agent, acpApprovalOf(held, text));

  useEffect(() => {
    setAgents(null);
    if (!agent) return undefined;
    let active = true;
    apiGet(ACP_AGENTS_PATH, token).then((answer) => { if (active) setAgents(answer); }, () => {});
    return () => { active = false; };
  }, [agent, token]);
  useEffect(() => {
    let active = true;
    setConsent(null);
    apiGet(acpConsentReadPath(bundle), token).then((payload) => { if (active) setConsent(payload); }, () => { if (active) setConsent({}); });
    return () => { active = false; };
  }, [bundle, token]);

  async function start() {
    if (busy || !body) return;
    setBusy(true); setFailure(null);
    try {
      const id = acpStartedId(await apiPost(ACP_START_PATH, token, body));
      if (id) { keepText(keptKey, ""); setHeld(null); location.replace(acpThreadHref(id, agent)); return; }
      setFailure(acpStartFailure(null, Boolean(agent)));
    } catch (error) {
      const waits = acpHeldSecret(error, body.text);   // SEC-T22: nothing was opened; the text stays in its box
      if (waits) setHeld(waits);
      else setFailure(acpStartFailure(error instanceof ApiError ? error : new ApiError({ message: String(error) }), Boolean(agent)));
    }
    setBusy(false);
  }

  const who = acpWho(agent, agents);
  const startTitle = acpText("thread.acp.start.title", who);
  return html`<section class="ns thread-view acp-thread acp-start" aria-label=${startTitle}>
    <div class="thread-head"><h3>${startTitle}</h3></div>
    <${AcpArea} bundle=${bundle} mode=${currentMode()} />
    ${consent && consent.configured !== true && html`<p class="message acp-consent-note" role="status">${t("thread.acp.consent_missing")}
      <a class="acp-consent-link" href="#apps">${t("thread.acp.consent_link")}</a></p>`}
    <div class="acp-controls">
      <label for="acp-start-text">${t("thread.acp.start.label")}</label>
      <textarea id="acp-start-text" rows="4" value=${text} disabled=${busy} ...${helpFor("acp_thread.start_text")}
        onInput=${(event) => setText(event.target.value)}></textarea>
      <${Help} topic="acp_thread.start_text" compact=${true} />
      <button type="button" class="btn" disabled=${busy || !body} ...${helpFor("acp_thread.start")}
        onClick=${start}>${busy ? t("thread.acp.start.starting") : t("thread.acp.start.button")}</button><${Help} topic="acp_thread.start" compact=${true} />
      <${HeldSecret} view=${acpHeldView(held, text, who, t("thread.acp.start.button"))} />
    </div>
    ${failure && html`<div class="acp-unavailable" role="alert">
      ${failure.titleKey && html`<p class="acp-unavailable-title">${t(failure.titleKey)}</p>`}
      <p class="message error">${failure.message || t(failure.textKey)}</p>
      ${failure.unavailable && html`<div class="acp-controls">
        <a class="btn secondary" href="#new" ...${helpFor("acp_thread.cli")}>${t(modeKey("thread.acp.choose_cli"))}</a><${Help} topic="acp_thread.cli" compact=${true} />
      </div>`}
    </div>`}
  </section>`;
}

// GUI5-T31b: the line with the folder of the conversation. The simple mode says the folder name and keeps the path in the tooltip.
export function AcpArea({ bundle, mode = "advanced" }) {
  if (mode === "simple") return html`<p class="acp-start-area" title=${bundle}>${t("thread.acp.start.folder", { name: folderName(bundle) })}</p>`;
  return html`<p class="acp-start-area">${t("thread.acp.start.area")} <code>${bundle}</code></p>`;
}
