// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// New session (GUI2-T03): a guided chat in place of the plain form. The greeting, three starting choices in the plus menu,
// workflow cards for free text, one question at a time (the inputs the workflows declare), and a summary card whose Launch
// button is the only thing that creates a run (the same POST /gui/api/runs the form uses). View as form opens the existing
// form (create-run.js) with the answers already in place. What happens next is decided by new-session-model.js (pure);
// this file reads the workflows, draws the conversation and calls the API. Every message is rendered as text.
// Free text goes to POST /gui/api/new-session/interpret (a model on the server proposes a workflow and inputs, GUI2-T17);
// without a valid proposal the words are compared with names and descriptions, and the chat says which one it used.
import { html, useState, useEffect, useLayoutEffect, useRef } from "../vendor/htm-preact-standalone.module.js";
import { ApiError, apiGet, apiPatch, apiPost } from "./api.js";
import { readRenewing } from "./renewing-read.js";
import { launchWithClick } from "./launch-click.js";
import { LAUNCH_TASK_MAX, buildContextChoices, conversationLinks, parseClearCommand, slashCommand, switchBlock, textToKeep } from "./chat-switch-model.js";
import { CARD_KEY, chatKey, keepText, keptText, newChatKey, takeNewText } from "./kept-text.js";   // UX-T34
import { BLOCKED_KEYS, ChatSwitchCard, closedSwitchText, consumeStopWaitingFailure, joinSwitchRead, launchSwitch, openSwitchCard,
  sameSwitchChoice, saveSwitchLink, stopOldWait, switchAppReady, switchCanSend, switchCardTouched, switchContextPath, switchReasons, switchText } from "./chat-switch.js";   // GUI5-T64
import { ContinuedNote, PreviousChatFold, SwitchMark, followChatLinks, personMessage } from "./chat-switch.js";   // GUI5-T65
import { consumeUnsentMessage, rememberSwitchApp, rememberStopWaitingFailure, rememberUnsentMessage, switchAppOf } from "./chat-switch.js";   // GUI5-T67
import { EarlierChats, conversationTitleOf, rememberConversationTitle } from "./chat-switch.js";   // UX-T36
import { JoinedChats, attemptEnds, chatThread } from "./chat-switch.js";   // UX-T43
import { EXECUTOR_LAUNCH_EVENT, publishLocal } from "./bus.js";   // GUI5-T39c: the history on the left hears of a launch
import { CreateRun, PreviewPanel } from "./create-run.js";
import { isRegisteredView } from "./extensions.js";
import { Help, helpFor } from "./help.js";
import { ComposerSendButton } from "./composer-send.js";
import { ChatQuestions, useChatQuestions } from "./chat-questions.js";
import { currentMode, modeKey } from "./gui-mode.js";   // SIM-T03
import { modeHelpEntry } from "./help-text.js";
import { ModelPicker } from "./model-picker.js";
import { EffortControl } from "./effort-control.js";   // UX-T33
import { buildModelPicker, connectionReason, groupAgyModels, modelLabel, panelModels, pickerListKeys, shownChoice, spentChoiceText } from "./model-picker-model.js";
import { askLevelOnce, LEVEL_OPTIONS, QUESTION_LINES } from "./office-level-question.js";
import {
  PROJECT_KEY, SOURCE_KEYWORDS, SOURCE_MODEL, STARTERS, SECRET_REVIEW_REASON, answerRows, buildLimitNotice,
  cardDescription, connectionLabel, createConversation, createSecretReview, currentQuestion, executorLaunchBody, formSeed, inputsPath,
  folderButtonText, folderErrorText, folderFrameworkRisk, folderPermissionText, folderUnavailableText, folderWarningLines, folderWarningShort,
  folderWhereText, withFolder,
  executorOutcomeText, executorTaskStateText, folderExecutorWhereText,   // GUI5-T30
  folderContextBody, folderContextText, folderLinkText, folderResumePlan, folderSessionRows,   // GUI5-T27
  cardOrigin, originLabel, interpretBody, isSecretReviewRequired, loadCatalog, officeConnectionData,
  officeExecutionModes, officeLevelRequiredText, officeLimitNotice, officeModelOptions, officeModelValue, officeOptions,
  officeRequestBody,
  officeAreaAllowsCloud, officeAreaForBundle, officeAreaPrivacy, officeAreaRequiresLocal, officeLevelText,
  hasAvailableLocalModel, parseCommand, plusMenuEntries, pickRuns, progress,
  automaticEffortPreferences, limitTimeText, quotaRemainingLines, reduce, runBody, secretResendRequest, selectOrchestratorSuggestion,
  selectSingleExecutorSuggestion, selectSingleModelSuggestion, singleSessionBody, singleSessionModels, suggestedEntries,
  effortLabel, effortNote, executorChoiceParts, executorPanel, executorQuotaShort, orderExecutorChoices, pickExecutorChoice, settleChoice, usableModel,   // GUI5-T36, UX-T33
  launchConfirmLines, launchConfirmReasons,   // GUI5-T38
  chainConfirmSummary,   // GUI5-T56
  chainReadingText, chainRoundText, connectionPaused, idleReviewer, quotaWindowLines,   // GUI5-T70
  modelSpentText, quotaWarningText, rowForModel, withAppQuota,   // USO-T20
  goneForRow, goneModelText,   // MOD-T11
  recipeChoices,   // EXA-T21c
  TRACK_FINAL_STATES, TRACK_POLL_MS, TRACK_TICK_MS, elapsedClock, executorTrackLine, launchTaskId, newLaunchRef, trackStart, cutReceipt,   // GUI5-T39a
  chainAttemptState,   // GUI5-T60
  asksForReview, chainCauseText, warningAnswer,   // GUI5-T72
  FOLLOW_UP_COUNTER_FROM, FOLLOW_UP_MAX, followUpTurns, resumeReasonKey, resumeRefused,   // UX-T16b
  acceptOffer,   // GUI5-T41
  defaultReviewer, reviewChoices, reviewLine, reviewOffer,   // GUI5-T40
  chainLine, chainPlanText, chainRunning, decisionIntent, reviewRequest, reviewSuggestion,   // GUI5-T49
  chatAppColor, chatMessageSections, readingTopicAt,   // GUI5-T52
  chatContext,   // GUI5-T55
  entryKey, requestOf, workflowTitle,   // OFA-T17
} from "./new-session-model.js";
import { AREA_TAG_ID, AREAS_ID, AreaTag, OfficeAreas, OfficeHeader } from "./office-chat.js";   // OFA-T17
import { LaunchError, OfficeStart, OfficeSummary, WhoMenu } from "./office-chat.js";   // OFA-T19
import { OfficeTexts, TEXTS_ID, useOfficeTexts } from "./office-texts.js";   // OFA-T26
import { startProblem } from "./office-texts-model.js";
import { FreshChat } from "./fresh-chat.js";   // UX-T34
import { choiceNamed, choiceOf, chosenLine, joined, lastAnswer, officeChoices, officeMessages, officeProject, officeTurn,
  writtenSoFar } from "./office-chat-model.js";
import { HAND_ROW, MODEL_ROW, allowApps, appChoice, appRefusal, firstWho, isApp, lowQuota, ownRefusal, promptSteps, startLine, startState, whoLabel, whoOf,
  whoRows } from "./office-chat-model.js";   // OFA-T19
import { jobInfo as statusInfo, jobTitle, onJobNews, someWorking, whileWorking } from "./job-state.js";   // UX-T39: the words of a run
import { keepByHand, startAppStep } from "./office-step.js";   // OFA-T19A
import { PlanDraftCard } from "./plan-draft.js";   // ARR3-T02
import { isPlanSuggested } from "./plan-draft-model.js";
import {
  NEW_SECTION, execThreadHref, navigate, officeHref, parseRoute, replaceAddress, routeHref, threadHref, useRoute,
} from "./route.js";
import { appKey, appName } from "./app-names.js";   // GUI5-T39b: the app of a reopened chat
import { readEffort, readNewSessionExecutor, readNewSessionFolder, readNewSessionMode, writeEffort, writeNewSessionExecutor, writeNewSessionFolder,
  writeNewSessionMode } from "./shell-state.js";
import { relativeTime, statusInfo as sessionStatusInfo } from "./session-text.js";   // GUI5-T27: the statuses of «In <folder>»; UX-T09: the age of a chat
import { chatLinks as linksOf, chatRoute, launchItems, latestFirst, LINKS_PATH as CHAT_LINKS_PATH, oneRowPerChat, runItems, sessionItems } from "./sidebar-model.js";   // UX-T09: the newest chats on a phone
import { StatusChip } from "./ui/status-chip.js";   // UX-T09: the dot of a chat row
import { FirstStepsCard } from "./start.js";   // UX-T06
import { AcpStart, AcpThread, RunThread } from "./thread.js";
import { consumeFollowUpDraft, saveFollowUpDraft } from "./thread-model.js";
import { MODE_LABELS, errorText, exampleText, fmtDate, notedFailure, reportArtifactUrl } from "./text.js";
import { currentLanguage, t } from "./i18n.js";
import { readableName } from "./readable-name.js";

const MODES = Object.keys(MODE_LABELS);
const SINGLE_PREVIEW_PATH = "/gui/api/runs/preview";
const SINGLE_RUN_PATH = "/gui/api/runs";
const EXECUTOR_LAUNCH_PATH = "/gui/api/executors/launch";
const EXECUTOR_STATUS_PATH = "/gui/api/executors/launch/";
const EXECUTOR_TASK_PREFIX = launchTaskId("");   // GUI5-T39b: only a launch's task («gui-executor-…») opens as its chat
const NEW_ADDRESS = routeHref(NEW_SECTION);
const OFFICE_LIST_PATH = "/gui/api/offices";
const newKey = () => (globalThis.crypto && crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random());
const asError = (failure) => (failure instanceof ApiError ? failure : new ApiError({ message: String(failure) }));

// USO-T20: what the quota of an app leaves to each model, and its saved pause, come with the list of apps, from the last check of the
// connections: that list is read after them. A list that cannot be read leaves the rows as they came.
const readChoiceList = (token) => apiGet("/gui/api/composer/executors", token);
const joinChoices = (rows, token) => readChoiceList(token).then((list) => withAppQuota(rows, list), () => rows);
const readConnections = (token) => apiGet("/gui/api/connections", token).then((rows) => joinChoices(rows, token));
const tellsModelsApart = (rows) => (rows?.connections || []).some((row) => (row?.quota?.windows || []).some((item) => typeof item?.group === "string" && item.group));
// Why this choice cannot be sent, with the models that have quota; a model that is not in the list says only its own reason.
const spentText = (context, row) => spentChoiceText(executorPanel(context)) || (row?.modelSpent ? connectionReason(row) : "");

// GUI5-T73: only the launch POST that carries the person's approval can start an app (launch_click.py). When the network
// drops in that one, nobody knows yet whether it started: a cut. In any POST before it, nothing was started.
async function postMarkingCut(path, token, body) {
  try { return await apiPost(path, token, body); }
  catch (failure) {
    const error = asError(failure);
    error.cut = error.status === 0 && Boolean(body.approval_id);
    throw error;
  }
}
// A touch screen does not get the soft keyboard pushed up just by opening the screen.
const finePointer = () => { try { return window.matchMedia("(pointer: fine)").matches; } catch (_) { return true; } };
const lostFocus = () => { const at = document.activeElement; return !at || at === document.body || at.isConnected === false; };
const prefillOf = (state) => { const question = currentQuestion(state); return question ? state.answers[question.key] || "" : ""; };
const displayKnownStepId = (id) => id === "answer" ? t("new_session.answer_step") : String(id);
const appModelName = (id) => (id ? displayKnownModel(id) : t("new_session.app_model"));   // OFA-T17: "" is the app's own model
const displayKnownModel = (id) => id === "local_default" ? t("new_session.local_default_model") : modelLabel(id);
const firstModel = (option) => (option?.own_model === true ? "" : option?.models?.[0] || "");   // EXA-T26: an app with its own model starts with it
const EXECUTOR_FAILURE_KEYS = {
  quota: "new_session.executor_failure_quota",
  blocked_open_session: "new_session.executor_failure_blocked_open_session",
  authentication: "new_session.executor_failure_authentication",
  permission_denied: "new_session.executor_failure_permission_denied",
  app_outdated: "new_session.executor_failure_app_outdated",
  outside_folder: "new_session.executor_failure_outside_folder",
  other: "new_session.executor_failure_other",
};
const displayExecutorNote = (note) => {
  const raw = String(note);
  const failure = /^failure:\s*([a-z_]+)(.*)$/.exec(raw);
  const key = failure && EXECUTOR_FAILURE_KEYS[failure[1]];
  return key ? t(key) + failure[2] : raw;
};
const displayExecutorEvidence = (evidence) => {
  const raw = String(evidence);
  const stderrPrefix = "stderr: ";
  return raw.startsWith(stderrPrefix)
    ? t("new_session.executor_stderr", { stderr: "" }) + raw.slice(stderrPrefix.length)
    : raw;
};
const START_REFUSED = { refused: "common.error.start_refused" };   // OFA-T14: what a refused launch says
const NO_ROUTES = {};   // OFA-T19: always the same object: who works outside the routes changes none

const mergeRoutingPreferences = (automatic, overrides) => {
  const merged = { ...automatic };
  for (const [step, preference] of Object.entries(overrides || {})) {
    merged[step] = { ...(merged[step] || {}), ...preference };
  }
  return merged;
};

// UX-T07: in simple mode the chip says «No office», and an office without an area says «<office> · The whole office»: the office
// decides the mode, so there is no mode select.
function OfficeSelector({ offices, officeId, officeArea = null, onSelect }) {
  if (!Array.isArray(offices) || offices.length === 0) return null;
  const simple = currentMode() === "simple";
  const choices = officeOptions({ offices }, currentMode()).map((item) => !simple ? item
    : item.value === "" ? { ...item, label: t("new_session.no_office_chip") }
    : item.value === officeId && !officeArea ? { ...item, label: t("new_session.office_coordinator", { office: item.label }) } : item);
  return html`<div class="ns-box-select ns-office-select">
    <label class="sr-only" for="ns-office-select">${t("new_session.office")}</label>
    <select id="ns-office-select" aria-label=${t("new_session.office")} value=${officeId}
      ...${helpFor("chat.office", { scope: "office-select" })}
      onChange=${(event) => onSelect(event.target.value)}>
      ${choices.map((item) => html`<option key=${item.value || "none"} value=${item.value}>${item.value === "" && !officeId && !simple
        ? t("new_session.office") : item.label}</option>`)}
    </select>
    <${Help} topic="chat.office" compact=${true} scope="office-select" />
  </div>`;
}

// SEC-T04: keep held secret-review state in memory while the user visits #approvals/<id> and returns to #new.
let heldSecretState = null;
if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
  window.addEventListener("multiagent:approval-decided", (event) => {
    const detail = event && event.detail ? event.detail : {};
    if (heldSecretState && heldSecretState.pendingSecret && heldSecretState.pendingSecret.approvalId === detail.id) {
      heldSecretState = { ...heldSecretState, decision: detail.decision || "" };
    }
  });
}

// GUI5-T39a: the bubble's clock is its own small component, so the one-second tick redraws only this span and not the
// whole session; its timer stops when the run ends (the bubble leaves «Working») and when the screen goes away.
function TrackClock({ started }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), TRACK_TICK_MS);   // the page's own clock: no network
    return () => clearInterval(timer);
  }, []);
  return html`<span class="ns-track-clock" aria-hidden="true"> · ${elapsedClock(now - started)}</span>`;
}

// EXA-T22: «Stop» in the app's tracking line, only while its task runs. It asks once; only «Yes, stop» sends the one POST (empty
// body: the server knows who asks). A double click is one POST (the ref, as in the other confirmations). The reply
// {stopped: false} (it had already ended) is no error: the chat goes on with what the next read says.
// GUI5-T49: while a review chain runs, the same button stops the chain (`chain`): its own POST, and no later step starts.
// GUI5-T68: `starting()` is true while the review's own POST is open. The server may not have the chain yet (404): the stop
// waits for it instead of failing. GUI5-T71: after an earlier review the server answers about that one until it saves the plan of
// the new one: `earlier(answer)` says so, and the stop waits for the new one too. Only an answer to a stop sent once that POST
// ended is taken as it is, so what the person confirmed never goes on after «Stop».
const STOP_RETRY_MS = 300;
// UX-T34: `round` is the control of the box: a square in the place of «↑» while the app works, with its question above it.
function StopRun({ taskId, token, onStopped, chain = false, starting = null, earlier = null, round = false }) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const posting = useRef(false);
  const yes = useRef(null);
  const trigger = useRef(null);
  const close = () => { setConfirming(false); if (round) trigger.current?.focus?.(); };
  // The trigger leaves when the question opens: the focus moves to the first answer so keyboard and screen-reader users keep their place.
  useEffect(() => { if (confirming) yes.current?.focus?.(); }, [confirming]);
  // UX-T34: the answer that was used leaves with the question, so the focus waits on the button until the box takes it.
  const answered = useRef(false);
  useEffect(() => {
    if (!round || confirming || busy || !answered.current) return;
    answered.current = false;
    if (lostFocus()) trigger.current?.focus?.({ preventScroll: true });
  }, [confirming, busy]);
  const stop = async () => {
    if (posting.current) return;
    posting.current = true;
    answered.current = true;
    setBusy(true);
    setError(null);
    try {
      const path = EXECUTOR_STATUS_PATH + encodeURIComponent(taskId) + (chain ? "/chain/stop" : "/stop");
      for (let sent = false; !sent;) {
        const open = Boolean(starting?.());
        try {
          const stopReply = await apiPost(path, token, {});
          sent = !(open && earlier?.(stopReply));
        } catch (failure) {
          if (failure?.status !== 404 || !open) throw failure;
        }
        if (!sent) await new Promise((resolve) => setTimeout(resolve, STOP_RETRY_MS));
      }
      setConfirming(false);
      onStopped();
    } catch (failure) {
      setError(failure?.message || errorText(failure));
      setConfirming(false);
    } finally {
      posting.current = false;
      setBusy(false);
    }
  };
  const open = () => { setError(null); setConfirming(!confirming); };
  return html`<div class=${"ns-stop" + (round ? " ns-stop-round" : "")} onKeyDown=${(event) => {
      if (!round || !confirming || event.key !== "Escape" || event.defaultPrevented) return;
      event.preventDefault(); close();
    }}>
    ${round && html`<button type="button" ref=${trigger} class="btn ns-send" title=${t("new_session.stop")} disabled=${busy}
      aria-expanded=${confirming ? "true" : "false"} ...${helpFor("chat.executor_launch", { scope: "stop" })}
      onClick=${open}><span class="sr-only">${t("new_session.stop")}</span><span class="ns-stop-mark" aria-hidden="true"></span></button>`}
    ${!round && !confirming && html`<div class="ns-stop-actions">
      <button type="button" class="btn secondary small" disabled=${busy} aria-expanded="false"
        ...${helpFor("chat.executor_launch", { scope: "stop" })} onClick=${open}>${t("new_session.stop")}</button>
      <${Help} topic="chat.executor_launch" compact=${true} scope="stop" />
    </div>`}
    ${confirming && html`<div class="ns-stop-confirm" role="group" aria-label=${t(chain ? "new_session.chain_stop_confirm" : "new_session.stop_confirm")}>
      <p>${t(chain ? "new_session.chain_stop_confirm" : "new_session.stop_confirm")}</p>
      <div class="ns-stop-actions">
        <button type="button" class="btn small" ref=${yes} disabled=${busy} ...${helpFor("chat.executor_launch", { scope: "stop-yes" })}
          onClick=${stop}>${t("new_session.stop_yes")}</button>
        <${Help} topic="chat.executor_launch" compact=${true} scope="stop-yes" />
        <button type="button" class="btn secondary small" disabled=${busy} ...${helpFor("chat.executor_launch", { scope: "stop-cancel" })}
          onClick=${close}>${t("new_session.cancel")}</button>
        <${Help} topic="chat.executor_launch" compact=${true} scope="stop-cancel" />
      </div>
    </div>`}
    ${error && html`<p class="ns-stop-error message error" role="alert">${error}</p>`}
  </div>`;
}

// GUI5-T39a: a message may bring its own markup (body, built with html`` and so still text) and an extra class. UX-T43: `before` is what
// comes before the first message, in the same log.
function Messages({ messages, initialTopic = "", hasReviewTopic = false, before = null }) {
  const logRef = useRef(null);
  const [reading, setReading] = useState(initialTopic);
  useEffect(() => {
    if (!initialTopic || !logRef.current || typeof IntersectionObserver === "undefined") return undefined;
    let headings = [];
    const update = () => {
      const next = readingTopicAt(headings, initialTopic);
      setReading((current) => current === next ? current : next);
    };
    const observer = new IntersectionObserver(update, { rootMargin: "-100px 0px -75% 0px" });
    const watch = () => {
      observer.disconnect();
      headings = [...logRef.current.querySelectorAll(".ns-topic-heading")];
      headings.forEach((heading) => observer.observe(heading));
      update();
    };
    const changes = typeof MutationObserver === "undefined" ? null : new MutationObserver(watch);
    changes?.observe(logRef.current, { childList: true, subtree: true });
    watch();
    return () => { changes?.disconnect(); observer.disconnect(); };
  }, [initialTopic]);
  const rows = initialTopic ? chatMessageSections(messages) : messages;
  const hasTopic = hasReviewTopic || rows.some((message) => message.topicStart);
  return html`<div class="ns-chat-log">
    ${initialTopic && hasTopic && html`<div class="ns-reading" aria-hidden="true">${t("new_session.chat_reading", { topic: reading || initialTopic })}</div>`}
    <div class="ns-thread" role="log" aria-label=${t("new_session.conversation")} ref=${logRef}>
      ${before}${rows.map((message) => html`
        ${message.topicStart && html`<h4 class="ns-topic-heading">${message.topic}</h4>`}
        ${message.showName && html`<span class="ns-speaker" data-app=${message.colorKey}>${message.appName}</span>`}
        ${message.role === "note" ? html`<p key=${message.id} class=${"ns-round-note muted small" + (message.className ? " " + message.className : "")}>${message.text}</p>` : html`<div key=${message.id} class=${"ns-msg " + (message.role === "user" ? "ns-user" : "ns-bot")
          + (message.className ? " " + message.className : "")} data-app=${message.role === "user" ? null : message.colorKey}>
          <span class="sr-only">${message.role === "user" ? t("new_session.you_prefix") : message.showName ? "" : t("new_session.assistant_prefix")}</span>${message.body}${message.text}
        </div>`}`) }
    </div>
  </div>`;
}

// GUI5-T70: one name per app in the whole chat, the one of Ajustes and of the list of apps: agy is «Antigravity» here too.
const chatAppName = (id) => (appKey(id) === "antigravity" ? connectionLabel("antigravity_cli") : appName(id));

// GUI5-T70: what asks for a confirmation is brought into view when it opens, with the focus on its title (never on the button
// that launches), and again when it is `settled` (its content was read). When it closes, the focus that was lost with it goes to
// the first of `back()` that takes it; a focus the person already moved stays. Who writes in the box keeps the focus and the
// place (a panel comes back when its launch fails), and a person who scrolled meanwhile is not taken back.
function useTitleFocus(open, back, settled = true) {
  const title = useRef(null);
  const was = useRef(false);
  const place = useRef(0);
  useEffect(() => {
    if (open) {
      const node = title.current;
      const top = () => node?.getBoundingClientRect?.().top ?? 0;
      const active = document.activeElement;
      const writing = Boolean(active) && active === composerInput() && !active.disabled;
      const again = was.current && active === node && Math.abs(top() - place.current) <= 1;
      if (!was.current && !writing) node?.focus?.({ preventScroll: true });
      if (again || (!was.current && !writing)) {
        node?.scrollIntoView?.({ block: "start" });
        place.current = top();
      }
    } else if (was.current && (!document.activeElement || document.activeElement === document.body)) {
      for (const node of back()) {
        node?.focus?.();
        if (node && document.activeElement === node) break;
      }
    }
    was.current = open;
  }, [open, settled]);
  return title;
}
const composerInput = () => document.getElementById?.("ns-composer-input");

// GUI5-T55: the context of this chat, folded under its heading: the apps it used, what each one does now and its quota with
// the age of that reading. Closed, it reads nothing; each opening reads the connections once (a GET) and a failed read only
// says so. It launches, tests and switches nothing, and it decides nothing: the decisions stay in the chat.
function ChatContext({ facts, connections = null, token }) {
  const [open, setOpen] = useState(false);
  const [read, setRead] = useState({ data: null, phase: "" });
  const alive = useRef(true);
  useEffect(() => () => { alive.current = false; }, []);
  const view = chatContext({ ...facts, connections: read.data || connections, now: Date.now(), nameOf: chatAppName, since: relativeTime });
  if (!view.rows.length) return null;
  const toggle = () => {
    const next = !open;
    setOpen(next);
    if (!next || read.phase === "loading") return;
    setRead((current) => ({ ...current, phase: "loading" }));
    readConnections(token).then(
      (data) => { if (alive.current) setRead({ data, phase: "" }); },
      () => { if (alive.current) setRead((current) => ({ ...current, phase: "failed" })); });
  };
  return html`<section class="ns-chat-context" aria-label=${t("new_session.chat_context")}>
    <div class="ns-chat-context-head">
      <button type="button" class="ns-chat-context-toggle" aria-expanded=${open ? "true" : "false"} aria-controls="ns-chat-context-body"
        ...${helpFor("chat.context_card")} onClick=${toggle}>
        <span class="ns-chat-context-title">${t("new_session.chat_context")}</span>
        <span class="ns-chat-context-now">${view.summary}</span>
      </button>
      <${Help} topic="chat.context_card" compact=${true} />
    </div>
    <div id="ns-chat-context-body" class="ns-chat-context-body" hidden=${!open}>
      ${open && html`<ul class="ns-chat-context-rows">
        ${view.rows.map((row) => html`<li key=${row.appId} class="ns-chat-context-row" data-app=${row.colorKey}>
          <span class="ns-chat-context-app">${row.name}</span>
          <span class="ns-chat-context-roles">${row.roles.map((item) => item.text).join(" · ")}</span>
          ${row.quota && html`<span class="ns-chat-context-quota"><span class="ns-chat-context-label">${t("new_session.remaining_quota")}</span> ${row.quota.text}</span>`}
          ${row.quota?.age && html`<span class="ns-chat-context-age">${row.quota.age}</span>`}
        </li>`)}
      </ul>`}
      ${open && read.phase === "loading" && html`<p class="ns-chat-context-reading muted small" role="status">${t("new_session.chat_context_reading")}</p>`}
      ${open && read.phase === "failed" && html`<p class="ns-chat-context-failed muted small" role="status">${t("new_session.chat_context_read_failed")}</p>`}
      ${open && html`<a class="ns-chat-context-usage" href=${routeHref("usage")} ...${helpFor("chat.context_card")}>${t("new_session.view_usage")}</a>`}
    </div>
  </section>`;
}

function Cards({ items, source, disabled, canShowAll, onPick, onShowAll }) {
  return html`<div class="ns-suggest">
    <div class="ns-cards" role="group" aria-label=${t("new_session.workflows")}>
      ${items.map(({ entry, matched }) => html`<button key=${entry.bundle + "|" + entry.id} type="button" class="ns-card" disabled=${disabled}
        ...${helpFor("chat.suggestion")} onClick=${() => onPick(entry)}>
        <span class="ns-card-name" title=${entry.id}>${readableName(entry.id)}</span>
        <span class="ns-card-desc">${cardDescription(entry)}</span>
        ${cardOrigin(entry, currentMode()) && html`<span class="ns-card-meta">${t("new_session.origin", { origin: cardOrigin(entry, currentMode()) })}</span>`}
        ${source === SOURCE_MODEL && html`<span class="ns-card-meta">${t("new_session.proposed_by_model")}</span>`}
        ${source === SOURCE_KEYWORDS && html`<span class="ns-card-meta">${t("new_session.proposed_by_matching")}</span>`}
        ${matched.length > 0 && html`<span class="ns-card-meta">${t("new_session.matches_terms", { terms: matched.join(", ") })}</span>`}
      </button>`)}
    </div>
    <div class="ns-row">
      <${Help} topic="chat.suggestion" compact=${true} />
      ${canShowAll && html`<button type="button" class="btn secondary" disabled=${disabled} ...${helpFor("chat.all")} onClick=${onShowAll}>${t("new_session.show_all_workflows")}</button>
        <${Help} topic="chat.all" compact=${true} />`}
    </div>
  </div>`;
}

// UX-T39: an open list of runs is read again when an app starts or ends and every few seconds while one of its jobs works. It reads
// the runs and nothing else; `onRuns` gets each new list, and an answer that comes late is left out.
function useJobs(runs, token, limit, onRuns) {
  const last = useRef({ ticket: 0 }).current;
  last.onRuns = onRuns;
  const open = Boolean(runs), working = someWorking(runs);
  const read = async () => {
    const ticket = ++last.ticket;
    const list = await apiGet("/gui/api/runs?limit=" + limit, token);
    if (ticket === last.ticket && Array.isArray(list)) last.onRuns(list);
  };
  useEffect(() => {
    if (!open) return undefined;
    const off = onJobNews(read);
    return () => { off(); last.ticket += 1; };
  }, [token, open]);
  useEffect(() => whileWorking(read, working), [token, working]);
}

function RunsList({ runs, inOffice = false }) {
  if (runs === null) return html`<p class="muted" aria-busy="true">${t("new_session.loading_runs")}</p>`;
  if (runs.error) return html`<p class="message error" role="alert">${errorText(runs.error)}</p>`;
  const simple = currentMode() === "simple";
  return html`<div class="ns-suggest">
    <p class="muted">${runs.runs.length === 0
      ? t(inOffice ? "new_session.office_chat_no_runs" : "new_session.no_runs_to_continue")
      : runs.resumable ? t(modeKey("new_session.open_run_to_continue")) : t("new_session.no_resumable_runs")}</p>
    <ul class="ns-run-list">
      ${runs.runs.map((run) => {
        const info = statusInfo(run);
        return html`<li key=${run.id}><a class="ns-card ns-run" href=${threadHref(run.id)} ...${helpFor("chat.runs")}>
          <span class="ns-card-name">${jobTitle(run)}${simple ? null
            : html` <span class="muted">· ${run.project_name}</span>`}</span>
          <span class=${"badge tone-" + info.tone}>${info.label}</span>
          <span class="ns-card-meta">${[fmtDate(run.created_at), ...(simple ? [] : [run.bundle, run.workflow_id])].filter(Boolean).join(" · ")}</span>
        </a></li>`;
      })}
    </ul>
    <${Help} topic="chat.runs" compact=${true} />
  </div>`;
}

// UX-T39: the four newest; the job of an office keeps its «Office · Area» when the office is not there any more.
const recentOf = (list) => list.slice(0, 4).map((run) => (String(run.bundle || "").includes("__") ? { ...run, display_name: jobTitle(run) } : run));

// GUI5-T27: «View all» opens «All conversations» (#sessions) in simple mode, where «Runs» is not shown; #runs in advanced.
function RecentConversations({ recent, simple }) {
  if (recent.error) return html`<p class="message error" role="alert">${errorText(recent.error)}</p>`;
  const runs = recent.runs || [];
  return html`<section class="ns-recent" aria-labelledby="ns-recent-title">
    <div class="ns-recent-head"><h2 id="ns-recent-title">${t("new_session.recent_conversations")}</h2>
      <a class="btn text" href=${routeHref(simple ? "sessions" : "runs")} ...${helpFor("chat.runs")}>${t("new_session.view_all_conversations")}</a>
      <${Help} topic="chat.runs" compact=${true} />
    </div>
    ${recent.runs === null
      ? html`<p class="muted small" role="status" aria-busy="true">${t("new_session.loading_runs")}</p>`
      : runs.length === 0
      ? html`<p class="muted small">${t("new_session.no_recent_conversations")}</p>`
      : html`<div class="ns-recent-grid">
        ${runs.map((run) => {
          const info = statusInfo(run);
          const ids = simple ? "" : [run.bundle, run.workflow_id].filter(Boolean).join(" · ");
          return html`<a key=${run.id} class="ns-recent-card" href=${threadHref(run.id)} ...${helpFor("chat.runs")}>
            <div class="ns-recent-card-head"><div><strong>${run.display_name || run.title || run.project_name || t("new_session.conversation")}</strong>
              ${ids && html`<div class="ns-card-meta">${ids}</div>`}</div>
              <span class="ns-recent-end"><span class=${"ns-recent-status tone-" + info.tone}>${info.label}</span>
                <span class="ns-recent-arrow" aria-hidden="true">→</span></span></div>
            <span class="sr-only">${t("new_session.continue_conversation")}</span>
          </a>`;
        })}
      </div>`}
  </section>`;
}

function QuestionCard({ question, n, total, disabled, onChoose }) {
  return html`<section class="ns-question" aria-label=${t("new_session.current_question")}>
    <p class="ns-q-count">${t("new_session.question_progress", { number: n, total, required: t(question.required ? "new_session.required" : "new_session.optional") })}</p>
    <p class="ns-q-label">${question.label}</p>
    ${question.description && html`<p id="ns-q-desc" class="ns-q-desc">${question.description}</p>`}
    ${question.example && html`<p id="ns-q-example" class="ns-q-example">${t("new_session.example")}: <span class="ns-example">${question.example}</span></p>`}
    ${question.kind === "choice" && html`<div class="ns-chips" role="group" aria-label=${t("new_session.options")}>
      ${question.choices.map((choice) => html`<button key=${choice} type="button" class="ns-chip" disabled=${disabled}
        ...${helpFor("chat.choice")} onClick=${() => onChoose(choice)}>${choice}</button>`)}
    </div>
    <${Help} topic="chat.choice" compact=${true} />`}
    <${Help} topic="chat.question" compact=${true} />
  </section>`;
}

function ConfirmCard({ conv, mock, state, busy, onLaunch, onEdit, onForm, boxRef }) {
  const { mode, setMode, sensitive, setSensitive, confirmReal, setConfirmReal, preview, previewError, previewing,
    routing, routingError, routingLoading, launchError, routingOverrides, setRoutingOverrides,
    fileToolsNotice, fileToolsMissing, privacyReason, localModelAvailable, localModelKnown, sensitiveLocked } = state;
  const office = state.office || null;           // OFA-T19: in an office the end of the summary says who does it and what is missing
  if (office && currentMode() === "simple") return html`<${OfficeSummary} title=${workflowTitle(conv.workflow)} office=${office} busy=${busy}
    error=${launchError} previewError=${previewError} refused=${office.refused} onLaunch=${onLaunch} onEdit=${onEdit} boxRef=${boxRef} />`;
  const byOther = Boolean(office?.byOther);      // an app or the person: neither the routes nor the way to run are theirs
  const cloudAllowed = state.cloudAllowed !== false;
  const blockers = [];
  if (!mock && !confirmReal) blockers.push(t("create_run.blocker_confirm_real"));
  if (fileToolsMissing) blockers.push(t("new_session.blocker_file_tools"));
  if (state.folderBlocked) blockers.push(t("new_session.blocker_folder_unavailable"));   // GUI5-T26
  const routingSteps = routing && Array.isArray(routing.steps) ? routing.steps : [];
  const changedRoutes = Object.entries(routingOverrides).filter(([, override]) => Object.keys(override).length > 0);
  if (previewing) blockers.push(t("new_session.blocker_wait_preferences"));
  if (previewError) blockers.push(t("new_session.blocker_fix_preview"));
  // UX-T39: «Ready» is only said when nothing is wrong, nothing is being checked and no box is missing.
  const ready = !launchError && !previewError && !previewing && (office ? office.start.ready : blockers.length === 0);
  const setRouteOverride = (step, field, value) => {
    setRoutingOverrides((current) => {
      const next = { ...current };
      const override = { ...(next[step.step_id] || {}) };
      if (!value) delete override[field];
      else override[field] = value;
      if (Object.keys(override).length) next[step.step_id] = override;
      else delete next[step.step_id];
      return next;
    });
  };
  return html`<section class="ns-confirm panel" aria-label=${t("new_session.summary_before_launch")} tabindex="-1" ref=${boxRef}>
    <p class="ns-confirm-title"><strong>${ready ? t("new_session.ready_to_launch", { workflow: workflowTitle(conv.workflow) }) : workflowTitle(conv.workflow)}</strong> ${cardOrigin(conv.workflow, currentMode()) && html`<span class="muted">· ${cardOrigin(conv.workflow, currentMode())}</span>`}</p>
    <${Help} topic="chat.confirm" />
    <dl class="ns-answers">
      <div class="ns-answer"><dt>${t("create_run.workflow_source")}</dt>
        <dd title=${conv.workflow.bundle || null}>${originLabel(conv.workflow)}</dd></div>
      ${answerRows(conv).filter((row) => !row.empty).map((row) => html`<div key=${row.key} class="ns-answer"><dt>${row.label}</dt>
        <dd>${row.empty ? html`<span class="muted">${t("new_session.no_answer")}</span>` : row.value}</dd></div>`)}
    </dl>
    ${byOther ? null : html`<section class="ns-routing" aria-label=${t("new_session.workflow_routing")}>
      <div class="ns-row"><strong>${t("new_session.expected_model_effort")}</strong><${Help} topic="chat.routing" compact=${true} /></div>
      ${routingLoading && html`<p class="muted small" role="status">${t("new_session.loading_expected_profile")}</p>`}
      ${routingError && html`<p class="message error" role="alert">${errorText(routingError)}</p>`}
      ${routing && routingSteps.length === 0 && html`<p class="muted small">${t("new_session.no_routing_steps")}</p>`}
      ${routingSteps.map((step) => html`<div key=${step.step_id} class="ns-routing-step">
        <span class="ns-card-name">${displayKnownStepId(step.step_id)}</span>
        ${step.status === "function" ? html`<p class="hint">${t("new_session.function_step", { name: step.function })}</p>` : html`
        <div class="ns-chips" role="group" aria-label=${t("new_session.step_settings", { step: displayKnownStepId(step.step_id) })}>
          ${[["mode", "new_session.mode", step.mode_options || []], ["profile_id", "new_session.profile", step.profile_options || []],
             ["level", "new_session.level", step.level_options || []]].map(([field, labelKey, options]) => {
            const label = t(labelKey);
            return html`
            <label class="ns-route-chip" key=${field}>${label}
              <select class="ns-chip" aria-label=${t("new_session.label_for_step", { label, step: displayKnownStepId(step.step_id) })}
                disabled=${busy || routingLoading || options.length === 0 || (field !== "profile_id" && !step.profile_id)} ...${helpFor("chat.routing")}
                value=${(routingOverrides[step.step_id] || {})[field] || ""}
                onChange=${(event) => setRouteOverride(step, field, event.target.value)}>
                <option value="">${t("new_session.workflow_default")}${step[field] ? " (" + step[field] + ")" : ""}</option>
                ${options.map((value) => html`<option key=${value} value=${value}>${field === "mode"
                  ? ({ supervised: t("new_session.mode_supervised"), automatic: t("new_session.mode_automatic"), single: t("new_session.mode_single") }[value] || value) : value}</option>`)}
              </select>
            </label>`;
          })}
          <label class="ns-route-chip">${t("new_session.model")}
            <select class="ns-chip" aria-label=${t("new_session.step_model", { step: displayKnownStepId(step.step_id) })} disabled=${busy || routingLoading ||
              !step.profile_id || officeModelOptions(step, routing, cloudAllowed).length === 0}
              ...${helpFor("chat.routing")} value=${officeModelValue(step, routingOverrides, routing, cloudAllowed)}
              onChange=${(event) => setRouteOverride(step, "model", event.target.value)}>
              <option value="">${t("new_session.default")}${officeModelOptions(step, routing, cloudAllowed).includes(step.model)
                ? " (" + displayKnownModel(step.model) + ")" : ""}</option>
              ${officeModelOptions(step, routing, cloudAllowed).map((model) => html`<option key=${model} value=${model}>${displayKnownModel(model)}</option>`)}
            </select>
          </label>
          <label class="ns-route-chip">${t("new_session.effort")}
            <select class="ns-chip" aria-label=${t("new_session.step_effort", { step: displayKnownStepId(step.step_id) })} disabled=${busy || routingLoading || !step.profile_id}
              ...${helpFor("chat.routing")} value=${routingOverrides[step.step_id] &&
                Object.prototype.hasOwnProperty.call(routingOverrides[step.step_id], "effort")
                ? routingOverrides[step.step_id].effort || "" : step.effort || ""}
              onChange=${(event) => setRouteOverride(step, "effort", event.target.value)}>
              <option value="">${t("new_session.default")}</option>
              ${(step.effort_options || []).map((effort) => html`<option key=${effort} value=${effort}>${effort}</option>`)}
            </select>
          </label>
        </div>
        `}
        ${step.status !== "function" && step.status !== "selected" && step.status !== "catalog_default" && html`<p class="hint">${t("new_session.router_reported", { reasons: (step.reason_codes || []).join(", ") || step.status })}</p>`}
      </div>`)}
    </section>`}
    <div class="two">
      ${byOther ? null : html`<div><label for="ns-mode">${t("create_run.execution_mode")}</label>
        <${Help} topic="create.mode" entry=${modeHelpEntry(mode)} />
        <select id="ns-mode" ...${helpFor("create.mode")} value=${mode} disabled=${busy || changedRoutes.length > 0} onChange=${(event) => setMode(event.target.value)}>
          ${officeExecutionModes(MODES, cloudAllowed).map((value) => html`<option key=${value} value=${value}>${t("create_run.execution_mode_" + value)}</option>`)}
        </select></div>`}
      <div class="check"><label><input type="checkbox" checked=${sensitive} disabled=${busy || changedRoutes.length > 0 || sensitiveLocked} ...${helpFor("create.sensitive")}
        onChange=${(event) => setSensitive(event.target.checked)} /> ${t("privacy.local_only")}</label>
        <${Help} topic="create.sensitive" />
        ${privacyReason && html`<p class="hint" role="status">${t(privacyReason)}</p>`}
        ${sensitiveLocked && localModelKnown && !localModelAvailable && html`<p class="hint" role="status">${t("privacy.no_local_model")}</p>`}</div>
    </div>
    ${!mock && !office && html`<div class="notice check"><label><input type="checkbox" checked=${confirmReal} disabled=${busy} ...${helpFor("create.confirm_real")}
      onChange=${(event) => setConfirmReal(event.target.checked)} /> ${t("create_run.confirm_real_text")}</label>
      <${Help} topic="create.confirm_real" /></div>`}
    <${PreviewPanel} preview=${preview} error=${previewError} loading=${previewing} />
    ${launchError && html`<${LaunchError} error=${launchError} refused=${office ? office.refused : START_REFUSED} />`}
    ${fileToolsNotice && fileToolsMissing && html`<p class="message error small" role="alert">${fileToolsNotice}</p>`}
    ${fileToolsNotice && !fileToolsMissing && html`<p class="hint" role="status">${fileToolsNotice}</p>`}
    ${!office && blockers.length > 0 && html`<p id="ns-blockers" class="hint" role="status">${t("new_session.blockers_summary", { blockers: blockers.join(" ") })}</p>`}
    ${!office && ready && html`<p class="hint" role="status">${t("new_session.launch_ready")}</p>`}
    ${changedRoutes.length > 0 && html`<button type="button" class="btn secondary" disabled=${busy} ...${helpFor("chat.routing")}
      onClick=${() => setRoutingOverrides({})}>${t("new_session.reset_routing")}</button>`}
    ${office ? html`<${OfficeStart} office=${office} busy=${busy} onLaunch=${onLaunch} onEdit=${onEdit} />` : html`<div class="actions">
      <button type="button" class="btn" disabled=${busy || blockers.length > 0} ...${helpFor("chat.launch", { also: "ns-blockers" })}
        onClick=${onLaunch}>${busy ? t("new_session.launching") : t("new_session.launch")}</button>
      <${Help} topic="chat.launch" compact=${true} />
      <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("chat.edit")} onClick=${onEdit}>${t("new_session.edit")}</button>
      <${Help} topic="chat.edit" compact=${true} />
    </div>`}
  </section>`;
}

// CUO-T06: limit notice with local reset time (or unknown) and up to 3 selection-only suggestion buttons.
// OFA-T17: in an office the text was sent and answered by its words, so the note that it stays in the box is not shown.
function LimitBanner({ notice, connections, busy, onSelectSuggestion, onKeepWriting, textStays = true }) {
  const view = notice && notice.text ? notice : buildLimitNotice(notice, connections);
  if (!view) return null;
  const resetTime = limitTimeText(view.resetsAt);
  const keepWriting = onKeepWriting || (() => document.getElementById("ns-composer-input")?.focus());
  return html`<div class="ns-msg ns-bot notice" role="status" aria-label=${t("new_session.limit_reached")}>
    <p>${view.text}</p>
    ${textStays && html`<p class="ns-limit-note">${t("new_session.limit_text_stays")}</p>`}
    <div class="ns-limit-actions">
      <button type="button" class="btn warn" disabled=${true} ...${helpFor("chat.limit_notice")}>
        ${resetTime ? t("new_session.return_at", { time: resetTime }) : t("new_session.return_when_reset")}</button>
      <${Help} topic="chat.limit_notice" compact=${true} />
      <button type="button" class="btn text" ...${helpFor("chat.composer")} onClick=${keepWriting}>
        ${t("new_session.keep_writing")}</button>
      <${Help} topic="chat.composer" compact=${true} />
      <a class="btn text" href=${routeHref("apps")} ...${helpFor("chat.connect_other")}>${t("new_session.apps_agents")}</a>
      <${Help} topic="chat.connect_other" compact=${true} />
    </div>
    ${view.suggestions.length > 0 && html`<div class="ns-chips" role="group" aria-label=${t("new_session.available_alternatives")}>
      ${view.suggestions.map((item) => html`<button key=${item.id} type="button" class="ns-chip" disabled=${busy}
        ...${helpFor("chat.limit_suggestion")} onClick=${() => onSelectSuggestion(item)}>${item.label}</button>`)}
    </div>
    <${Help} topic="chat.limit_suggestion" compact=${true} />`}
  </div>`;
}

// GUI5-T26: the «Folder» row of the box (option B: its own row above the context row). The person picks a folder in this
// PC's own folder window (the server's dialog, or the desktop app's when it offers one) and never types a path; the folders
// chosen before are read again when the list opens (GUI5-T27: the start screen reads them once for «Recent folders», and
// onList/onRemoved keep that list in step with this one). Agents only read a folder until the person confirms «Can edit» on this
// screen (a one-use approval, as «Activar»); going back to read only needs nothing. The warnings say the risks in plain words
// and never block; «Remove» takes a folder off the list and touches no file. The choice itself lives in NewSession.
const FOLDERS_PATH = "/gui/api/project-folders";
const folderPath = (id, action = "") => FOLDERS_PATH + "/" + encodeURIComponent(id) + (action ? "/" + action : "");
const approvalPath = (id, action) => "/gui/api/approvals/" + encodeURIComponent(id) + "/" + action;

// USO-T22: going back to read only does not reach a job already running, so the row says how many may keep editing and links
// to a few of their chats. `jobs` null means that the server could not read them; with none there is nothing to say.
const RUNNING_JOB_LINKS = 3;
function RunningJobs({ jobs }) {
  if (Array.isArray(jobs) && !jobs.length) return null;
  const count = Array.isArray(jobs) ? jobs.length : 0;
  const chats = (jobs || []).filter((job) => String(job.task_id).startsWith(EXECUTOR_TASK_PREFIX)).slice(0, RUNNING_JOB_LINKS);
  return html`<div class="ns-folder-running" role="status">
    <p>${t("new_session.folder_read_running_" + (count > 1 ? "many" : count === 1 ? "one" : "unknown"), { count })}</p>
    ${chats.map((job) => html`<a key=${job.task_id} href=${execThreadHref(job.task_id)} ...${helpFor("chat.folder")}>${job.title}</a>`)}
  </div>`;
}

function FolderBar({ token, folder, onFolder, running, onRunning, onList = null, onRemoved = null }) {
  const [open, setOpen] = useState(false);
  const [list, setList] = useState({ folders: null, error: null });
  const [busy, setBusy] = useState("");
  const [error, setError] = useState(null);
  const [ask, setAsk] = useState(null);                 // the write request whose note the person is reading
  // GUI5-T34: the warnings start folded on a phone and open on a desktop; what the person does with them is kept.
  const [warnOpen, setWarnOpen] = useState(() => !window.matchMedia?.("(max-width: 599.98px)")?.matches);
  const button = useRef(null);
  const chooseButton = useRef(null);
  const alive = useRef(true);
  useEffect(() => () => { alive.current = false; }, []);
  useEffect(() => { setAsk(null); }, [folder?.id]);   // a note belongs to the folder it was asked for
  const listReads = useRef(0);                         // GUI5-T81: the newest read of the list, as in NewSession
  const chosen = useRef(folder);
  chosen.current = folder;
  const run = async (kind, work) => {
    if (busy) return;
    setBusy(kind);
    setError(null);
    try { await work(); }
    catch (failure) { if (alive.current) setError(asError(failure)); }
    finally { if (alive.current) setBusy(""); }
  };
  const close = () => { setOpen(false); button.current?.focus(); };
  async function load() {
    const turn = ++listReads.current;
    setList((current) => ({ ...current, error: null }));
    try {
      const data = await apiGet(FOLDERS_PATH, token);
      if (!alive.current || turn !== listReads.current) return;
      const folders = Array.isArray(data?.folders) ? data.folders : [];
      setList({ folders, error: null });
      // GUI5-T81: while it was read the person chose another folder (or none), or changed what agents may do in this one. The
      // list is older than that, so it fills the menu and says nothing about the chosen folder.
      if (folder !== chosen.current) return;
      if (onList) onList(folders);
      // The chosen folder is shown as the list has it now (moved, unplugged or gone from the list).
      // GUI5-T62: the folder of the chat before (`note`) that is not in it stays, with its reason, until the person chooses.
      const now = folder ? folders.find((item) => item.id === folder.id) || null : null;
      if (folder && (now || !folder.note)) onFolder(now);
    } catch (failure) {
      if (alive.current && turn === listReads.current) setList((current) => ({ folders: current.folders || [], error: asError(failure) }));
    }
  }
  function toggle() {
    if (open) { setOpen(false); return; }
    setOpen(true);
    setError(null);
    load();
  }
  const choose = () => run("pick", async () => {
    const language = currentLanguage();
    const desktop = globalThis.multiagentDesktop;
    const result = desktop && typeof desktop.pickFolder === "function"
      ? await desktop.pickFolder({ language }) : await apiPost(FOLDERS_PATH + "/pick", token, { language });
    if (!alive.current || !result || result.cancelled || !result.folder) return;
    onFolder(result.folder);
    close();
  });
  const select = (item) => run("select", async () => {
    const data = await apiPatch(folderPath(item.id), token, { touch: true });
    if (!alive.current) return;
    onFolder(data?.folder || item);
    close();
  });
  const remove = (item) => run("remove", async () => {
    await apiPost(folderPath(item.id, "remove"), token, {});
    if (!alive.current) return;
    listReads.current += 1;   // GUI5-T81: a list asked for before still has this folder
    setList((current) => ({ ...current, folders: (current.folders || []).filter((row) => row.id !== item.id) }));
    if (onRemoved) onRemoved(item.id);
    if (folder?.id === item.id) onFolder(null);
    chooseButton.current?.focus();
  });
  const clear = () => { onFolder(null); setError(null); close(); };
  const askWrite = () => run("permission", async () => {
    const request = await apiPost(folderPath(folder.id, "permission/request"), token, {});
    if (alive.current) setAsk(request);
  });
  const confirmWrite = () => run("permission", async () => {
    const request = ask;
    setAsk(null);
    const challenge = await apiPost(approvalPath(request.approval_id, "challenge"), token, {});
    if (!challenge || typeof challenge.code !== "string" || !challenge.code) {
      throw new ApiError({ code: "invalid_state", details: { reason: "invalid_or_expired_code" } });
    }
    if (request.sha256 && challenge.sha256 && request.sha256 !== challenge.sha256) {
      throw new ApiError({ code: "invalid_state", details: { reason: "folder_changed" } });
    }
    await apiPost(approvalPath(request.approval_id, "decision"), token, { code: challenge.code, decision: "approve" });
    const data = await apiPatch(folderPath(folder.id, "permission"), token, { permission: "write", approval_id: request.approval_id });
    if (!alive.current) return;
    onRunning(null);
    onFolder(data?.folder || { ...folder, permission: "write" });
  });
  const setReadOnly = () => run("permission", async () => {
    setAsk(null);
    const data = await apiPatch(folderPath(folder.id, "permission"), token, { permission: "read" });
    if (!alive.current) return;
    onRunning({ folder: folder.id, jobs: Array.isArray(data?.running_jobs) ? data.running_jobs : null });
    onFolder(data?.folder || { ...folder, permission: "read" });
  });
  const name = folder ? folder.name || folder.path : "";
  const unavailable = Boolean(folder) && folder.available === false;
  const writing = folder?.permission === "write" && !unavailable;
  const warnings = folderWarningLines(folder);
  const shortLines = folderWarningShort(folder);
  const failure = error ? folderErrorText(error) || errorText(error) : "";
  const rows = list.folders || [];
  return html`<div class="ns-folder">
    ${warnings.length > 0 && html`<details class="ns-folder-warn" role="note" aria-label=${t("new_session.folder_warnings")}
      open=${warnOpen} onToggle=${(event) => setWarnOpen(Boolean(event.currentTarget.open))}>
      <summary><span class="ns-folder-warn-line">${warnings.length > 1
        ? t("new_session.folder_warnings_count", { count: warnings.length, first: shortLines[0] || "" }) : shortLines[0] || warnings[0]}</span></summary>
      ${warnings.map((line) => html`<p key=${line}>${line}</p>`)}</details>`}
    ${unavailable && html`<p class="ns-folder-unavailable" role="status">${folder.note || folderUnavailableText(folder)}</p>`}
    ${ask && folder && html`<div class="ns-folder-confirm" role="group" aria-label=${t("new_session.folder_write_title", { name })}>
      <p>${t("new_session.folder_write_note", { name })}</p>
      ${folderFrameworkRisk(ask) && html`<p><strong>${t("new_session.folder_write_framework_risk")}</strong></p>`}
      <div class="ns-folder-confirm-actions">
        <button type="button" class="btn warn" disabled=${Boolean(busy)} ...${helpFor("chat.folder")}
          onClick=${confirmWrite}>${t("new_session.folder_write_confirm", { name })}</button>
        <button type="button" class="btn secondary" disabled=${Boolean(busy)} ...${helpFor("chat.folder")}
          onClick=${() => setAsk(null)}>${t("new_session.folder_write_cancel")}</button>
      </div>
    </div>`}
    ${folder && running?.folder === folder.id && !ask && !writing && html`<${RunningJobs} jobs=${running.jobs} />`}
    ${failure && html`<p class="message error small ns-folder-error" role="alert">${failure}</p>`}
    <div class="ns-folder-bar" onKeyDown=${(event) => {
      // Esc closes the open list from anywhere in the row (an open help text closes first) and the focus goes back to the button.
      if (event.key === "Escape" && open && !event.defaultPrevented) { event.preventDefault(); close(); }
    }}>
      <div class="ns-folder-wrap">
        <button type="button" ref=${button} class="ns-folder-btn" title=${folder ? folder.path : null}
          aria-expanded=${open ? "true" : "false"} ...${helpFor("chat.folder")} onClick=${toggle}>
          <span class="ns-folder-btn-label">${folderButtonText(name ? folder : null)}</span>
          ${folder && html`<span class="sr-only">${folder.path}</span>`}
          <span class="ns-folder-chevron" aria-hidden="true"></span>
        </button>
        ${open && html`<div class="ns-folder-menu" role="group" aria-label=${t("new_session.folder_list_title")}>
          <p class="ns-folder-menu-title">${t("new_session.folder_list_title")}</p>
          ${list.folders === null && !list.error && html`<p class="muted small" role="status">${t("new_session.folder_list_loading")}</p>`}
          ${list.error && html`<p class="message error small" role="alert">${errorText(list.error)}</p>`}
          ${list.folders && rows.length === 0 && !list.error && html`<p class="muted small">${t("new_session.folder_list_empty")}</p>`}
          ${rows.length > 0 && html`<ul class="ns-folder-list">
            ${rows.map((item) => html`<li key=${item.id} class="ns-folder-row">
              <button type="button" class="ns-folder-pick" title=${item.path} aria-current=${folder?.id === item.id ? "true" : null}
                disabled=${Boolean(busy)} ...${helpFor("chat.folder")} onClick=${() => select(item)}>
                <span class="ns-folder-name">${item.name || item.path}</span>
                <span class="ns-folder-path">${item.path}</span>
                ${(item.available === false || item.permission === "write") && html`<span
                  class=${"ns-folder-badge" + (item.available === false ? "" : " write")}>${folderPermissionText(item)}</span>`}
              </button>
              <button type="button" class="ns-folder-remove" disabled=${Boolean(busy)}
                aria-label=${t("new_session.folder_remove_aria", { name: item.name || item.path })} ...${helpFor("chat.folder")}
                onClick=${() => remove(item)}>${t("new_session.folder_remove")}</button>
            </li>`)}
          </ul>`}
          <div class="ns-folder-menu-foot">
            ${folder && html`<button type="button" class="ns-folder-clear" disabled=${Boolean(busy)} ...${helpFor("chat.folder")}
              onClick=${clear}>${t("new_session.folder_clear")}</button>`}
            <button type="button" ref=${chooseButton} class="ns-folder-choose" disabled=${Boolean(busy)} ...${helpFor("chat.folder")}
              onClick=${choose}>${busy === "pick" ? t("new_session.folder_choosing") : t("new_session.folder_choose")}</button>
          </div>
        </div>`}
      </div>
      ${folder && (unavailable
        ? html`<span class="ns-perm-pill unavailable">${t("new_session.folder_unavailable")}</span>`
        : html`<button type="button" class=${"ns-perm-pill" + (writing ? " write" : "")} disabled=${Boolean(busy)}
            aria-label=${t(writing ? "new_session.folder_pill_write_aria" : "new_session.folder_pill_read_aria", { name })}
            ...${helpFor("chat.folder")} onClick=${writing ? setReadOnly : askWrite}>${folderPermissionText(folder)}</button>`)}
      <${Help} topic="chat.folder" compact=${true} />
    </div>
  </div>`;
}

// GUI5-T27: «Recent folders», the start screen of «New session» while no folder is chosen. One click resumes a folder: its
// office, area, project and mode come back (NewSession.resumeFolder) and no executor is chosen or turned on. A folder that
// cannot be reached is never chosen: the click only says why. «+ Choose folder…» opens the same folder window as the row.
// The full path is the card's title; the card shows it shortened, and in simple mode no id or internal key.
const RECENT_FOLDER_LIMIT = 4;

function RecentFolders({ list, offices, simple, busy, opening, notice, onResume, onChoose }) {
  const folders = (list.folders || []).slice(0, RECENT_FOLDER_LIMIT);
  return html`<section class="ns-folders" aria-labelledby="ns-folders-title">
    <div class="ns-folders-head"><h2 id="ns-folders-title">${t("new_session.recent_folders")}</h2>
      <span class="ns-folders-actions"><button type="button" class="btn text ns-folders-choose" disabled=${busy}
        ...${helpFor("chat.folder", { scope: "recent-folders" })} onClick=${onChoose}>${t("new_session.folder_choose")}</button>
      <${Help} topic="chat.folder" compact=${true} scope="recent-folders" /></span>
    </div>
    ${opening && html`<p class="muted small" role="status">${opening}</p>`}
    ${notice && html`<p class="ns-folders-note" role="status">${notice}</p>`}
    ${list.folders === null && !list.error
      ? html`<p class="muted small" role="status" aria-busy="true">${t("new_session.recent_folders_loading")}</p>`
      : list.error ? html`<p class="muted small">${t("new_session.recent_folders_failed")}</p>`
      : folders.length === 0 ? html`<p class="muted small">${t("new_session.recent_folders_empty")}</p>`
      : html`<div class="ns-folders-grid">${folders.map((item) => {
        const gone = item.available === false;
        const context = folderContextText(item, offices, simple);
        return html`<button key=${item.id} type="button" class=${"ns-folder-card" + (gone ? " unavailable" : "")} title=${item.path}
          disabled=${busy} ...${helpFor("chat.folder", { scope: "recent-folders" })} onClick=${() => onResume(item)}>
          <span class="ns-folder-card-head"><span class="ns-folder-card-name">${item.name || item.path}</span>
            <span class=${"ns-folder-card-badge" + (!gone && item.permission === "write" ? " write" : "")}>${folderPermissionText(item)}</span></span>
          <span class="ns-folder-card-path">${item.path}</span>
          ${context && html`<span class="ns-folder-card-meta">${context}</span>`}
          <span class="sr-only">${t("new_session.resume_folder")}</span>
        </button>`;
      })}</div>`}
  </section>`;
}

// GUI5-T27: «In <folder>» once a folder is chosen: the CLI sessions that ran in it (they open in «Sessions») and the runs of
// the framework linked to it (they open their thread). NewSession reads them (GET /gui/api/sessions?folder_id=<id>, CAR-T01)
// once per chosen folder, so moving to the folder's office does not read them again; reading changes nothing.
// GUI5-T32: «View folder tasks» next to the title opens #tasks/<folder id> (the task groups launched in this folder) when the
// tasks extension is there; it sits in this secondary line, never in the folder bar.
const FOLDER_SESSION_LIMIT = 6;

function FolderSessions({ folder, state }) {
  const current = state.folderId === folder.id ? state : { rows: null, error: null };
  const rows = current.rows || [];
  return html`<section class="ns-folders ns-folder-sessions" aria-labelledby="ns-folder-sessions-title">
    <div class="ns-folders-head"><h2 id="ns-folder-sessions-title" title=${folder.path}>${t("new_session.folder_sessions", { name: folder.name || folder.path })}</h2>
      <span class="ns-folders-actions">${isRegisteredView("tasks") && html`<a class="btn text ns-folders-tasks"
        href=${routeHref("tasks", folder.id)} title=${t("new_session.folder_tasks_title")}
        ...${helpFor("chat.folder_sessions", { scope: "folder-sessions" })}>${t("new_session.folder_tasks")}</a>`}
      <${Help} topic="chat.folder_sessions" compact=${true} scope="folder-sessions" /></span></div>
    ${current.rows === null
      ? html`<p class="muted small" role="status" aria-busy="true">${t("new_session.folder_sessions_loading")}</p>`
      : current.error ? html`<p class="muted small">${t("new_session.folder_sessions_failed")}</p>`
      : rows.length === 0 ? html`<p class="muted small">${t("new_session.folder_sessions_empty")}</p>`
      : html`<div class="ns-folders-grid">${rows.map((row) => {
        const info = sessionStatusInfo(row.status);
        return html`<a key=${row.id} class="ns-folder-session" href=${row.run ? threadHref(row.runId) : routeHref("sessions", row.id)}
          ...${helpFor("chat.folder_sessions", { scope: "folder-sessions" })}>
          <span class="ns-folder-session-title">${row.title}</span>
          <span class="ns-folder-session-meta">${[row.kind, info.label].filter(Boolean).join(" · ")}</span>
          <span class="sr-only">${t("new_session.open_folder_session")}</span>
        </a>`;
      })}</div>`}
  </section>`;
}

// UX-T09: the clean home page of simple mode. Under the box and its summary line: the first three STARTERS as secondary
// buttons (a press writes the text in the box and sends nothing), on a phone the three newest chats as rows, and every
// list of before (recent folders, the chosen folder's sessions, recent conversations) folded into one closed «Pick up
// something recent». Advanced mode keeps the lists where they were and the suggestions in «＋».
const SUGGESTION_COUNT = 3;
const PHONE_CHAT_COUNT = 3;
const PHONE_QUERY = "(max-width: 767.98px)";
const PHONE_READ_LIMIT = 20;

function Suggestions({ disabled, onPick }) {
  return html`<div class="ns-suggestions" role="group" aria-label=${t("new_session.suggestions")}>
    ${STARTERS.slice(0, SUGGESTION_COUNT).map((starter) => html`<button key=${starter.id} type="button" class="btn secondary ns-suggestion"
      disabled=${disabled} ...${helpFor("chat.starters", { scope: "suggestions" })} onClick=${() => onPick(starter)}>${starter.label}</button>`)}
    <${Help} topic="chat.starters" compact=${true} scope="suggestions" />
  </div>`;
}

function usePhone() {
  const read = () => { try { return window.matchMedia(PHONE_QUERY).matches; } catch (_) { return false; } };
  const [phone, setPhone] = useState(read);
  useEffect(() => {
    let list = null;
    try { list = window.matchMedia(PHONE_QUERY); } catch (_) { return undefined; }
    if (!list || typeof list.addEventListener !== "function") return undefined;
    const change = () => setPhone(read());
    list.addEventListener("change", change);
    return () => list.removeEventListener("change", change);
  }, []);
  return phone;
}

// The same rows as the bar's «Recientes» (launches, runs, app sessions), newest first: each opens its own chat.
// GUI5-T75: a chat that continued in another app is one row, the newest chat (which links to the old one); the cap counts what is left.
function PhoneChats({ token }) {
  const [read, setRead] = useState(null);
  useEffect(() => {
    let active = true;
    Promise.allSettled([
      apiGet("/gui/api/sessions?limit=" + PHONE_READ_LIMIT, token),
      apiGet("/gui/api/runs?limit=" + PHONE_READ_LIMIT, token),
      apiGet("/gui/api/executors/launches?limit=" + PHONE_READ_LIMIT, token),
      apiGet(CHAT_LINKS_PATH, token),
    ]).then(([sessions, runs, launches, links]) => {
      if (!active) return;
      setRead({ sessions: sessions.status === "fulfilled" ? sessions.value?.sessions : [],
        runs: runs.status === "fulfilled" && Array.isArray(runs.value) ? runs.value : [],
        launches: launches.status === "fulfilled" && Array.isArray(launches.value?.launches) ? launches.value.launches : [],
        links: (links.status === "fulfilled" && linksOf(links.value)) || [] });
    });
    return () => { active = false; };
  }, [token]);
  useJobs(read?.runs, token, PHONE_READ_LIMIT, (runs) => setRead((before) => ({ ...before, runs })));
  const items = read && latestFirst(oneRowPerChat([...sessionItems(read.sessions, { launches: read.launches }),
    ...runItems(read.runs, "simple"), ...launchItems(read.launches, [], read.links)])).slice(0, PHONE_CHAT_COUNT);
  if (!items || items.length === 0) return null;
  const now = Date.now();
  return html`<ul class="ns-phone-rows" aria-label=${t("new_session.recent_conversations")}>${items.map((item) => {
    const route = chatRoute(item);
    return html`<li key=${item.key}><a class="ns-phone-row" href=${routeHref(route[0], route[1])} title=${item.title}>
      <${StatusChip} status=${item.dot} labels=${item.dotLabels || "dot"} variant="dot" detail=${item.dotLabels ? "" : item.detail} />
      <span class="ns-phone-title">${item.title}</span>
      <span class="ns-phone-age">${item.word || relativeTime(item.updatedAt, now)}</span>
    </a></li>`;
  })}</ul>`;
}

function WelcomeAfter({ token, disabled, onPick, children }) {
  const phone = usePhone();
  return html`<div class="ns-welcome-after">
    <${Suggestions} disabled=${disabled} onPick=${onPick} />
    ${phone && html`<${PhoneChats} token=${token} />`}
    <details class="ns-resume"><summary>${t("new_session.resume_recent")}</summary>${children}</details>
  </div>`;
}

// GUI3-T06: the same task box is used by all three flows; its controls only choose or navigate.
// GUI5-T26: the «Folder» row comes first; while the chosen folder cannot be reached, nothing is sent from the box.
// GUI5-T30: a single session brings its own «↑» (sendControl, with its help in sendHelp): with a model it opens the review,
// never a run; with an executor it is the approval and launches (GUI5-T38), unless a reason asks to confirm first.
// UX-T04: the «?» of the box (the message, «＋», the model, «↑», then Back and Skip) sit in one row under it, in the order of their
// controls and shown only with help on; each control keeps its aria-describedby, and the «?» inside the «＋» menu stay in the menu.
// GUI5-T49: `suggestion` is the gray text of the empty box (its placeholder, and a line under it that the box is described by):
// Right arrow or Tab writes it, Enter then sends it like any text, and typing anything else takes it away. `extraMenu` are
// entries the chat adds to «＋» ([{id, label, run, disabled, topic}]), each with its help.
// OFA-T17: in an office nothing is above the box: `menuTop(close)` brings the office and the list of its areas into «＋», before
// the mode of the advanced mode, and `tag` is the area the person chose, inside the box.
function SessionBox({ task, onTask, onSubmit: submitTask, disabled, label, placeholder, rows = 2, mode, onMode,
  folderControl = null, folderBlocked = false,
  officeControl = null, modelControl, modelHelp = null, project, projects, onProject, onExecutor, onForm, error, describedBy = "", onBack, onSkip, inputRef,
  onStarter, showStarters = false, executorActive = false, maxLength, allowExecutor = true, allowForm = true,
  showProject = true, showSubmit = true, sendControl = null, sendHelp = null, hidden = false, resetKey = "", officeChosen = false,
  suggestion = "", suggestionHint = "", extraMenu = null, onClear = null, clearHint = "", menuTop = null, tag = null }) {
  // GUI5-T62: a folder that cannot be reached stops every message, not «/clear» where the box takes it (it sends nothing).
  const onSubmit = folderBlocked ? (value) => { if ((executorActive || onClear) && parseClearCommand(value)) submitTask(value); } : submitTask;
  // UX-T07: simple mode has no mode select (the office decides the mode), plain names in «＋», and the board project only
  // with an office chosen (only the Coordinator uses it).
  const simpleBox = currentMode() === "simple";
  const [menuOpen, setMenuOpen] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [overLimit, setOverLimit] = useState(false);
  const textarea = useRef(null);
  const menuButton = useRef(null);
  const menuBox = useRef(null);
  const lastResetKey = useRef(resetKey);
  const projectAvailable = showProject && projects.length > 0 && (!simpleBox || officeChosen);
  const formAvailable = allowForm && plusMenuEntries(currentMode()).includes("form");
  // UX-T09: in simple mode the suggestions sit under the box, so «＋» does not list them again.
  const plusStarters = showStarters && !simpleBox;
  const extras = (Array.isArray(extraMenu) ? extraMenu : []).map((entry) => ({ topic: "chat.box_menu", ...entry }));
  const menuAvailable = Boolean(menuTop) || allowExecutor || formAvailable || plusStarters || projectAvailable || extras.length > 0;
  // UX-T34: «/» shows the one command of a chat; Enter, «↑» or a click on it run it. A folder that is gone does not stop it.
  const command = onClear && !disabled ? slashCommand(task) : "";
  const runOrSend = (value) => onSubmit(command || value);
  const ghost = suggestion && !task && !disabled ? suggestion : "";
  useEffect(() => {
    const box = textarea.current;
    if (!box) return;
    const line = typeof getComputedStyle === "function" ? Number.parseFloat(getComputedStyle(box).lineHeight) || 24 : 24;
    const limit = Math.min(line * 8 + 8, (window.innerHeight || 720) * .4);
    setOverLimit(box.scrollHeight > limit + 1);
  }, [task, expanded]);
  useEffect(() => { if (hidden || !menuAvailable) setMenuOpen(false); }, [hidden, menuAvailable]);
  // GUI5-T37: the open «＋» menu also closes with a press outside it and its button (the same pattern as SinglePicker).
  useEffect(() => {
    if (!menuOpen || typeof document === "undefined" || typeof document.addEventListener !== "function") return undefined;
    const outside = (event) => {
      const target = event.target;
      if (menuButton.current?.contains?.(target) || menuBox.current?.contains?.(target)) return;
      setMenuOpen(false);
    };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [menuOpen]);
  useEffect(() => {
    if (lastResetKey.current === resetKey) return;
    lastResetKey.current = resetKey;
    setMenuOpen(false);
  }, [resetKey]);
  const modeSelect = !simpleBox && html`<div class="ns-box-select ns-mode-select"><label class="sr-only" for="ns-mode-select">${t("new_session.mode")}</label><select id="ns-mode-select" aria-label=${t("new_session.session_mode")} value=${mode} ...${helpFor("chat.session_mode")}
        onChange=${(event) => onMode(event.target.value)}><option value="orchestrator">${t(modeKey("new_session.coordinator_mode"))}</option>
        <option value="single">${t("new_session.single_session")}</option></select><${Help} topic="chat.session_mode" compact=${true} /></div>`;
  return html`<div class="ns-composer-shell" hidden=${hidden}>
    ${folderControl}
    ${!menuTop && html`<div class="ns-composer-context">
      ${officeControl}
      ${modeSelect}
    </div>`}
    <form class="ns-composer" hidden=${hidden} onSubmit=${(event) => { event.preventDefault(); runOrSend(task); }} aria-busy=${disabled ? "true" : "false"}>
    <div class="ns-composer-head"><label class="sr-only" for="ns-composer-input">${label}</label></div>
    ${tag}
    ${command && html`<button type="button" class="ns-slash" ...${helpFor("chat.composer")} onClick=${() => { textarea.current?.focus?.({ preventScroll: true }); onSubmit(command); }}>
      <strong>${command}</strong> <span>${clearHint || t("chat_switch.clear_command")}</span></button>`}
    <textarea id="ns-composer-input" ref=${(node) => { textarea.current = node; if (inputRef) inputRef.current = node; }}
      class=${expanded ? "ns-composer-expanded" : ""} rows=${2} maxlength=${maxLength} value=${task} placeholder=${ghost || placeholder} disabled=${disabled}
      data-suggestion=${ghost || null}
      aria-invalid=${error ? "true" : null} ...${helpFor("chat.composer", { also: [describedBy, ghost ? "ns-composer-suggestion" : "", error ? "ns-composer-error" : ""].filter(Boolean).join(" ") })}
      onInput=${(event) => { setMenuOpen(false); onTask(event.target.value); }} onKeyDown=${(event) => {
        if (ghost && !event.currentTarget.value && !event.shiftKey && !event.isComposing && (event.key === "ArrowRight" || event.key === "Tab")) {
          event.preventDefault(); onTask(ghost); return;
        }
        if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
          event.preventDefault(); if (!event.repeat) runOrSend(event.currentTarget.value);
        }
      }}></textarea>
    ${overLimit && !expanded && html`<button type="button" class="ns-composer-expand"
      title=${t("new_session.composer_expand_help")} ...${helpFor("chat.composer")} onClick=${() => setExpanded(true)}>${t("new_session.composer_expand")}</button>`}
    ${ghost && html`<p id="ns-composer-suggestion" class="ns-suggestion-hint">${suggestionHint || t("new_session.decision_hint", { text: ghost })}</p>`}
    ${error && html`<p id="ns-composer-error" class="field-error" role="alert">${error}</p>`}
    <div class="ns-box-controls">
      <div class="ns-control-slot ns-plus-slot" hidden=${!menuAvailable} onKeyDown=${(event) => {
        // Esc anywhere in the slot closes the open menu too (an open help text closes first and prevents the default).
        if (event.key === "Escape" && menuOpen && !event.defaultPrevented) { event.preventDefault(); setMenuOpen(false); menuButton.current?.focus(); }
      }}>
        <div class="ns-plus-wrap" hidden=${!menuAvailable} onfocusout=${(event) => {
        // Focus moving to something outside «＋» and its menu closes the menu (a null target, as on a window blur, does not).
        const next = event.relatedTarget;
        if (menuOpen && next && !event.currentTarget.contains?.(next)) setMenuOpen(false);
      }} onKeyDown=${(event) => {
        // Esc closes the menu from «＋» as well as from inside it, and the focus goes back to «＋».
        if (event.key === "Escape" && menuOpen && !event.defaultPrevented) { event.preventDefault(); setMenuOpen(false); menuButton.current?.focus(); }
      }}><button type="button" ref=${menuButton} class="ns-plus" aria-label=${t("new_session.more_options")} aria-expanded=${menuOpen ? "true" : "false"}
        title=${menuTop ? t("new_session.more_options") : null} ...${helpFor("chat.box_menu")} onClick=${() => setMenuOpen(!menuOpen)}><span aria-hidden="true">＋</span></button>
        ${menuOpen && menuAvailable && html`<div class="ns-plus-menu" ref=${menuBox} role="group" aria-label=${t("new_session.more_options")}>
          ${menuTop && menuTop(() => setMenuOpen(false))}
          ${menuTop && modeSelect}
          ${extras.map((entry) => html`<button key=${entry.id} type="button" disabled=${Boolean(entry.disabled)} ...${helpFor(entry.topic, { scope: "decision-" + entry.id })}
            onClick=${() => { setMenuOpen(false); entry.run(); }}>${entry.label}</button>
          <${Help} topic=${entry.topic} compact=${true} scope=${"decision-" + entry.id} />`)}
          ${allowExecutor && html`<button type="button" disabled=${executorActive && !simpleBox} ...${helpFor("chat.executor_launch")}
            onClick=${() => { setMenuOpen(false); onExecutor(); }}>${simpleBox
              ? t(executorActive ? "new_session.use_model_instead" : "new_session.use_app_instead") : t("new_session.use_executor")}</button>
          <${Help} topic="chat.executor_launch" compact=${true} />`}
          ${formAvailable && html`<button type="button" ...${helpFor("chat.form")} onClick=${() => { setMenuOpen(false); onForm(); }}>${t(simpleBox ? "new_session.fill_form" : "new_session.view_as_form")}</button>
            <${Help} topic="chat.form" compact=${true} />`}
          ${plusStarters && STARTERS.map((starter) => html`<button key=${starter.id} type="button" disabled=${disabled}
            ...${helpFor("chat.starters")} onClick=${() => { setMenuOpen(false); onStarter(starter); }}>${starter.label}</button>`)}
          ${plusStarters && html`<${Help} topic="chat.starters" compact=${true} />`}
          ${projectAvailable && html`<div class="ns-box-select ns-project-select"><label class="sr-only" for="ns-project-select">${t(simpleBox ? "new_session.board_project" : "new_session.project")}</label><select id="ns-project-select" aria-label=${t(simpleBox ? "new_session.board_project" : "new_session.project")} value=${executorActive ? "" : project} disabled=${executorActive}
            ...${helpFor("chat.project_select")} onChange=${(event) => onProject(event.target.value)}>
            <option value="">${executorActive ? t("new_session.not_for_executor") : project && !officeChosen ? t("new_session.choose_on_confirm") : t(simpleBox ? "new_session.board_project" : "new_session.project")}</option>
            ${projects.map((name) => html`<option key=${name} value=${name}>${name}</option>`)}</select>
            <${Help} topic="chat.project_select" compact=${true} /></div>`}
        </div>`}
        </div>
      </div>
      ${modelControl && html`<div class="ns-control-slot ns-model-slot">${modelControl}</div>`}
      ${showSubmit && html`<div class="ns-control-slot ns-send-slot">
        ${sendControl || html`<${ComposerSendButton} type="submit" disabled=${disabled || folderBlocked} label=${t("new_session.send")} topic="chat.send" />`}</div>`}
    </div>
    ${(onBack || onSkip) && html`<div class="ns-composer-row">
      ${onBack && html`<button type="button" class="btn secondary" disabled=${disabled} ...${helpFor("chat.back")} onClick=${onBack}>${t("new_session.previous_question")}</button>`}
      ${onSkip && html`<button type="button" class="btn secondary" disabled=${disabled} ...${helpFor("chat.skip")} onClick=${onSkip}>${t("new_session.skip")}</button>`}
    </div>`}
    </form>
    <div class="ns-composer-help">
      <${Help} topic="chat.composer" compact=${true} />
      ${menuAvailable && html`<${Help} topic="chat.box_menu" compact=${true} />`}
      ${modelControl && modelHelp}
      ${showSubmit && (sendHelp || html`<${Help} topic="chat.send" compact=${true} />`)}
      ${onBack && html`<${Help} topic="chat.back" compact=${true} />`}
      ${onSkip && html`<${Help} topic="chat.skip" compact=${true} />`}
    </div>
  </div>`;
}

// GUI5-T30: the mark above the welcome title, shared by the Coordinator and both single sessions.
function HomeMark() {
  return html`<svg class="ns-home-mark" viewBox="0 0 80 80" role="img" aria-label=${t("new_session.logo")}>
    <circle cx="40" cy="40" r="26" fill="none" stroke="currentColor" stroke-width="1.5" />
    <circle cx="40" cy="40" r="8" fill="none" stroke="currentColor" stroke-width="1.5" />
    <path d="M40 14v18M40 48v18M14 40h18M48 40h18" fill="none" stroke="currentColor" stroke-width="1.5" />
  </svg>`;
}

// GUI5-T30: the pill of a single session (as the Coordinator's model pill): one button in the bar that opens a popover with
// every choice and its status. The popover content is always drawn (hidden while closed), so its controls keep their ids;
// Esc closes it and gives the focus back to the pill, and a click outside closes it.
// GUI5-T36: onOpen runs just before it opens (the executor menu starts fresh each time) and ownFocus leaves the first focus
// to the content; content(close, open) also says whether the popover is open.
// OFA-T19: `help` is the topic of the pill when it is not the one of a single session.
function SinglePicker({ kind, id, popoverId, label, text, title = undefined, disabled = false, content, onOpen = null, ownFocus = false, openRequest = false, help = null }) {
  const [open, setOpen] = useState(false);
  const trigger = useRef(null);
  const popover = useRef(null);
  const close = (focus = false) => { setOpen(false); if (focus) trigger.current?.focus?.(); };
  useEffect(() => {
    if (!open) return undefined;
    const box = popover.current;
    if (!ownFocus && box && typeof box.querySelector === "function") {
      box.querySelector(".ns-auto-option:not(:disabled), input:not(:disabled), select:not(:disabled)")?.focus?.();
    }
    if (typeof document === "undefined" || typeof document.addEventListener !== "function") return undefined;
    const outside = (event) => {
      const target = event.target;
      if (trigger.current?.contains?.(target) || popover.current?.contains?.(target)) return;
      setOpen(false);
    };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [open]);
  useEffect(() => { if (openRequest) { onOpen?.(); setOpen(true); } }, [openRequest]);   // GUI5-T64: asked from outside; onOpen takes the request back
  return html`<div class="ns-picker-slot ns-single-picker"><div class="ns-model-select">
    <button type="button" id=${id} ref=${trigger} class="ns-auto-trigger" title=${title} disabled=${disabled}
      aria-haspopup="dialog" aria-expanded=${open ? "true" : "false"} aria-controls=${popoverId}
      ...${help ?? (kind === "executor" ? helpFor("chat.executor_launch", { scope: "picker" }) : helpFor("chat.single_model"))}
      onClick=${() => { if (!open && onOpen) onOpen(); setOpen(!open); }}>${text}</button>
    <div id=${popoverId} ref=${popover} class="ns-auto-popover popover-surface" role="dialog" aria-label=${label} hidden=${!open}
      onKeyDown=${(event) => {
        if (event.key !== "Escape" || event.defaultPrevented) return;
        event.preventDefault();
        close(true);
      }}>${content(close, open)}</div>
  </div></div>`;
}

// GUI5-T30: «Where» under the box of both single sessions, as in the Coordinator.
// GUI5-T38: with an executor, `summary` is what a send approves, on one line. Where it does not fit (a phone) it is cut with
// «…»; its title and the accessible name keep the whole line.
function SingleWhere({ project, folder, folderText, mock, summary = "" }) {
  return html`<div class="ns-where" role="status" aria-label=${summary ? t("new_session.where") + ": " + summary : t("new_session.where")}>
      ${summary ? html`<span class="ns-where-line" title=${summary}><strong>${t("new_session.where")}:</strong> ${summary}</span>` : html`
      <span><strong>${t("new_session.where")}:</strong> ${project || t("new_session.no_office")}</span>
      ${folder && html`<span class="ns-where-separator" aria-hidden="true"></span>
      <span title=${folder.path}>${folderText}</span>`}`}
      ${mock && html`<span class="ns-where-separator" aria-hidden="true"></span>
      <span>${t("new_session.test_run_no_cost")}</span>`}
    </div>`;
}

// SES-T03: one task, one catalog model, then the same run thread as every workflow.
// GUI5-T30: the screen has the Coordinator's shape: a centered welcome (title, mark, recent folders and conversations) while
// nothing is sent, the box at the foot with «＋», the model pill and «↑», and «Where» under it. «↑» or Enter shows the task as
// the person's message and the review card above the box; only that card's «Launch» creates the run.
export function SingleSession({
  token, mock, connections, task, onTaskChange, project, projects, onProject, onMode, onForm,
  initialProvider = "", onSwitchExecutor = null, officeControl = null, folder = null, folderControl = null,
  onLaunched = null,   // GUI5-T27: the folder keeps the context this launch used
  notices = null, start = null, followUp = null,   // GUI5-T30: NewSession's notices, welcome lists and follow-up note
  noApp = false,   // UX-T07: no app is active, so this screen says where to activate one (the person does it)
  onRenew = null,   // USO-T18: the menu opened: ask for the quota again
}) {
  const folderBlocked = Boolean(folder) && folder.available === false;   // GUI5-T26
  const [model, setModel] = useState("");
  const [catalogPreview, setCatalogPreview] = useState(null);
  const [preview, setPreview] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [confirmReal, setConfirmReal] = useState(false);
  const [confirmCloud, setConfirmCloud] = useState(false);
  const [ready, setReady] = useState(false);
  const attempt = useRef({ fingerprint: "", key: "" });
  useEffect(() => {
    let active = true;
    Promise.all(["local", "cloud"].map((execution_mode) => apiPost(SINGLE_PREVIEW_PATH, token, {
      workflow_id: "ask_once", bundle: null, inputs: { task: "Vista previa" }, execution_mode,
    }))).then(([local, cloud]) => {
      if (!active) return;
      const cloudSteps = cloud.routing.steps;
      setCatalogPreview({
        ...local.routing,
        steps: local.routing.steps.map((step) => ({
          ...step,
          model_options: [...new Set([
            ...step.model_options,
            ...(cloudSteps.find((item) => item.step_id === step.step_id)?.model_options || []),
          ])],
        })),
      });
    },
      (failure) => { if (active) setError(asError(failure)); });
    return () => { active = false; };
  }, [token]);
  const choices = singleSessionModels(connections, catalogPreview);
  useLayoutEffect(() => {   // CI-T16: at once, as the first app of SingleExecutorSession: never over a model the person just chose
    if (!initialProvider || model) return;
    const hit = choices.find((choice) => choice.provider === initialProvider && choice.models.length > 0);
    if (hit) setModel(hit.models[0].id);
  }, [initialProvider, choices, model]);
  const cloudSelected = choices.some((choice) => choice.provider !== "ollama" &&
    choice.models.some((item) => item.id === model));
  const selected = choices.some((choice) => choice.models.some((item) => item.id === model));
  const activeLimit = error?.details?.limit || choices.find((choice) => choice.limit)?.limit || null;
  const updateTask = (value) => {
    onTaskChange(value);
  };
  const selectSuggestion = (item) => {
    const next = selectSingleModelSuggestion(item, choices, task);
    if (next.target === "single-executor") {
      if (onSwitchExecutor) onSwitchExecutor(next.executorId, next.task);
      return;
    }
    if (next.model) {
      setModel(next.model);
      setConfirmCloud(false);
      edit();
    }
  };
  const clear = () => { onTaskChange(""); setConfirmReal(false); setConfirmCloud(false); edit(); };
  const check = async (value) => {
    if (!ready && !busy && parseClearCommand(typeof value === "string" ? value : task)) { clear(); return; }   // UX-T34: as in every chat
    if (ready || !task.trim() || !selected || busy || folderBlocked) return;   // a second «↑» or Enter never launches
    setBusy(true); setError(null);
    try {
      const body = singleSessionBody(task, model, false, project);
      const { project_name, ...previewBody } = body;
      const result = await apiPost(SINGLE_PREVIEW_PATH, token, previewBody);
      setPreview(result); setReady(true);
    } catch (failure) { setError(asError(failure)); }
    finally { setBusy(false); }
  };
  const launch = async () => {
    if (!ready || !preview || !selected || busy || folderBlocked || (!mock && !confirmReal) || (cloudSelected && !confirmCloud)) return;
    setBusy(true); setError(null);
    try {
      // GUI5-T26: the run is linked to the chosen folder (the preview takes no folder).
      const body = withFolder(singleSessionBody(task, model, cloudSelected && confirmCloud, project), folder);
      const fingerprint = JSON.stringify(body);
      if (attempt.current.fingerprint !== fingerprint) attempt.current = { fingerprint, key: newKey() };
      const run = await apiPost(SINGLE_RUN_PATH, token, {
        ...body, idempotency_key: attempt.current.key,
      });
      attempt.current = { fingerprint: "", key: "" };
      if (onLaunched) onLaunched();
      onTaskChange("");
      keepText(newChatKey(), "");                    // UX-T34: it was sent, so «New chat» opens empty the next time
      location.hash = threadHref(run.id);
    } catch (failure) { setError(asError(failure)); setBusy(false); }
  };
  const edit = () => { setReady(false); setPreview(null); setError(null); };
  const simple = currentMode() === "simple";
  const picker = buildModelPicker(connections);
  const disconnectedCount = picker.disconnected.length;
  const chosen = choices.find((choice) => choice.models.some((item) => item.id === model)) || null;
  // One name for a choice in the pill, the popover and the select: «Gemini · cloud_fast» (only the app when it has no model).
  const choiceLabel = (choice, id = "") => connectionLabel(choice.provider) + (id ? " · " + displayKnownModel(id) : "");
  const pillText = chosen ? choiceLabel(chosen, model)
    : catalogPreview && !choices.some((choice) => choice.models.length) ? t("model_picker.connect_model") : t("model_picker.choose_model");
  const statusOf = (choice) => [choice.status, choice.quotaNote, choice.reason].filter(Boolean).join(" · ");
  const modelGroups = [["local_pc", choices.filter((choice) => choice.provider === "ollama")],
    ["cloud_services", choices.filter((choice) => choice.provider !== "ollama")]];
  const executors = onSwitchExecutor ? picker.executors : [];
  const offApps = picker.disconnected.filter((item) => item.kind === "executor" && !item.limited);   // UX-T08: last, with a link and nothing else
  const chooseModel = (id, close) => { setModel(id); setConfirmCloud(false); edit(); close(true); };
  const modelControl = html`<${SinglePicker} kind="model" id="ns-single-model-trigger" popoverId="ns-single-popover"
    label=${t("new_session.single_session_model")} text=${pillText} onOpen=${onRenew} content=${(close) => html`<div class="ns-picker-menu">
    <div class="ns-picker-list-col" onKeyDown=${pickerListKeys}>
    ${executors.length > 0 && html`<section class="ns-auto-group"><h3>${t("model_picker.apps_pc")}</h3>
      ${executors.map((item) => html`<button type="button" key=${item.id} class="ns-auto-option" ...${helpFor("chat.single_model")}
        onClick=${() => { close(); onSwitchExecutor(item.id, task); }}>
        <span><strong>${item.label}</strong><small>${t("new_session.use_executor")}</small></span>
        <span class="ns-auto-quota">${item.quota[0] || t("model_picker.ready")}</span>
      </button>`)}
    </section>`}
    ${modelGroups.map(([group, items]) => items.length > 0 && html`<section key=${group} class="ns-auto-group"><h3>${t("model_picker." + group)}</h3>
      ${items.map((choice) => choice.models.length
        ? choice.models.map((item) => html`<button type="button" key=${item.id} class="ns-auto-option"
          aria-current=${item.id === model ? "true" : null} ...${helpFor("chat.single_model")} onClick=${() => chooseModel(item.id, close)}>
          <span><strong>${choiceLabel(choice, item.id)}</strong>${statusOf(choice) && html`<small>${statusOf(choice)}</small>`}</span>
        </button>`)
        : html`<button type="button" key=${choice.provider} class="ns-auto-option" disabled=${true} ...${helpFor("chat.single_model")}>
          <span><strong>${choiceLabel(choice)}</strong><small>${statusOf(choice) || t("model_picker.not_connected")}</small></span>
        </button>`)}
    </section>`)}
    ${offApps.length > 0 && html`<section class="ns-auto-group"><h3>${t("model_picker.disconnected", { count: offApps.length })}</h3>
      ${offApps.map((item) => html`<button type="button" key=${item.id} class="ns-auto-connect" ...${helpFor("chat.connect_other")}
        onClick=${() => { close(); location.hash = routeHref("apps"); }}>
        <span><strong>${item.label}</strong><small>${item.reason || t("model_picker.not_connected")}</small></span>
        <span>${t("model_picker.connect_in_apps")}</span>
      </button>`)}
    </section>`}
    <div class="ns-box-select ns-single-model-select"><label class="sr-only" for="ns-single-model">${t("new_session.model")}</label><select id="ns-single-model" aria-label=${t("new_session.single_session_model")} value=${model}
      ...${helpFor("chat.single_model")} onChange=${(event) => {
        if (event.target.value === "connect") { location.hash = routeHref("apps"); return; }
        setModel(event.target.value); setConfirmCloud(false); edit();
      }}><option value="">${choices.some((choice) => choice.models.length) ? t("model_picker.choose_model") : t("model_picker.connect_model")}</option>
      ${choices.map((choice) => choice.models.map((item) => html`<option key=${item.id} value=${item.id}>${choiceLabel(choice, item.id)}</option>`))}
      <option value="connect">${t("model_picker.connect_another", { count: disconnectedCount })}</option></select>
    </div>
    <div class="ns-picker-details">
      <section class="ns-single-model-details" aria-label=${t("new_session.model_status")}>
        ${!catalogPreview && !error && html`<p role="status">${t("new_session.loading_system_models")}</p>`}
        ${choices.map((choice) => html`<p key=${choice.provider} class="muted small">${connectionLabel(choice.provider)}${choice.status ? " · " + choice.status : ""}
          ${choice.quotaNote ? " · " + choice.quotaNote : ""}${choice.reason ? " · " + choice.reason : ""}</p>`)}
        ${catalogPreview && choices.length === 0 && html`<p role="status">${t("new_session.no_connected_providers")}</p>`}
        <p class="muted small ns-row">${t("new_session.provider_status")} <${Help} topic="chat.connection_checks" compact=${true} /></p>
      </section>
      <div class="ns-row"><button type="button" class="ns-auto-connect" ...${helpFor("chat.connect_other")}
        onClick=${() => { close(); location.hash = routeHref("apps"); }}>
        <span><strong>${t("model_picker.connect_another", { count: disconnectedCount })}</strong></span><span>${t("model_picker.apps_agents_link")}</span>
      </button><${Help} topic="chat.connect_other" compact=${true} /></div>
    </div></div></div>`} />`;
  const welcome = !ready;
  return html`<div class=${"ns ns-single" + (welcome ? " ns-welcome" : "")}>
    <div class="ns-intro">${simple
      ? html`<h2 class="ns-title">${t("new_session.single_session")}</h2>`
      : html`<h3 class="ns-title">${t("new_session.single_session")}</h3>`}
      ${welcome && html`<${HomeMark} />`}
      <p class=${simple ? "sr-only" : "ns-lead"}>${t("new_session.single_session_system_lead")}</p>
    </div>
    ${notices}
    ${simple && noApp && html`<p class="muted small ns-no-app" role="status"><a href=${routeHref("apps")}>${t("new_session.activate_an_app")}</a></p>`}
    ${welcome && start}
    ${ready && html`<${Messages} messages=${[{ id: "task", role: "user", text: task }]} />`}
    <${LimitBanner} notice=${activeLimit} connections=${connections} busy=${busy} onSelectSuggestion=${selectSuggestion} />
    ${error && html`<${LaunchError} error=${error} refused=${START_REFUSED} />`}
    ${ready && html`<section class="ns-confirm panel" aria-label=${t("new_session.summary_before_launch")}>
      <p><strong>${t("new_session.model")}:</strong> ${displayKnownModel(model)}</p><p><strong>${t("new_session.project")}:</strong> ${project || t("new_session.single_session")}</p>
      ${folder && html`<p title=${folder.path}><strong>${t("new_session.folder")}:</strong> ${folder.name || folder.path} (${folderLinkText(folder)})</p>`}
      <p><strong>${t("new_session.task")}:</strong> ${task}</p>
      <${PreviewPanel} preview=${preview} error=${null} loading=${false} headingLevel=${currentMode() === "simple" ? 3 : 4} />
      ${cloudSelected && html`<label class="check"><input type="checkbox" checked=${confirmCloud}
        ...${helpFor("chat.cloud_confirm")} onChange=${(event) => setConfirmCloud(event.target.checked)} />
        ${t("new_session.confirm_cloud_task")}</label><${Help} topic="chat.cloud_confirm" compact=${true} />`}
      ${!mock && html`<label class="check"><input type="checkbox" checked=${confirmReal}
        ...${helpFor("create.confirm_real")} onChange=${(event) => setConfirmReal(event.target.checked)} />
        ${t("new_session.confirm_real_single")}</label>`}
      ${!error && !busy && !folderBlocked && html`<p class="muted small" role="status">${(!mock && !confirmReal) || (cloudSelected && !confirmCloud)
        ? t("new_session.blockers_summary", { blockers: t("new_session.office_start_confirm_first") }) : t("new_session.launch_ready")}</p>`}
      <button type="button" class="btn" disabled=${busy || !selected || folderBlocked || (!mock && !confirmReal) || (cloudSelected && !confirmCloud)}
        ...${helpFor("chat.launch")} onClick=${launch}>${busy ? t("new_session.launching") : t("new_session.launch")}</button>
      <${Help} topic="chat.launch" compact=${true} />
      <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("chat.edit")} onClick=${edit}>${t("new_session.edit")}</button>
      <${Help} topic="chat.edit" compact=${true} />
    </section>`}
    <${SessionBox} task=${task} onTask=${(value) => { updateTask(value); edit(); }} onSubmit=${check}
      disabled=${ready || busy} label=${t("new_session.task")} placeholder=${t("new_session.task_placeholder")} rows=${5} mode="single" onMode=${onMode}
      folderControl=${folderControl} folderBlocked=${folderBlocked}
      officeControl=${officeControl} modelControl=${modelControl} modelHelp=${html`<${Help} topic="chat.single_model" compact=${true} />`}
      project=${project} projects=${projects} onProject=${onProject}
      onExecutor=${() => onSwitchExecutor("", task)} onForm=${onForm} showProject=${projects.length > 0}
      allowExecutor=${!(simple && noApp)} onClear=${clear} clearHint=${t("chat_switch.clear_command_here")}
      sendControl=${html`<${ComposerSendButton} type="submit" disabled=${ready || busy || !task.trim() || !selected || folderBlocked}
        label=${t("new_session.review_and_launch")} topic="chat.single_task" />`}
      sendHelp=${html`<${Help} topic="chat.single_task" compact=${true} />`} />
    <${SingleWhere} project=${project} folder=${folder} folderText=${folderWhereText(folder)} mock=${mock} />
    ${welcome && followUp}
    ${mock && !simple && html`<p class="muted small ns-mock-note">${t("new_session.mock_note")}</p>`}
  </div>`;
}

// GUI5-T72: one app measured now (what «Apps» asks when it opens). The list keeps what it measured before. It launches nothing.
const readAppNow = (executorId, token) => apiPost("/gui/api/connections/" + encodeURIComponent(executorId) + "/check", token, {});

// GUI5-T41: the chat reads the complete task for its review label, which launch_status does not include.
// Opening the confirmation sends nothing. Only the person's confirmed click reads the current revision and accepts it.
// GUI5-T49: in simple mode the question is answered in the box («yes» and Enter are the confirmation), so «Accept» is an
// entry of «＋» there; advanced mode keeps the button. The chat of a review or of an analysis (`review.reviews`,
// `review.analyzes`) decides nothing: its line names the chat of the work and links to it.
// GUI5-T71: a review may have started in another tab, so the click also reads where the review is. While one is open
// (`reviewOpen`: it works, or waits for the answer to a quota warning) nothing is sent: the chat shows it and says why.
const reviewIsOpen = (chain) => chainRunning(chain) || chain?.stop === "quota_warning";
function AcceptOffer({ taskId, state, token, onRefresh, renderExtra = null, simple = false, review = null, chain = null,
  hold = false }) {   // GUI5-T80: the app's questions wait, or are not read yet: nothing is decided
  const [task, setTask] = useState(null);
  const [parentTitle, setParentTitle] = useState("");
  const parentId = (typeof review?.reviews === "string" && review.reviews) || (typeof review?.analyzes === "string" && review.analyzes) || "";
  const [reviewActive, setReviewActive] = useState(false);   // GUI5-T40: a review that is not cancelled decides instead of this button
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const posting = useRef(false);
  const [held, setHeld] = useState(false);                   // GUI5-T71: the last click met an open review
  const path = taskId ? "/gui/api/tasks/" + encodeURIComponent(taskId) : "";
  const reviewOpen = reviewIsOpen(chain);
  useEffect(() => { if (!reviewOpen) setHeld(false); }, [reviewOpen]);   // that review ended or was stopped: its sentence goes

  useEffect(() => {
    if (!path || !["submitted", "accepted"].includes(state)) return undefined;
    let active = true;
    apiGet(path, token).then((value) => { if (active) setTask(value); }, () => {});
    return () => { active = false; };
  }, [path, state, token]);

  useEffect(() => {
    if (!parentId) return undefined;
    let active = true;
    apiGet(EXECUTOR_STATUS_PATH + encodeURIComponent(parentId), token).then(
      (value) => { if (active && typeof value?.request?.title === "string") setParentTitle(value.request.title.trim()); }, () => {});
    return () => { active = false; };
  }, [parentId, token]);

  const offer = acceptOffer(task?.state === state && !hold ? task : null);
  const confirm = async () => {
    if (posting.current) return;
    posting.current = true;
    setBusy(true);
    setError(null);
    setHeld(false);
    try {
      const [fresh, status] = await Promise.all([apiGet(path, token), apiGet(EXECUTOR_STATUS_PATH + encodeURIComponent(taskId), token)]);
      if (reviewIsOpen(status?.chain)) {
        setTask(fresh);
        setHeld(true);
        setConfirming(false);
        await onRefresh(status);
        return;
      }
      // A stale offer must not approve a result that the person has not reviewed.
      if (!acceptOffer(fresh).show || fresh.state !== "submitted") {
        setTask(fresh);
        setError(t("new_session.accept_conflict"));
        setConfirming(false);
        await onRefresh();
        return;
      }
      await apiPost(path + "/review", token, { action: "accept", expected_revision: fresh.revision });
      setTask({ ...fresh, state: "accepted" });
      setConfirming(false);
      await onRefresh();
    } catch (failure) {
      if (failure?.status === 409) {
        apiGet(path, token).then(setTask, () => {});
        // The server refused it for a review that started after the read above; if it is over by now, the person looks again.
        const now = failure.code === "review_in_progress" ? await onRefresh() : null;
        if (reviewIsOpen(now?.chain)) setHeld(true);
        else setError(t("new_session.accept_conflict"));
        if (failure.code !== "review_in_progress") await onRefresh();
      } else {
        setError(failure?.message || errorText(failure));
      }
      setConfirming(false);
    } finally {
      posting.current = false;
      setBusy(false);
    }
  };
  if (parentId) {
    return html`<div class="ns-accept-offer">
      <p class="ns-review-parent" role="status">${parentTitle ? t("new_session.review_parent", { title: parentTitle }) : t("new_session.review_parent_untitled")}
        ${" "}<a href=${execThreadHref(parentId)} ...${helpFor("thread.approve", { scope: "review-parent" })}>${t("new_session.review_parent_link")}</a></p>
      <${Help} topic="thread.approve" compact=${true} scope="review-parent" />
    </div>`;
  }
  const open = offer.show && task?.state === "submitted" && !reviewActive;
  const extra = renderExtra ? renderExtra(task?.state === state ? task : null, setReviewActive,
    { can: open, confirming, accept: confirm, open: () => { setError(null); setHeld(false); setConfirming(true); } }) : null;   // GUI5-T40: the review controls follow
  const refused = error || (held ? t("new_session.accept_in_review") : null);
  if (!offer.show && !refused && !extra) return null;
  const box = html`<div class="ns-accept-offer" role="status">
    ${offer.show && !(reviewActive && task?.state === "submitted") && html`<p>${offer.text}</p>`}
    ${open && !confirming && !simple && html`<div class="ns-accept-actions">
      <button type="button" class="btn secondary" disabled=${busy} aria-expanded="false"
        ...${helpFor("thread.approve", { scope: "chat-accept" })} onClick=${() => { setError(null); setHeld(false); setConfirming(true); }}>${t("new_session.accept")}</button>
      <${Help} topic="thread.approve" compact=${true} scope="chat-accept" />
    </div>`}
    ${confirming && !reviewActive && html`<div class="ns-accept-confirm" role="group" aria-label=${t("new_session.accept_confirm")}>
      <p>${t("new_session.accept_confirm")}</p>
      <div class="ns-accept-actions">
        <button type="button" class="btn" disabled=${busy} ...${helpFor("thread.approve", { scope: "chat-accept-yes" })}
          onClick=${confirm}>${t("new_session.accept_yes")}</button>
        <${Help} topic="thread.approve" compact=${true} scope="chat-accept-yes" />
        <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("thread.approve", { scope: "chat-accept-cancel" })}
          onClick=${() => setConfirming(false)}>${t("new_session.cancel")}</button>
        <${Help} topic="thread.approve" compact=${true} scope="chat-accept-cancel" />
      </div>
    </div>`}
    ${refused && html`<p class="ns-accept-error message error" role="alert">${refused}</p>`}
  </div>`;
  return html`${offer.show || refused ? box : null}${extra}`;
}

// ORQ-T73b: the line of a chain (`chainLine`) with how far the person's click reaches, from the scope the chain froze in its
// plan (`chain.plan.quota_accept_scope`, never the setting read apart). Stopped by agy's warning under 10 % in a chain
// confirmed with «whole_chain», it says the click also covers the next agy steps of this chain («this step only» otherwise,
// and always between 10 % and 15 %). While the chain keeps that acceptance, its running line reminds it (the first review
// too, which has no line of its own otherwise).
// GUI5-T71: a chain that stopped because its next step uses the quota of the app that the accepted warning was not about says
// so, instead of only «Usage limit reached». The cause reaches the page as the English sentence of `_quota_gap` in
// review_chain.py, which is only read here, never painted; any other sentence keeps the usual line (tests/test_gui5_t71.py
// reads every sentence the server writes, so a change of its words does not lose the cause unseen).
const QUOTA_NAMES = { gemini: "new_session.chain_quota_gemini", claude_gpt: "new_session.chain_quota_claude_gpt" };
const OTHER_QUOTA = new RegExp("^The accepted warning was about the quota «(\\w+)» of the app\\. This step also uses (?:its quota «(\\w+)»|the other one), "
  + "(?:and how much is left of that one is not known now|which has ([\\d.]+) % left and was not accepted)\\.$");
const UNNAMED_QUOTA = /^The accepted warning does not say which quota of the app it was about\b/;
function otherQuotaText(chain, next = "", unreviewed = false, author = "") {
  const detail = chain.stop === "quota" && typeof chain.detail === "string" ? chain.detail : "";
  if (UNNAMED_QUOTA.test(detail)) return chainCauseText("quota_not_named", next, { author }, unreviewed);
  const [, accepted, needed, left] = OTHER_QUOTA.exec(detail) || [];
  if (!QUOTA_NAMES[accepted] || (needed && !QUOTA_NAMES[needed])) return "";
  const names = { author, accepted: t(QUOTA_NAMES[accepted]), needed: needed ? t(QUOTA_NAMES[needed]) : "",
    left: left ? t("new_session.chain_quota_left", { percent: left }) : t("new_session.chain_quota_left_unknown") };
  return chainCauseText(needed ? "quota_other" : "quota_other_unnamed", next, names, unreviewed);
}

// SEC-T19: the cause of a review that failed, when its last attempt names one that the person can act on; "" for any other.
const failureCause = (attempts) => {
  const code = notedFailure((attempts || []).slice(-1)[0]);
  return code ? errorText({ code: "executor_failure", details: { failure_kind: code } }) : "";
};

export function chainReachLine(chain, names = {}) {
  const row = chainLine(chain, names);
  if (!chain) return row;
  if (row?.phase === "stopped" && chain.stop === "reviewer_failed" && names.failure) {   // after what happened, before what to do
    const cause = t("new_session.chain_cause.reviewer_failed", { reviewer: names.reviewer || "" });
    return { ...row, text: row.text.replace(cause, () => cause + " " + names.failure) };
  }
  const otherQuota = row?.phase === "stopped" ? otherQuotaText(chain, names.next, names.unreviewed, names.author || "") : "";
  if (otherQuota) return { ...row, text: otherQuota };
  if (row?.phase === "stopped" && chain.stop === "quota_warning" && chain.quota_warning?.band === "pause_floor"
      && chain.plan?.quota_accept_scope === "whole_chain") {
    return { ...row, text: [t("new_session.chain_stop.quota_warning"), t("new_session.chain_quota_pause_floor"),
      t("new_session.chain_quota_whole_chain")].join(" ") };
  }
  if (!chain.quota_acceptance || chain.stop) return row;
  const reminder = t("new_session.chain_quota_accepted");
  if (row?.phase === "running") return { ...row, text: row.text + " " + reminder };
  return !row && chain.step === "reviewing" ? { phase: "running", text: reminder, clock: false } : row;
}

// GUI5-T58: a stopped chain is not read again by itself, so the warning on the screen may be an old one. Two chains wait for
// the person at the same warning only when every one of these fields is equal (a field an older server leaves out is left out
// of both). `chainMark` is where a chain is: a line about a warning goes away when it changes.
const WARNING_FIELDS = ["task_id", "attempt_seq", "pause_seq", "executor_id", "band"];
// GUI5-T71: the warning on the screen, as the server names it (SEC-T14): what the person's click accepts, and nothing else.
const warningSeen = (chain) => ({ task_id: chain.quota_warning?.task_id, attempt_seq: chain.quota_warning?.attempt_seq,
  pause_seq: chain.quota_warning?.pause_seq ?? null, round: chain.round, remaining_percent: chain.quota_remaining_percent ?? null });
export function sameQuotaWarning(shown, fresh) {
  if (shown?.stop !== "quota_warning" || fresh?.stop !== "quota_warning" || shown.round !== fresh.round) return false;
  return WARNING_FIELDS.every((field) => shown.quota_warning?.[field] === fresh.quota_warning?.[field]);
}
// GUI5-T71: `planOf` is which chain it is (each confirmed review saves its own plan), so a second one that stops as the first did
// is news too. An older server that says neither gives "": then nothing is taken for an earlier chain.
const planOf = (chain) => String(chain?.plan_ref ?? chain?.plan?.confirmed_at ?? "");
const chainMark = (chain) => (chain ? JSON.stringify([planOf(chain), chain.step, chain.stop, chain.round,
  ...WARNING_FIELDS.map((field) => chain.quota_warning?.[field])]) : "");

// GUI5-T56: what one chain confirmation covers, above «Start review» and above «Confirm», in both modes: the app and model of
// the author, of its analysis and of the reviewer, the folder and its permission (or none), each app's measured quota with the
// age of its measurement, and the rounds with the most turns. It is the only place simple mode names the models. While the
// folder or the apps are read it says so (and the confirmation waits); a folder that could not be read is «Unavailable», and
// «Read again» repeats the same reads. ORQ-T73b: so are the settings of the quota warning: while they are read it waits, and
// if they could not be read they are «Not available» and «Read again» reads them (`onRereadSettings`). GUI5-T60: a folder that is
// no longer in the list blocks the confirmation for good: one line says so, with no «Read again» and nothing else to wait for.
function ChainConfirm({ summary, simple, busy = false, onReread = null, onRereadSettings = null }) {
  if (!summary) return null;
  const place = summary.folder;
  const removed = summary.pending.includes("folder_removed");
  const reading = !removed && (summary.pending.includes("folder") || summary.pending.includes("quota") || summary.pending.includes("settings"));
  const failed = summary.pending.includes("folder_unknown");
  const unread = !removed && summary.pending.includes("settings_unknown");
  const canReread = (failed && onReread) || (unread && onRereadSettings);
  const reread = () => {
    if (failed && onReread) onReread();
    if (unread && onRereadSettings) onRereadSettings();
  };
  return html`<div class="ns-chain-confirm" role="group" aria-label=${t("new_session.chain_confirm_label")}>
    <dl class="ns-answers">
      ${summary.roles.map((item) => html`<div key=${item.role} class="ns-answer"><dt>${item.label}</dt><dd>${item.text}</dd></div>`)}
      ${place.state !== "reading" && html`<div class="ns-answer"><dt>${t("new_session.chain_confirm_folder")}</dt>${place.state === "read"
        ? html`<dd title=${place.path}>${place.name} (${place.permission})${!simple && place.path ? html`<span class="ns-folder-path">${place.path}</span>` : null}</dd>`
        : html`<dd>${place.state === "unknown" ? place.permission : place.name}</dd>`}</div>`}
      ${summary.quotas.map((item) => html`<div key=${"quota-" + item.appId} class="ns-answer"><dt>${item.label}</dt>${item.lines.map((line, index) => html`<dd key=${index}>${line}</dd>`)}${item.age && html`<dd class="muted small">${item.age}</dd>`}</div>`)}
      ${summary.settings?.state === "unknown" && html`<div class="ns-answer"><dt>${t("new_session.chain_confirm_settings")}</dt><dd>${summary.settings.text}</dd></div>`}
      <div class="ns-answer"><dt>${t("new_session.chain_confirm_rounds")}</dt><dd>${summary.roundsText}</dd></div>
    </dl>
    ${summary.editsText && html`<p class="ns-chain-confirm-edits">${summary.editsText}</p>`}
    ${reading && html`<p class="ns-chain-confirm-status muted small" role="status">${chainReadingText(summary.pending)}</p>`}
    ${removed && html`<p class="ns-chain-confirm-status" role="status">${t("new_session.chain_confirm_folder_removed")}</p>`}
    ${!reading && failed && html`<p class="ns-chain-confirm-status" role="status">${t("new_session.chain_confirm_folder_failed")}</p>`}
    ${!reading && unread && html`<p class="ns-chain-confirm-status" role="status">${t("new_session.chain_confirm_settings_failed")}</p>`}
    ${!reading && canReread && html`<div class="ns-review-actions">
      <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("chat.executor_launch", { scope: "chain-reread" })}
        onClick=${reread}>${t("new_session.chain_confirm_reread")}</button>
      <${Help} topic="chat.executor_launch" compact=${true} scope="chain-reread" />
    </div>`}
  </div>`;
}

// GUI5-T71: the refusals of a review, or of the answer to its warning, that have a cause to say and something to do about it. The
// server sends the cause as the code or as `details.reason`; "" for any other one (its usual sentence).
const REVIEW_REFUSALS = { chain_coordinator_busy: "new_session.chain_busy_elsewhere", chain_plan_differs: "new_session.chain_other_open",
  author_not_submitted: "new_session.chain_work_changed", no_result: "new_session.chain_no_result" };
function reviewRefusal(err, folderKey) {
  const causes = { ...REVIEW_REFUSALS, folder_unavailable: folderKey };
  const key = causes[err.details?.reason] || causes[err.code];
  return key ? t(key) : "";
}

// GUI5-T58: why a confirmation still waits, in the words of the box above, for the person who already wrote «yes».
function chainWaitText(summary) {
  const pending = summary?.pending || [];
  if (pending.includes("folder_removed")) return t("new_session.chain_confirm_folder_removed");
  if (["folder", "quota", "settings"].some((name) => pending.includes(name))) return chainReadingText(pending);
  return [pending.includes("folder_unknown") ? t("new_session.chain_confirm_folder_failed") : "",
    pending.includes("settings_unknown") ? t("new_session.chain_confirm_settings_failed") : ""].filter(Boolean).join(" ");
}

// Whether the work of a chat started with permission to edit its folder (null: not read). GUI5-T72: the server always sends the list.
const startedToEdit = (task) => (!task ? null : !Array.isArray(task.file_scope) || task.file_scope.length > 0);

// GUI5-T40: ask another app to review the result, read its line and answer in this chat and decide with one click. Nothing
// here starts by itself: «Start review» and the two decisions are the person's clicks (the decisions ask once). The panel
// proposes the first active app other than the author's (or the same app with another model); the person may change it.
// GUI5-T49: the same decisions are written in the box (hub.handle): «yes» accepts, «have Copilot review it» shows one line
// with what it covers and its confirmation launches the review chain (analyze, and the rounds the text asked for), and after
// a review any other text asks for changes with that text as the cause. The gray suggestion of the box comes from here
// (onHint). The steps and the stop of a chain are lines of this chat; they ask nothing and launch nothing. In simple mode
// the buttons of before are entries of «＋» (hub.run); advanced mode keeps them in the bubble.
function ReviewOffer({ task, taskId, state, review, author, connections, token, simple, onRefresh, onActive = null,
  chain = null, authorName = "", facts = null, hub = null, onHint = null, plain = null, title = "", folder, onReread = null,
  roundWaits = false, hold = false }) {   // GUI5-T72: the changes of a round wait for the person's «Apply the changes now» (the chat draws it)
  const [made, setMade] = useState(null);                   // the reviewer this chat asked for: {id, at, executorId, model}
  const [rstatus, setRstatus] = useState(null);             // that reviewer's launch status
  const [panel, setPanel] = useState({ open: false, loading: false, options: null, connections: null, pick: null });
  const [confirming, setConfirming] = useState(null);       // "accept" | "request_changes" while the person is asked once
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [decided, setDecided] = useState("");
  const [draft, setDraft] = useState(null);                 // GUI5-T49: the review a typed request asked for, before its confirmation
  const [note, setNote] = useState(null);                   // a line about a request that launched nothing: {kind: "line" | "none" | "wait", text, app}
  const [known, setKnown] = useState(null);                 // the apps read for a typed request: {options, connections}
  const [showModels, setShowModels] = useState(false);      // simple mode lists the models only when asked
  const [quotaPolicy, setQuotaPolicy] = useState("ask");    // ORQ-T73a: the chain_quota_warning setting, read when a chain is confirmed
  const [quotaScope, setQuotaScope] = useState("one_step"); // ORQ-T73b: the chain_quota_accept_scope setting, read with it
  const [quotaRead, setQuotaRead] = useState("reading");    // ORQ-T73b: how both were read: "reading", "read" or "unknown"
  const quotaReads = useRef(0);
  const [quotaError, setQuotaError] = useState(null);       // ORQ-T73a: what the answer to a quota warning was refused with: {text, mark, moved}
  const [answerReading, setAnswerReading] = useState(false);   // GUI5-T58: that answer only waits for a read, so «Stop» stays open
  const readingAnswer = useRef(false);
  const answerTurn = useRef(0);
  const posting = useRef(false);
  const knownRead = useRef(null);
  const analyzingSince = useRef(0);
  // GUI5-T68: the review whose approved POST is open ({executorId, model, label, at, mark}): the server answers it only when
  // the reviewer ends, so the chat follows the chain meanwhile. `mark` is where the chain was before it.
  const [sending, setSending] = useState(null);
  const sendingNow = useRef(false);
  const planBefore = useRef("");                            // GUI5-T71: the chain (`planOf`) of before that click
  const refusedAt = useRef(null);                           // GUI5-T71: a refusal about the open review: {text, mark}; it goes with it
  const chainSeen = useRef(chain);                          // GUI5-T72: the chain of the newest draw, for a send that ends later
  chainSeen.current = chain;
  const [cut, setCut] = useState(null);                     // GUI5-T72: the network broke with the approved POST open: {mark}
  const leaving = useRef("");                               // GUI5-T72: the message already asked about at a quota warning
  const factReads = useRef(0);                              // GUI5-T68: the newest read of the apps and their quota for a confirmation
  const requests = useRef(0);                               // and the newest thing the person asked for in the box
  const path = EXECUTOR_STATUS_PATH + encodeURIComponent(taskId);
  const reviewerId = chain?.reviewer_task_id || made?.id || review?.task_id || "";
  const current = reviewerId && rstatus?.task?.task_id === reviewerId ? rstatus : null;
  const reviewerState = current?.task?.state || (made ? "running" : review?.state || "");

  // The reviewer is read once (a reopened chat) and then every 4 s until it ends, as the author's own chat does.
  // GUI5-T49: the read that sees the end stops the timer itself. The cleanup of the next draw runs a moment later, and a tick
  // in between read the finished reviewer once more (seen on Linux, where short timers are exact).
  useEffect(() => {
    if (!reviewerId || TRACK_FINAL_STATES.includes(current?.task?.state)) return undefined;
    let active = true;
    let timer = null;
    const read = () => apiGet(EXECUTOR_STATUS_PATH + encodeURIComponent(reviewerId), token).then(
      (data) => {
        if (!active) return;
        if (TRACK_FINAL_STATES.includes(data?.task?.state)) { active = false; clearInterval(timer); }
        setRstatus(data);
      }, () => {});
    if (!current) read();
    timer = setInterval(read, TRACK_POLL_MS);
    return () => { active = false; clearInterval(timer); };
  }, [reviewerId, current?.task?.state, token]);

  // GUI5-T49: while a chain runs and the author's own task rests, the author's status is read every 4 s: it brings the step.
  // GUI5-T68: also from the approved click on, before the chain is known; it is the same one timer. A chain that already
  // stopped or waits for the person at another place than before the click is the news: the open POST hides nothing then.
  const chainBusy = chainRunning(chain);
  const working = Boolean(sending) && (chainBusy || chainMark(chain) === sending.mark);
  const starting = working && !chainBusy;                     // nothing read yet: what the chat knows is of before the click
  const following = chainBusy || working;
  useEffect(() => {
    if (!following || !TRACK_FINAL_STATES.includes(state)) return undefined;
    const timer = setInterval(() => { onRefresh(); }, TRACK_POLL_MS);
    return () => clearInterval(timer);
  }, [following, state]);

  // While this author's review is running, submitted or accepted only its decision remains: the plain «Accept» of the chat hides.
  const side = Boolean(review?.reviews || review?.analyzes);   // a reviewer's or an analysis's own chat has no review of its own
  // ORQ-T73a: a chain stopped by a quota warning waits for the person's answer here; meanwhile the work is not decided.
  const quotaWait = !side && chain?.stop === "quota_warning";
  // GUI5-T71: two reviews decide nothing about this result, so the plain «Accept» comes back (the person can always accept):
  // `loose`, a reviewer that did not deliver before its chain ended or stopped (also one that the server still has as working
  // because its program was closed), and `outdated`, the review of an earlier attempt («…-review-1» when the work is on its
  // attempt 2). A chain that ended keeps naming its own reviewer, so a newer one that the server has (`review`, asked for from the
  // command line) is neither: it may be working, or be the review of now.
  const chainOver = Boolean(chain) && !chainBusy && !quotaWait && !working;
  const loose = chainOver && Boolean(review) && review.task_id === reviewerId
    && ![review.state, reviewerState].some((value) => ["submitted", "accepted"].includes(value));
  const reviewedAttempt = Math.max(...[reviewerId, review?.task_id]
    .map((id) => Number(/-review-(\d+)(?:-\d+)?$/.exec(id || "")?.[1])).filter(Number.isFinite));
  const outdated = !following && !quotaWait && Number.isFinite(reviewedAttempt) && task?.attempt > reviewedAttempt;
  const reviewing = (!side && Boolean(review || made) && !decided && !loose && !outdated
    && ["ready", "claimed", "running", "submitted", "accepted"].includes(reviewerState || "running")) || quotaWait || working;
  useEffect(() => {
    if (onActive) onActive(reviewing);
    return () => { if (onActive) onActive(false); };
  }, [reviewing]);

  const gone = side || decided === "request_changes";         // the author goes on
  const shownTask = task?.state === state ? task : null;
  const reviewed = reviewOffer(shownTask, review || made ? { ...(review || {}), state: reviewerState || "running" } : null);
  const now = outdated ? { ...reviewOffer(shownTask, null), line: reviewed.line } : reviewed;   // its line stays, as what was said then
  const offer = hold ? { ...now, ask: false, decide: false } : now;   // GUI5-T80: the app's questions go first
  const decide = offer.decide && !decided && !following && !quotaWait;
  const ask = offer.ask && !decided && !following && !quotaWait && (!made || reviewerState === "cancelled");
  const route = (current?.task?.routings || []).slice(-1)[0] || null;
  const planned = chain?.plan?.reviewer || null;
  const reviewerApp = (starting && sending.executorId) || route?.executor_id || current?.request?.executor_id || planned?.executor_id
    || review?.executor_id || made?.executorId || "";
  const reviewerModel = starting ? sending.model : route?.model || current?.request?.model || planned?.model || made?.model || "";
  const verdict = current?.latest_result?.verdict || review?.verdict || "";
  const reviewerLabel = reviewerApp ? chatAppName(reviewerApp) : t("new_session.review_this_app");
  const reviewerFull = reviewerModel && (!simple || showModels) ? `${reviewerLabel} (${reviewerModel})` : reviewerLabel;
  const running = starting || (working && !offer.line && chain.step === "reviewing");   // GUI5-T68: sent, and no reviewer to read yet
  const said = running || offer.line ? reviewLine({ state: running ? "running" : reviewerState, app: reviewerApp ? chatAppName(reviewerApp) : "",
    model: reviewerModel, verdict }, simple) : null;
  const line = said?.phase === "running" && !working && chain?.stop ? null : said;   // a chain that stopped reviews nothing: its own line says so
  const started = line?.phase === "running" ? trackStart(running ? null : current?.task, sending?.at ?? made?.at ?? null) : null;
  const result = !starting && current?.latest_result && ["submitted", "accepted"].includes(reviewerState) ? current.latest_result : null;
  const analysis = !starting && chain?.analysis_result && typeof chain.analysis_result === "object" ? chain.analysis_result : null;
  const analysisNotes = analysis && Array.isArray(analysis.decisions)
    ? analysis.decisions.filter((item) => typeof item === "string" && item.trim()) : [];
  // GUI5-T68: a chain stopped at a limit after a change, with its newest reviewer not finished, left that change unreviewed.
  const newest = current?.task?.state || review?.state || "";
  const unreviewed = (chain?.round || 0) > 0 && Boolean(newest) && !["submitted", "accepted"].includes(newest);
  // GUI5-T72: the sentence of a stop says only what this chat can do now: apply the changes of the round, ask for another
  // review, decide, or (the author works, waits, or its task was not read yet) nothing more than the cause.
  const nextStep = roundWaits ? "apply" : ask ? "ask" : !decided && (offer.decide || plain?.can) ? "decide" : "none";
  // GUI5-T80: «Answer its questions» goes away with the questions; the stop itself stays saved in the chain and keeps its line.
  const chainRow = gone || starting ? null : chainReachLine(chain, { author: authorName, reviewer: reviewerFull, unreviewed, next: nextStep,
    answered: !hold, failure: failureCause(current?.task?.attempts) });   // ORQ-T73b
  if (chainRow?.clock && !analyzingSince.current) analyzingSince.current = Date.now();
  const sensitive = chain && !starting && chain.stop !== "sensitive_path" && Array.isArray(chain.sensitive)
    ? chain.sensitive.filter((item) => typeof item === "string" && item) : [];
  const folded = Boolean(chain) && line?.phase === "done";      // a chain shows the verdict on one line; the whole review is its chat
  const verdictText = verdict ? (verdict === "ready" ? t("new_session.chat_verdict_ready")
    : ["needs_changes", "blocked", "failed"].includes(verdict) ? t("new_session.report.verdict." + verdict) : verdict) : "";

  // The panel: the apps and models that can review this author's result. A reopened chat has no connections: the panel reads them.
  // GUI5-T68: what the chat read for this confirmation wins over what the page read when it opened.
  const optionRows = panel.options || known?.options || null;
  const connectionData = withAppQuota(panel.connections || known?.connections || connections || null, optionRows);   // USO-T20
  const appsOf = (read, options) => {
    const rows = withAppQuota(read, options);
    const picker = buildModelPicker(rows);
    const active = (picker.executors || []).map((item) => {
      const option = (options || []).find((candidate) => candidate.executor_id === item.id);
      return { id: item.id, label: item.label, models: option?.models || [], ownModel: option?.own_model === true, available: item.selectable === true && option?.available === true };
    });
    // GUI5-T49: the apps that are off are known by name, so a request that names one can say so; they never review.
    const off = (picker.disconnected || []).filter((item) => item.kind === "executor")
      .map((item) => ({ id: item.id, label: item.label, models: [], available: false,
        paused: connectionPaused((rows?.connections || []).find((row) => row.id === item.id)) }));   // GUI5-T70
    return { picker, apps: active.concat(off) };
  };
  const { picker: pickerData, apps } = appsOf(connectionData, optionRows);
  const pickerApps = pickerData.executors;
  const choices = reviewChoices(apps, author);
  const fallback = defaultReviewer(apps, author);
  const picked = panel.pick && choices.some((choice) => choice.id === panel.pick.executorId) ? panel.pick : fallback;
  const chosen = picked ? choices.find((choice) => choice.id === picked.executorId) || null : null;
  const chosenModel = chosen ? (chosen.models.includes(picked.model) ? picked.model : chosen.model) : "";
  const rowOf = (id) => (connectionData?.connections || []).find((item) => item.id === id) || null;
  // GUI5-T68: with «Ask me in the chat before going on» this confirmation accepts no warning of agy, so its line says who asks.
  const reasonsFor = (id, label, model) => launchConfirmLines(launchConfirmReasons({ connection: rowForModel(rowOf(id), model),
    choice: (pickerApps || []).find((item) => item.id === id) || null }), { connection: rowForModel(rowOf(id), model), app: label,
    asksLater: id === "antigravity_cli" && quotaRead === "read" && quotaPolicy === "ask" });
  const chosenRow = chosen ? rowOf(chosen.id) : null;
  const reasons = chosen ? reasonsFor(chosen.id, chosen.label, chosenModel) : [];
  // USO-T20: a model without quota reviews nothing: the page says it with the ones that have, and the person chooses.
  const spentOf = (id, model) => {
    const app = apps.find((item) => item.id === id), entry = (value) => ({ value, label: value || t("new_session.app_model"), spent: modelSpentText(rowOf(id), value) });
    return app ? spentChoiceText({ model, models: ["", ...app.models].map(entry) }) : "";
  };
  const chosenSpent = chosen ? spentOf(chosen.id, chosenModel) : "";
  const draftSpent = draft ? spentOf(draft.executorId, draft.model) : "";
  // GUI5-T56: what the one confirmation covers, for the panel's choice and for a typed request. It waits for the folder
  // (`folder` undefined: a reopened chat still reads it, so it has no default) and for the apps (the panel reads them again
  // while it opens).
  // ORQ-T73b: and for the two settings of the quota warning; one that could not be read blocks it until it is read.
  const summaryOf = (reviewer, rounds) => (reviewer ? chainConfirmSummary({ author: { executorId: author?.executorId || "",
    model: author?.model || "", name: authorName }, reviewer, rounds, analyze: true, folder,
    connections: panel.loading ? undefined : connectionData, now: Date.now(), since: relativeTime, nameOf: chatAppName,
    settings: { state: quotaRead },
    startedToEdit: startedToEdit(task) }) : null);
  const panelSummary = summaryOf(chosen ? { executorId: chosen.id, model: chosenModel, name: chosen.label } : null, 0);
  const draftSummary = summaryOf(draft ? { executorId: draft.executorId, model: draft.model, name: draft.label } : null, draft?.rounds || 0);
  const draftReady = Boolean(draftSummary?.ready) && !draftSpent;
  // The list of apps after the connections: what each model has left is of that reading.
  const readBoth = (rows) => Promise.allSettled([rows.then(() => {}, () => {}).then(() => readChoiceList(token)), rows]);

  const readApps = () => {
    if (!knownRead.current) {
      knownRead.current = readBoth(connections ? Promise.resolve(connections) : apiGet("/gui/api/connections", token)).then(([options, rows]) => {
        const value = { options: options.status === "fulfilled" ? options.value?.executors || [] : [],
          connections: rows.status === "fulfilled" ? rows.value : null };
        // A read that failed is no empty list of apps: it is told as an error and the next request reads again.
        const failed = [options, rows].find((item) => item.status === "rejected");
        if (failed) { knownRead.current = null; return { ...value, failed: failed.reason }; }
        setKnown((prev) => (prev?.fresh ? prev : value));     // GUI5-T68: never over a read made for a confirmation
        return value;
      });
    }
    return knownRead.current;
  };
  // GUI5-T68: a confirmation shows the quota of now, so the panel and each typed request read the apps again. Only the newest
  // read counts (`old` otherwise): an answer that comes late changes nothing.
  const readFresh = () => {
    const turn = factReads.current + 1;
    factReads.current = turn;
    return readBoth(apiGet("/gui/api/connections", token)).then(([options, rows]) => {
      const value = { options: options.status === "fulfilled" ? options.value?.executors || [] : [],
        connections: rows.status === "fulfilled" ? rows.value : null };
      const failed = [options, rows].find((item) => item.status === "rejected");
      if (turn !== factReads.current) return { ...value, old: true };
      if (failed) return { ...value, failed: failed.reason };
      knownRead.current = Promise.resolve(value);
      setKnown({ ...value, fresh: true });
      return value;
    });
  };
  // ORQ-T73a: what confirming a chain also accepts. ORQ-T73b: read with how far one acceptance under 10 % reaches. Until both
  // are read the safe defaults stay («ask», «one_step»); a read that fails is no guess: the confirmation says «Not available»
  // and waits for «Read again». Only the newest read answers.
  const readQuotaPolicy = () => {
    const turn = quotaReads.current + 1;
    quotaReads.current = turn;
    setQuotaPolicy("ask");
    setQuotaScope("one_step");
    setQuotaRead("reading");
    Promise.allSettled([apiGet("/gui/api/settings/chain-quota-warning", token),
      apiGet("/gui/api/settings/chain-quota-accept-scope", token)]).then(([policy, scope]) => {
      if (turn !== quotaReads.current) return;
      if (policy.status !== "fulfilled" || scope.status !== "fulfilled") { setQuotaRead("unknown"); return; }
      setQuotaPolicy(policy.value?.mode === "accept_on_confirm" ? "accept_on_confirm" : "ask");
      setQuotaScope(scope.value?.mode === "whole_chain" ? "whole_chain" : "one_step");
      setQuotaRead("read");
    });
  };
  const closedPanel = { open: false, loading: false, options: null, connections: null, pick: null };
  // GUI5-T58: while a chain runs or waits for the answer to a warning no other review can start: the panel and the line to
  // confirm close, so no button is left that would do nothing.
  const held = chainBusy || quotaWait;
  useEffect(() => {
    if (!held) return;
    if (panel.open) setPanel(closedPanel);
    if (draft) setDraft(null);
  }, [held, panel.open, draft]);
  // The line about a warning belongs to where the chain was then: another warning, or another step, takes it away.
  const mark = chainMark(chain);
  useEffect(() => { setQuotaError((value) => (value && value.mark !== mark ? null : value)); }, [mark]);
  const quotaLine = quotaError && quotaError.mark === mark ? quotaError : null;
  // GUI5-T72: so does the line about what was written at that warning, and a second Enter only counts for the same one.
  useEffect(() => {
    leaving.current = "";
    setNote((value) => (value?.mark !== undefined && value.mark !== mark ? null : value));
  }, [mark]);
  // GUI5-T72: after a cut the server may still have started the review. The author's status is read every 4 s until it shows
  // it (its error goes, `refusedAt`) or answers three times that nothing started. Nothing is ever sent again from here.
  useEffect(() => {
    if (!cut) return undefined;
    if (cut.mark !== mark) { setCut(null); return undefined; }
    let left = 3;
    const timer = setInterval(async () => {
      const now = await onRefresh();
      if (now) left -= 1;
      if (left <= 0) { clearInterval(timer); setCut((value) => (value === cut ? null : value)); }
    }, TRACK_POLL_MS);
    return () => clearInterval(timer);
  }, [cut, mark]);
  useEffect(() => {
    const told = refusedAt.current;
    if (!told || told.mark === mark) return;
    refusedAt.current = null;
    setError((value) => (value === told.text ? null : value));
  }, [mark]);
  // GUI5-T72: the effect above runs after the draw that already shows the review: that draw leaves the old error out too.
  const shownError = error && refusedAt.current && refusedAt.current.mark !== mark && refusedAt.current.text === error ? null : error;
  const openPanel = () => {
    setError(null);
    setNote(null);
    setDraft(null);
    setShowModels(false);
    readQuotaPolicy();
    setPanel({ open: true, loading: true, options: null, connections: null, pick: null });
    readFresh().then(({ options, connections: rows, failed, old }) => {
      if (old) return;
      const found = appsOf(rows || connections, options).apps;
      // GUI5-T49: with no app or model that can review there is no empty panel: one line says where to turn one on.
      if (!failed && !defaultReviewer(found, author)) {
        setPanel(closedPanel);
        const idle = idleReviewer(found, author);
        setNote({ kind: "none", text: "", app: idle?.label || "", paused: Boolean(idle?.paused) });
        return;
      }
      setPanel((value) => ({ ...value, loading: false, options, connections: rows }));
      if (failed) setError(errorText(failed));
    });
  };
  const toldByChain = (status) => ["quota_warning", "stopped_by_person"].includes(status?.chain?.stop);
  // The one POST of a review. `plan` is the confirmed line of a typed request, or the line the panel shows above its
  // «Start review» (no rounds): that one confirmation covers the whole chain, so it travels with analyze and its rounds.
  // GUI5-T56: nothing is posted while the confirmation still waits for the folder or the apps, or the folder could not be
  // read: the button, a typed «yes» and Enter all come here.
  const startReview = async (reviewer, plan, summary) => {
    if (posting.current || !reviewer || !summary?.ready) return;
    posting.current = true;
    setBusy(true);
    setError(null);
    setCut(null);
    const markBefore = chainMark(chain);
    let sentAt = 0;
    // GUI5-T68: the POST with the person's approved click stays open while the reviewer works; from then on the chat follows it.
    const post = (target, auth, body) => {
      if (body?.approval_id) {
        sentAt = Date.now();
        sendingNow.current = true;
        planBefore.current = planOf(chain);
        setNote(null);
        setSending({ executorId: reviewer.executorId, model: reviewer.model || "", at: sentAt, mark: chainMark(chain) });
      }
      return apiPost(target, auth, body);
    };
    try {
      // ORQ-T73a: with «accept on confirm» this one confirmation also accepts agy's warning for the first review.
      // GUI5-T68: only then, and only when that setting was read: a warning the page already shows is never accepted in
      // silence. The chain stops at it and the chat asks.
      const warned = reviewer.executorId === "antigravity_cli" && Boolean(plan) && quotaRead === "read" && quotaPolicy === "accept_on_confirm";
      const result = await launchWithClick(path + "/review", token, { confirmed: true, executor_id: reviewer.executorId,
        ...(reviewer.model ? { model: reviewer.model } : {}), ...(plan ? { analyze: true, rounds: plan.rounds } : {}),
        ...(warned ? { accept_quota_warning: true } : {}) }, post);
      const refused = result?.launch?.outcome && !["running", "submitted"].includes(result.launch.outcome);
      setMade({ id: result.task_id, at: sentAt || Date.now(), executorId: reviewer.executorId, model: reviewer.model });
      setRstatus(result.status || null);
      setPanel(closedPanel);
      setDraft(null);
      publishLocal({ type: EXECUTOR_LAUNCH_EVENT, task_id: result.task_id });
      const now = plan ? await onRefresh() : null;         // the author's status now brings the chain
      // GUI5-T58: a chain that waits at agy's warning says it with its own line; kept as an error it would outlive the answer.
      // GUI5-T68: nor is the person's own «Stop» an error.
      if (refused && !toldByChain(now)) setError(executorOutcomeText(result.launch.outcome));
    } catch (failure) {
      const err = asError(failure);
      const notice = err.details?.limit ? buildLimitNotice(err.details.limit, connectionData) : null;
      // Keep the draft after a click challenge failure; other refusals close the attempted plan.
      if (plan && err.details?.reason !== "user_click_required") setDraft(null);
      // ORQ-T73a: the chain's line says where it stopped. GUI5-T58: any 409 means the screen is behind the server, so the
      // author's status is read once; the limit that a chain waits at is told by its line, not as an error that stays.
      // GUI5-T72: so it is when the network broke with the approved POST open: a review that started is shown, with no error.
      const lost = err.status === 0 && sentAt > 0;
      const now = plan && (err.status === 409 || err.code === "limit_reached" || notice || lost) ? await onRefresh() : null;
      const markNow = chainMark(now ? now.chain : chainSeen.current);
      if (lost && markNow !== markBefore) { setPanel(closedPanel); return; }
      if (lost) {
        refusedAt.current = { text: errorText(err), mark: markNow };
        setCut({ mark: markNow });
      }
      // Another window of the program coordinates the chains: one plain line, and nothing is tried again.
      if (!(err.code === "limit_reached" && now?.chain?.stop === "quota_warning") && now?.chain?.stop !== "stopped_by_person") {
        const text = reviewRefusal(err, "new_session.folder_error_unavailable") || notice?.text || errorText(err);
        if (err.details?.reason === "chain_plan_differs" && now) refusedAt.current = { text, mark: chainMark(now.chain) };
        setError(text);
      }
    } finally {
      posting.current = false;
      sendingNow.current = false;
      setSending(null);
      setBusy(false);
    }
  };
  const launchReview = () => { if (!chosenSpent) startReview(chosen ? { executorId: chosen.id, model: chosenModel } : null, { rounds: 0 }, panelSummary); };
  const launchDraft = () => { if (draftReady) startReview(draft, draft, draftSummary); };
  const sendDecision = async (action, cause) => {
    if (posting.current || !action) return;
    posting.current = true;
    setBusy(true);
    setError(null);
    try {
      const fresh = await apiGet("/gui/api/tasks/" + encodeURIComponent(taskId), token);
      // A stale offer must not decide on a result that changed since the person read it.
      if (fresh.state !== "submitted" || fresh.label?.key !== "review") {
        setError(t("new_session.review_conflict"));
        setConfirming(null);
        await onRefresh();
        return;
      }
      await apiPost(path + "/review/decision", token, { action, expected_revision: fresh.revision,
        ...(action === "request_changes" ? { cause } : {}) });
      setDecided(action);
      setConfirming(null);
      await onRefresh();
    } catch (failure) {
      const err = asError(failure);
      setError(err.status === 409 ? t("new_session.review_conflict") : err.message || errorText(err));
      setConfirming(null);
      if (err.status === 409) await onRefresh();
    } finally {
      posting.current = false;
      setBusy(false);
    }
  };
  const reviewCause = t("new_session.review_cause", { app: reviewerApp ? chatAppName(reviewerApp) : t("new_session.review_this_app") });
  const confirm = () => sendDecision(confirming, reviewCause);
  // ORQ-T73a: «Accept the warning and go on» sends the person's one click for this stop only; «Stop» ends the chain. Either
  // way the author's status is read again: a refusal (the chain moved on, another stop) shows where the chain is now.
  // GUI5-T58: the click is for the warning on the screen when it was made. The author's status is read first, and if the chain
  // waits at another warning, or no longer waits, nothing is sent; a read that fails sends nothing either. The buttons open
  // again when the read after the answer ends. «Stop» never waits for a read: pressed during one, it takes the turn, and an
  // «Accept» that was not sent yet never is. (Between that read and the POST only the server can tell a warning that changed.)
  // GUI5-T71: so the POST carries the warning of the screen (`seen`), and the server refuses it before the click if it is another.
  const answerWarning = async (accept) => {
    if (posting.current && (accept || !readingAnswer.current)) return;
    const shown = chain;
    const turn = answerTurn.current + 1;
    answerTurn.current = turn;
    const mine = () => turn === answerTurn.current;
    const onlyReads = (value) => { if (mine()) { readingAnswer.current = value; setAnswerReading(value); } };
    posting.current = true;
    setBusy(true);
    setError(null);
    setQuotaError(null);
    onlyReads(accept);
    try {
      if (accept) {
        let fresh = null;
        try { fresh = await apiGet(path, token); } catch (failure) {
          if (mine()) setQuotaError({ text: errorText(asError(failure)), mark: chainMark(shown), moved: false });
          return;
        }
        if (!mine()) return;
        if (!sameQuotaWarning(shown, fresh?.chain)) {
          setQuotaError({ text: t("new_session.chain_quota_changed"), mark: chainMark(fresh?.chain), moved: true });
          await onRefresh(fresh);
          return;
        }
        onlyReads(false);
      }
      let refused = null;
      try {
        if (accept) await launchWithClick(path + "/chain/continue", token, { confirmed: true, seen: warningSeen(shown) });
        else await apiPost(path + "/chain/stop", token, {});
      } catch (failure) {
        const err = asError(failure);
        const moved = ["chain_step_changed", "chain_not_waiting"].includes(err.code);
        // ORQ-T75: an app that cannot start now leaves the chain at this same warning, so the line says the cause.
        const cause = { executor_paused: "new_session.chain_quota_app_paused",
          executor_disabled: "new_session.chain_quota_app_off" }[err.details?.reason];
        const text = moved ? t("new_session.chain_quota_changed") : cause
          ? t(cause, { app: chatAppName(err.details.executor_id || shown?.quota_warning?.executor_id) })
          : reviewRefusal(err, "new_session.chain_quota_folder_away") || errorText(err);
        refused = { text, mark: chainMark(shown), moved };
        setQuotaError(refused);
      }
      onlyReads(accept || Boolean(refused));               // a «Stop» that was refused can be pressed again at once
      const now = await onRefresh();
      if (refused?.moved && now && mine()) setQuotaError({ ...refused, mark: chainMark(now.chain) });
    } finally {
      if (mine()) {
        onlyReads(false);
        posting.current = false;
        setBusy(false);
      }
    }
  };

  // GUI5-T49: what the box means now. A typed request is read against every known app; what it understood waits as one line.
  // GUI5-T72: a chain that waits for the answer to a quota warning has a moment of its own («warning»): only its buttons answer.
  const baseStage = gone ? "" : following ? "busy" : quotaWait ? "warning" : decide ? "decide" : plain?.can && !reviewing ? "result" : "";
  const stage = draft && !["busy", "warning"].includes(baseStage) && !gone ? "confirm" : baseStage;
  const rule = reviewSuggestion(facts || {});
  const proposal = fallback ? { ...fallback, label: apps.find((app) => app.id === fallback.executorId)?.label || fallback.executorId } : null;
  useEffect(() => {
    if (baseStage === "result" && rule.review && ask) readApps();   // the suggestion names the app that can review
  }, [baseStage, rule.review, ask]);
  const suggestReview = baseStage === "result" && rule.review && ask && Boolean(proposal);
  const finalVerdict = analysis?.verdict || verdict;
  const applyText = t("new_session.decision_apply");
  const suggestion = stage === "confirm" ? t("new_session.decision_confirm")
    : stage === "decide" ? (finalVerdict === "ready" ? t("new_session.decision_yes") : finalVerdict === "needs_changes" ? applyText : "")
      : stage === "result" ? (suggestReview ? t("new_session.decision_review", { app: proposal.label }) : t("new_session.decision_yes")) : "";
  const requestReview = async (text) => {
    setNote(null);
    setDraft(null);
    setPanel(closedPanel);
    const turn = requests.current + 1;
    requests.current = turn;
    setNote({ kind: "reading", app: "", text: chainReadingText([folder === undefined ? "folder" : "", "quota"]) });
    const read = await readFresh();                            // GUI5-T68: the quota of now, not the one of an earlier request
    if (read.old || turn !== requests.current) return;         // a newer request, or another answer in the box, took its place
    setNote(null);
    if (read.failed) { setError(errorText(read.failed)); return; }   // not "there is no other app": the list could not be read
    const found = reviewRequest(text, appsOf(read.connections, read.options).apps, author);
    if (found.ok) {
      readQuotaPolicy();
      setDraft({ executorId: found.executorId, model: found.model, label: found.label, rounds: found.rounds,
        defaulted: found.defaulted, capped: found.capped });
      return;
    }
    if (found.problem === "none") { setNote({ kind: "none", app: found.name, text: "", paused: Boolean(found.paused) }); return; }
    const said = found.problem === "two_reviewers" ? t("new_session.decision_two_reviewers")
      : t("new_session.decision_" + found.problem, { name: found.name });
    setNote({ kind: "line", app: "", text: said + " " + t("new_session.decision_try",
      { text: t("new_session.decision_review", { app: found.propose.label }) }) });
  };
  const keep = (key, values = {}) => {                      // GUI5-T72: nothing is sent; the text stays, and a line says why
    setError(null);
    setNote({ kind: "line", app: "", text: t("new_session." + key, values), mark });
    return "keep";
  };
  const handle = (text) => {
    if (stage === "warning") {
      if (posting.current) return keep("decision_busy");
      if (warningAnswer(text)) { leaving.current = ""; return keep("decision_warning"); }
      if (leaving.current !== text) {                         // it goes to the author, whose new attempt leaves the review behind
        leaving.current = text;
        return keep("decision_warning_leave", { author: authorName || t("new_session.review_this_app") });
      }
      leaving.current = "";
      setNote(null);
      return false;
    }
    const intent = decisionIntent(text, stage);
    if (intent !== "confirm") requests.current += 1;          // an earlier request still being read leaves no late line
    if (intent === "message") {                               // any other text goes to the app, as before
      if (draft) setDraft(null);
      if (note) setNote(null);
      return false;
    }
    setError(null);
    if (intent === "confirm") {
      if (!draftReady) { setNote({ kind: "wait", app: "", text: "" }); return "keep"; }   // GUI5-T58: the text stays
      launchDraft();
      return true;
    }
    if (stage === "busy") { setNote({ kind: "line", app: "", text: t("new_session.decision_busy") }); return true; }
    // GUI5-T68: between the click and the approved POST a review is being sent: a «yes» to the result does not accept it.
    if (intent === "accept" && posting.current && !chain?.stop) return "keep";
    if (stage === "decide" && intent === "changes" && asksForReview(text)) return keep("decision_reviewed");   // GUI5-T72
    if (intent === "review") {
      if (!ask) return keep("decision_no_review");
      requestReview(text);
      return true;
    }
    if (draft) setDraft(null);
    setNote(null);
    if (intent === "accept") {                                // the person's Enter is the confirmation
      if (baseStage === "decide") { sendDecision("accept", ""); return true; }
      if (baseStage === "result" && plain?.can) { plain.accept(); return true; }
      return false;
    }
    const words = String(text).trim();                        // "changes": after a review, the text is the cause
    const suggested = words.toLowerCase() === applyText.toLowerCase();
    sendDecision("request_changes", suggested ? (analysis ? t("new_session.decision_apply_cause") : reviewCause) : words.slice(0, 500));
    return true;
  };
  const menuKeys = !simple || gone ? "" : [plain?.can && !reviewing && !plain.confirming ? "accept" : "", ask && !panel.open ? "review" : "",
    decide && !confirming ? "decide-accept" : "", decide && !confirming ? "decide-changes" : ""].filter(Boolean).join(",");
  const run = (key) => {
    setError(null);
    if (key === "accept") plain?.open();
    else if (key === "review") openPanel();
    else if (key === "decide-accept") setConfirming("accept");
    else if (key === "decide-changes") setConfirming("request_changes");
  };
  // Enter on the empty box is the confirmation of the line that waits (it says so under the box); otherwise it does nothing.
  // GUI5-T58: while that confirmation still waits for a read, a line says so (it goes when it can be confirmed).
  const enter = () => {
    if (stage !== "confirm") return false;
    if (draftReady) launchDraft();
    else setNote({ kind: "wait", app: "", text: "" });
    return true;
  };
  const waits = Boolean(draft) && !draftReady;
  useEffect(() => { if (!waits) setNote((value) => (value?.kind === "wait" ? null : value)); }, [waits]);
  const waitText = note?.kind === "wait" && waits ? t("new_session.decision_not_ready") + " " + (chainWaitText(draftSummary) || draftSpent) : "";
  if (hub) hub.current = gone ? null : { handle, run, enter };
  // GUI5-T68: while Enter cannot confirm yet, the hint says what is missing.
  const hintText = stage !== "confirm" ? "" : draftReady ? t("new_session.decision_confirm_hint") : chainWaitText(draftSummary) || draftSpent;
  useEffect(() => { if (onHint) onHint({ text: busy ? "" : suggestion, menu: menuKeys, hint: hintText }); }, [suggestion, menuKeys, busy, hintText]);
  useEffect(() => () => { if (onHint) onHint(null); if (hub) hub.current = null; }, []);

  // GUI5-T70: the panel opens in view on its title and gives the focus back to what opened it. A review asked for in writing is
  // only brought into view: the focus stays in the box, where Enter confirms it.
  const askButton = useRef(null);
  const panelTitle = useTitleFocus(panel.open && !working, () => [askButton.current,
    simple ? document.querySelector?.(".ns-plus") : null, composerInput()], !panel.loading);
  const draftBox = useRef(null);
  const draftOpen = Boolean(draft) && !working;
  useEffect(() => { if (draftOpen) draftBox.current?.scrollIntoView?.({ block: "start" }); }, [draftOpen]);

  const noneShown = note?.kind === "none";
  const noneApp = noneShown ? note.app : "";
  if (gone) return null;   // a reviewer's own chat has no review; after «request changes» the author goes on
  if (!ask && !panel.open && !line && !shownError && !decide && !chainRow && !draft && !note && !analysis && !suggestReview && !quotaLine) return null;
  const appText = (choice) => {
    const shown = choice.id === chosen?.id ? chosenModel : choice.model;
    return !simple && shown ? `${choice.label} · ${shown}` : choice.label;
  };
  // GUI5-T68: what was confirmed hides while its review runs; a POST that fails before creating anything shows it again.
  const panelShown = panel.open && !working;
  const draftShown = Boolean(draft) && !working;
  const draftReasons = draft ? reasonsFor(draft.executorId, draft.label, draft.model) : [];
  // ORQ-T73a: above the confirmation of a chain, so it is read before the button, what the «accept on confirm» setting
  // also accepts and what it does not.
  const quotaNote = quotaPolicy === "accept_on_confirm"
    ? html`<p class="ns-chain-quota-note" role="note">${t("new_session.chain_quota_accept_on_confirm")}</p>` : null;
  // ORQ-T73b: with «whole_chain», before the confirmation too, how far one acceptance under 10 % will reach.
  const scopeNote = quotaRead === "read" && quotaScope === "whole_chain"
    ? html`<p class="ns-chain-scope-note muted" role="note">${t("new_session.chain_quota_scope_note")}</p>` : null;
  return html`<div class="ns-review">
    ${(reviewerId || starting) && (line || chainRow || analysis) && html`<h4 class="ns-topic-heading">${t("new_session.chat_review_topic", { title: title || t("new_session.single_executor_session") })}</h4>`}
    ${suggestReview && !draft && html`<p class="ns-decision-reason" role="status">${t("new_session.decision_suggest", { app: proposal.label,
      reason: rule.reason === "asked" ? t("new_session.decision_reason_asked")
        : t(rule.files === 1 ? "new_session.decision_reason_file" : "new_session.decision_reason_files", { files: rule.files, minutes: rule.minutes }) })}</p>`}
    ${ask && !panel.open && !simple && html`<div class="ns-review-actions">
      <button type="button" ref=${askButton} class="btn secondary" aria-expanded="false" ...${helpFor("chat.executor_launch", { scope: "review-ask" })}
        onClick=${openPanel}>${t("new_session.review_ask")}</button>
      <${Help} topic="chat.executor_launch" compact=${true} scope="review-ask" />
    </div>`}
    ${panelShown && html`<section class="ns-review-panel" aria-label=${t("new_session.review_panel")}>
      <h4 class="ns-review-title" tabindex="-1" ref=${panelTitle}>${t("new_session.review_panel")}</h4>
      ${chosen && quotaNote}
      ${chosen && scopeNote}
      <${Help} topic="chat.executor_launch" compact=${true} scope="review-panel" />
      ${panel.loading && html`<p class="muted small" role="status">${t("new_session.review_loading")}</p>`}
      ${chosen && html`<fieldset class="ns-review-choices">
        <legend>${t("new_session.review_app")}</legend>
        ${choices.map((choice) => html`<label key=${choice.id} class="ns-executor-choice">
          <input type="radio" name="ns-review-app" data-kind="review-app" data-value=${choice.id} checked=${choice.id === chosen.id}
            disabled=${busy} ...${helpFor("chat.executor_launch", { scope: "review-panel" })} onClick=${() => setPanel((value) => ({ ...value, pick: { executorId: choice.id, model: choice.model } }))} />
          <span>${appText(choice)}</span></label>`)}
      </fieldset>`}
      ${chosen && (!simple || showModels) && chosen.models.length > 0 && html`<fieldset class="ns-review-choices">
        <legend>${t("new_session.review_model")}</legend>
        ${chosen.models.map((model) => html`<label key=${model || "app-default"} class="ns-executor-choice">
          <input type="radio" name="ns-review-model" data-kind="review-model" data-value=${model} checked=${model === chosenModel}
            disabled=${busy || Boolean(modelSpentText(chosenRow, model))} ...${helpFor("chat.executor_launch", { scope: "review-panel" })} onClick=${() => setPanel((value) => ({ ...value, pick: { executorId: chosen.id, model } }))} />
          <span>${appModelName(model)}</span>${modelSpentText(chosenRow, model) && html`<small>${modelSpentText(chosenRow, model)}</small>`}</label>`)}
      </fieldset>`}
      ${chosenSpent && html`<p class="ns-review-hint ns-model-spent" role="status">${chosenSpent}</p>`}
      ${chosen?.id === author?.executorId && html`<p class="ns-review-hint">${t("new_session.review_same_app", { app: chosen.label })}</p>`}
      ${reasons.length > 0 && html`<ul class="ns-review-reasons" aria-label=${t("new_session.confirm_reasons")}>
        ${reasons.map((reason) => html`<li key=${reason}>${reason}</li>`)}</ul>`}
      ${chosen && html`<div class="ns-chain-plan">
        <p role="status">${chainPlanText({ reviewer: chosenModel && (!simple || showModels) ? `${chosen.label} (${modelLabel(chosenModel)})` : chosen.label,
          author: authorName || t("new_session.review_this_app"), rounds: 0 })}</p>
        <${ChainConfirm} summary=${panelSummary} simple=${simple} busy=${busy} onReread=${onReread}
          onRereadSettings=${readQuotaPolicy} />
      </div>`}
      <div class="ns-review-actions">
        ${chosen && html`<button type="button" class="btn" disabled=${busy || !panelSummary?.ready || Boolean(chosenSpent)} ...${helpFor("chat.executor_launch", { scope: "review-launch" })}
          onClick=${launchReview}>${t("new_session.review_start")}</button>
        <${Help} topic="chat.executor_launch" compact=${true} scope="review-launch" />`}
        ${chosen && simple && !showModels && chosen.models.length > 0 && html`<button type="button" class="btn secondary ns-review-model-toggle"
          disabled=${busy} aria-expanded="false" ...${helpFor("chat.executor_launch", { scope: "review-models" })}
          onClick=${() => setShowModels(true)}>${t("new_session.review_model_choose")}</button>
        <${Help} topic="chat.executor_launch" compact=${true} scope="review-models" />`}
        <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("chat.executor_launch", { scope: "review-cancel" })}
          onClick=${() => setPanel(closedPanel)}>${t("new_session.cancel")}</button>
        <${Help} topic="chat.executor_launch" compact=${true} scope="review-cancel" />
      </div>
    </section>`}
    ${noneShown && html`<p class="ns-review-none" role="status">${noneApp ? t(note.paused ? "new_session.review_none_paused" : "new_session.review_none_app", { app: noneApp })
      : t("new_session.review_none")} <a href=${routeHref("apps")} ...${helpFor("chat.connect_other", { scope: "review-none" })}>${t("new_session.apps_agents")}</a></p>
      <${Help} topic="chat.connect_other" compact=${true} scope="review-none" />`}
    ${line && !folded && !quotaWait && !(chainRow?.phase === "running" && chain.step === "reviewing" && (chain.round || 0) > 0) && html`<p class=${"ns-review-line ns-app-" + chatAppColor(reviewerApp) + (line.phase === "failed" ? " ns-review-failed" : "")} role="status">
      <span key=${line.phase}>${line.text}</span>${started !== null ? html`<${TrackClock} started=${started} />` : null}</p>`}
    ${folded && html`<p class=${"ns-review-reviewed ns-app-" + chatAppColor(reviewerApp)} role="status">${t("new_session.review_reviewed", { app: reviewerFull })} <strong class=${"ns-review-verdict ns-verdict-" + (verdict || "unknown")}>${verdictText}</strong><span
      aria-hidden="true"> · </span><a class="ns-review-full" href=${execThreadHref(reviewerId)}
      ...${helpFor("chat.executor_launch", { scope: "review-full" })}>${t("new_session.review_full")}</a></p>
      <${Help} topic="chat.executor_launch" compact=${true} scope="review-full" />`}
    ${result && (!chain || (!chainBusy && !analysis)) && html`<div class=${"ns-review-answer ns-app-" + chatAppColor(reviewerApp)} aria-label=${t("new_session.review_answer")}>
      <p>${result.summary}</p>
      <${ReportCard} key=${result.ref} result=${result} token=${token} />
    </div>`}
    ${analysis && !chainBusy && html`<div class="ns-analysis" role="group" aria-label=${t("new_session.chain_analysis", { author: authorName })}>
      ${typeof analysis.summary === "string" && analysis.summary && html`<p>${analysis.summary}</p>`}
      ${analysisNotes.length > 0 && html`<ul class="ns-analysis-decisions">${analysisNotes.map((item, index) => html`<li key=${index}>${item}</li>`)}</ul>`}
    </div>`}
    ${sensitive.length > 0 && html`<p class="ns-review-note" role="status">${t("new_session.chain_sensitive", { paths: sensitive.join(", ") })}</p>`}
    ${quotaLine?.moved && html`<p class="ns-review-error message error" role="alert">${quotaLine.text}</p>`}
    ${chainRow && html`<p class=${"ns-chain-line" + (chainRow.phase === "stopped" ? " ns-chain-stopped" : "")} role="status">
      <span key=${chainRow.text}>${chainRow.text}</span>${chainRow.clock ? html`<${TrackClock} started=${analyzingSince.current} />` : null}</p>`}
    ${quotaWait && html`<div class="ns-chain-quota" role="group" aria-label=${t("new_session.chain_quota_label")}>
      <div class="ns-review-actions">
        <button type="button" class="btn" disabled=${busy} ...${helpFor("chat.executor_launch", { scope: "chain-continue" })}
          onClick=${() => answerWarning(true)}>${t("new_session.chain_quota_continue")}</button>
        <${Help} topic="chat.executor_launch" compact=${true} scope="chain-continue" />
        <button type="button" class="btn secondary" disabled=${busy && !answerReading} ...${helpFor("chat.executor_launch", { scope: "chain-stop" })}
          onClick=${() => answerWarning(false)}>${t("new_session.stop")}</button>
        <${Help} topic="chat.executor_launch" compact=${true} scope="chain-stop" />
      </div>
      ${quotaLine && !quotaLine.moved && html`<p class="ns-review-error message error" role="alert">${quotaLine.text}</p>`}
    </div>`}
    ${following && state !== "running" && html`<${StopRun} key=${taskId + ":chain"} taskId=${taskId} token=${token} chain=${true}
      starting=${() => sendingNow.current} earlier=${(answer) => planBefore.current !== "" && planOf(answer) === planBefore.current} onStopped=${() => { onRefresh(); }} />`}
    ${decide && !confirming && html`<p class="ns-decision-prompt">${t("new_session.decision_work_prompt", { author: authorName || t("new_session.review_this_app") })}</p>`}
    ${decide && !confirming && !simple && html`<div class="ns-review-decision"><div class="ns-review-actions">
      <button type="button" class="btn" disabled=${busy} aria-expanded="false" ...${helpFor("thread.approve", { scope: "review-accept" })}
        onClick=${() => { setError(null); setConfirming("accept"); }}>${t("new_session.review_accept")}</button>
      <${Help} topic="thread.approve" compact=${true} scope="review-accept" />
      <button type="button" class="btn secondary" disabled=${busy} aria-expanded="false" ...${helpFor("thread.approve", { scope: "review-changes" })}
        onClick=${() => { setError(null); setConfirming("request_changes"); }}>${t("new_session.review_changes")}</button>
      <${Help} topic="thread.approve" compact=${true} scope="review-changes" />
    </div></div>`}
    ${decide && confirming && html`<div class="ns-review-decision"><div class="ns-review-confirm" role="group" aria-label=${t("new_session.review_confirm")}>
      <p>${t("new_session.review_confirm")}</p>
      <div class="ns-review-actions">
        <button type="button" class="btn" disabled=${busy} ...${helpFor("thread.approve", { scope: "review-yes" })}
          onClick=${confirm}>${t("new_session.review_yes")}</button>
        <${Help} topic="thread.approve" compact=${true} scope="review-yes" />
        <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("thread.approve", { scope: "review-no" })}
          onClick=${() => setConfirming(null)}>${t("new_session.cancel")}</button>
        <${Help} topic="thread.approve" compact=${true} scope="review-no" />
      </div>
    </div></div>`}
    ${draftShown && quotaNote}
    ${draftShown && scopeNote}
    ${draftShown && html`<div class="ns-chain-plan" ref=${draftBox} role="group" aria-label=${t("new_session.chain_plan_label")}>
      <p>${chainPlanText({ reviewer: draft.model ? `${draft.label} (${modelLabel(draft.model)})` : draft.label, author: authorName || t("new_session.review_this_app"),
        rounds: draft.rounds, defaulted: draft.defaulted, capped: draft.capped, analyze: true })}</p>
      ${draftReasons.length > 0 && html`<ul class="ns-review-reasons" aria-label=${t("new_session.confirm_reasons")}>
        ${draftReasons.map((reason) => html`<li key=${reason}>${reason}</li>`)}</ul>`}
      ${draftSpent && html`<p class="ns-review-hint ns-model-spent" role="status">${draftSpent}</p>`}
      <${ChainConfirm} summary=${draftSummary} simple=${simple} busy=${busy} onReread=${onReread}
        onRereadSettings=${readQuotaPolicy} />
      <div class="ns-review-actions">
        <button type="button" class="btn" disabled=${busy || !draftReady} ...${helpFor("chat.executor_launch", { scope: "chain-confirm" })}
          onClick=${launchDraft}>${t("new_session.decision_confirm")}</button>
        <${Help} topic="chat.executor_launch" compact=${true} scope="chain-confirm" />
        <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("chat.executor_launch", { scope: "chain-cancel" })}
          onClick=${() => setDraft(null)}>${t("new_session.cancel")}</button>
        <${Help} topic="chat.executor_launch" compact=${true} scope="chain-cancel" />
      </div>
    </div>`}
    ${note?.kind === "reading" && html`<p class="muted" role="status">${note.text}</p>`}
    ${(note?.kind === "line" || waitText) && html`<p class="ns-review-note" role="status">${waitText || note.text}</p>`}
    ${shownError && !quotaWait && html`<p class="ns-review-error message error" role="alert">${shownError}</p>`}
  </div>`;
}

// UX-T34: an app that only asks something ends as «blocked»; its questions are right below, so no verdict is shown (`asking`).
function ReportCard({ result, token, asking = false }) {
  const [viewer, setViewer] = useState(null);
  const risks = Array.isArray(result?.risks) ? result.risks.filter((value) => typeof value === "string" && value.trim()) : [];
  const paths = Array.isArray(result?.paths) ? result.paths.filter((value) => typeof value === "string" && value.trim()) : [];
  const usage = result?.usage && typeof result.usage === "object" && !Array.isArray(result.usage)
    ? Object.entries(result.usage).filter(([key, value]) => key && (typeof value === "string" || typeof value === "number")) : [];
  const verdict = typeof result?.verdict === "string" && !asking ? result.verdict : "";
  if (!verdict && !risks.length && !paths.length && !usage.length) return null;
  const read = async (path) => {
    const url = reportArtifactUrl(path, result.task_id);
    if (!url) { setViewer({ path, error: true }); return; }
    setViewer({ path, loading: true });
    try {
      const artifact = await apiGet(url, token);
      setViewer({ path, content: artifact.content, nonText: artifact.encoding !== "utf-8", truncated: !artifact.eof });
    } catch (_) { setViewer({ path, error: true }); }
  };
  const verdicts = ["ready", "needs_changes", "blocked", "failed"];
  return html`<div class="ns-executor-report" aria-label=${t("new_session.report.title")}>
    <strong>${t("new_session.report.title")}</strong>
    ${verdict ? html`<p>${t("new_session.report.verdict_label")}: <strong class="ns-report-verdict">${verdicts.includes(verdict)
      ? t("new_session.report.verdict." + verdict) : verdict}</strong></p>` : null}
    ${risks.length ? html`<div><strong>${t("new_session.report.risks")}</strong><ul>${risks.map((risk) => html`<li>${risk}</li>`)}</ul></div>` : null}
    ${usage.length ? html`<div><strong>${t("new_session.report.usage")}</strong><dl>${usage.map(([key, value]) => html`<dt>${key}</dt><dd>${value}</dd>`)}</dl></div>` : null}
    ${paths.length ? html`<div><strong>${t("new_session.report.paths")}</strong><ul>${paths.map((path, index) => html`<li key=${index}>
      <a class="ns-report-link" href=${reportArtifactUrl(path, result.task_id) || "#"}
        ...${helpFor("chat.executor_launch", { scope: "report-" + index })}
        onClick=${(event) => { event.preventDefault(); read(path); }}>${path}</a>
      <${Help} topic="chat.executor_launch" scope=${"report-" + index} compact=${true} /></li>`)}</ul></div>` : null}
    ${viewer ? html`<div role="status"><strong>${viewer.path}</strong>
      ${viewer.loading ? html`<p>${t("new_session.report.loading")}</p>` : viewer.error ? html`<p>${t("new_session.report.unavailable")}</p>`
        : viewer.nonText ? html`<p>${t("new_session.report.non_text")}</p>` : html`<pre>${viewer.content}</pre>`}
      ${viewer.truncated ? html`<p>${t("new_session.report.truncated")}</p>` : null}
    </div>` : null}
  </div>`;
}

// GUI5-T36: the executor pill opens a menu of apps: the chosen one first with a mark, each with its «model · level» in gray and
// its quota in one line. UX-T33: a row opens its models under it, and beside the list (under it on a phone, always in view) one control
// of effort shows the levels of the chosen model, whatever app the person is looking at. Both live inside the popover, so a click in them
// does not close it (SinglePicker closes on a pointerdown outside). Keys: ↑ ↓ Home End between apps; → or Enter open the models; there
// ↑ ↓ move, Enter or Space choose and go to the effort, ← or Esc go back to the app; Esc elsewhere closes the popover and gives the
// focus back to the pill. Choosing a model keeps the menu open while it has levels; choosing a level closes it.
// rows: [{ id, label, openable, reason, warning, agyNotice, parts, quota, quotaLines, panel, pick(kind, value) }].
const PANEL_ID = "ns-executor-panel";
const elementsIn = (root, test, found = []) => {
  for (const node of root?.childNodes || []) {
    if (node.nodeType !== 1) continue;
    if (test(node)) found.push(node);
    elementsIn(node, test, found);
  }
  return found;
};
const isChoiceRadio = (node) => node.localName === "input" && Boolean(node.getAttribute("data-kind")) && !node.disabled;
const modelParts = (parts) => parts.map((part, index) => (index === 0 ? displayKnownModel(part) : part));

function ExecutorMenu({ rows, selectedId, busy, active, close, onChoose, status, footer, models = [], onPickModel = null }) {
  const [firstId] = useState(selectedId);     // the order is kept while the menu is open, so the rows do not jump
  const order = orderExecutorChoices(rows.filter((row) => row.connected !== false), firstId);
  const offRows = rows.filter((row) => row.connected === false);   // UX-T08: the apps that are not connected go last
  const opens = (id) => order.some((row) => row.id === id && row.openable);
  const [panelId, setPanelId] = useState(() => (opens(selectedId) ? selectedId : ""));
  const [want, setWant] = useState(() => (active ? { kind: "row", id: null, reveal: true } : null));
  const listRef = useRef(null);
  const panelRef = useRef(null);
  const effortRef = useRef(null);
  const panelRow = order.find((row) => row.id === panelId && row.openable) || null;
  // UX-T33: the effort is always of this one. MOD-T11: a model that is gone has none.
  const chosenRow = order.find((row) => row.id === selectedId && row.openable && !row.panel.gone) || null;
  const tabId = panelRow?.id || order[0]?.id;
  const rowNodes = () => elementsIn(listRef.current, (node) => Boolean(node.getAttribute("data-executor")));

  useEffect(() => {   // a focus request waits until its row or radio is drawn
    if (!want) return;
    let target = null;
    if (want.kind === "row") {
      const items = rowNodes();
      target = want.id ? items.find((node) => node.getAttribute("data-executor") === want.id) : items[0];
    } else {
      const radios = elementsIn((want.kind === "effort" ? effortRef : panelRef).current, isChoiceRadio);
      target = radios.find((node) => node.checked) || radios[0];
    }
    if (target) {
      target.focus?.();
      if (want.reveal) showPanel(target);
      setWant(null);
    }
  });

  // UX-T33: the models open under their row: the menu scrolls just enough to show them, and never past the row itself.
  function showPanel(row) {
    const box = row.closest?.(".ns-auto-popover");
    if (!box || !panelRef.current?.getBoundingClientRect) return;
    const view = box.getBoundingClientRect(), models = panelRef.current.getBoundingClientRect(), strip = effortRef.current?.getBoundingClientRect();
    const end = strip && strip.left <= models.left ? strip.top : view.bottom;      // on a phone the effort is a strip at the foot
    box.scrollTop += Math.max(0, Math.min(models.bottom - end, row.getBoundingClientRect().top - view.top - 12));
  }

  const openPanel = (id, focusInside) => {
    if (!opens(id)) return;
    setPanelId(id);
    setWant(focusInside ? { kind: "panel" } : { kind: "row", id, reveal: true });   // the row that was used stays in view when another one folds
  };
  function choose(kind, value, keyboard = false) {
    const row = kind === "effort" ? chosenRow : panelRow;
    if (!row || busy) return;
    const result = row.pick(kind, value);
    if (!result) return;
    // The level in use may be only the nearest one: confirming it is no new choice, so the one the person wanted stays.
    const confirms = kind === "effort" && row.panel.efforts.some((item) => item.checked && item.value === value);
    onChoose(row.id, confirms ? { ...result, level: "" } : result);
    if (result.done) close(true);
    else if (keyboard && kind === "model") setWant({ kind: "effort" });
  }
  function listKeys(event) {
    const id = event.target?.getAttribute?.("data-executor");
    if (!id) return;
    const index = order.findIndex((row) => row.id === id);
    const step = { ArrowDown: index + 1, ArrowUp: index - 1, Home: 0, End: order.length - 1 }[event.key];
    if (step !== undefined) {
      event.preventDefault();
      const next = order[(step + order.length) % order.length];
      rowNodes().find((node) => node.getAttribute("data-executor") === next.id)?.focus?.();
    } else if (event.key === "ArrowRight" || event.key === "Enter") {
      event.preventDefault();
      openPanel(id, true);
    } else if (event.key === "ArrowLeft" && panelId === id) {
      event.preventDefault();
      setPanelId("");
    }
  }
  // The same keys for the models of an app and for the levels; only the models have a row to go back to.
  function radioKeys(event, box, back) {
    if (back && (event.key === "ArrowLeft" || event.key === "Escape")) {
      event.preventDefault();      // here Esc goes back to the app; SinglePicker leaves a handled Esc alone
      event.stopPropagation();
      setWant({ kind: "row", id: panelId });
      return;
    }
    const target = event.target;
    if (!target || !isChoiceRadio(target)) return;
    const radios = elementsIn(box.current, isChoiceRadio);
    const index = radios.indexOf(target);
    const step = { ArrowDown: index + 1, ArrowUp: index - 1, Home: 0, End: radios.length - 1 }[event.key];
    if (step !== undefined) {
      event.preventDefault();      // a radio would also choose on an arrow: here the arrows only move
      radios[(step + radios.length) % radios.length].focus?.();
    } else if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
      event.preventDefault();
    } else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();      // Enter would also send the form around the box
      choose(target.getAttribute("data-kind"), target.getAttribute("data-value"), true);
    }
  }

  const choice = (item) => html`<label key=${item.value || "app-default"} class="ns-executor-choice">
    <input type="radio" name="ns-executor-model-choice" data-kind="model" data-value=${item.value}
      checked=${item.checked} disabled=${busy || Boolean(item.spent || item.gone)} ...${helpFor("chat.executor_launch", { scope: "picker" })} onClick=${() => choose("model", item.value)} />
    <span>${displayKnownModel(item.label)}</span>${!item.value && html`<small>${t("new_session.app_model_help")}</small>`}
    ${(item.spent || item.gone) && html`<small class="ns-model-off">${item.spent || item.gone}</small>`}
  </label>`;
  const modelView = panelModels(panelRow?.panel.models);   // EXA-T20d: the models the app confirmed, and the ones it has not
  const refusedLevels = chosenRow?.panel.refused || [];
  // EXA-T20d: «Other model…» takes a name the person types (only apps with their own models, not agy's groups). Its button says
  // the same as a click on a radio: the panel's pick returns null for a bad shape or a model the app refused in this version.
  const [other, setOther] = useState("");
  const otherName = other.trim();
  const otherGone = panelRow?.panel.other && otherName ? panelRow.goneOf(otherName) : "";   // MOD-T11: retired, or refused
  const otherReady = Boolean(panelRow?.panel.other) && !busy && Boolean(panelRow.pick("model", otherName));
  const useOther = () => { if (otherReady) { choose("model", otherName); setOther(""); } };
  const otherKeys = (event) => {
    if (event.key === "Enter") {
      event.preventDefault();       // Enter would also send the form around the box
      useOther();
    }
    if (event.key !== "Escape") event.stopPropagation();   // the arrows move the cursor here; only Esc goes back to the list
  };
  const modelSections = [["local_pc", models.filter((item) => item.id === "ollama")],
    ["cloud_services", models.filter((item) => item.id !== "ollama")]];
  const panel = () => html`<div class="ns-executor-panel" id=${PANEL_ID} ref=${panelRef} role="group"
      aria-label=${t("new_session.models_of", { app: panelRow.label })} onKeyDown=${(event) => radioKeys(event, panelRef, true)}>
      ${panelRow.warning && html`<span class="ns-picker-notice">${panelRow.warning}</span>`}
      ${(modelView.checked.length > 0 || modelView.unverified.length === 0) && html`<fieldset id="ns-executor-model"><legend>${t("new_session.model")}</legend>
        ${modelView.checked.map(choice)}
      </fieldset>`}
      ${modelView.unverified.length > 0 && html`<fieldset id="ns-executor-model-unverified" class="ns-executor-unverified">
        <legend>${t("new_session.models_unverified")}</legend>
        ${modelView.unverified.map(choice)}
      </fieldset>`}
      ${panelRow.panel.other && html`<div class="ns-executor-other">
        <label for="ns-executor-other-model">${t("new_session.other_model")}</label>
        <input type="text" id="ns-executor-other-model" value=${other} maxlength="80" autocomplete="off" spellcheck="false"
          placeholder=${t("new_session.other_model")} disabled=${busy} ...${helpFor("chat.executor_launch", { scope: "picker" })}
          onInput=${(event) => setOther(event.currentTarget.value)} onKeyDown=${otherKeys} />
        <button type="button" class="btn secondary ns-executor-other-use" disabled=${!otherReady}
          ...${helpFor("chat.executor_launch", { scope: "picker" })} onClick=${useOther}>${t("new_session.other_model_use")}</button>
        ${otherGone && html`<p class="ns-picker-refused-model" role="status">${otherGone}</p>`}
      </div>`}
      ${panelRow.quotaLines.map((line) => html`<span class="muted small" key=${line}>${line}</span>`)}
      ${panelRow.agyNotice && html`<span class="ns-picker-notice">${panelRow.agyNotice}</span>`}
    </div>`;
  return html`<div class=${"ns-executor-menu ns-picker-menu" + (chosenRow ? " has-effort" : "")}>
    <div class="ns-executor-list-col ns-picker-list-col">
      <section class="ns-auto-group"><h3>${t("model_picker.apps_pc")}</h3>
        ${status}
        <div class="ns-executor-picker" role="group" aria-label=${t("new_session.connected_executors")} ref=${listRef}
          onKeyDown=${listKeys}>
          ${order.map((row) => {
            const chosen = row.id === selectedId;
            const open = panelRow?.id === row.id;
            return html`<div class="ns-app-item" key=${row.id}><button type="button" data-executor=${row.id}
              class=${"ns-app-row" + (row.openable ? "" : " ns-picker-unavailable")} aria-current=${chosen ? "true" : undefined}
              aria-disabled=${row.openable ? undefined : "true"} aria-expanded=${row.openable ? String(open) : undefined}
              aria-controls=${open ? PANEL_ID : undefined} tabindex=${row.id === tabId ? "0" : "-1"}
              title=${row.openable ? t("new_session.models_of", { app: row.label }) : row.reason || undefined}
              ...${helpFor("chat.executor_launch", { scope: "picker" })} onClick=${() => (open ? setPanelId("") : openPanel(row.id, false))}>
              <span class="ns-app-mark" aria-hidden="true">${chosen ? "✓" : ""}</span>
              <span class="ns-executor-facts"><strong>${row.label}</strong>
                ${row.parts.length > 0 && html`<span class="ns-app-line">${modelParts(row.parts).join(" · ")}</span>`}
                ${row.reason && html`<span class="ns-picker-reason">${row.reason}</span>`}
                ${row.quota && html`<span class="ns-app-quota">${row.quota.text}</span>
                  <progress class="limit-bar mini" max="100" value=${row.quota.used} aria-hidden="true"></progress>`}
              </span>
              ${row.openable && html`<span class="ns-app-chevron" aria-hidden="true">${open ? "⌄" : "›"}</span>`}
            </button>${open && panel()}</div>`;
          })}
        </div>
      </section>
      ${onPickModel && html`<div onKeyDown=${pickerListKeys}>${modelSections.map(([group, items]) => items.length > 0
        && html`<section key=${group} class="ns-auto-group"><h3>${t("model_picker." + group)}</h3>
          ${items.map((item) => html`<button type="button" key=${item.id} class="ns-auto-option" ...${helpFor("chat.single_model")}
            onClick=${() => onPickModel(item.id)}>
            <span><strong>${item.label}</strong><small>${item.verificationLabel || t("model_picker.connected")}</small></span>
            <span class="ns-auto-quota">${item.quota[0] || t("model_picker.ready")}</span>
          </button>`)}
        </section>`)}</div>`}
      ${offRows.length > 0 && html`<section class="ns-auto-group"><h3>${t("model_picker.disconnected", { count: offRows.length })}</h3>
        <div onKeyDown=${pickerListKeys}>${offRows.map((row) => html`<button type="button" key=${row.id} class="ns-auto-connect"
          ...${helpFor("chat.connect_other")} onClick=${() => { close(); location.hash = routeHref("apps"); }}>
          <span><strong>${row.label}</strong><small>${row.reason || t("model_picker.not_connected")}</small></span>
          <span>${t("model_picker.connect_in_apps")}</span></button>`)}</div>
      </section>`}
      ${footer}
    </div>
    ${chosenRow && html`<div class="ns-effort-col" ref=${effortRef} onKeyDown=${(event) => radioKeys(event, effortRef, false)}>
      <${EffortControl} id="ns-executor-effort" efforts=${chosenRow.panel.efforts} note=${chosenRow.panel.note} disabled=${busy}
        help=${helpFor("chat.executor_launch", { scope: "picker" })}
        onChoose=${(value) => choose("effort", value)} onConfirm=${(value) => choose("effort", value)} />
      ${refusedLevels.length > 0 && html`<p class="ns-picker-refused-effort">${t("new_session.effort_refused_note", {
        app: chosenRow.label, level: refusedLevels.map((value) => effortLabel(value)).join(", "), model: chosenRow.panel.model })}</p>`}
    </div>`}
  </div>`;
}

// GUI5-T62: what the new chat says after the old one was emptied: what stays, whether the old app goes on, and its address.
function ClearedNotice({ notice }) {
  return html`<p class="notice ns-cleared-notice" role="status">${[...(notice.taken ? [] : [t("chat_switch.cleared_notice")]),
    ...(notice.running ? [t("chat_switch.cleared_running_note")] : [])].join(" ") + " "}${notice.taskId && html`<a
    href=${execThreadHref(notice.taskId)}>${t("chat_switch.cleared_open_old")}</a>`}</p>`;   // no address without a launch name

}

// GUI5-T81: a message that did not arrive after its chat was left has no box to go back to. The chat on the screen takes it, as any refused
// message, when it is the same chat or a clean one with the same choices, and its box is empty (takeReturned). If not, it waits here, in the
// memory of this page, and a notice shows it whole until the person takes it or throws it away: what they are writing is never touched.
const returnedSends = { list: [], take: null, draw: null };
function keepReturned(list) {
  returnedSends.list = list;
  returnedSends.draw?.(list);
}
const dropReturned = (item) => keepReturned(returnedSends.list.filter((one) => one !== item));
function returnSend(item) {
  if (!returnedSends.take?.(item)) keepReturned([...returnedSends.list, item]);
}
const FOLLOW_UP_CODES = ["follow_up_busy", "follow_up_not_ready"];
const sendErrorText = (error) => (FOLLOW_UP_CODES.includes(error.code) ? t("new_session." + error.code) : folderErrorText(error) || errorText(error));

// `blocked`: the box has something else, so nothing is put in it; `busy`: this chat is sending, so its box takes nothing. A message for
// another chat is taken there: the link opens it.
function ReturnedSends({ chatId = "", blocked = false, busy = false, onFresh, onHere = null }) {
  const [list, setList] = useState(returnedSends.list);
  useLayoutEffect(() => {
    returnedSends.draw = setList;
    setList(returnedSends.list);
  }, []);
  return list.map((item, index) => {
    const scope = "returned-" + index;
    const away = item.follow && item.id !== chatId;
    const drop = () => { dropReturned(item); setTimeout(() => composerInput()?.focus?.({ preventScroll: true }), 0); };   // its button is gone
    const take = () => {
      if (!item.follow) { dropReturned(item); onFresh({ ...item, draft: item.text, notice: null }); }
      else if (onHere(item)) drop();
    };
    return html`<div key=${scope} class="ns-msg ns-bot notice ns-follow-resume ns-returned" role="status">
      <p>${item.unknown ? t("new_session.cut_unknown")
        : [t("chat_questions.not_sent", { app: item.app }), item.error ? sendErrorText(item.error) : ""].filter(Boolean).join(" ")}</p>
      <p class="ns-switch-exact" tabindex="0">${item.text}</p>
      ${!item.follow && html`<p class="muted small">${item.choice}</p>`}
      ${(away || item.unknown) && html`<a href=${execThreadHref(item.id)}>${t("chat_switch.cleared_open_old")}</a>`}
      ${!away && blocked && html`<p class="muted small">${t("new_session.blocker_unsent_text")}</p>`}
      <div class="actions">
        ${!away && html`<button type="button" class="btn secondary" disabled=${blocked || (item.follow && busy)} ...${helpFor("chat.executor_launch", { scope })}
          onClick=${take}>${t("new_session.edit_message")}</button>`}
        <button type="button" class="btn text" ...${helpFor("chat.executor_launch", { scope })}
          onClick=${drop}>${t("thread.office.discard")}</button>
        <${Help} topic="chat.executor_launch" compact=${true} scope=${scope} />
      </div>
    </div>`;
  });
}

// SES-T04: an executor is chosen and reviewed separately from the model-only ask_once flow.
// GUI5-T30: the same screen as the single session with a model. The executors, the model and the effort live in the pill's
// popover. The tracking card names the state and the last attempt in plain words; the raw values stay under «Technical
// details» (open by default in advanced mode). The box stays; «Fresh chat» clears the screen after a launch.
// GUI5-T38: «Where» shows what a send approves (app · model · effort · quota · folder and its permission), and «↑» or Enter is
// the approval: the text moves to the person's bubble, the box empties and the launch starts with the same body, token and
// `confirmed: true` as «Approve and launch». The card still comes first, with one line per reason, when the task can edit the
// folder, the quota is nearly used up or the app brings a quota warning (launchConfirmReasons). A refused launch gives
// the text back to the box, and only one launch is posted at a time.
// GUI5-T39a: the chat is the tracking: from the click, the app's bubble under the person's says «Working · <time>», the
// attention, then «Done · <time> · <tokens>» or the failure, and the answer follows as a bubble. The card under the chat
// keeps the plain state and the session link only in advanced mode; in simple mode it only folds the raw values.
function SingleExecutorSession({
  token, mock, connections, connectionLoading, connectionError, onRetry, onBack,
  task, onTaskChange, project, projects, onProject, onMode, onForm,
  initialExecutorId = "", fresh = null, onFreshTaken = null, onFreshChat = null, onSwitchModel = null, officeControl = null, folder = null, folderControl = null,
  onLaunched = null,   // GUI5-T27: the folder keeps the context this launch used
  notices = null, start = null, followUp = null,   // GUI5-T30: NewSession's notices, welcome lists and follow-up note
  reopenId = "",   // GUI5-T39b: the task of a launch whose chat is opened again from its address; it only reads
  onNoApp = null,   // UX-T07: simple mode found no active app, so the screen with a model takes over
  onRenew = null,   // USO-T18: the menu opened: ask for the quota again
}) {
  const folderBlocked = Boolean(folder) && folder.available === false;   // GUI5-T26
  const [executorId, setExecutorId] = useState(fresh?.executorId || initialExecutorId);   // GUI5-T62: `fresh`: the chat emptied before
  const [model, setModel] = useState(fresh?.model || "");
  const [wantedEffort, setWantedEffort] = useState(readEffort);   // UX-T33: the level the person chose for every app and model
  const [composer, setComposer] = useState({ options: [], loading: !reopenId, error: null });
  const [ready, setReady] = useState(false);
  const [busy, setBusy] = useState(false);
  const [launchError, setLaunchError] = useState(null);
  const [limitNotice, setLimitNotice] = useState(null);
  const [launched, setLaunched] = useState(null);
  const [tracking, setTracking] = useState({ data: null, error: null });
  const [menuSeq, setMenuSeq] = useState(0);   // GUI5-T36: after tracking, so the seeded-hook tests keep their positions
  const [sentTask, setSentTask] = useState("");   // GUI5-T38: the text in the person's bubble (last, for the same reason)
  // GUI5-T39a: the launch the chat follows ({ref, clickedAt}) and the bubble's clock (after sentTask, for the same reason).
  const [run, setRun] = useState(null);
  // GUI5-T39b: a reopened chat is «loading», «open», «missing» or «failed» (with its error); last, for the same reason.
  const [reopened, setReopened] = useState(reopenId ? { phase: "loading", error: null } : null);
  // UX-T16b: the chat goes on in the same task. The text of the next follow-up (its own box state: a reopened chat has no
  // draft), the follow-up waiting for its confirmation card, the person's bubble before the status has it, the refused resume
  // ({reason, text}), the «busy»/«not ready» line, and the folder and app facts the confirmation reads (last, as above).
  const [followText, setFollowText] = useState(() => (reopenId ? keptText(chatKey(reopenId)) : ""));   // UX-T34: what was not sent
  const [followDraft, setFollowDraft] = useState(null);
  const [followSent, setFollowSent] = useState(null);
  const [resumeIssue, setResumeIssue] = useState(null);
  const [followNotice, setFollowNotice] = useState("");
  const [followFacts, setFollowFacts] = useState(null);
  const followGate = useRef(null);                 // UX-T16b: the attempt a running follow-up started from; a late read of it is ignored
  const followReads = useRef(0);                   // GUI5-T57: the newest read of the follow-up's facts; only its answer is shown
  const posting = useRef(false);                   // GUI5-T38: one launch POST at a time (two clicks, a repeated Enter)
  const ownAddress = useRef("");                   // GUI5-T39b: the chat's address this screen put in the bar
  const [choiceInfoOpen, setChoiceInfoOpen] = useState(false);

  useEffect(() => {
    if (reopenId) return undefined;                // GUI5-T39b: a reopened chat chooses nothing
    let active = true;
    setComposer({ options: [], loading: true, error: null });
    apiGet("/gui/api/composer/executors", token).then(
      (data) => { if (active) setComposer((list) => ({ ...list, options: data.executors || [], loading: false, error: null })); },
      (failure) => { if (active) setComposer((list) => ({ ...list, options: [], loading: false, error: asError(failure) })); },
    );
    return () => { active = false; };
  }, [token, reopenId]);

  function renewChoices() {   // USO-T18: a pause that ended changes this list too
    onRenew?.();
    setWantedEffort(readEffort());            // UX-T33: another window may have changed it
    if (!composer.loading) readChoices();
  }
  function readChoices() {
    const turn = ++choiceReads.current;       // leaving the page moves it on
    const readFor = connections;              // USO-T20: the quota of the models is of these connections, also when the list cannot be read
    readChoiceList(token).then(
      (data) => { if (turn === choiceReads.current) setComposer({ options: data.executors || [], loading: false, error: null, readFor }); },
      () => { if (turn === choiceReads.current) setComposer((list) => ({ ...list, readFor })); });
  }

  useLayoutEffect(() => {   // CI-T16: at once, as the first app below: never over a model the person just chose
    if (!executorId || model) return;
    const option = composer.options.find((item) => item.executor_id === executorId);
    if (option) setModel(firstModel(option));
  }, [executorId, composer.options, model]);

  // UX-T07: in simple mode the box starts with an app already chosen: the app launched last in this browser (only its id is
  // kept), or the first active one. A saved app that is no longer active is forgotten. Choosing never turns an app on; without
  // an active app the screen with a model takes over and says where to activate one.
  // CI-T16: in the same draw that enables the rows: a moment later it would replace the app the person just chose.
  useLayoutEffect(() => {
    if (currentMode() !== "simple" || reopenId || executorId) return;
    if (connectionLoading || connectionError || !connections || composer.loading || composer.error) return;
    const active = buildModelPicker(connections).executors.filter((item) => item.selectable
      && composer.options.some((option) => option.executor_id === item.id && option.available === true));
    const stored = readNewSessionExecutor();
    if (stored && !active.some((item) => item.id === stored)) writeNewSessionExecutor("");
    const hit = active.find((item) => item.id === stored) || active[0];
    if (hit) chooseExecutor(hit.id);
    else if (onNoApp) onNoApp();
  }, [executorId, connections, connectionLoading, connectionError, composer.loading, composer.error, composer.options, reopenId]);

  // GUI5-T39a: the chat follows the launch from the click. While the POST is open it reads the task of the page's own
  // name (a 404 before the task exists, or any other error then, changes nothing on the screen); after it, the task the
  // POST names. At most once every 4 s, no read at once (the POST's answer brings the status), none once the task ends,
  // and a late read never takes a finished state back.
  // CI-T06: the read that sees the end stops the timer itself, as GUI5-T49 does for the reviewer. The cleanup of the next
  // draw runs a moment later, and a tick in between read the finished launch once more (seen on Linux, where short timers
  // are exact).
  const taskState = tracking.data?.task?.state;
  const followId = launched?.task_id || (run?.ref ? launchTaskId(run.ref) : "");
  const answered = Boolean(launched);
  useEffect(() => {
    if (!followId || TRACK_FINAL_STATES.includes(taskState)) return undefined;
    let active = true;
    let timer = null;
    const refresh = () => apiGet(EXECUTOR_STATUS_PATH + encodeURIComponent(followId), token).then(
      (data) => {
        if (!active) return;
        const cut = cutGuard.current;      // GUI5-T73: this read may already say what «Check again» would
        if (cut && !cut.card && !cut.checking && cutReceipt(cut.kind, data, cut.beforeData) === "received") {
          if (TRACK_FINAL_STATES.includes(data.task.state)) { active = false; clearInterval(timer); }
          settleCut(cut, "received", data);
          return;
        }
        const gate = followGate.current;   // UX-T16b: the read of the old, finished attempt (before the server moved) is not news
        if (gate !== null && TRACK_FINAL_STATES.includes(data?.task?.state) && (data.task.attempt ?? 0) <= gate) return;
        if (TRACK_FINAL_STATES.includes(data?.task?.state)) { active = false; clearInterval(timer); }
        setTracking((prev) => (TRACK_FINAL_STATES.includes(prev.data?.task?.state) ? prev : { data, error: null }));
      },
      (failure) => { if (active && answered) setTracking((prev) => ({ data: prev.data, error: asError(failure) })); },
    );
    timer = setInterval(refresh, TRACK_POLL_MS);   // as the run thread: the GUI never polls every 2 s or faster
    return () => { active = false; clearInterval(timer); };
  }, [followId, answered, token, taskState]);

  // UX-T16b: what the confirmation of a follow-up reads: the folder the task works in (its permission, as the server has it now)
  // and the app's quota row. Read when the chat is ready to go on; a folder that cannot be read counts as one that can be edited.
  const attemptCount = (tracking.data?.task?.attempts || []).length;
  const followKey = launched?.task_id && taskState === "submitted" ? launched.task_id + ":" + attemptCount : "";
  const chatRequest = tracking.data?.request || null;
  // GUI5-T56: the reads themselves, also for «Read again». A folder that could not be read is marked `unknown`: the follow-up
  // still asks as for one that can be edited (UX-T16b), but no permission is shown for it and a review chain waits for a read.
  // GUI5-T60: a list that was read without that folder also marks it `removed`: reading it again would never find it.
  // GUI5-T57: two reads may answer in any order; only the newest one is applied, so an older answer (or failure) changes nothing.
  const readFollowFacts = (key, apply) => {
    const folderId = chatRequest?.folder_id || "";
    const appId = chatRequest?.executor_id || executorId;
    const needConnections = !connections;
    const needFolders = Boolean(folderId) && folder?.id !== folderId;
    if (!needConnections && !needFolders) return false;   // the page already has both: nothing to read
    const turn = followReads.current + 1;
    followReads.current = turn;
    Promise.allSettled([
      needConnections ? readConnections(token) : Promise.resolve(connections),
      needFolders ? apiGet("/gui/api/project-folders", token) : Promise.resolve({ folders: [folder] }),
    ]).then(([connectionRead, folderRead]) => {
      if (turn !== followReads.current) return;
      const rows = connectionRead.status === "fulfilled" ? connectionRead.value?.connections || [] : [];
      let known = null;
      if (folderId) {
        const listed = folderRead.status === "fulfilled" && Array.isArray(folderRead.value?.folders) ? folderRead.value.folders : null;
        known = listed?.find((item) => item?.id === folderId) || null;
        if (!known) known = { id: folderId, name: "", path: "", permission: "write", available: true, unknown: true, removed: Boolean(listed) };
      }
      apply({ key, folder: known, connection: rows.find((item) => item.id === appId) || null });
    });
    return true;
  };
  useEffect(() => {
    if (!followKey) return undefined;
    let active = true;
    readFollowFacts(followKey, (next) => { if (active) setFollowFacts(next); });
    return () => { active = false; };
  }, [followKey, token, connections, folder]);
  // «Read again»: the folder is told as being read until the same reads answer; a reply for an older result is dropped.
  const rereadFacts = () => {
    const key = followKey;
    if (!key || !readFollowFacts(key, (next) => setFollowFacts((prev) => (prev?.key === key ? next : prev)))) return;
    setFollowFacts((prev) => (prev?.key === key ? { ...prev, folder: undefined } : prev));   // applied before the answer
  };

  // GUI5-T39b: the chat of a launch opened again from its address («#new/exec/<task id>»: a reload, Back, the history). It
  // reads the launch once and then is the same chat as after a launch: the follow above reads it every 4 s until it ends,
  // and the bubbles, the answer and the card below are the same code. Only a launch's task is read; anything else, or a
  // task that does not exist, is «not found».
  useEffect(() => {
    if (!reopenId) return undefined;
    if (!reopenId.startsWith(EXECUTOR_TASK_PREFIX) || reopenId === EXECUTOR_TASK_PREFIX) {
      setReopened({ phase: "missing", error: null });
      return undefined;
    }
    let active = true;
    apiGet(EXECUTOR_STATUS_PATH + encodeURIComponent(reopenId), token).then(
      (data) => {
        if (!active) return;
        setTracking({ data, error: null });
        setSentTask(typeof data?.request?.objective === "string" ? data.request.objective : "");
        setLaunched({ task_id: reopenId, launch: null });
        setReopened({ phase: "open", error: null });
      },
      (failure) => {
        if (!active) return;
        const error = asError(failure);
        setReopened([404, 422].includes(error.status) ? { phase: "missing", error: null } : { phase: "failed", error });
      },
    );
    return () => { active = false; };
  }, [reopenId, token]);

  // GUI5-T39b: from the click the address is this chat's own («#new/exec/<task id>»), put there without "hashchange", so
  // nothing on the screen moves and a reload opens this same chat. «Fresh chat», a refused launch and leaving this screen
  // for another one at the same address give «#new» back. Once the person goes to another address, the address is theirs.
  useEffect(() => {
    if (reopenId) return;
    if (followId) {
      ownAddress.current = execThreadHref(followId);
      replaceAddress(ownAddress.current);
    } else if (ownAddress.current) {
      if (location.hash === ownAddress.current) replaceAddress(NEW_ADDRESS);
      ownAddress.current = "";
    }
  }, [followId, reopenId]);
  useEffect(() => {
    if (reopenId || typeof window === "undefined" || typeof window.addEventListener !== "function") return undefined;
    const forget = () => { ownAddress.current = ""; };
    window.addEventListener("hashchange", forget);
    return () => {
      window.removeEventListener("hashchange", forget);
      if (ownAddress.current && location.hash === ownAddress.current) replaceAddress(NEW_ADDRESS);
    };
  }, [reopenId]);

  // GUI5-T39c: the history on the left hears of this launch at once (bus.js), not at its next minute: at the click and on a
  // refusal (post below), when the first read of the launch answers (its task exists) and when it ends. A reopened chat only
  // tells the end it sees. The notice only makes the sidebar read again: nothing here moves the chat or the address.
  const announced = useRef({ id: "", state: null });   // the launch told about and the last state seen
  useEffect(() => {
    const seen = tracking.data?.task;
    if (!followId || !seen || (seen.task_id && seen.task_id !== followId)) return;
    const before = announced.current.id === followId ? announced.current.state : null;
    announced.current = { id: followId, state: seen.state };
    const ended = TRACK_FINAL_STATES.includes(seen.state);
    if (before === null ? !reopenId : ended && !TRACK_FINAL_STATES.includes(before)) {
      publishLocal({ type: EXECUTOR_LAUNCH_EVENT, task_id: followId });
    }
  }, [tracking.data, followId, reopenId]);

  // EXA-T22: the person stopped this run ({id, at}); last of the hooks, so the seeded-hook tests keep their positions.
  const [stopped, setStopped] = useState(null);
  // GUI5-T49: what the finished chat offers in its box ({text, menu}: the gray suggestion and the entries of «＋») and the
  // way to it (the review section reads a sent text first and runs the entries); after `stopped`, for the same reason.
  const [offerUi, setOfferUi] = useState(null);
  const decisionHub = useRef(null);
  const statusReads = useRef({ asked: 0, shown: 0, chat: "" });   // GUI5-T68: the reads of refreshAfterAccept: a late one never covers a newer one
  // GUI5-T72: «Apply the changes now»: the read before it, why the last click started nothing, and its card ({text, folder,
  // connection}: the request of the round and the facts just read).
  const [applying, setApplying] = useState(false);
  const [applyIssue, setApplyIssue] = useState("");
  const [roundCard, setRoundCard] = useState(null);
  const applyRead = useRef(false);
  const applyRef = useRef(null);
  // GUI5-T70: «Confirm this launch» opens in view on its title; closed, the focus goes back to the box. `early`: the text the
  // person tried to send while the apps were still being read. Last, for the same reason.
  const cardShown = (ready && !launched) || followDraft !== null || Boolean(roundCard);
  const cardTitle = useTitleFocus(cardShown, () => [applyRef.current, composerInput()]);
  const [early, setEarly] = useState(false);
  const readingApps = connectionLoading || composer.loading;
  useEffect(() => { if (!readingApps) setEarly(false); }, [readingApps]);
  // GUI5-T72: a round that started some other way (another tab) leaves nothing to confirm and no old cause; and a chat the
  // person left (this component goes with it) is no chat any more, so a click that was still reading starts nothing.
  useEffect(() => {
    if (taskState !== "needs_changes") setRoundCard(null);
    if (taskState === "submitted") setApplyIssue("");      // not at «running»: the click's own run may be refused right after
  }, [taskState]);
  useEffect(() => () => { statusReads.current.chat = null; }, []);
  // GUI5-T62: the notice of the chat just emptied ({taskId, running}), and whether this screen was left: a launch POST that
  // ends after that writes nothing in the next chat. The notice goes with the next message (post below) or with this screen; the
  // choice is taken once, so a later screen never starts with it. Last, for the same reason.
  const [clearNotice, setClearNotice] = useState(fresh?.notice || null);
  const leftChat = useRef(false);
  const leaveCut = useRef(null);                   // GUI5-T81
  useEffect(() => () => { leftChat.current = true; leaveCut.current?.(); }, []);
  useEffect(() => {
    if (!fresh) return;
    if (onFreshTaken) onFreshTaken();
    composerInput()?.focus?.({ preventScroll: true });
  }, []);
  useEffect(() => { if (clearNotice) composerInput()?.focus?.({ preventScroll: true }); }, [clearNotice]);
  // GUI5-T64: continuing this chat with another app or model has its own choice and its own card (chat-switch.js): it never
  // changes the app of this screen. The card lives in a ref too, so what a read brings joins it as it is then; `switchKept` is
  // a message of a closed card that the box could not take. Last, for the same reason.
  const [switchCard, setSwitchCard] = useState(null);
  const switchNow = useRef(null);
  const switchKept = useRef("");
  const switchReads = useRef(0);                   // closing the card, or another app, drops the read that is still open
  const [switchConnections, setSwitchConnections] = useState(null);
  const [switchMenu, setSwitchMenu] = useState({ seq: 0, ask: false, reading: false, error: null });
  const switchMenuReads = useRef(0);
  const [switchFailure] = useState(() => consumeStopWaitingFailure(reopenId));
  const switchTitle = useTitleFocus(Boolean(switchCard), () => [document.getElementById("ns-executor-trigger")], Boolean(switchCard?.context));
  useEffect(() => () => { switchReads.current += 1; switchMenuReads.current += 1; }, []);
  // GUI5-T65: the links of this chat with the one before it and the one after it, as the server keeps them. They are read when
  // the chat opens and when its first attempt starts: before that the server does not give the link. A failed read keeps what
  // is shown and is not told. Last, for the same reason.
  const [chatLinks, setChatLinks] = useState({ chatId: "", links: [] });
  const linkedId = launched?.task_id || "";
  const linkedStarted = (tracking.data?.task?.attempt ?? 0) >= 1;
  // GUI5-T73: new hooks stay after the seeded positions. The guard blocks a second send even before Preact redraws.
  const cutGuard = useRef(null);
  const sendingCard = useRef(false);               // GUI5-T82: what is being sent is the card of another app, and not something else of the chat
  const [cutPending, setCutPending] = useState(null);
  const retryLaunch = useRef(fresh?.retry || null);
  const [followReceipt, setFollowReceipt] = useState(null);
  // A retry that found the first message already sent ({kept}: a new text waits in the box). The chat is then shown as the
  // server has it, like a reopened one: the app and folder chosen for the retry are not the ones at work.
  const [foundFirst, setFoundFirst] = useState(null);
  // GUI5-T67: the switch whose connection was cut before its task existed ({ref, app, task, linked, error}): the next try has its
  // name. And the text of a retry that found the first message already sent, which waits in the box of this chat.
  const switchRetry = useRef(null);
  // GUI5-T80: the questions of the app about its last answer. `questionConfirm` is the card that waits while its message is
  // confirmed: whatever closes that confirmation without a send (cancel, «Fresh chat», another chat) answers it «not sent».
  const questionConfirm = useRef(null);
  const settleQuestion = (sent) => { const settle = questionConfirm.current; questionConfirm.current = null; settle?.(sent); };
  const questionWait = useRef(null);   // {message, settle}: answers sent before this chat read its folder and its app
  const settleWait = (sent) => { const waiting = questionWait.current; questionWait.current = null; waiting?.settle(sent); };
  const questionBatch = useChatQuestions({ taskId: followId, attempt: tracking.data?.latest_result?.attempt,
    resultRef: tracking.data?.latest_result?.ref, state: taskState, token, hooks: { useEffect, useRef, useState },
    isWriting: () => Boolean(followText.trim()) || (Boolean(composerInput()) && document.activeElement === composerInput()),
    onMoved: () => apiGet(EXECUTOR_STATUS_PATH + encodeURIComponent(followId), token).then(
      (data) => { if (posting.current || cutGuard.current) return false; refreshAfterAccept(data); return true; }, () => false) });
  useEffect(() => (followDraft === null ? undefined : () => settleQuestion(false)), [followDraft]);
  useEffect(() => () => settleWait(false), [questionBatch.key, taskState]);   // another answer, or this screen is gone
  // The answers whose confirmation is still open do not outlive what they answer: another window may have gone on.
  const questionAbout = questionBatch.key + "|" + taskState;
  const confirmAbout = useRef("");
  useEffect(() => { if (questionConfirm.current && confirmAbout.current !== questionAbout) setFollowDraft(null); }, [questionAbout]);
  const [unsent] = useState(() => consumeUnsentMessage(reopenId));
  useEffect(() => { if (unsent) { setFollowText(unsent); setFoundFirst({ kept: true }); } }, []);
  // UX-T34: going to another section and back does not lose what was written: the box, or the card that asks before it sends. The
  // answers to an app's questions and a text the page wrote are not kept. At once: a message that was sent never comes back.
  const [goingOn, setGoingOn] = useState("");      // the message that goes on with a chat whose app was stopped or failed
  // After «Yes, stop» the round button leaves too: the box takes the focus as soon as it can be written in, once, and only when the
  // person has not moved it.
  const goingNow = useRef(false);
  const boxAfterStop = useRef(false);
  useEffect(() => {
    const node = boxAfterStop.current ? composerInput() : null;
    if (!node || node.disabled) return;
    boxAfterStop.current = false;
    if (lostFocus()) node.focus?.({ preventScroll: true });
  }, [stopped, tracking.data]);
  const keepable = followDraft !== null ? followDraft : followText === t("chat_switch.better_summary_request") ? "" : textToKeep(followText);
  useLayoutEffect(() => { if (linkedId) keepText(chatKey(linkedId), questionConfirm.current ? "" : keepable); }, [linkedId, keepable]);
  const cardKept = useRef(false);                  // only this screen forgets the text of its own card: another one may still take it
  useLayoutEffect(() => {
    const open = !reopenId && ready && !launched;
    if (open || cardKept.current) keepText(CARD_KEY, open ? sentTask : "");
    cardKept.current = open;
  }, [ready, launched, sentTask]);
  useEffect(() => (linkedId ? followChatLinks(linkedId, token, (links) => setChatLinks((shown) => ({ chatId: linkedId,
    links: links || (shown.chatId === linkedId ? shown.links : []) }))) : undefined), [linkedId, linkedStarted, token]);
  // UX-T33: some apps say their models with their quota, so the list is read again when the server ends that reading.
  // USO-T20: and with each reading that has a quota for each group of models, because the list says what is left to each one.
  const quotaRenewing = useRef(false);
  const choiceReads = useRef(0);
  useEffect(() => () => { choiceReads.current += 1; }, []);
  useEffect(() => {
    if (tellsModelsApart(connections) || (quotaRenewing.current && connections?.quota_renewing !== true)) readChoices();
    quotaRenewing.current = connections?.quota_renewing === true;
  }, [connections]);
  const quotaRows = withAppQuota(connections, composer.options);   // the connections of the page, with it
  // GUI5-T65: the chat this one comes from, and the newest one that went on from it.
  const linksRead = chatLinks.chatId === linkedId;
  const links = linkedId && linksRead ? chatLinks.links : [];
  const incoming = links.find((link) => link.new_task_id === linkedId) || null;
  const outgoing = links.find((link) => link.old_task_id === linkedId) || null;
  // UX-T36: a chat that goes on from another one is the same conversation, so its heading is the title of the first chat. The links say it,
  // by the rule of the lists; while they do not say where this chat comes from, the page uses what it remembers, or the chat's own title.
  const firstTitle = (incoming ? conversationLinks(links, linkedId)[0]?.old_title : conversationTitleOf(linkedId || reopenId)) || "";
  useEffect(() => { if (incoming) rememberConversationTitle(linkedId, firstTitle); }, [linkedId, incoming === null, firstTitle]);
  // MOD-T11: an app that did not take the message may not have that model any more: its list is read again, once for each failed try of
  // this screen. The app's own answer stays where it is.
  const failedTry = run && launched && (tracking.data?.task?.attempts || [])[attemptCount - 1]?.failure_kind ? attemptCount : 0;
  useEffect(() => { if (failedTry) readChoices(); }, [failedTry]);
  const rereadRefused = (failure) => { if (failure.details?.reason === "model_not_supported") readChoices(); };
  // GUI5-T81: a message of a chat that was left, and that did not arrive: whether this chat takes it, with what any refused send says (post,
  // postFollow). `asked`: the person pressed «Edit message»; only then is one that may have arrived put in a box, or one that was not written in
  // the box (`ask`: the message of the card of another app, or the answers of the question card).
  function takeReturned(item, asked = false) {
    if (!item.unknown && clearNotice?.taskId === item.id) setClearNotice(null);   // «the app goes on there» is not true any more
    if (!leftChat.current && cameThrough(item)) return true;                      // the chat on the screen shows it: there is nothing to give back
    if (leftChat.current || posting.current || cutGuard.current || (item.unknown && !asked)) return false;
    if (item.follow) {
      if (item.id !== launched?.task_id || followDraft !== null || switchNow.current || goingOn) return false;
      if (resumeRefused(item.error)) { refreshAfterAccept(); return true; }   // the server kept it, and the chat offers it
      if (((item.ask || questionBatch.locked) && !asked) || (followText.trim() && followText.trim() !== item.text.trim())) return false;
      setFollowText(item.text);
      if (questionBatch.locked) questionBatch.write();
      if (item.ask) return true;                   // the notice said why, and what refused it was not this app
    } else {
      if (reopenId || run || launched || busy || ready || task.trim() || executorId !== item.executorId || model !== item.model
        || (folder?.id || "") !== item.folderId) return false;
      onTaskChange(item.text);
      retryLaunch.current = item.retry;
    }
    if (FOLLOW_UP_CODES.includes(item.error?.code)) setFollowNotice(item.error.code);
    else if (item.error) {
      setLaunchError(item.error);
      rereadRefused(item.error);
      if (item.error.details?.limit) setLimitNotice(buildLimitNotice(item.error.details.limit, quotaRows));
    }
    return true;
  }
  useLayoutEffect(() => {
    returnedSends.take = takeReturned;
    return () => { if (returnedSends.take === takeReturned) returnedSends.take = null; };
  });
  useEffect(() => {                                // what waited for this chat, once it is open
    const own = launched && returnedSends.list.find((item) => item.follow && takeReturned(item));
    if (own) dropReturned(own);
  }, [launched?.task_id]);
  // The chat on the screen shows that it arrived: a launch by its text, a follow-up among the turns after those it was sent behind (`turns`;
  // without them it is not known where to look). Only the turns of the person have a text.
  const cameThrough = (item) => (item.to || item.id) === launched?.task_id
    && (!item.follow || item.to ? [item.unknown || item.error?.cut ? tracking.data?.request?.objective : ""]
      : item.turns >= 0 ? (tracking.data?.turns || []).slice(item.turns).map((turn) => turn.text) : [])
      .some((text) => text?.trim() === item.text.trim() || (item.to && text?.startsWith(item.text.trim())));
  useEffect(() => { returnedSends.list.filter(cameThrough).forEach(dropReturned); }, [launched?.task_id, tracking.data]);

  const drawSwitch = (card) => { switchNow.current = card; setSwitchCard(card); };
  const patchSwitch = (change) => { if (switchNow.current) drawSwitch({ ...switchNow.current, ...change }); };

  // The menu opens at once and is drawn once: what is still missing is read meanwhile and fills its rows.
  function readSwitchMenu() {
    const turn = ++switchMenuReads.current;
    setWantedEffort(readEffort());
    setChoiceInfoOpen(false);
    setSwitchMenu((menu) => ({ seq: menu.seq + 1, ask: false, reading: !connections, error: null }));
    if (!connections) {
      apiGet("/gui/api/connections", token).then((data) => {
        if (turn !== switchMenuReads.current) return;
        setSwitchConnections(data);
        setSwitchMenu((menu) => ({ ...menu, reading: false }));
        // USO-T20: the menu does not wait for what is left to each model; a newer read of the apps is never replaced.
        joinChoices(data, token).then((rows) => setSwitchConnections((now) => (now === data ? rows : now)));
      }, (failure) => {
        if (turn === switchMenuReads.current) setSwitchMenu((menu) => ({ ...menu, reading: false, error: asError(failure) }));
      });
    }
    if (!composer.options.length && !composer.loading) {
      setComposer((list) => ({ ...list, options: [], loading: true, error: null }));
      apiGet("/gui/api/composer/executors", token).then(
        (data) => setComposer((list) => ({ ...list, options: data.executors || [], loading: false, error: null })),
        (failure) => setComposer((list) => ({ ...list, options: [], loading: false, error: asError(failure) })));
    }
  }

  // «＋» and the limit notice: the same menu as the pill, or the same reason why there is none.
  function openSwitch() {
    if (busy) return;
    if (switchExcluded || switchBlocked) {
      setChoiceInfoOpen(true);
      document.getElementById("ns-executor-trigger")?.focus?.();
      return;
    }
    if (closeSwitch()) setSwitchMenu((menu) => ({ ...menu, ask: true }));
  }

  // The one way to close the card. While it is being sent it stays. Its message goes back to the box, or waits for the next card.
  function closeSwitch(boxRequest = "") {
    if (posting.current || cutGuard.current) return false;
    switchReads.current += 1;
    if (!switchNow.current) return true;
    const next = closedSwitchText(switchNow.current, { box: followText, takes: canFollow || canGoOn, max: canFollow ? FOLLOW_UP_MAX : LAUNCH_TASK_MAX,
      request: boxRequest });
    switchKept.current = next.kept;
    if (next.box !== followText) setFollowText(next.box);
    drawSwitch(null);
    return true;
  }

  // The chat as it is now for the chosen app, its folder and its quota. `failed` is what to say if the read explains nothing.
  async function readSwitchContext(failed = "") {
    if (!switchNow.current) return;
    const target = switchNow.current;
    const turn = ++switchReads.current;
    const wanted = () => turn === switchReads.current && !leftChat.current && Boolean(switchNow.current);
    const oldId = followId || reopenId;
    patchSwitch({ reading: true, blocked: "", error: "", reread: false });
    const [contextRead, folderRead, connectionRead] = await Promise.allSettled([
      apiGet(switchContextPath(EXECUTOR_STATUS_PATH + encodeURIComponent(oldId), target), token),
      apiGet("/gui/api/project-folders", token),
      readConnections(token),
    ]);
    if (!wanted()) return;
    let context = contextRead.status === "fulfilled" ? contextRead.value : null;
    const blocked = Object.hasOwn(BLOCKED_KEYS, context?.can_switch?.reason || "") ? context.can_switch.reason : "";
    if (blocked) {                                 // nothing written yet: the pill explains it; otherwise the card stays
      await refreshAfterAccept();
      if (!wanted()) return;
      if (switchCardTouched(switchNow.current)) patchSwitch({ reading: false, blocked });
      else if (closeSwitch()) setChoiceInfoOpen(blocked);
      return;
    }
    if (!context) {                                // «Nothing» can still be sent: the task itself gives the revision
      const task = await apiGet("/gui/api/tasks/" + encodeURIComponent(oldId), token).catch(() => null);
      if (!wanted()) return;
      context = { revision: task?.revision || 0, can_switch: { ok: true }, summary: null, full: null, masked: 0, hold: null, unread: true };
    }
    const folderId = chatRequest ? chatRequest.folder_id || "" : folder?.id || "";   // the chat's own, also when it has none
    const listed = folderRead.status === "fulfilled" && Array.isArray(folderRead.value?.folders) ? folderRead.value.folders : null;
    const place = !folderId ? null : listed?.find((item) => item?.id === folderId)
      || { id: folderId, name: "", path: "", available: false, unknown: !listed, removed: Boolean(listed) };
    if (connectionRead.status === "fulfilled") setSwitchConnections(connectionRead.value);
    const rows = (connectionRead.status === "fulfilled" ? connectionRead.value : appsRead)?.connections || [];
    const app = rowForModel(rows.find((item) => item.id === target.id) || null, target.model);
    const gone = goneForRow(app, target.model);    // MOD-T11: the card says it and sends nothing; the text stays in it
    drawSwitch(joinSwitchRead(switchNow.current, { context, folder: place, error: [failed, gone].filter(Boolean).join(" "),
      appsUnread: connectionRead.status !== "fulfilled", connection: gone ? { ...app, enabled: false } : app }));
  }

  // A choice of the menu sends nothing: it opens the card. UX-T33: a model brings the level the person chose, or its nearest one.
  function selectSwitch(id, result) {
    const pick = { executorId: id, model: result.model || "", effort: result.effort || "" };
    keepLevel(result);
    if (posting.current) return;
    if (sameSwitchChoice(pick, chatApp) && (!result.level || pick.effort === (chatApp.effort || ""))) { setChoiceInfoOpen("same"); return; }
    const message = switchKept.current || resumeShown?.text || (followDraft !== null ? followDraft : followText);
    if (ready || followDraft !== null || roundCard) edit();   // one card at a time; its text goes back to the box
    setChoiceInfoOpen(false);
    drawSwitch(openSwitchCard({ id, model: pick.model, effort: pick.effort }, message, Boolean(switchKept.current)));
    readSwitchContext();
  }

  function chooseSwitchEffort(level) {
    const result = pickExecutorChoice(switchContext, "effort", level);
    if (!result || posting.current) return;
    keepLevel(result);
    patchSwitch({ model: result.model, effort: result.effort });
  }

  async function sendSwitch() {
    const card = switchNow.current;
    if (posting.current || cutGuard.current || !switchCanSend(card)) return;
    const sent = switchText(card);
    const oldId = followId || reopenId;
    const accepts = card.id === "antigravity_cli"
      && switchReasons(card, choices.find((item) => item.id === card.id)).includes("app_warning");   // only a warning the card showed
    const body = executorLaunchBody(sent.text, card.id, card.model, card.effort, accepts, card.folder?.id, "");
    // GUI5-T67: with a context the launch carries it (`previous_chat`), and the server makes the link with the task. With
    // «Nothing», or an older server, the link is saved first, as in GUI5-T64: never both, or there would be two links.
    if (sent.separate) body.previous_chat = { task_id: oldId, mode: card.mode, text: sent.contextText, expected_revision: card.context.revision };
    const app = { id: card.id, model: card.model, effort: card.effort, label: executorLabels[card.id] ? "" : choices.find((item) => item.id === card.id)?.label || "" };
    const pending = { kind: "launch", card, app, body, oldId, separate: Boolean(sent.separate), messageChars: sent.messageChars };
    const first = switchRetry.current;
    // The link of a first try belongs to its exact text and app, so another text cannot use its name. Before it takes a new
    // one, the first is looked for once more: if it arrived after all, its chat opens and nothing else is sent.
    const sameTry = first && !sent.separate && first.task === body.task && first.app.id === app.id && (first.app.model || "") === (app.model || "");
    if (first?.linked && !sameTry && !await followSwitch({ ...pending, ref: first.ref, retry: first }, () => Promise.reject(first.error))) return;
    const retry = first?.linked && !sameTry ? null : first;
    const ref = retry?.ref || newLaunchRef();      // a refused launch is over: the next one is another, with its own name
    body.launch_ref = ref;
    await followSwitch({ ...pending, ref, retry }, async () => {
      if (!sent.separate) {
        await saveSwitchLink(EXECUTOR_STATUS_PATH + encodeURIComponent(oldId), token, { launch_ref: ref, mode: card.mode,
          message_chars: sent.messageChars, task: body.task, executor_id: card.id, model: card.model || null,
          expected_revision: card.context.revision }).catch((failure) => { throw Object.assign(asError(failure), { ofLink: true }); });
      }
      return launchRequest(body);
    });
  }

  // UX-T34: the app was stopped, or it failed, and the person writes again: the same app, model and effort go on in a linked chat
  // that receives the whole conversation (or its summary, when it is too long). Nothing more is asked unless a first message would
  // ask too, the old chat still waits for its quota, the app cannot start now, or one of them could not be read: then the card stays
  // and says it.
  async function goOn(text) {
    if (posting.current || cutGuard.current || goingNow.current) return;   // Enter and a click before the next draw are one message
    goingNow.current = true;
    setGoingOn(text);
    setLimitNotice(null);
    setChoiceInfoOpen(false);
    drawSwitch(openSwitchCard({ id: chatApp.executorId, model: chatApp.model, effort: chatApp.effort }, text));
    try {
      await readSwitchContext();
      const read = switchNow.current;
      const whole = read?.context && buildContextChoices({ context: read.context, message: read.message }).choices.find((item) => item.id === "full");
      if (whole && !whole.disabled) patchSwitch({ mode: "full" });
      const card = switchNow.current;
      if (leftChat.current || !card || card.error || card.context?.hold || card.mode === "none" || !switchCanSend(card) || !switchAppReady(card)
        || switchReasons(card, choices.find((item) => item.id === card.id)).length > 0) return;
      await sendSwitch();
    } finally {
      goingNow.current = false;
      if (!leftChat.current) setGoingOn("");
    }
  }

  // GUI5-T67: sends a switch and goes to its chat. When the connection is cut it asks what GUI5-T73 asks: two reads of the new
  // task (readAfterCut), «Check again» while it cannot be read, and the same name for the next try while there is no task. «Check
  // again» comes back here with the failure it had instead of a launch, so it posts nothing. It needs no screen (launchSwitch).
  // Returns whether it is known that nothing was sent.
  async function followSwitch(pending, launch) {
    const { card, app, body, ref, retry } = pending;
    const newId = launchTaskId(ref);
    const oldPath = EXECUTOR_STATUS_PATH + encodeURIComponent(pending.oldId);
    const stopWaiting = card.stopWait && card.context.hold ? () => stopOldWait(oldPath, token, card.context.revision) : null;
    let seen = null;
    let decision = "";                             // what the reads after a cut say
    let nameUsed = false;                          // a task with this name was made and cancelled
    const read = async () => { seen = await apiGet(EXECUTOR_STATUS_PATH + encodeURIComponent(newId), token); return seen; };
    const settle = async (failure) => {
      if (failure.cut || (retry && failure.code === "launch_ref_used")) {
        holdCut({ ...pending, error: failure, checking: true });
        const answer = await readAfterCut(pending);
        decision = answer.decision;
        seen = answer.data || null;
      } else if (failure.status === 0) {
        return failure.ofLink ? null : read();
      } else if (retry && failure.details?.reason !== "user_click_required") {
        await read().catch(() => null);            // refused for another reason: the first message may have arrived meanwhile
      } else {
        return null;
      }
      if (seen?.task?.state !== "cancelled" || seen.task.attempt) return seen;
      nameUsed = true;                             // made and cancelled before it started: nothing was sent
      return null;
    };
    rememberSwitchApp(newId, retry && retry.app.id !== app.id ? null : app);   // another app: which one works is not known yet
    posting.current = sendingCard.current = true;
    setBusy(true);
    patchSwitch({ error: "", reread: false });
    try {
      const id = await launchSwitch({ newId, launch, read, settle, stopWaiting, intervalMs: TRACK_POLL_MS });
      cutGuard.current = null;
      switchRetry.current = null;
      const original = retry && typeof seen?.request?.objective === "string" ? seen.request.objective : null;
      const message = card.message.trim();
      if (original !== null && original.trim() !== body.task && personMessage(original, null, true).trim() !== message) rememberUnsentMessage(newId, message);
      writeNewSessionExecutor((retry && seen?.request?.executor_id) || card.id);
      if (onLaunched) onLaunched(true);
      keepText(chatKey(pending.oldId), "");         // UX-T34: it was sent
      rememberConversationTitle(id, card.mode === "none" ? "" : chatTitle, true);
      publishLocal({ type: EXECUTOR_LAUNCH_EVENT, task_id: id });
      if (!leftChat.current) {                     // who went somewhere else stays there
        leftChat.current = true;
        location.hash = execThreadHref(id);
      }
      return false;
    } catch (failure) {
      const error = asError(failure);
      if (decision === "unknown") {
        if (!leftChat.current) { holdCut({ ...pending, error, checking: false }); return false; }
        cutGuard.current = null;
        if (stopWaiting) rememberStopWaitingFailure(newId);      // nobody is left to ask again: if that chat exists, it says so
        publishLocal({ type: EXECUTOR_LAUNCH_EVENT, task_id: newId });
        giveBackSwitch(pending, { unknown: true });
        return false;
      }
      cutGuard.current = null;
      if (nameUsed) switchRetry.current = null;
      else if (error.cut && error !== retry?.error) switchRetry.current = { ref, app, task: body.task, linked: !pending.separate, error };
      if (leftChat.current) {
        giveBackSwitch(pending, { error });
        return false;
      }
      rereadRefused(error);
      setCutPending(null);
      if (error.details?.limit) setLimitNotice(buildLimitNotice(error.details.limit, quotaRows));
      const ofChat = error.ofLink || pending.separate;           // what the old chat refuses comes with the link or with the launch
      if (ofChat && error.code === "chat_changed") patchSwitch({ error: t("chat_switch.chat_changed"), reread: true });
      else if (ofChat && error.code === "data_not_allowed") readSwitchContext();
      else if (ofChat && error.code === "chat_busy") readSwitchContext(t("chat_switch.link_failed"));
      else if (error.ofLink || ["context_not_saved", "launch_ref_used"].includes(error.code)) patchSwitch({ error: t("chat_switch.link_failed") });
      else patchSwitch({ error: folderErrorText(error) || errorText(error) });
      return true;
    } finally {
      posting.current = sendingCard.current = false;
      if (!leftChat.current && !cutGuard.current) setBusy(false);
    }
  }

  // GUI5-T39b: until the reopened chat is read, or when it cannot be, the screen says so and links to «#new».
  if (reopened && reopened.phase !== "open") {
    const heading = t("new_session.single_executor_session");
    return html`<div class="ns ns-single">
      <div class="ns-intro">${currentMode() === "simple"
        ? html`<h2 class="ns-title">${heading}</h2>` : html`<h3 class="ns-title">${heading}</h3>`}</div>
      ${reopened.phase === "loading"
        ? html`<p class="muted small" role="status">${t("new_session.exec_loading")}</p>`
        : html`<div class="ns-msg ns-bot notice ns-exec-missing" role=${reopened.phase === "missing" ? "status" : "alert"}>
          <p>${reopened.phase === "missing" ? t("new_session.exec_not_found") : errorText(reopened.error)}</p>
          <p><a href=${NEW_ADDRESS}>${t("new_session.exec_new_session")}</a></p>
        </div>`}
    </div>`;
  }

  const appsRead = launched && switchConnections ? switchConnections : quotaRows || switchConnections;   // GUI5-T64: the newest read of the apps
  const picker = buildModelPicker(appsRead);
  // EXA-T21c: the CLI recipes the person activated come last in the menu, in advanced mode only (their way in, as for «Apps»).
  const recipes = currentMode() === "simple" ? [] : recipeChoices(composer);
  const choices = picker.executors.concat(picker.disconnected.filter((item) => item.kind === "executor"), recipes);
  const selected = choices.find((item) => item.id === executorId) || null;
  const selectedOption = composer.options.find((item) => item.executor_id === executorId) || null;
  const pageRow = (id) => (quotaRows?.connections || []).find((item) => item.id === id) || null;
  const appConnection = pageRow(executorId);
  // GUI5-T36: one context per app row: its models, efforts (agy: its base models and levels) and the current choice.
  // EXA-T20d: and which models the app has not confirmed, and which it refused in its version.
  // GUI5-T64: in a launched chat, the chat's own app. UX-T33: its level is the one it runs with; a new chat uses the one the person
  // chose for everything, and each model its nearest one.
  const running = launched && chatRequest?.executor_id
    ? { executorId: chatRequest.executor_id, model: chatRequest.model || "", effort: chatRequest.effort || "" } : null;
  const current = running || { executorId, model };
  const contextOf = (id, option) => ({ executorId: id, models: option?.models || [], efforts: option?.efforts || [],
    modelEfforts: option?.model_efforts || {}, wanted: running?.executorId === id ? "" : wantedEffort,
    effortStates: option?.effort_states || {}, effortRefused: option?.effort_refused || {},
    modelStates: option?.model_states || {}, modelRefused: option?.model_refused || [], available: option?.available === true, ownDefault: option?.own_model === true,
    modelRetired: option?.model_retired || [], label: option?.label || "",   // MOD-T11: only a recipe brings its name
    modelQuota: option?.model_quota || null,   // USO-T20
    variants: id === "antigravity_cli" ? groupAgyModels(option?.models || []) : [], selected: current });
  // UX-T33: the levels of the model of the card. The one it has is the card's own, and what it says is about the one the person chose.
  const switchContext = switchCard && { ...contextOf(switchCard.id, composer.options.find((item) => item.executor_id === switchCard.id)),
    wanted: "", selected: { executorId: switchCard.id, model: switchCard.model, effort: switchCard.effort } };
  const switchPanel = switchContext && executorPanel(switchContext);
  const switchLevels = switchPanel && { efforts: switchPanel.efforts,
    note: effortNote({ levels: switchPanel.efforts.map((item) => item.value), used: switchPanel.used, wanted: wantedEffort }) };
  const selectedAvailable = Boolean(selected && selected.selectable && selectedOption && selectedOption.available);
  const models = selectedOption?.models || [];
  // UX-T33: the model and the level of a launch, the card and the pill alike. A level the app refused with this model is not one of its
  // levels (EXA-T20b), and a model without levels sends none ("" = the app's own).
  const boxContext = { ...contextOf(executorId, selectedOption), wanted: wantedEffort, selected: { executorId, model } };
  const { model: launchModel, effort: launchEffort } = settleChoice(boxContext, model);
  // USO-T20: the app as the chosen model finds it: its warning, its windows and, without quota, why nothing is sent. The quota of the
  // models is read a moment after the one of the app, and until then nothing is sent either.
  const selectedConnection = rowForModel(appConnection, launchModel);
  const quotaUnread = (row) => Boolean(row) && !row.model_quota && composer.readFor !== connections && tellsModelsApart({ connections: [row] });
  // A follow-up the server saved but could not start (a refused resume the page no longer remembers after a reload): the
  // task waits in «needs_changes» with the person's last turn. The text is in the chat; the person may go on in a new session.
  const waitingTurns = followUpTurns(tracking.data?.turns);
  const waitingText = launched && taskState === "needs_changes" && !busy && waitingTurns?.length > 1
    && waitingTurns[waitingTurns.length - 1].role === "user"
    && !chainRoundText(waitingTurns[waitingTurns.length - 1].text) ? waitingTurns[waitingTurns.length - 1].text : "";   // GUI5-T71: the request of a round is the review's own, not a message to send again
  // MOD-T11: a chat opened from its address has no list of apps, so its app is read before that text can be sent again. What the page
  // read for the message that was just refused is enough: that button takes the focus as soon as it is there.
  const waitingKey = waitingText && !connections ? launched.task_id + ":waits" : "";
  const factsAppId = (launched && chatRequest?.executor_id) || executorId;
  const factsRow = !launched ? appConnection : connections ? pageRow(factsAppId) : (waitingKey ? followFacts?.key.startsWith(launched.task_id + ":") : followFacts?.key === followKey)
    ? followFacts.connection : undefined;
  const factsModel = running ? running.model : launchModel;
  const factsOption = () => ({ models: factsRow.offered_models || Object.keys(factsRow.model_quota || {}).filter(Boolean),      // a chat opened from its address has no list of apps
    model_retired: factsRow.model_retired, model_refused: factsRow.model_refused,
    ...composer.options.find((item) => item.executor_id === factsAppId), model_quota: factsRow.model_quota });
  const factsContext = !factsRow || factsRow.available === false ? null : launched ? contextOf(factsAppId, factsOption()) : boxContext;
  const goneText = factsContext ? executorPanel(factsContext).gone : "";   // MOD-T11: it goes the same way as a model without quota
  const noQuota = goneText || (factsContext ? spentText(factsContext, rowForModel(factsRow, factsModel)) : "");
  const choiceReady = Boolean(selectedAvailable && (models.includes(model) || usableModel(boxContext, model)) && !folderBlocked)
    && !(noQuota && !launched) && !quotaUnread(appConnection);
  const canReview = Boolean((ready ? sentTask : task).trim() && choiceReady && !busy);   // GUI5-T38: once sent, the bubble's text
  const cardReady = roundCard ? !busy : followDraft !== null ? Boolean(followDraft.trim()) && !busy && !noQuota : canReview;   // UX-T16b
  // GUI5-T38: why this launch asks first; with no reason, «↑» or Enter launches at once.
  // UX-T16b: a follow-up asks about the task's own folder and app (read above); the first send, about the box's.
  // The page's own folder and app rows are used when they are the task's; otherwise they are read (above) and the box waits.
  const factsRead = followFacts?.key === followKey;
  const taskFolderId = chatRequest?.folder_id || "";
  const factsFolder = !launched ? folder : !taskFolderId ? null : folder?.id === taskFolderId ? folder : factsRead ? followFacts.folder : undefined;
  const factsConnection = launched && connections && quotaUnread(factsRow) ? undefined : rowForModel(factsRow, factsModel);
  const confirmReasons = launchConfirmReasons({ folder: factsFolder, connection: factsConnection, choice: launched ? null : selected });
  const liveIssue = resumeIssue && (!questionBatch.key || questionBatch.key === resumeIssue.answer) ? resumeIssue : null;   // GUI5-T80: another window may have gone on
  const resumeShown = liveIssue || (waitingText ? { reason: "", text: waitingText } : null);
  // GUI5-T72: a review stopped after it gave the work back to its author for a round, and that step did not start: the request
  // of the round waits as the last turn. It is the review's, so it has its own button, whatever stopped the chain.
  const lastTurn = waitingTurns?.length > 1 ? waitingTurns[waitingTurns.length - 1] : null;
  const roundText = launched && taskState === "needs_changes" && !busy && lastTurn?.role === "user" && chainRoundText(lastTurn.text)
    && !reviewIsOpen(tracking.data?.chain) ? lastTurn.text : "";
  const canFollow = Boolean(launched) && taskState === "submitted" && !busy && !ready && followDraft === null && !resumeShown
    && Boolean(followKey) && factsFolder !== undefined && factsConnection !== undefined;   // UX-T16b: only a finished chat takes a follow-up
  useEffect(() => { if (canFollow && questionWait.current) settleWait(sendQuestion(questionWait.current.message)); }, [canFollow]);   // GUI5-T80
  useEffect(() => { if (waitingKey) readFollowFacts(waitingKey, setFollowFacts); }, [waitingKey, token]);   // MOD-T11

  const updateTask = (value) => {
    onTaskChange(value);
  };

  // GUI5-T38: a card closed without a launch gives the sent text back to the box.
  function backToBox() {
    if (ready && !launched && sentTask) {
      onTaskChange(sentTask);
      setSentTask("");
    }
    setReady(false);
  }

  // UX-T33: a level the person picked is for every app from now on, in this chat and in the next ones.
  function keepLevel(result) {
    if (!result.level) return;
    writeEffort(result.level);
    setWantedEffort(result.level);
  }

  // GUI5-T36: the picker passes the model it chose; otherwise the first model.
  function chooseExecutor(id, nextModel = null) {
    const option = composer.options.find((item) => item.executor_id === id);
    setExecutorId(id);
    setModel(nextModel ?? firstModel(option));
    backToBox();
    setLaunchError(null);
    setLimitNotice(null);
  }

  function selectSuggestion(item) {
    const next = selectSingleExecutorSuggestion(item, task || sentTask);
    if (next.target === "single") {
      if (onSwitchModel) onSwitchModel(next.provider, next.task);
      return;
    }
    if (next.executorId) chooseExecutor(next.executorId);
  }

  function edit() {
    setRoundCard(null);           // GUI5-T72: the request of a round is not the person's text: the box stays as it was
    if (followDraft !== null) {   // UX-T16b: a card closed without a follow-up gives the text back to the box
      if (!questionConfirm.current) setFollowText(followDraft);   // GUI5-T80: the answers of a card wait in the card
      setFollowDraft(null);
    }
    backToBox();
    setLaunchError(null);
    setLimitNotice(null);
  }

  // GUI5-T38: the launch POST, the same body as before. Only the card's button accepts agy's floor warning, as before; a
  // refused launch (409, 422, a limit) shows today's error and gives the whole text back to the box.
  // GUI5-T39a: the POST carries the launch's name, and from the click the app's bubble counts the time under the person's;
  // an approved card gives way to it at once.
  const launchRequest = (body) => launchWithClick(EXECUTOR_LAUNCH_PATH, token, body, postMarkingCut);   // UX-T16b: the one POST of a launch and of a follow-up
  // A 404 may race the server's task creation. Only one delayed read is made before returning the text.
  async function readAfterCut(pending) {
    const id = pending.kind === "launch" ? launchTaskId(pending.ref) : pending.taskId;
    for (let read = 0; read < 2; read += 1) {
      let data, limit;
      // GUI5-T81: a server that hangs never answers; without a limit the message would stay out of reach.
      const late = new Promise((resolve) => { limit = setTimeout(resolve, 5 * TRACK_POLL_MS); });
      try { data = await Promise.race([apiGet(EXECUTOR_STATUS_PATH + encodeURIComponent(id), token), late]); }
      catch (failure) { if (asError(failure).status === 404 && pending.kind === "launch") data = null; }
      clearTimeout(limit);
      const decision = cutReceipt(pending.kind, data, pending.beforeData);
      if (decision !== "not_received" || read === 1) return { decision, data };
      await new Promise((resolve) => setTimeout(resolve, TRACK_POLL_MS));
    }
  }
  const holdCut = (cut) => { cutGuard.current = cut; if (!leftChat.current) setCutPending(cut); };
  // GUI5-T81: this chat was left and its message did not arrive, or nobody knows: it goes back with the choices it was sent with, which are
  // read at the send (`sentNow`), because they can change until the chat is left. The level is not one of them: it is one for every app.
  const sentNow = () => ({ app: executorName, executorId, model, folderId: folder?.id || "",
    choice: [...choiceParts.slice(0, 2), folder ? folderButtonText(folder) : t("new_session.where_folder_none")].join(" · ") });
  const giveBack = (sent) => returnSend({ follow: false, ask: false, error: null, unknown: false, retry: null, ...sent });
  function giveBackSwitch({ card, app, oldId, ref }, how) {
    if (keptText(chatKey(oldId)).trim() === card.message.trim()) keepText(chatKey(oldId), "");      // it waits in one place
    giveBack({ follow: true, ask: true, id: oldId, app: linkedName(app.id, app.label), text: card.message, to: launchTaskId(ref), ...how });
  }
  function giveBackCut(cut, decision, data = null) {
    const follow = cut.kind !== "launch";
    const id = follow ? cut.taskId : launchTaskId(cut.ref);
    if (decision !== "received") {
      const unknown = decision === "unknown";
      if (!cut.saved) giveBack({ ...cut.choices, follow, ask: Boolean(cut.fromCard), id, text: cut.text, unknown, error: unknown ? null : cut.error,
        retry: follow ? null : { ref: cut.ref }, turns: cut.beforeData?.turns?.length });
    } else if (cut.retry && cut.text.trim() !== (data.request?.objective ?? cut.text).trim()) giveBack({ ...cut.choices, follow: true, id, text: cut.text });   // the first one arrived
  }
  leaveCut.current = () => {
    const cut = cutGuard.current;
    if (!cut || cut.checking) return;
    if (cut.card) giveBackSwitch(cut, { unknown: true });      // nobody is left to press «Check again»
    else giveBackCut(cut, "unknown");
  };
  async function checkCut(pending) {
    if (cutGuard.current?.checking) return;
    if (pending.card) { followSwitch(pending, () => Promise.reject(pending.error)); return; }   // GUI5-T67
    const checking = { ...pending, checking: true };
    holdCut(checking);
    const { decision, data } = await readAfterCut(checking);
    if (leftChat.current) {
      publishLocal({ type: EXECUTOR_LAUNCH_EVENT, task_id: checking.kind === "launch" ? launchTaskId(checking.ref) : checking.taskId });
      cutGuard.current = null;
      giveBackCut(checking, decision, data);
      return;
    }
    if (decision === "unknown") {
      holdCut({ ...checking, checking: false });
      return;
    }
    settleCut(checking, decision, data);
  }
  function settleCut(checking, decision, data) {
    cutGuard.current = null;
    setCutPending(null);
    setBusy(false);
    if (checking.kind === "launch") {
      if (decision === "received") {
        const original = data.request?.objective ?? checking.text;
        const kept = Boolean(checking.retry) && checking.text.trim() !== original.trim();   // the server trims what it keeps
        setSentTask(original);
        if (kept) setFollowText(checking.text);
        if (checking.retry) setFoundFirst({ kept });
        setTracking({ data, error: null });
        setLaunched({ task_id: launchTaskId(checking.ref), launch: null });
        setReady(false);
        retryLaunch.current = null;
        const app = data.request?.executor_id || (checking.retry ? "" : executorId);
        if (app) writeNewSessionExecutor(app);
        if (onLaunched) onLaunched();
      } else {
        retryLaunch.current = { ref: checking.ref };
        setLaunchError(checking.error);
        setRun(null);
        setTracking({ data: null, error: null });
        setReady(false);
        setSentTask("");
        onTaskChange(checking.text);
      }
    } else if (decision === "received") {
      followGate.current = null;
      setTracking({ data, error: null });
      setFollowSent(null);
      setFollowReceipt({ taskId: checking.taskId, attempt: checking.beforeData?.task?.attempt ?? 0 });
    } else {
      followGate.current = null;
      setTracking({ data: checking.beforeData, error: null });
      setRun(checking.beforeRun);
      setFollowSent(null);
      if (checking.issue) setResumeIssue(checking.issue);      // its button stays, with the reason and the answers it is about
      else if (!checking.fromCard && !checking.saved) setFollowText(checking.text);
      setLaunchError(checking.error);
      setFollowReceipt(null);
    }
    publishLocal({ type: EXECUTOR_LAUNCH_EVENT, task_id: checking.kind === "launch" ? launchTaskId(checking.ref) : checking.taskId });
  }
  async function post(text, acceptWarning) {
    if (posting.current) return;
    posting.current = true;
    const retry = retryLaunch.current;
    const ref = retry?.ref || newLaunchRef();
    const choices = sentNow();
    const clickedAt = Date.now();
    setRun({ ref, clickedAt });
    setClearNotice(null);                              // GUI5-T62: the new chat has begun
    setTracking({ data: null, error: null });
    setReady(false);
    setBusy(true);
    setLaunchError(null);
    setLimitNotice(null);
    const notice = { type: EXECUTOR_LAUNCH_EVENT, task_id: ref ? launchTaskId(ref) : null };   // GUI5-T39c
    try {
      const request = launchRequest(executorLaunchBody(text, executorId, launchModel, launchEffort, acceptWarning, folder?.id, ref));
      // GUI5-T39c: sent; the server makes the task before it starts the app, so the sidebar's read (debounced) finds it.
      publishLocal(notice);
      const result = await request;
      if (leftChat.current) {                        // GUI5-T62: the person left: only what the next launch reads is kept
        writeNewSessionExecutor(executorId);
        if (onLaunched) onLaunched(true);
        return;
      }
      setTracking({ data: result.status, error: null });
      if (result.limit) setLimitNotice(buildLimitNotice(result.limit, quotaRows));
      setLaunched({ task_id: result.task_id, launch: result.launch });
      retryLaunch.current = null;
      setReady(false);
      writeNewSessionExecutor(executorId);   // UX-T07: the next «New session» opens on this app
      if (onLaunched) onLaunched();
    } catch (failure) {
      const err = asError(failure);
      if ((err.cut || (retry && err.code === "launch_ref_used")) && ref) {
        await checkCut({ kind: "launch", ref, text, error: err, retry, choices });
        return;
      }
      // GUI5-T73: a refused retry says nothing about the first message, which may still be on its way. While the server has no
      // task with that name the next send uses it again; a name this refusal used up (its task was made and cancelled) goes.
      if (retry && err.status !== 0 && err.details?.reason !== "user_click_required") {
        const unused = await apiGet(EXECUTOR_STATUS_PATH + encodeURIComponent(launchTaskId(ref)), token)
          .then(() => false, (missing) => asError(missing).status === 404);
        if (!unused) retryLaunch.current = null;
      }
      if (leftChat.current) {                        // GUI5-T62: the row of a refused launch still goes at once
        publishLocal(notice);
        giveBack({ ...choices, id: ref ? launchTaskId(ref) : "", text, error: err, retry: retryLaunch.current });   // GUI5-T81
        return;
      }
      setLaunchError(err);
      rereadRefused(err);
      if (err.details?.limit) setLimitNotice(buildLimitNotice(err.details.limit, quotaRows));
      setRun(null);                                  // GUI5-T39a: a refused launch takes the app's bubble away
      setTracking({ data: null, error: null });
      setReady(false);
      setSentTask("");
      onTaskChange(text);
      publishLocal(notice);                          // GUI5-T39c: a refused launch is no row of the history
    } finally {
      posting.current = false;
      if (!leftChat.current && !cutGuard.current) setBusy(false);
    }
  }

  // UX-T16b: a follow-up in the same task. The body names the task and the text; the app, model and effort are the chat's
  // (the status's request), never a folder or a launch name. The person's bubble shows at once and the box stays empty. A
  // refused resume (409 resume_unavailable) keeps the text and offers a new session; the person decides. Any other refusal
  // gives the text back to the box.
  // GUI5-T72: `round` is the request of a round («Apply the changes now»): refused, its text never goes to the box; the chat
  // reads the task again and, while the changes still wait, one sentence says why nothing started, next to the button.
  // GUI5-T80: `fromCard` are the answers of the question card, which keeps them: refused, they never go to the box. It answers
  // true only when the server took the message.
  async function postFollow(text, mode = "resume", acceptWarning = false, round = false, fromCard = false) {
    if (posting.current || !launched) return false;
    posting.current = true;
    const taskId = launched.task_id;
    setRoundCard(null);
    setApplyIssue("");
    const beforeData = tracking.data;
    const beforeRun = run;
    setFollowReceipt(null);
    setFoundFirst((found) => found && { kept: false });
    followGate.current = beforeData?.task?.attempt ?? 0;
    const issue = mode === "new_session" ? liveIssue : null;   // a new session that cannot start leaves its offer as it was
    setFollowDraft(null);
    setResumeIssue(null);
    setFollowNotice("");
    setLaunchError(null);
    setLimitNotice(null);
    setBusy(true);
    setRun({ ref: "", clickedAt: Date.now(), follow: true });
    setFollowSent(mode === "resume" ? { text, count: followUpTurns(beforeData?.turns)?.length ?? 0 } : null);
    setTracking({ data: beforeData ? { ...beforeData, task: { ...beforeData.task, state: "running", status: "running", continuity: null } } : null,
      error: null });
    announced.current = { id: taskId, state: "running" };   // so the end of this follow-up is told to the history, as a launch's
    publishLocal({ type: EXECUTOR_LAUNCH_EVENT, task_id: taskId });
    try {
      const result = await launchRequest(
        executorLaunchBody(text, chatApp.executorId, chatApp.model, chatApp.effort, acceptWarning, "", "", { taskId, mode }));
      if (leftChat.current) { publishLocal({ type: EXECUTOR_LAUNCH_EVENT, task_id: taskId }); return false; }
      followGate.current = null;
      setTracking({ data: result.status, error: null });
      if (result.limit) setLimitNotice(buildLimitNotice(result.limit, quotaRows));
      if (round && result.status?.task?.state === "needs_changes") {   // answered, but the app did not start
        setRun(beforeRun);
        setApplyIssue(result.launch?.outcome === "waiting_turn" ? t("new_session.apply_changes_no_place")
          : executorOutcomeText(result.launch?.outcome));
        announced.current = { id: taskId, state: "needs_changes" };
        return false;
      }
      setLaunched({ task_id: result.task_id, launch: result.launch });
      setFollowSent(null);
      return true;
    } catch (failure) {
      const err = asError(failure);
      if (!round && err.cut) {
        await checkCut({ kind: "follow", taskId, text, error: err, beforeData, beforeRun, issue, fromCard,
          saved: mode === "new_session", choices: { app: followAppName } });
        return false;
      }
      if (leftChat.current) {
        publishLocal({ type: EXECUTOR_LAUNCH_EVENT, task_id: taskId });
        if (mode === "resume" && !round) giveBack({ follow: true, ask: fromCard, id: taskId, app: followAppName, text, error: err, turns: beforeData?.turns?.length });   // GUI5-T81
        return false;
      }
      followGate.current = null;
      if (round) {
        const now = await apiGet(EXECUTOR_STATUS_PATH + encodeURIComponent(taskId), token).catch(() => null);
        const data = now || beforeData;
        setTracking({ data, error: null });
        if (data?.task?.state !== "needs_changes") return false;       // it had started, or the work moved on: the chat shows it
        setRun(beforeRun);
        const notice = err.details?.limit ? buildLimitNotice(err.details.limit, quotaRows) : null;
        const cause = { executor_paused: "new_session.apply_changes_paused", executor_disabled: "new_session.apply_changes_off" }[err.details?.reason];
        setApplyIssue(cause ? t(cause, { app: chatAppName(err.details.executor_id || chatApp.executorId) })
          : folderErrorText(err) || notice?.text || (["follow_up_busy", "follow_up_not_ready"].includes(err.code)
            ? t("new_session.accept_conflict") : errorText(err)));
        announced.current = { id: taskId, state: "needs_changes" };
        publishLocal({ type: EXECUTOR_LAUNCH_EVENT, task_id: taskId });
      } else if (mode === "resume" && resumeRefused(err)) {
        setResumeIssue({ reason: resumeRefused(err), text, fromCard, acceptWarning, answer: questionBatch.key });
        apiGet(EXECUTOR_STATUS_PATH + encodeURIComponent(taskId), token).then(
          (data) => setTracking({ data, error: null }), () => {});
      } else {
        setTracking({ data: beforeData, error: null });
        setRun(beforeRun);
        setFollowSent(null);
        if (issue) setResumeIssue(issue);
        else if (mode === "resume" && !fromCard) setFollowText(text);   // a new session's text is saved with the task and its button stays
        if (err.code === "follow_up_busy") setFollowNotice("follow_up_busy");
        else if (err.code === "follow_up_not_ready") setFollowNotice("follow_up_not_ready");
        else {
          setLaunchError(err);
          rereadRefused(err);
          if (err.details?.limit) setLimitNotice(buildLimitNotice(err.details.limit, quotaRows));
        }
        announced.current = { id: taskId, state: beforeData?.task?.state ?? null };
        publishLocal({ type: EXECUTOR_LAUNCH_EVENT, task_id: taskId });
      }
      return false;
    } finally {
      posting.current = false;
      if (!leftChat.current && !cutGuard.current) setBusy(false);
    }
  }

  // GUI5-T80: the answers of the question card, by the same rules as a message of the box. It answers whether they were sent.
  // The card may be answered before the box is ready (the folder and the app are still being read): then they wait for it.
  function sendQuestion(message) {
    if (posting.current || cutGuard.current || questionConfirm.current) return Promise.resolve(false);
    if (followKey && (factsFolder === undefined || factsConnection === undefined)) {
      return new Promise((settle) => { questionWait.current = { message, settle }; });
    }
    if (!canFollow || noQuota) return Promise.resolve(false);
    closeSwitch();
    if (!confirmReasons.length) return postFollow(message, "resume", false, false, true);
    setFollowDraft(message);
    confirmAbout.current = questionAbout;
    return new Promise((resolve) => { questionConfirm.current = resolve; });
  }

  // GUI5-T72: the button of a round that did not start. The folder and the app are read now, not as the page had them (the list
  // of apps keeps what it measured before, for example a pause that already ended, so the app's own check is asked): the same
  // reasons as any send decide whether the card asks first, and only its button accepts agy's warning. A folder that cannot be
  // read counts as one that can be edited; with the app unread nothing is sent. One click, one launch.
  async function applyRound() {
    if (posting.current || applyRead.current || !roundText) return;
    const text = roundText;
    const chat = followId;
    applyRead.current = true;
    setApplying(true);
    setApplyIssue("");
    setLaunchError(null);
    setLimitNotice(null);
    let card = null;
    try {
      const folderId = chatRequest?.folder_id || "";
      // GUI5-T74: with a folder, it and the work are read first: no app is asked for changes that it could not write.
      const [places, work] = folderId ? await Promise.allSettled([
        apiGet("/gui/api/project-folders", token), apiGet("/gui/api/tasks/" + encodeURIComponent(chat), token)]) : [];
      if (statusReads.current.chat !== chat) return;       // the person left this chat meanwhile
      const listed = places?.status === "fulfilled" && Array.isArray(places.value?.folders) ? places.value.folders : null;
      const found = listed?.find((item) => item?.id === folderId);
      const why = !found || found.available === false ? ""
        : work.status === "fulfilled" && startedToEdit(work.value) === false ? t("new_session.apply_changes_started_read", { app: followAppName })
          : found.permission === "read" ? t("new_session.apply_changes_read_only", { app: followAppName }) : "";
      if (why) { setApplyIssue({ text: why, newChat: true }); return; }
      const [app] = await Promise.allSettled([readAppNow(chatApp.executorId, token)]);
      if (statusReads.current.chat !== chat) return;
      if (app.status !== "fulfilled") { setApplyIssue(errorText(asError(app.reason))); return; }
      if (app.value?.measured === false) {                 // another check of this app is still running
        setApplyIssue(t("new_session.apply_changes_unread", { app: chatAppName(chatApp.executorId) }));
        return;
      }
      const place = !folderId ? null : found
        || { id: folderId, name: "", path: "", permission: "write", available: true, unknown: true, removed: Boolean(listed) };
      const joined = app.value ? await joinChoices({ connections: [app.value] }, token) : null;   // USO-T20: the quota of its model
      if (statusReads.current.chat !== chat) return;
      const connection = rowForModel(joined?.connections[0] || null, chatApp.model);
      const gone = goneForRow(connection, chatApp.model);                  // MOD-T11
      if (gone) { setApplyIssue({ text: gone, newChat: true }); return; }
      if (connection?.modelSpent) { setApplyIssue(connectionReason(connection)); return; }
      card = { text, folder: place, connection };
      if (launchConfirmReasons(card).length > 0) { setRoundCard(card); card = null; }
    } finally {
      applyRead.current = false;
      setApplying(false);
    }
    if (card) await postFollow(text, "new_session", false, true);
  }

  async function launch() {   // the card's «Approve and launch»
    if (roundCard) {
      if (busy) return;
      await postFollow(roundCard.text, "new_session", chatApp.executorId === "antigravity_cli" && Boolean(roundCard.connection?.warning), true);
      return;
    }
    if (followDraft !== null) {   // UX-T16b: the card of a follow-up
      if (!followDraft.trim() || busy) return;
      const settle = questionConfirm.current;   // GUI5-T80: the card hears how this click ended, not how a second one did
      questionConfirm.current = null;
      const sent = await postFollow(followDraft, "resume", chatApp.executorId === "antigravity_cli" && Boolean(factsConnection?.warning),
        false, Boolean(settle));
      settle?.(sent);
      return;
    }
    if (!ready || !canReview || busy) return;
    await post(sentTask, executorId === "antigravity_cli" && Boolean(selectedConnection?.warning));
  }

  // GUI5-T38: «↑» or Enter. The text moves to the bubble and the box empties; the card shows when a reason asks for it,
  // otherwise this send is the approval and the launch starts now.
  function send(value) {
    // GUI5-T62: «/clear» goes first: below, any text may be the answer to a review. It is never sent.
    const entered = typeof value === "string" ? value : canFollow || canGoOn ? followText : task;
    if (switchCard || cutGuard.current) return;
    if (parseClearCommand(entered)) { keepText(chatKey(followId || reopenId), ""); clearChat({ draft: "", notice: true }); return; }
    if (canFollow) {   // UX-T16b: the box of a finished chat sends a follow-up (the same approval rules as the first send)
      const followUp = (typeof value === "string" ? value : followText).trim();
      if (!followUp) { decisionHub.current?.enter(); return; }   // GUI5-T49: Enter alone confirms the review line that waits
      if (followUp.length > FOLLOW_UP_MAX || posting.current) return;
      setFollowNotice("");
      const answered = decisionHub.current?.handle(followUp);   // GUI5-T49: an answer to «do you accept it?» is no message for the app
      if (answered === "keep") return;                          // GUI5-T58: it cannot be confirmed yet, so the text stays in the box
      if (!answered && noQuota) return;                         // USO-T20: the line under the chat says why; the text stays
      setFollowText("");
      if (answered) return;
      if (confirmReasons.length > 0) setFollowDraft(followUp);
      else postFollow(followUp, "resume", false);
      return;
    }
    if (canGoOn && goneText) return;                            // MOD-T11: the same line says it; the text stays
    if (canGoOn) { if (entered.trim() && entered.trim().length <= LAUNCH_TASK_MAX) goOn(entered.trim()); return; }   // UX-T34
    const text = typeof value === "string" ? value : task;
    if (text.trim() && !choiceReady && readingApps && !launched) setEarly(true);   // GUI5-T70: nothing is sent, and the chat says why
    if (!text.trim() || !choiceReady || busy || ready || launched || posting.current) return;
    setSentTask(text);
    onTaskChange("");
    setLaunchError(null);
    setLimitNotice(null);
    if (confirmReasons.length > 0) setReady(true);
    else post(text, false);
  }

  // GUI5-T62: the one way to a clean chat with the same app, model, effort and folder: «/clear» and «Fresh chat» (UX-T34),
  // and the links to a new session (without the notice). A reopened chat, or one whose launch POST is still open, gives its place to a new
  // screen (NewSession.startFreshChat); any other is emptied here. Nothing is stopped and the old chat stays at its address.
  function leftNotice() {             // what the next screen says about this chat
    const block = switchBlock({ taskState, attempt: tracking.data?.task?.attempt, chain: tracking.data?.chain, review: tracking.data?.review });
    return { taskId: followId || reopenId,
      running: !stoppedNow && (busy || posting.current || (Boolean(block) && tracking.data?.chain?.stop !== "quota_warning")) };
  }
  function clearChat({ draft = "", notice = true } = {}) {
    const oldId = followId || reopenId;
    if (!oldId && !run && !launched) { retryLaunch.current = null; onTaskChange(""); setEarly(false); return; }
    if (oldId && draft) keepText(chatKey(oldId), "");      // UX-T34: the text goes with the person; it is not left in both chats
    const left = notice ? leftNotice() : null;
    if (reopenId || busy || posting.current) {
      leftChat.current = true;
      if (onFreshChat) onFreshChat({ executorId: chatRequest?.executor_id || executorId,
        model: chatRequest?.model || model,
        folderId: chatRequest ? chatRequest.folder_id || "" : folder?.id || "", draft, notice: left });
      return;
    }
    setChoiceInfoOpen(false);
    setClearNotice(left);
    setLaunched(null);
    retryLaunch.current = null;
    switchRetry.current = null;
    cutGuard.current = null;
    setCutPending(null);
    setFollowReceipt(null);
    setFoundFirst(null);
    setRun(null);
    setTracking({ data: null, error: null });
    setReady(false);
    setSentTask("");
    setLaunchError(null);
    setLimitNotice(null);
    onTaskChange(draft);
    setEarly(false);
    setFollowText("");                 // UX-T16b
    setFollowDraft(null);
    setFollowSent(null);
    setResumeIssue(null);
    setFollowNotice("");
    setRoundCard(null);                // GUI5-T72
    setApplyIssue("");
    switchReads.current += 1;          // GUI5-T64: the card and its text were of the old chat
    switchKept.current = "";
    drawSwitch(null);
    followGate.current = null;
    statusReads.current.chat = null;
  }

  function startOver() { clearChat({ draft: "", notice: false }); }

  // GUI5-T64: what the person wrote and did not send: the message of a closed card and the text of the box (never the request
  // for a better summary, which the page wrote).
  // GUI5-T81: nor what the card of another app is sending, which comes back by itself if it does not arrive.
  const cardGoes = () => sendingCard.current || Boolean(cutGuard.current?.card);
  const sentByCard = (text) => cardGoes() && [switchNow.current?.message, switchNow.current?.seed].some((sent) => sent?.trim() === text.trim());
  // GUI5-T82: an open card that is not sending gives its message as if it were closed first: in the place of the text it was opened with
  // (goOn() opens it with the text of the box without its outer spaces).
  const unsentText = () => {
    const card = cardGoes() ? null : switchNow.current;
    const { box, kept } = card ? closedSwitchText(card, { box: followText.trim() === card.seed.trim() ? card.seed : followText, takes: true, max: Infinity })
      : { box: followText, kept: switchKept.current };
    return [kept, box !== t("chat_switch.better_summary_request") ? textToKeep(box) : ""]
      .filter((text, index, list) => text.trim() && !sentByCard(text) && list.findIndex((other) => other.trim() === text.trim()) === index).join("\n\n");
  };

  const executorLabels = {
    claude_cli: "Claude", codex_cli: "Codex", copilot_cli: "Copilot", antigravity_cli: "Antigravity",
  };
  const linkedName = (id, label) => label || executorLabels[id] || chatAppName(id);
  const ownMessage = (text) => personMessage(text, incoming, Boolean(linkedId) && !linksRead);
  const sessions = tracking.data?.task?.sessions || [];
  const attempts = tracking.data?.task?.attempts || [];
  const latestAttempt = attempts[attempts.length - 1] || null;
  const failureKind = latestAttempt ? latestAttempt.failure_kind : launched?.launch?.failure_kind;
  const attemptOutcome = latestAttempt?.outcome || launched?.launch?.outcome;
  // GUI5-T60: an attempt agy refused with its quota warning is no failure while the chain waits for the answer or goes on.
  const chainAttempt = chainAttemptState(tracking.data?.chain, followId, latestAttempt, taskState);
  const endedBadly = tracking.data?.task?.state === "failed" || Boolean(failureKind)
    || ["failed", "quota_exhausted", "permission_blocked", "blocked_open_session", "timeout", "cancelled",
      "secret_review_required"].includes(attemptOutcome);
  // UX-T34: an attempt that was cancelled did not fail: the person stopped it (or it was closed with the program).
  const stoppedAttempt = attemptOutcome === "cancelled" && !failureKind && !chainAttempt && ["paused", "cancelled"].includes(taskState);
  const failedAttempt = endedBadly && !chainAttempt && !stoppedAttempt;
  const attemptText = chainAttempt === "answer" ? t("new_session.track_answer")
    : attemptOutcome && !(endedBadly && chainAttempt) ? executorOutcomeText(attemptOutcome) : "";
  const taskEnded = TRACK_FINAL_STATES.includes(taskState) || failedAttempt || stoppedAttempt;
  const failureText = failedAttempt ? errorText({ code: "executor_failure",
    details: { failure_kind: notedFailure(latestAttempt || launched?.launch) || failureKind || "other" } }) : "";   // SEC-T19
  const sessionLinks = {
    claude_cli: "claude", codex_cli: "codex", copilot_cli: "copilot", antigravity_cli: "antigravity",
  };
  // Of the app: a model without quota has a line of its own.
  const appLimit = appConnection?.limit || (appConnection?.pause ? { code: "limit_reached", target: executorId, resets_at: appConnection.pause.until, suggestions: [] } : null);
  const activeLimit = limitNotice || (appLimit ? buildLimitNotice(appLimit, quotaRows) : null);
  const simple = currentMode() === "simple";
  const switchExcluded = Boolean(tracking.data?.review?.reviews || tracking.data?.review?.analyzes);
  const firstRun = Boolean(run) && !launched;      // GUI5-T64: this chat's first launch, with its POST still open
  const switchBlocked = switchBlock({ taskState, attempt: tracking.data?.task?.attempt, chain: tracking.data?.chain, review: tracking.data?.review });
  // UX-T34: a chat that ended without an answer to follow (stopped, failed, or accepted) takes one more message too: goOn().
  const canGoOn = Boolean(launched) && Boolean(chatRequest?.executor_id) && !canFollow && !busy && !ready && !goingOn && followDraft === null && !resumeShown
    && !roundText && !switchExcluded && !switchBlocked && ["paused", "failed", "cancelled", "accepted"].includes(taskState);
  const takesMore = canFollow || canGoOn;
  const chainStops = chainRunning(tracking.data?.chain) || tracking.data?.chain?.stop === "quota_warning";
  // GUI5-T64: why the pill changes nothing. A chat the server found busy a moment ago says it with the reason it gave.
  const choiceReason = switchExcluded ? t("new_session.chat_choice_locked") : BLOCKED_KEYS[switchBlocked || choiceInfoOpen]
    ? t(BLOCKED_KEYS[switchBlocked || choiceInfoOpen]) : choiceInfoOpen === "same" ? t("chat_switch.same_choice") : "";
  const welcome = !reopenId && !ready && !launched && !busy;
  const executorName = selected?.label || executorLabels[executorId] || executorId;
  // UX-T16b: the app, model and effort of the chat, as the server read them (the box's choice for a chat the page just made).
  // GUI5-T67: a chat made by a switch has no app on the server until it starts: until then, the one chosen for it on this page.
  const switchedTo = reopenId && !chatRequest?.executor_id ? switchAppOf(reopenId) : null;
  const chatApp = chatRequest?.executor_id
    ? { executorId: chatRequest.executor_id, model: chatRequest.model || "", effort: chatRequest.effort || "" }
    : switchedTo ? { executorId: switchedTo.id, model: switchedTo.model, effort: switchedTo.effort } : { executorId, model: launchModel, effort: launchEffort };
  // UX-T43: the chats before this one with the same app are its thread (`joined`). UX-T36: the chat of another app just before them has its
  // own block. One older chat has it too, and two or more share a closed one.
  const { joined, opening, older } = chatThread(links, linkedId, chatApp.executorId);
  const before = opening ? [...(older.length > 1 ? [] : older), opening] : [];
  const asServerHas = Boolean(reopenId || foundFirst);   // GUI5-T73
  const followAppName = (!asServerHas && executorName) || chatRequest?.executor_label || switchedTo?.label || executorLabels[chatApp.executorId]
    || chatAppName(chatApp.executorId);   // EXA-T21c: a recipe's name comes from the server, never «unknown»
  const cardApp = launched ? followAppName : executorName;
  const cardAppId = launched ? chatApp.executorId : executorId;
  const cardModel = launched ? chatApp.model : launchModel;
  const cardChoice = shownChoice(cardAppId, cardModel, launched ? chatApp.effort : launchEffort);
  const cardFolder = roundCard ? roundCard.folder : factsFolder;            // GUI5-T72: the facts of the card on the screen
  const cardConnection = roundCard ? roundCard.connection : factsConnection;
  const reasonLines = launchConfirmLines(roundCard ? launchConfirmReasons(roundCard) : confirmReasons,
    { folder: cardFolder, connection: cardConnection, app: cardApp });
  const menuRows = choices.map((item) => {
    const option = composer.options.find((candidate) => candidate.executor_id === item.id);
    const selectable = item.selectable && option?.available === true;
    const reason = !item.selectable ? item.reason : !option
      ? t(launched && composer.loading ? "new_session.loading_models_efforts" : "new_session.no_supported_models")
      : !option.available ? t("new_session.no_model_effort_options") : null;
    const context = contextOf(item.id, option);
    const panel = executorPanel(context);
    // USO-T20: the quota and the warning of the model that the row names.
    const connection = rowForModel((appsRead?.connections || []).find((candidate) => candidate.id === item.id), settleChoice(context).model);
    return { id: item.id, label: item.label, connected: item.selectable || item.limited, openable: selectable && !busy, reason,
      warning: connection?.chosenQuota ? quotaWarningText(connection.warning) : item.warning,
      agyNotice: item.agyNotice, parts: selectable ? executorChoiceParts(context) : [], quota: executorQuotaShort(connection),
      quotaLines: quotaRemainingLines(connection?.quota), panel, goneOf: (name) => goneModelText(context, name),
      // A launched chat opens its card with any choice, so it closes the menu. The model it already has changes nothing.
      pick: (kind, value) => {
        if (kind === "model" && running?.executorId === item.id && value === panel.model && !panel.gone) {
          return { model: running.model, effort: running.effort, level: "", done: true };
        }
        const result = pickExecutorChoice(kind === "model" ? { ...context, wanted: wantedEffort } : context, kind, value);
        return result && launched ? { ...result, done: true } : result;
      } };
  });
  // GUI5-T39b: a reopened chat shows the app, model and effort its launch used, as the server read them; it chooses nothing.
  const request = tracking.data?.request || null;
  // GUI5-T39b: once the launch is read, the chat is named by its title (the server's, the same as the history's).
  const chatTitle = firstTitle || (typeof request?.title === "string" && request.title.trim() ? request.title : "");
  const ranWith = shownChoice(request?.executor_id, request?.model, request?.effort);
  const reopenedParts = request?.executor_id ? [request.executor_label || executorLabels[request.executor_id] || chatAppName(request.executor_id),
    ...(ranWith.model ? [displayKnownModel(ranWith.model)] : []), ...(ranWith.effort ? [effortLabel(ranWith.effort)] : [])] : [];
  const choiceParts = asServerHas ? reopenedParts
    : executorId ? [executorName, ...modelParts(executorChoiceParts({ ...contextOf(executorId, selectedOption), selected: current }))] : [];
  // UX-T33: the button says the model and its level; the app only when it runs its own model. Its title has the three.
  const named = asServerHas ? ranWith.model : executorId && settleChoice({ ...contextOf(executorId, selectedOption), selected: current }).base;
  const pillParts = named ? choiceParts.slice(1) : choiceParts.filter((_, index) => asServerHas || index !== 1);
  const pillText = pillParts.length ? pillParts.join(" · ") : t("new_session.choose_executor");
  // GUI5-T38: «Where» names what a send approves; the quota only with a real figure («X % used (Y % left)»), never «0 %».
  // GUI5-T39b: a reopened chat approves nothing: «Where» names only what its launch used, with no quota.
  const whereSummary = asServerHas ? choiceParts.join(" · ") : [...choiceParts, executorQuotaShort(selectedConnection)?.text,
    !folder ? t("new_session.where_folder_none") : folder.name || folder.path ? folderExecutorWhereText(folder) : ""].filter(Boolean).join(" · ");
  const executorControl = (launched || firstRun) && (switchExcluded || switchBlocked) ? html`<div class="ns-picker-slot ns-single-picker"><div class="ns-model-select">
    <button type="button" id="ns-executor-trigger" class="ns-auto-trigger"
      title=${[choiceParts.join(" · "), t("new_session.chat_choice_locked")].filter(Boolean).join("\n")} aria-expanded=${choiceInfoOpen ? "true" : "false"} ...${helpFor("chat.executor_launch")}
      onClick=${() => setChoiceInfoOpen((value) => !value)}>${pillText}</button>
    </div></div>` : html`<${SinglePicker} kind="executor" id="ns-executor-trigger" popoverId="ns-executor-popover"
    label=${launched ? t("chat_switch.menu_title") : t("new_session.executor_choice")} text=${pillText} title=${choiceParts.length ? choiceParts.join(" · ") : undefined} disabled=${Boolean(launched) && busy} ownFocus=${true}
    onOpen=${launched ? readSwitchMenu : () => { setMenuSeq((value) => value + 1); renewChoices(); }} openRequest=${Boolean(launched) && switchMenu.ask} content=${(close, open) => html`<${ExecutorMenu} key=${launched ? "switch" + switchMenu.seq : menuSeq}
      rows=${menuRows} selectedId=${launched ? chatApp.executorId : executorId} busy=${busy} active=${open} close=${close}
      models=${launched ? [] : picker.models} onPickModel=${!launched && onSwitchModel ? (provider) => { close(); onSwitchModel(provider, task); } : null}
      onChoose=${launched ? selectSwitch : (id, result) => { keepLevel(result); chooseExecutor(id, result.model); }}
      status=${html`
        ${(connectionLoading || switchMenu.reading) && html`<p class="muted small" role="status">${t("new_session.checking_executor_connections")}</p>`}
        ${switchMenu.error && html`<p class="message error" role="alert">${errorText(switchMenu.error)}</p>`}
        ${composer.loading && html`<p class="muted small" role="status">${t("new_session.loading_models_efforts")}</p>`}
        ${choices.length === 0 && !connectionLoading && !switchMenu.reading && !switchMenu.error && html`<p class="muted small" role="status">${t("new_session.no_connected_executors")}</p>`}`}
      footer=${html`<div class="ns-picker-details">
        <a class="ns-auto-connect ns-view-usage" href=${routeHref("usage")} onClick=${() => close()}>
          <span><strong>${t("new_session.view_usage")}</strong></span><span aria-hidden="true">›</span></a>
        <div class="ns-row"><button type="button" class="ns-auto-connect" ...${helpFor("chat.connect_other")}
          onClick=${() => { close(); location.hash = routeHref("apps"); }}>
          <span><strong>${t("model_picker.connect_another", { count: picker.disconnected.length })}</strong></span><span>${t("model_picker.apps_agents_link")}</span>
        </button><${Help} topic="chat.connect_other" compact=${true} /></div>
        ${!launched && onBack && html`<button type="button" class="ns-auto-option" ...${helpFor("chat.executor_launch", { scope: "picker" })}
          onClick=${() => { close(); onBack(); }}><span><strong>${t("new_session.back_to_model_session")}</strong></span></button>`}
      </div>`} />`} />`;

  const choiceNote = choiceReason && !switchCard && html`<div class="ns-chat-choice-note" role="status"><p>
      ${choiceReason} <a href=${NEW_ADDRESS}
        ...${helpFor("chat.restart")} onClick=${(event) => { event.preventDefault(); startOver(); }}>${t("new_session.exec_new_session")}</a>
      <${Help} topic="chat.restart" compact=${true} /></p>
      ${switchBlocked === "chain_active" && chainStops && html`<${StopRun} taskId=${followId} token=${token} chain=${true}
        onStopped=${() => { setChoiceInfoOpen(false); refreshAfterAccept(); }} />`}</div>`;

  // GUI5-T39a: the chat is the tracking. Under the person's bubble the app's says «Working · 3 min 12 s» (the clock is
  // hidden from screen readers; a new state is a new node in the log, so it is announced), the attention when there is
  // one, then «Done · <time> · <tokens>» or today's failure sentence; the answer follows as another bubble of the app.
  // UX-T16b: while a follow-up runs, the time counts from its click, not from the first attempt's start.
  const trackTask = tracking.data?.task && run?.follow
    ? { ...tracking.data.task, routings: (tracking.data.task.routings || []).filter((item) => Date.parse(item?.created_at) >= run.clickedAt) }
    : tracking.data?.task || null;
  const stoppedNow = Boolean(stopped) && stopped.id === followId && !(run?.clickedAt >= stopped.at);   // a follow-up after it runs again
  const attemptLine = run || launched ? executorTrackLine({ task: trackTask, launch: launched?.launch || null,
    failed: failureText, clickedAt: run?.clickedAt ?? null, now: Date.now(), usage: tracking.data?.latest_result?.usage,
    progress: tracking.data?.progress ?? null, folder: Boolean(chatRequest ? chatRequest.folder_id : folder) }) : null;
  // GUI5-T60: the turn waits for the person at the warning; once accepted it works, also before the server says «running».
  const baseLine = attemptLine && chainAttempt === "answer" ? { phase: "waiting", text: t("new_session.track_answer"), clock: "" }
    : attemptLine && chainAttempt && taskState === "paused" ? { phase: "working", text: t("new_session.track_working"), clock: "" } : attemptLine;
  // EXA-T22: after «Yes, stop» the line says «Stopped» until a new follow-up; the task is as the route left it (paused).
  const trackLine = followReceipt?.taskId === followId && (trackTask?.attempt ?? 0) <= followReceipt.attempt
    ? { phase: "other", text: t("new_session.resume_pending"), clock: "" }
    : baseLine && (stoppedAttempt || (stoppedNow && ["working", "stalled", "approval", "other"].includes(baseLine.phase)))
      ? { phase: "other", text: t("new_session.stopped"), clock: "" } : baseLine;
  const stoppable = Boolean(followId) && taskState === "running" && !stoppedNow && ["working", "stalled", "approval"].includes(trackLine?.phase);
  const canRegisterSession = !taskEnded && !stoppedNow && (stoppable || ["working", "stalled", "approval"].includes(trackLine?.phase));
  const trackStarted = trackLine?.clock ? trackStart(trackTask, run?.clickedAt ?? null) : null;
  const answer = tracking.data?.latest_result || null;
  // GUI5-T49: the facts of the rule that suggests a review: the folder's permission, the files of the report, the minutes and
  // tokens of the last attempt and the person's own message.
  const chain = tracking.data?.chain || null;
  const attemptEnd = Date.parse(latestAttempt?.created_at);
  const attemptStart = (tracking.data?.task?.routings || []).map((item) => Date.parse(item?.created_at))
    .filter((time) => Number.isFinite(time) && time <= attemptEnd).pop();
  const reviewFacts = { permission: factsFolder?.permission || "", files: (Array.isArray(answer?.paths) ? answer.paths : []).length,
    minutes: Number.isFinite(attemptEnd) && Number.isFinite(attemptStart) ? (attemptEnd - attemptStart) / 60000 : 0,
    tokens: Number(latestAttempt?.usage?.total_tokens ?? answer?.usage?.total_tokens) || 0,
    request: ownMessage(typeof chatRequest?.objective === "string" ? chatRequest.objective : sentTask) };
  const showOffer = (next) => setOfferUi((prev) => (prev?.text === next?.text && prev?.menu === next?.menu && prev?.hint === next?.hint ? prev : next));
  // GUI5-T58: it answers with the status it read (null when the read failed); a status just read by the caller is only shown.
  // GUI5-T68: a read asked by a chat the person left («Fresh chat» with its review still open) paints nothing in the next one.
  statusReads.current.chat = followId;
  const refreshAfterAccept = (known = null) => {
    const turn = statusReads.current.asked + 1;
    statusReads.current.asked = turn;
    const newest = () => {
      if (statusReads.current.chat !== followId || turn < statusReads.current.shown) return false;
      statusReads.current.shown = turn;
      return true;
    };
    return (known ? Promise.resolve(known) : apiGet(EXECUTOR_STATUS_PATH + encodeURIComponent(followId), token)).then(
      (data) => { if (newest()) setTracking({ data, error: null }); return data; },
      (failure) => { if (newest()) setTracking((prev) => ({ ...prev, error: asError(failure) })); return null; },
    );
  };
  let answerBubble = null;
  if (answer) {
    answerBubble = { id: "answer", role: "bot", className: "ns-executor-response", body: html`<p>${answer.summary}</p>
      <${ReportCard} key=${answer.ref} result=${answer} token=${token} asking=${questionBatch.asked} />
      <${ChatQuestions} key=${answer.ref + ":questions"} batch=${questionBatch} app=${followAppName} stuck=${Boolean(liveIssue?.fromCard)} hidden=${followDraft !== null}
        onSend=${sendQuestion} onWrite=${() => { settleWait(false); questionBatch.write(); closeSwitch(); setTimeout(() => composerInput()?.focus?.(), 0); }} />
      <${AcceptOffer} key=${answer.ref + ":accept" + (questionBatch.recovered ? "-again" : "")} taskId=${followId} state=${taskState} token=${token} simple=${simple}
        review=${tracking.data?.review || null} chain=${chain} hold=${questionBatch.hold}
        onRefresh=${refreshAfterAccept} renderExtra=${(authorTask, setReviewActive, plain) => html`<${ReviewOffer} key=${answer.ref + ":review"} task=${authorTask} onActive=${setReviewActive}
          taskId=${followId} state=${taskState} review=${tracking.data?.review || null}
          author=${{ executorId: chatApp.executorId, model: chatApp.model }} connections=${quotaRows}
          chain=${chain} authorName=${followAppName} facts=${reviewFacts} hub=${decisionHub} onHint=${showOffer} plain=${plain} title=${chatTitle}
          folder=${factsFolder} onReread=${rereadFacts} roundWaits=${Boolean(roundText)} hold=${questionBatch.hold}
          token=${token} simple=${simple} onRefresh=${refreshAfterAccept} />`} />` };
  }
  // UX-T16b: with the turns of the status, the chat draws the person's bubbles and the app's answers in order (the last answer
  // keeps the report card and the «Done» line); a status without turns is drawn as before.
  const turns = followUpTurns(tracking.data?.turns);
  const thread = [];
  let notSent = false;                          // GUI5-T80: the last message was refused, so no line below speaks of a delivery
  if (turns) {
    const lastAnswer = turns.reduce((found, turn, index) => (turn.role === "bot" ? index : found), -1);
    const ends = attemptEnds(tracking.data, true).map((end, index) => ({ at: end.at, id: "end-" + index, role: "note", className: "ns-answer-end", text: end.text }));   // UX-T43
    turns.forEach((turn, index) => {
      thread.push(...ends.filter((end) => end.at === index));
      if (turn.role === "user") {
        const round = chain ? chainRoundText(turn.text) : "";   // GUI5-T70: the chain asked for this round; it is no message of the person
        thread.push({ id: "turn-" + index, role: round ? "note" : "user", text: round || (index === 0 ? ownMessage(turn.text) : turn.text) });
        return;
      }
      const words = turn.summary || (turn.outcome && turn.outcome !== "submitted" ? executorOutcomeText(turn.outcome) : "");
      const last = index === lastAnswer;
      const withCard = last && answerBubble && (answer.attempt ?? turn.attempt) === turn.attempt;
      thread.push({ id: "turn-" + index, role: "bot", className: "ns-executor-response", body: html`${withCard ? answerBubble.body
        : words && html`<p>${words}</p>`}${last && trackLine?.phase === "done" && html`<span class="ns-track-done">${trackLine.text}</span>`}` });
    });
    const lastTurn = thread[thread.length - 1]?.role;
    thread.push(...ends.filter((end) => end.at >= turns.length));
    const sends = followSent && turns.length <= followSent.count;
    if (sends) thread.push({ id: "follow-sent", role: "user", text: followSent.text });
    // GUI5-T80: the app did not take the person's answer (it cannot go on with its session), so the chat does not leave it as sent.
    notSent = Boolean(resumeShown) && questionBatch.asked && (sends || lastTurn === "user");
    if (notSent) {
      thread.push({ id: "not-sent", role: "note", text: t("chat_questions.not_sent", { app: followAppName }) });
    }
  } else {
    thread.push({ id: "task", role: "user", text: ownMessage(sentTask || task) });
  }
  if (trackLine && !notSent && !(turns && trackLine.phase === "done")) {
    thread.push({ id: "track", role: "bot", className: "ns-track" + (trackLine.phase === "failed" ? " ns-track-failed" : ""),
      body: html`<span class="ns-track-state" key=${trackLine.phase + (trackLine.step || "")}>${trackLine.announce || trackLine.text}</span>${trackLine.announce
        ? html`<span class="ns-track-tokens" aria-hidden="true">${trackLine.text.slice(trackLine.announce.length)}</span>` : null}${trackStarted !== null
        ? html`<${TrackClock} started=${trackStarted} />` : null}` });
  }
  if (goingOn) thread.push({ id: "going-on", role: "user", text: goingOn });
  // The plain «Status» and «Last attempt» lines a failed (or paused) run showed in simple mode stay, as a small bubble
  // under the app's (advanced mode has them in the card): only the session links and «waiting for the session» moved.
  if (simple && launched && !notSent && !stoppedAttempt && ["failed", "other"].includes(trackLine?.phase) && (tracking.data?.task || attemptOutcome)) {
    thread.push({ id: "detail", role: "bot", className: "ns-track-detail", body: html`
      ${tracking.data?.task && trackLine.phase !== "other" && html`<span class="ns-track-line">${t("new_session.status")}: ${executorTaskStateText(tracking.data.task)}</span>`}
      ${attemptOutcome && html`<span class="ns-track-line">${t("new_session.last_attempt")}: ${executorOutcomeText(attemptOutcome)}</span>`}` });
  }
  if (answer && !turns) thread.push(answerBubble);
  const workTopic = t("new_session.chat_work_topic", { title: chatTitle || t("new_session.single_executor_session") });
  // The round cause is emitted by the review chain (review_chain.py); the changes start at its first round. An ordinary
  // question has no reliable review timestamp here, so it stays in the work topic.
  const changeTurn = chain?.round > 0 && turns
    ? turns.findIndex((turn) => turn.role === "user" && /^Round \d+ of \d+, confirmed by the person at /.test(turn.text || "")) : -1;
  let pastChangeTurn = false;
  thread.forEach((message) => {
    if (changeTurn >= 0 && message.id === "turn-" + changeTurn) pastChangeTurn = true;
    message.topic = pastChangeTurn ? t("new_session.chat_changes_topic") : workTopic;
    if (message.role !== "bot") return;
    message.appId = chatApp.executorId;
    message.appName = followAppName;
  });

  const wholeTask = turns?.[0]?.text || chatRequest?.objective || sentTask || task;
  // The page (main.js) draws the h2 unless this is simple mode or a chat opened from its address, so there is always one.
  const ownHeading = simple || Boolean(reopenId);
  // UX-T34: a clean chat with the same app and folder is one button beside the title (it was in «＋», and «Start over» at the end).
  const freshChat = launched || run ? () => clearChat({ draft: textToKeep(followDraft !== null ? followDraft : unsentText() || task) }) : null;
  const cardWarning = cardConnection?.chosenQuota ? quotaWarningText(cardConnection.warning) : selected?.warning;   // USO-T20
  // Without quota only an answer about the result can be sent; any other message waits in the box, and this line says why.
  const saysNoQuota = noQuota && !busy && !switchCard && !goingOn && (!launched || canFollow || followDraft !== null || Boolean(resumeShown)
    || (canGoOn && Boolean(goneText)));
  return html`<div class=${"ns ns-single" + (welcome ? " ns-welcome" : "")}>
    <div class=${"ns-intro" + (freshChat ? " ns-intro-chat" : "")}>
      ${chatTitle
        ? ownHeading ? html`<h2 class="ns-title" title=${chatTitle}>${chatTitle}</h2>`
          : html`<h3 class="ns-title" title=${chatTitle}>${chatTitle}</h3>`
        : ownHeading ? html`<h2 class="ns-title">${t("main.new_session")}</h2>`
          : html`<h3 class="ns-title">${t("new_session.single_executor_session")}</h3>`}
      ${welcome && html`<${HomeMark} />`}
      ${!reopenId && !launched && !run && html`<p class=${simple ? "sr-only" : "ns-lead"}>${t("new_session.single_executor_lead")}</p>`}
      ${freshChat && html`<${FreshChat} topic="chat.clear" disabled=${Boolean(goingOn)} onClick=${freshChat} />`}
    </div>
    ${(launched || run) && tracking.data?.task && html`<${ChatContext} key=${followId} token=${token} connections=${quotaRows}
      facts=${{ appId: chatApp.executorId, appName: followAppName, task: tracking.data.task, chain,
        review: tracking.data?.review || null, stopped: stoppedNow }} />`}
    ${notices}
    ${welcome && start}
    ${connectionError && html`<div class="ns-row"><p class="message error" role="alert">${errorText(connectionError)}</p>
      <button type="button" class="btn secondary" ...${helpFor("chat.executor_launch")} onClick=${onRetry}>${t("new_session.retry_connections")}</button>
      <${Help} topic="chat.executor_launch" compact=${true} /></div>`}
    ${composer.error && html`<p class="message error" role="alert">${errorText(composer.error)}</p>`}
    ${older.length > 1 && html`<${EarlierChats} chats=${older} links=${links} token=${token} nameOf=${linkedName} />`}
    ${before.map((link) => html`<${PreviousChatFold} key=${link.old_task_id} link=${link} links=${links} token=${token} nameOf=${linkedName}
      scope=${link === opening ? "" : link.old_task_id} />`)}
    ${opening && !joined.length && html`<${SwitchMark} key=${linkedId} link=${opening} task=${wholeTask} model=${chatApp.model}
        simple=${simple} nameOf=${linkedName} token=${token} />`}
    ${(ready || launched || busy || run) && html`<${Messages} messages=${thread} initialTopic=${workTopic} hasReviewTopic=${Boolean(answer && (tracking.data?.review || chain))}
      before=${joined.length > 0 && html`<${JoinedChats} chatId=${linkedId} thread=${{ joined, opening }} links=${links} token=${token} nameOf=${linkedName}
        simple=${simple} task=${wholeTask} model=${chatApp.model} />`} />`}
    <${LimitBanner} notice=${activeLimit} connections=${quotaRows} busy=${busy} onSelectSuggestion=${launched ? openSwitch : selectSuggestion} />
    ${launchError && html`<${LaunchError} error=${launchError} />`}
    ${cutPending && html`<div class="notice ns-cut-status" role="status">
      <p>${t(cutPending.checking ? "new_session.cut_checking" : "new_session.cut_unknown")}</p>
      <button type="button" class="btn secondary" disabled=${cutPending.checking} title=${t("new_session.cut_check_help")}
        ...${helpFor("chat.executor_launch", { scope: "cut-check" })} onClick=${() => checkCut(cutPending)}>${t("new_session.cut_check_again")}</button>
      <${Help} topic="chat.executor_launch" scope="cut-check" compact=${true}
        entry=${{ title: t("new_session.cut_check_again"), hint: t("new_session.cut_check_help"),
          more: [t("new_session.cut_check_help"), t("new_session.cut_unknown")] }} />
    </div>`}
    ${switchFailure && html`<p class="message error" role="alert">${t("chat_switch.stop_waiting_failed")}</p>`}
    ${outgoing && html`<${ContinuedNote} link=${outgoing} nameOf=${linkedName} />`}
    ${followNotice && html`<p class="message error" role="alert">${t("new_session." + followNotice)}</p>`}
    ${resumeShown && html`<div class="ns-msg ns-bot notice ns-follow-resume" role="status">
      <p>${t(resumeReasonKey(resumeShown.reason), { app: followAppName })}</p>
      <button type="button" class="btn secondary" disabled=${busy || Boolean(noQuota) || Boolean(waitingKey && factsRow === undefined)} ...${helpFor("chat.executor_launch", { scope: "follow-resume" })}
        onClick=${() => postFollow(resumeShown.text, "new_session", Boolean(resumeShown.acceptWarning))}>${t("new_session.follow_up_new_session")}</button>
      <${Help} topic="chat.executor_launch" compact=${true} scope="follow-resume" />
    </div>`}
    ${roundText && !roundCard && html`<div class="ns-msg ns-bot notice ns-apply">
      <p>${t("new_session.apply_changes_note", { author: followAppName })}</p>
      <button type="button" ref=${applyRef} class="btn" disabled=${busy || applying} ...${helpFor("chat.apply_changes")}
        onClick=${applyRound}>${t("new_session.apply_changes")}</button>
      <${Help} topic="chat.apply_changes" compact=${true} />
      ${applying && html`<p class="ns-apply-checking muted small" role="status">${t("new_session.apply_changes_checking", { app: followAppName })}</p>`}
      ${applyIssue && html`<p class="ns-apply-issue message error" role="alert">${applyIssue.text || applyIssue}</p>`}
      ${applyIssue.newChat && html`<a class="btn secondary" href=${NEW_ADDRESS} ...${helpFor("chat.restart", { scope: "apply-new" })}
          onClick=${(event) => { event.preventDefault(); startOver(); }}>${t("new_session.exec_new_session")}</a>
        <${Help} topic="chat.restart" compact=${true} scope="apply-new" />`}
    </div>`}
    ${switchCard && !goingOn && html`<${ChatSwitchCard} card=${switchCard} source=${followAppName}
      target=${executorLabels[switchCard.id] || choices.find((item) => item.id === switchCard.id)?.label || chatAppName(switchCard.id)}
      sameApp=${switchCard.id === chatApp.executorId} sameModel=${sameSwitchChoice({ executorId: switchCard.id, model: switchCard.model }, chatApp)} simple=${simple} choice=${choices.find((item) => item.id === switchCard.id)} busy=${busy}
      stopReview=${switchCard.blocked === "chain_active" && chainStops && html`<${StopRun} taskId=${followId} token=${token} chain=${true}
        onStopped=${() => { refreshAfterAccept().then(() => readSwitchContext()); }} />`}
      levels=${switchLevels} onEffort=${chooseSwitchEffort} onChange=${patchSwitch} onSend=${sendSwitch} onClose=${() => closeSwitch()} onReread=${() => readSwitchContext()}
      onBetterSummary=${canFollow && !activeLimit && sessions.some((item) => item.readable)
        ? () => closeSwitch(t("chat_switch.better_summary_request")) : null}
      titleRef=${switchTitle} onKeyDown=${(event) => { if (event.key === "Escape" && !event.defaultPrevented) { event.preventDefault(); closeSwitch(); } }} />`}
    ${cardShown && !switchCard && html`<section class="ns-confirm panel" aria-label=${t("new_session.launch_confirmation")}>
      ${simple
        ? html`<h3 class="ns-panel-title ns-confirm-title" tabindex="-1" ref=${cardTitle}>${t("new_session.confirm_this_launch")}</h3>`
        : html`<h4 class="ns-confirm-title" tabindex="-1" ref=${cardTitle}>${t("new_session.confirm_this_launch")}</h4>`}
      ${reasonLines.length > 0 && html`<ul class="ns-confirm-reasons" aria-label=${t("new_session.confirm_reasons")}>
        ${reasonLines.map((line) => html`<li key=${line}>${line}</li>`)}</ul>`}
      <dl class="ns-answers">
        <div class="ns-answer"><dt>${t("new_session.executor")}</dt><dd>${cardApp}</dd></div>
        <div class="ns-answer"><dt>${t("new_session.model")}</dt><dd>${appModelName(cardChoice.model)}</dd></div>
        <div class="ns-answer"><dt>${t("new_session.effort")}</dt><dd>${cardChoice.effort ? effortLabel(cardChoice.effort) : t("new_session.default")}</dd></div>
        <div class="ns-answer"><dt>${t("new_session.remaining_quota")}</dt>${quotaWindowLines(cardConnection, [cardModel]).map((line, index) => html`<dd key=${index}>${line}</dd>`)}</div>
        <div class="ns-answer"><dt>${t("new_session.folder")}</dt>${cardFolder?.unknown
          ? html`<dd>${t("new_session.folder_unavailable")}</dd>`   // GUI5-T56: a folder that could not be read has no permission to show
          : cardFolder
          ? html`<dd title=${cardFolder.path}>${cardFolder.name || cardFolder.path} (${folderPermissionText(cardFolder)})<span class="ns-folder-path">${cardFolder.path}</span></dd>`
          : html`<dd>${t("new_session.folder_executor_none")}</dd>`}</div>
        <div class="ns-answer"><dt>${t("new_session.task")}</dt><dd>${roundCard ? chainRoundText(roundCard.text) : followDraft !== null ? followDraft : sentTask}</dd></div>
      </dl>
      ${cardWarning && html`<p class="notice ns-picker-notice" role="status">${cardWarning}</p>`}
      ${selected?.agyNotice && html`<p class="notice ns-picker-notice">${selected.agyNotice}</p>`}
      <p class="hint" role="status">${t("new_session.nothing_until_approve_launch")}</p>
      <button type="button" class="btn" disabled=${busy || !cardReady}
        ...${helpFor("chat.executor_launch")} onClick=${launch}>${busy ? t("new_session.launching") : t("new_session.approve_and_launch")}</button>
      <${Help} topic="chat.executor_launch" compact=${true} />
      <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("chat.executor_launch")} onClick=${edit}>${t("new_session.edit")}</button>
      <${Help} topic="chat.executor_launch" compact=${true} />
    </section>`}
    ${launched && html`<section class=${"ns-executor-tracking" + (simple ? "" : " panel")} aria-label=${t("new_session.executor_tracking")}>
      ${!simple && html`<h4>${t("new_session.task_tracking")}</h4>`}
      ${tracking.error && html`<p class="message error" role="alert">${errorText(tracking.error)}</p>`}
      ${!simple && tracking.data?.task && html`<p>${t("new_session.status")}: ${executorTaskStateText(tracking.data.task)}</p>`}
      ${!simple && attemptText && html`<p>${t("new_session.last_attempt")}: ${attemptText}</p>`}
      ${(!simple || tracking.data?.task || attemptOutcome || latestAttempt?.evidence || launched.launch?.evidence
        || (latestAttempt?.notes || launched.launch?.notes || []).length > 0) && html`<details class="ns-executor-details" open=${!simple && !taskEnded}>
        <summary>${t("new_session.technical_details")}</summary>
        ${tracking.data?.task && html`<p class="muted small">${t("new_session.status")}: ${executorTaskStateText(tracking.data.task)}</p>`}
        ${attemptOutcome && html`<p class="muted small">${t("new_session.last_attempt")}: ${attemptText || executorOutcomeText(attemptOutcome)}</p>`}
        ${(latestAttempt?.evidence || launched.launch?.evidence) && html`<p class="muted small">${displayExecutorEvidence(latestAttempt?.evidence || launched.launch.evidence)}</p>`}
        ${(latestAttempt?.notes || launched.launch?.notes || []).map((note) => html`<p class="muted small" key=${note}>${displayExecutorNote(note)}</p>`)}
        ${!simple && sessions.length === 0 && canRegisterSession && html`<p class="muted small">${t("new_session.waiting_for_session")}</p>`}
        ${!simple && sessions.map((session) => {
          const source = sessionLinks[session.executor_id];
          return source && session.readable && html`<p key=${session.session_id}><a class="btn secondary"
            href=${routeHref("sessions", source + ":" + session.session_id)}
            ...${helpFor("chat.executor_launch")}>${t("new_session.open_session_in_sessions")}</a>
            <${Help} topic="chat.executor_launch" compact=${true} /></p>`;
        })}
      </details>`}
    </section>`}
    ${canFollow && html`<div class="ns-follow-meta">
      <a href=${NEW_ADDRESS} onClick=${(event) => { event.preventDefault(); startOver(); }}>${t("new_session.follow_up_long")}</a>
      ${followText.length >= FOLLOW_UP_COUNTER_FROM && html`<p class=${"ns-follow-counter muted small" + (followText.length >= FOLLOW_UP_MAX ? " ns-follow-counter-full" : "")}
        aria-live="polite">${t("new_session.follow_up_counter", { used: followText.length, max: FOLLOW_UP_MAX })}</p>`}
    </div>`}
    ${firstRun && choiceInfoOpen && choiceNote}
    ${launched && choiceInfoOpen && html`${choiceNote}`}
    ${clearNotice && html`<${ClearedNotice} notice=${clearNotice} />`}
    <${ReturnedSends} chatId=${launched?.task_id || ""} blocked=${Boolean((launched ? followText : task).trim() || ready || followDraft !== null || switchCard || goingOn)} busy=${busy}
      onFresh=${(choice) => { const left = leftNotice(); leftChat.current = true; onFreshChat({ ...choice, notice: left.running ? { ...left, taken: true } : null }); }} onHere=${(item) => takeReturned(item, true)} />
    ${early && readingApps && html`<p class="ns-early-send muted small" role="status">${t("new_session.send_too_early")}</p>`}
    ${saysNoQuota && html`<p class="ns-early-send ns-model-spent muted small" role="status">${noQuota}</p>`}
    ${foundFirst?.kept && followText && !switchCard && html`<p class="ns-cut-first muted small" role="status">${t("new_session.cut_first_sent")}</p>`}
    ${switchCard && !goingOn ? html`<p class="ns-switch-composer-locked" role="status">${t("chat_switch.composer_locked")}</p>` : html`<${SessionBox} task=${goingOn ? "" : launched || foundFirst?.kept ? followText : task} onTask=${(value) => { if (takesMore) setFollowText(value); else { if (!value) retryLaunch.current = null; updateTask(value); edit(); } }}
      onSubmit=${send} disabled=${canFollow ? questionBatch.locked : canGoOn ? false : Boolean(goingOn) || ready || busy || Boolean(launched) || followDraft !== null}
      label=${t("new_session.task")} placeholder=${questionBatch.locked ? t("chat_questions.locked") : takesMore ? t("new_session.follow_up_placeholder", { app: followAppName })
        : stoppable || goingOn ? t("new_session.working_placeholder", { app: followAppName }) : t("new_session.task_placeholder")}
      rows=${5} maxLength=${canFollow ? FOLLOW_UP_MAX : LAUNCH_TASK_MAX} executorActive=${true}
      mode="single" onMode=${onMode} folderControl=${foundFirst ? null : folderControl} folderBlocked=${folderBlocked}
      officeControl=${officeControl} modelControl=${asServerHas && !choiceParts.length ? null : executorControl}
      modelHelp=${html`<${Help} topic="chat.executor_launch" compact=${true} scope="picker" />`}
      project=${project} projects=${projects} onProject=${onProject}
      showProject=${false} onExecutor=${() => { if (simple && onBack) onBack(); }} onForm=${onForm} allowExecutor=${!reopenId && !launched && !stoppable && !goingOn && (!simple || Boolean(onBack))} allowForm=${!reopenId}
      sendControl=${stoppable
        ? html`<${StopRun} key=${followId} taskId=${followId} token=${token} round=${true} chain=${chainRunning(chain)}
          onStopped=${() => { boxAfterStop.current = true; setStopped({ id: followId, at: Date.now() }); refreshAfterAccept(); }} />`
        : takesMore
        ? html`<${ComposerSendButton} type="submit" disabled=${(canFollow && (questionBatch.locked || (noQuota && !offerUi?.text && !offerUi?.menu))) || (canGoOn && Boolean(goneText)) || !followText.trim() || followText.length > (canFollow ? FOLLOW_UP_MAX : LAUNCH_TASK_MAX)}
          label=${t("new_session.send")} topic="chat.executor_launch" />`
        : html`<${ComposerSendButton} type="submit" disabled=${!canReview || ready || Boolean(launched)}
          label=${t("new_session.send_and_launch")} topic="chat.executor_launch" />`}
      suggestion=${canFollow && answer && offerUi?.text ? offerUi.text : ""} suggestionHint=${offerUi?.hint || ""}
      onClear=${freshChat}
      extraMenu=${answer && offerUi?.menu ? offerUi.menu.split(",").map((id) => ({ id, run: () => decisionHub.current?.run(id),
        label: t({ accept: "new_session.accept", review: "new_session.review_ask", "decide-accept": "new_session.review_accept",
          "decide-changes": "new_session.review_changes" }[id]) })) : null}
      sendHelp=${html`<${Help} topic="chat.executor_launch" compact=${true} scope=${stoppable ? "stop" : ""} />`} />`}
    <${SingleWhere} project="" folder=${foundFirst ? null : folder} folderText=${folderExecutorWhereText(folder)} mock=${false} summary=${whereSummary} />
    ${welcome && followUp}
  </div>`;
}

// UX-T07: what a screen without a chosen office starts as. Simple mode has no mode select: with no office the box is a
// single session with an app (the office is what turns it into the Coordinator); advanced keeps the mode last chosen.
function startKind(officeId, officeArea) {
  if (officeId) return officeArea ? "single" : "orchestrator";
  return currentMode() === "simple" ? "single-executor" : readNewSessionMode();
}

export function NewSession({ token, mock }) {
  const route = useRoute();
  // GUI5-T39b: every address change is a new route object. The live chat of a launch keeps its own address without
  // «hashchange», so going to «#new» (the sidebar's «New session», a link, Back) must give a fresh, empty screen: the
  // session is keyed by this count. A run that goes on stays on the server; only the view starts again.
  const lastRoute = useRef(route);
  const routeChanges = useRef(0);
  if (lastRoute.current !== route) { lastRoute.current = route; routeChanges.current += 1; }
  const officeId = route.kind === "office" ? route.office : "";
  const officeArea = route.kind === "office" ? route.area : null;
  const runId = route.section === "new" ? route.id : null;
  // OFA-T17: a text held in an office does not come back in another one.
  const restored = !runId && heldSecretState?.officeId === officeId ? heldSecretState : null;
  const store = useRef(restored ? restored.conv : createConversation());
  const [conv, setConv] = useState(store.current);
  const [view, setView] = useState("chat");                        // "chat" or "form" (the existing create-run form)
  const [formInitial, setFormInitial] = useState(null);
  const [catalog, setCatalog] = useState({ entries: [], loading: true, error: null });
  const [officeCatalog, setOfficeCatalog] = useState({ entries: [], loading: false, error: null });
  const [officeCatalogVersion, setOfficeCatalogVersion] = useState(0);
  const [areasOpen, setAreasOpen] = useState(null);   // OFA-T17: what the person asked for in «＋»; null: as the chat needs it
  const [officeList, setOfficeList] = useState({ offices: [], loading: true, error: null });
  const [officeDetail, setOfficeDetail] = useState(null);
  const [OfficeSourceUpdateView, setOfficeSourceUpdateView] = useState(null);
  const [sourceUpdateLoadFailed, setSourceUpdateLoadFailed] = useState(false);
  const [officeScene, setOfficeScene] = useState(null);
  const [officePrivacy, setOfficePrivacy] = useState({ officeId: "", data: null, loading: false, error: null });
  const [officeLoading, setOfficeLoading] = useState(false);
  const [officeError, setOfficeError] = useState(null);
  const [officeRead, setOfficeRead] = useState(0);    // OFA-T17: «Retry» when the office could not be read
  const [privacyRead, setPrivacyRead] = useState(0);  // OFA-T19: the same for its privacy
  const [unknownOfficeNotice, setUnknownOfficeNotice] = useState(false);
  const [connections, setConnections] = useState({ data: null, loading: true, error: null });
  const [composerOptions, setComposerOptions] = useState({ data: null, loading: true, error: null });
  const [selectedConnection, setSelectedConnection] = useState(null);
  const [sessionKind, setSessionKind] = useState(restored ? restored.sessionKind : startKind(officeId, officeArea));
  const [draft, setDraft] = useState(() => (restored ? restored.draft : runId ? "" : takeNewText(officeId)));   // UX-T34
  const [draftOf, setDraftOf] = useState(runId ? null : officeId);
  const shownDraft = useRef("");
  shownDraft.current = draft;
  const [project, setProject] = useState("");
  const [folder, setFolder] = useState(null);                        // GUI5-T26: the project folder of «Folder»
  const [recentFolders, setRecentFolders] = useState({ folders: null, error: null });   // GUI5-T27: «Recent folders»
  const [folderSessions, setFolderSessions] = useState({ folderId: "", rows: null, error: null });   // GUI5-T27: «In <folder>»
  const [folderNotice, setFolderNotice] = useState("");             // GUI5-T27: why a recent folder was not opened
  const [folderWork, setFolderWork] = useState({ kind: "", name: "" });   // GUI5-T27: "resume" or "pick" while it runs
  const resumeKind = useRef(null);                                  // GUI5-T27: the mode a resume asks for after its route
  const folderRestored = useRef(false);                             // GUI5-T27: the folder of before a reload, once
  const [followUpNotice, setFollowUpNotice] = useState(false);
  const [waitingOffice, setWaitingOffice] = useState("");      // OFA-T19: the office that a text not sent is waiting for
  const [projects, setProjects] = useState([]);
  const [recentRuns, setRecentRuns] = useState({ runs: null, error: null });
  const [busy, setBusy] = useState(false);
  const [pendingCloud, setPendingCloud] = useState(null);
  const [officeLevelQuestion, setOfficeLevelQuestion] = useState(null);
  const [officeLevelNotice, setOfficeLevelNotice] = useState(null);
  const [pendingSecret, setPendingSecret] = useState(restored ? restored.pendingSecret : null);
  const [limitNotice, setLimitNotice] = useState(null);
  const [planDraft, setPlanDraft] = useState(null);                  // ARR3-T02: the draft of a plan_suggested answer
  const [singleExecutorId, setSingleExecutorId] = useState("");
  const [singleProvider, setSingleProvider] = useState("");
  const [runs, setRuns] = useState(null);
  const [pickedAutomatic, setAutomaticModel] = useState(true);
  const [automaticEffort, setAutomaticEffort] = useState("medium");
  const automaticPreferences = useRef({ workflowKey: "", effort: "", values: {} });
  const automaticRouting = useRef({ workflowKey: "", routing: null });
  const [pickedMode, setMode] = useState("auto");
  const [sensitive, setSensitiveState] = useState(false);
  const sensitiveTouched = useRef(false);
  const sensitiveOwn = useRef(false);            // OFA-T19: what the person ticked: the page never takes it back
  const setSensitive = (value) => { sensitiveTouched.current = true; sensitiveOwn.current = value; setSensitiveState(value); };
  const [confirmReal, setConfirmReal] = useState(false);
  const [preview, setPreview] = useState(null);
  const [previewWorkflowKey, setPreviewWorkflowKey] = useState("");
  const [previewError, setPreviewError] = useState(null);
  const [previewAsked, setPreviewing] = useState(false);
  const [launchError, setLaunchError] = useState(null);
  const [pickedRoutes, setRoutingOverrides] = useState({});
  // OFA-T19: who does the work of an office. `pickedWho` is only what the person chose, with its office; the rest is read from it.
  const [pickedWho, setPickedWho] = useState(restored?.who || null);
  const [whoAsked, setWhoAsked] = useState(false);                   // the summary asks to open the menu
  const [whoEffort, setWhoEffort] = useState(readEffort);            // UX-T33: the level the person chose for every app
  const [support, setSupport] = useState({ key: "", data: null, error: null, loading: false });   // whether an app can do this job
  const [supportRead, setSupportRead] = useState(0);
  const [allowing, setAllowing] = useState(false);
  const allowTurn = useRef(null);
  const [allowSaid, setAllowSaid] = useState("");
  const [noApp, setNoApp] = useState(false);   // UX-T07: simple mode found no active app
  const alive = useRef(true);
  const catalogRun = useRef(null);
  const officeCatalogRun = useRef(null);
  const routeKey = [route.kind, officeId, officeArea].join("|");
  const shownRoute = useRef(routeKey);
  const officeRouteKey = useRef(routeKey);       // OFA-T19: one per visit, since coming back to an office starts another conversation
  const lastWorkflowRouteKey = useRef(routeKey);
  useEffect(() => {
    if (lastWorkflowRouteKey.current === routeKey) return;
    const fromOffice = lastWorkflowRouteKey.current.startsWith("office|") && !runId;
    lastWorkflowRouteKey.current = routeKey;
    setAreasOpen(null);
    // The box of the office is another one, and the control that asked for the office, or left it, went with the old screen.
    if ((officeId || fromOffice) && finePointer() && lostFocus()) composerInput()?.focus?.({ preventScroll: true });
  }, [routeKey]);
  useEffect(() => { setAreasOpen(null); }, [conv.phase]);
  // «What this office can do» opens in the conversation: the focus goes to it, and back to the box when the person closes it.
  useEffect(() => {
    if (areasOpen === null) return;
    if (areasOpen) document.getElementById?.(AREAS_ID)?.querySelector?.(".ns-area")?.focus?.();
    else composer.current?.focus?.({ preventScroll: true });
  }, [areasOpen]);
  const routeChanged = shownRoute.current !== routeKey;
  const selectedWorkflow = conv.workflow;
  const officesForBundle = officeId ? [...officeList.offices, { id: officeId }] : officeList.offices;
  const selectedBundleArea = officeAreaForBundle(selectedWorkflow?.bundle, officesForBundle);
  const unresolvedOfficeBundle = Boolean(selectedWorkflow?.bundle?.includes("__")
    && (officeList.error || (officeList.loading && !selectedBundleArea)));
  const effectiveOfficeId = selectedBundleArea?.officeId || officeId;
  // A reply that comes back after the route changed (another office, another area or plain #new) belongs to the old
  // screen, and its handler still holds the old office: nothing it brings back is shown or confirmed here.
  const replyIsStale = (startKey) => !alive.current || officeRouteKey.current !== startKey;
  const ticket = useRef(0);
  const attempt = useRef({ fingerprint: "", key: "" });
  const startTurn = useRef(0);                   // OFA-T19: an answer about an earlier click, or of another page, changes nothing here
  const starting = useRef(false);
  const modelRouting = useRef({ key: "", routing: null });   // the last preview of the model of the area: with an app there is none
  const followArea = useRef(null);               // the area of a text that comes back to its office, until its choices are read
  const composer = useRef(null);
  const endMark = useRef(null);
  const confirmBox = useRef(null);
  const firstFocus = useRef(true);
  const sentInOffice = useRef(false);            // OFA-T17: something was sent, so the box takes the focus back once it is free
  const followSummary = useRef(false);           // OFA-T17: the end of a new summary stays in view until its preview is there
  const keepOfficeDraft = useRef(false);         // OFA-T17: the person left the area of the page, not the conversation nor what they were writing

  function chooseMode(value) {
    const next = value === "single" ? "single" : "orchestrator";
    writeNewSessionMode(next);
    if (next !== sessionKind) {
      automaticPreferences.current = { workflowKey: "", effort: "", values: {} };
      automaticRouting.current = { workflowKey: "", routing: null };
    }
    if (officeId && officeArea && next === "orchestrator") {
      setSessionKind(next);
      location.hash = officeHref(officeId);
      return;
    }
    setSessionKind(next);
  }

  function chooseExecutor(executorId = "") {
    if (currentMode() !== "simple") writeNewSessionMode("single");   // UX-T07: simple mode has no saved mode; advanced keeps the one it chose
    setAutomaticModel(true);
    setAutomaticEffort("medium");
    automaticPreferences.current = { workflowKey: "", effort: "", values: {} };
    automaticRouting.current = { workflowKey: "", routing: null };
    setSingleExecutorId(executorId);
    setSessionKind("single-executor");
  }

  function changeAutomaticModel(enabled) {
    setAutomaticModel(enabled);
    if (!enabled) automaticPreferences.current = { workflowKey: "", effort: "", values: {} };
  }

  function chooseProject(value) {
    setProject(value);
    if (store.current.workflow) {
      dispatch({ type: "project", project: officeId ? officeProject(value, officeName) : value });
      if (currentQuestion(store.current)?.key === PROJECT_KEY) setDraft(value);
    }
  }

  // GUI5-T27: the chosen folder is remembered by its id only (shell-state.js), never by its path; the recent list follows it.
  function chooseFolder(next) {
    freshFolderRead.current += 1;
    setFolder(next || null);
    setFolderNotice("");
    writeNewSessionFolder(next?.id || "");
    if (next?.id) setRecentFolders((current) => (current.folders
      ? { ...current, folders: [next, ...current.folders.filter((item) => item.id !== next.id)] } : current));
  }

  function forgetFolder(id) {
    setRecentFolders((current) => (current.folders
      ? { ...current, folders: current.folders.filter((item) => item.id !== id) } : current));
  }

  // GUI5-T27: after a launch the folder keeps the context it used (office, area, project, mode), so one click on it brings
  // that context back. Best effort: the run is already launched, and a failure here changes nothing on the screen.
  // GUI5-T62: `left`: the person already went on to another chat, so the answer updates the list and not the chosen folder.
  function saveFolderContext(context, left = false) {
    const chosen = folder;
    if (!chosen?.id || chosen.available === false) return;
    apiPatch(folderPath(chosen.id), token, folderContextBody(context)).then((data) => {
      const saved = data?.folder;
      if (!saved?.id) return;
      if (!left) setFolder((current) => (current?.id === saved.id ? saved : current));
      setRecentFolders((current) => (current.folders
        ? { ...current, folders: current.folders.map((item) => (item.id === saved.id ? saved : item)) } : current));
    }, () => {});
  }

  // GUI5-T27: one click on a recent folder. A folder that cannot be reached is never chosen (the click only says why); a
  // reachable one is touched, chosen, and its office, area, project and mode come back. No executor is chosen or turned on.
  async function resumeFolder(item) {
    if (folderWork.kind) return;
    if (item.available === false) { setFolderNotice(folderUnavailableText(item)); return; }
    setFolderNotice("");
    setFolderWork({ kind: "resume", name: item.name || item.path });
    try {
      const data = await apiPatch(folderPath(item.id), token, { touch: true });
      const chosen = data?.folder || item;
      if (chosen.available === false) {   // it became unreachable after the list was read: say why, never choose it
        setRecentFolders((current) => (current.folders
          ? { ...current, folders: current.folders.map((row) => (row.id === chosen.id ? chosen : row)) } : current));
        setFolderNotice(folderUnavailableText(chosen));
        return;
      }
      const plan = folderResumePlan(chosen, officeList.loading || officeList.error ? null : officeList.offices);
      if (plan.areaId) {
        // An area that is no longer in its office is dropped; the office itself is checked by its route.
        // GUI5-T81: a read that failed says nothing about the area, so it stays: the route reads the office again, and says so
        // with «Retry» while it cannot.
        const detail = await apiGet(OFFICE_LIST_PATH + "/" + encodeURIComponent(plan.officeId), token).catch(() => null);
        if (detail && !(Array.isArray(detail.areas) && detail.areas.some((area) => area?.id === plan.areaId))) plan.areaId = "";
      }
      chooseFolder(chosen);
      applyResume(plan);
    } catch (failure) {
      const error = asError(failure);
      setFolderNotice(folderErrorText(error) || errorText(error));
      if (failure?.status === 404) forgetFolder(item.id);
    } finally { setFolderWork({ kind: "", name: "" }); }
  }

  function applyResume(plan) {
    setUnknownOfficeNotice(plan.officeGone);
    chooseProject(plan.project);
    const resumeMode = !plan.officeId && currentMode() === "simple" && plan.mode === "orchestrator" ? "single-executor" : plan.mode;   // UX-T07
    const kind = plan.officeId ? (plan.areaId || plan.mode !== "single" ? "" : "single") : resumeMode;
    if (!plan.officeId && kind) writeNewSessionMode(plan.mode === "orchestrator" ? "orchestrator" : "single");   // UX-T07: what advanced mode opens on, not what simple shows
    const target = plan.officeId ? officeHref(plan.officeId, plan.areaId || null) : "#new";
    const next = parseRoute(target);
    const nextKey = [next.kind, next.kind === "office" ? next.office : "", next.kind === "office" ? next.area : null].join("|");
    if (nextKey !== routeKey) {
      resumeKind.current = kind || null;   // the route change below resets the screen, then applies this mode
      location.hash = target;
      return;
    }
    if (kind === "single-executor") chooseExecutor("");
    else if (kind) setSessionKind(kind);
  }

  // GUI5-T27: «+ Choose folder…» of the start screen opens the same folder window as the «Folder» row.
  async function pickFolder() {
    if (folderWork.kind) return;
    setFolderNotice("");
    setFolderWork({ kind: "pick", name: "" });
    try {
      const language = currentLanguage();
      const desktop = globalThis.multiagentDesktop;
      const result = desktop && typeof desktop.pickFolder === "function"
        ? await desktop.pickFolder({ language }) : await apiPost(FOLDERS_PATH + "/pick", token, { language });
      if (result && !result.cancelled && result.folder) chooseFolder(result.folder);
    } catch (failure) {
      const error = asError(failure);
      setFolderNotice(folderErrorText(error) || errorText(error));
    } finally { setFolderWork({ kind: "", name: "" }); }
  }

  // Every change of the conversation goes through the pure reducer; this returns the new state at once. The writing box is
  // refilled in the same render (the answer already given after «Editar» or «Pregunta anterior», empty otherwise), so the
  // next key press never reads the text of the previous question; keepDraft leaves what the user typed.
  function dispatch(action, { keepDraft = false } = {}) {
    store.current = reduce(store.current, action);
    setConv(store.current);
    if (!keepDraft) setDraft(prefillOf(store.current));
    return store.current;
  }

  // The workflows and their descriptions, read once when the screen opens (and again with «Reintentar»).
  function startCatalog() {
    setCatalog({ entries: [], loading: true, error: null });
    catalogRun.current = loadCatalog({
      get: (path) => apiGet(path, token),
      onUpdate: (entries) => { if (alive.current) setCatalog({ entries, loading: true, error: null }); },
    }).then(
      (entries) => { if (alive.current) setCatalog({ entries, loading: false, error: null }); return { entries, error: null }; },
      (failure) => { const error = asError(failure); if (alive.current) setCatalog({ entries: [], loading: false, error }); return { entries: [], error }; },
    );
  }

  function retryCatalog() {
    if (officeError) { setOfficeError(null); setOfficeRead((value) => value + 1); }
    else if (officeId) setOfficeCatalogVersion((value) => value + 1);
    else startCatalog();
  }

  useEffect(() => {
    let active = true;
    if (runId) {
      // OFA-T17: a run reads no offices, so its list is not read yet: an empty one would say that the next office does not exist.
      setOfficeList({ offices: [], loading: true, error: null });
      return () => { active = false; };
    }
    setOfficeList({ offices: [], loading: true, error: null });
    apiGet(OFFICE_LIST_PATH, token).then(
      (payload) => {
        if (active) setOfficeList({
          offices: Array.isArray(payload?.offices) ? payload.offices : [],
          loading: false,
          error: null,
        });
      },
      (failure) => {
        if (active) setOfficeList({ offices: [], loading: false, error: asError(failure) });
      },
    );
    return () => { active = false; };
  }, [runId, token, officeRead]);

  useEffect(() => {
    alive.current = true;
    if (!officeId) startCatalog();
    else setCatalog({ entries: [], loading: false, error: null });
    return () => { alive.current = false; };
  }, [token, officeId]);

  useEffect(() => {
    if (!officeId) {
      setOfficeDetail(null);
      setOfficeScene(null);
      setOfficeLoading(false);
      setOfficeError(null);
      setOfficeCatalog({ entries: [], loading: false, error: null });
      officeCatalogRun.current = null;
      return undefined;
    }
    if (officeList.loading) return undefined;
    if (officeList.error) {
      setOfficeError(officeList.error);
      setOfficeLoading(false);
      return undefined;
    }
    // The office is gone: what was written for it goes to the box of a new chat.
    const officeGone = () => {
      const waiting = consumeFollowUpDraft();
      if (waiting?.officeId && waiting.officeId !== officeId) saveFollowUpDraft(waiting);
      else saveFollowUpDraft({ followUpText: joined(waiting?.followUpText, shownDraft.current) });
      keepText(newChatKey(officeId), "");
      setUnknownOfficeNotice(true);
      navigate("new");
    };
    if (!officeList.offices.some((office) => office.id === officeId)) {
      officeGone();
      return undefined;
    }
    let active = true;
    setOfficeLoading(true);
    setOfficeError(null);
    setOfficeDetail(null);
    setOfficeScene(null);
    setOfficeCatalog({ entries: [], loading: true, error: null });
    officeCatalogRun.current = null;
    const path = OFFICE_LIST_PATH + "/" + encodeURIComponent(officeId);
    Promise.all([apiGet(path, token), apiGet(path + "/scene", token)]).then(
      ([detail, scene]) => {
        if (!active) return;
        setOfficeDetail(detail);
        setOfficeScene(scene);
        setOfficeLoading(false);
      },
      (failure) => {
        if (!active) return;
        if (failure?.status === 404 || failure?.details?.reason === "office_not_installed") {
          officeGone();
          return;
        }
        setOfficeError(asError(failure));
        setOfficeLoading(false);
      },
    );
    return () => { active = false; };
  }, [officeId, officeList, token]);

  useEffect(() => {
    if (!officeId || !officeDetail || officeDetail.id !== officeId) return undefined;
    let active = true;
    const bundles = (Array.isArray(officeDetail.areas) ? officeDetail.areas : [])
      .map((area) => officeId + "__" + area.id);
    setOfficeCatalog({ entries: [], loading: true, error: null });
    officeCatalogRun.current = loadCatalog({
      get: (path) => apiGet(path, token),
      bundles,
      onUpdate: (entries) => {
        if (active) setOfficeCatalog({ entries, loading: true, error: null });
      },
    }).then(
      (entries) => {
        if (active) setOfficeCatalog({ entries, loading: false, error: null });
        return { entries, error: null };
      },
      (failure) => {
        const error = asError(failure);
        if (active) setOfficeCatalog({ entries: [], loading: false, error });
        return { entries: [], error };
      },
    );
    return () => { active = false; };
  }, [officeId, officeDetail, officeCatalogVersion, token]);

  useEffect(() => {
    if (!effectiveOfficeId) {
      setOfficePrivacy({ officeId: "", data: null, loading: false, error: null });
      return undefined;
    }
    let active = true;
    setOfficePrivacy({ officeId: effectiveOfficeId, data: null, loading: true, error: null });
    apiGet(OFFICE_LIST_PATH + "/" + encodeURIComponent(effectiveOfficeId) + "/privacy", token).then(
      (data) => { if (active) setOfficePrivacy({ officeId: effectiveOfficeId, data, loading: false, error: null }); },
      (failure) => {
        if (active) setOfficePrivacy({ officeId: effectiveOfficeId, data: null, loading: false, error: asError(failure) });
      },
    );
    return () => { active = false; };
  }, [effectiveOfficeId, token, privacyRead]);

  useEffect(() => {
    const nextKey = [route.kind, officeId, officeArea].join("|");
    if (shownRoute.current === nextKey) return;
    shownRoute.current = nextKey;
    officeRouteKey.current = Symbol(nextKey);
    if (keepOfficeDraft.current) {                 // OFA-T17: the same chat, now with the whole office
      keepOfficeDraft.current = false;
      setSessionKind(startKind(officeId, officeArea));
      return;
    }
    setBusy(false);
    startTurn.current += 1;
    starting.current = false;
    setSupport({ key: "", data: null, error: null, loading: false });
    setAllowing(false);
    setAllowSaid("");
    setWhoAsked(false);
    sensitiveTouched.current = false;
    setSensitiveState(false);
    setOfficeLevelQuestion(null);
    setOfficeLevelNotice(null);
    const fresh = runId || officeId ? null : freshChat.current;
    const held = fresh || resumeKind.current ? null : restored;      // OFA-T19: a text that waits for a review is only in its own office
    setPendingSecret(held ? held.pendingSecret : null);
    store.current = held ? held.conv : createConversation();
    setConv(store.current);
    // GUI5-T74: the box of a clean chat already has its draft (startFreshChat) and this runs after it is on the screen: what the
    // person wrote there meanwhile stays.
    if (!fresh) setDraft(held ? held.draft : runId ? "" : takeNewText(officeId));   // UX-T34
    setDraftOf(runId ? null : officeId);
    // An office leaves its name as the project, and here nobody chose it (OFA-T19). A resumed folder brings its own.
    if (!officeId && !resumeKind.current) setProject((current) => (officeList.offices.some((item) => item.name === current) ? "" : current));
    setPlanDraft(null);
    setPendingCloud(null);
    setLimitNotice(null);
    setSelectedConnection(null);
    setRoutingOverrides({});
    setAutomaticModel(true);
    setAutomaticEffort("medium");
    automaticPreferences.current = { workflowKey: "", effort: "", values: {} };
    automaticRouting.current = { workflowKey: "", routing: null };
    setLaunchError(null);
    setView("chat");
    setFormInitial(null);
    setFollowUpNotice(false);
    const resumed = resumeKind.current;   // GUI5-T27: the mode of a resumed folder, once
    resumeKind.current = null;
    freshChat.current = null;
    if (resumed === "single-executor" && !fresh) setSingleExecutorId("");
    if (fresh) {
      setSessionKind("single-executor");
      return;
    }
    setNoApp(false);
    setSessionKind(resumed || (held ? held.sessionKind : startKind(officeId, officeArea)));
    if (route.kind === "office") setUnknownOfficeNotice(false);
  }, [route.kind, officeId, officeArea]);

  // UX-T34: the text waits in memory while the person looks at another section. A message that was sent leaves the box, so it is not
  // kept; nor is an answer the page proposes, nor what waits for a secret to be reviewed (heldSecretState has it).
  // `draftOf` is the office the text was written in: when the address changes, both change together in the effect above.
  const keepDraft = pendingSecret || draft === prefillOf(conv) ? "" : textToKeep(draft);
  useLayoutEffect(() => { if (draftOf !== null) keepText(newChatKey(draftOf), keepDraft); }, [draftOf, keepDraft]);
  // Coming back from a run (#new/run/<id>) the address is the same section, so the effect of the route does nothing: the box takes its
  // text here, and also when another mode takes the place of a first message whose card was open.
  useEffect(() => {
    if (runId) return;
    setDraft((current) => current || takeNewText(officeId));
    setDraftOf(officeId);
  }, [runId, officeId, sessionKind]);

  // GUI5-T06: consume a client-side follow-up draft once when arriving at #new without inventing an office or auto-launching.
  useEffect(() => {
    if (runId) return;
    const followUp = consumeFollowUpDraft();
    if (!followUp) return;
    if (followUp.officeId && followUp.officeId !== officeId) {       // OFA-T19: the text of an office waits for that office
      saveFollowUpDraft(followUp);
      if (!officeId) setWaitingOffice(followUp.officeId);              // «New chat» stays one, and says where that text is
      return;
    }
    followArea.current = followUp.officeArea ? { officeId, area: followUp.officeArea } : null;
    setBusy(false);
    setPendingCloud(null);
    setOfficeLevelQuestion(null);
    setOfficeLevelNotice(null);
    setLimitNotice(null);
    setPlanDraft(null);
    clearSecret();
    setRoutingOverrides({});
    automaticPreferences.current = { workflowKey: "", effort: "", values: {} };
    automaticRouting.current = { workflowKey: "", routing: null };
    store.current = createConversation();
    setConv(store.current);
    setLaunchError(null);
    setView("chat");
    setFormInitial(null);
    setSessionKind(officeId ? startKind(officeId, officeArea)
      : currentMode() === "simple" ? "single-executor" : readNewSessionMode() === "single" ? "single" : "orchestrator");
    setDraft(followUp.followUpText || "");
    setProject(followUp.projectName || "");
    setFollowUpNotice(!officeId);
    setWaitingOffice("");
    if (composer.current && !composer.current.disabled) composer.current.focus({ preventScroll: true });
  }, [runId, officeId]);

  // SES-T02: connection checks only read status; choosing a row never launches it.
  const connectionsRead = useRef(null);      // USO-T18: how to stop the reading in course
  useEffect(() => () => connectionsRead.current?.(), []);
  function refreshConnections() {
    setConnections((current) => ({ data: current.data, loading: true, error: null }));
    connectionsRead.current?.();
    connectionsRead.current = readRenewing("/gui/api/connections", token,
      (data) => { if (alive.current) setConnections({ data, loading: false, error: null }); },
      (failure) => { if (alive.current) setConnections({ data: null, loading: false, error: asError(failure) }); });
  }
  // USO-T18: the menu opens with what is known, and the quota is asked again meanwhile. Nothing on the screen waits for it.
  function renewConnections() {
    if (connections.loading) return;
    connectionsRead.current?.();
    connectionsRead.current = readRenewing("/gui/api/connections", token,
      (data) => { if (alive.current) setConnections({ data, loading: false, error: null }); });
  }

  useEffect(() => {
    if (!runId) refreshConnections();
  }, [token, runId]);

  useEffect(() => {
    if (runId) return;
    let active = true;
    setRecentRuns({ runs: null, error: null });
    apiGet("/gui/api/runs?limit=50", token).then((runs) => {
      if (!active) return;
      const list = Array.isArray(runs) ? runs : [];
      setProjects([...new Set(list.map((run) => run.project_name).filter(Boolean))]);
      setRecentRuns({ runs: recentOf(list), error: null });
    }, (failure) => {
      if (active) setRecentRuns({ runs: [], error: asError(failure) });
    });
    return () => { active = false; };
  }, [token, runId]);

  // GUI5-T27: the folders chosen before, read for «Recent folders». The first answer also brings back the folder chosen before
  // a reload (by its id), or forgets that id once the folder is no longer in the list. A folder that cannot be reached now is
  // not chosen, as with its card; its id stays, so it comes back once its drive is connected again.
  useEffect(() => {
    if (runId) return undefined;
    let active = true;
    apiGet(FOLDERS_PATH, token).then((data) => {
      if (!active) return;
      const folders = Array.isArray(data?.folders) ? data.folders : [];
      setRecentFolders({ folders, error: null });
      if (folderRestored.current) return;
      folderRestored.current = true;
      const stored = readNewSessionFolder();
      if (!stored) return;
      const found = folders.find((item) => item.id === stored);
      if (!found) writeNewSessionFolder("");
      else if (found.available !== false) setFolder((current) => current || found);
    }, (failure) => {
      if (active) setRecentFolders({ folders: [], error: asError(failure) });
    });
    return () => { active = false; };
  }, [token, runId]);

  useEffect(() => {
    if (runId || !folder?.id) return undefined;
    let active = true;
    const folderId = folder.id;
    setFolderSessions({ folderId, rows: null, error: null });
    apiGet("/gui/api/sessions?folder_id=" + encodeURIComponent(folderId) + "&limit=" + FOLDER_SESSION_LIMIT, token).then(
      (data) => { if (active) setFolderSessions({ folderId, rows: folderSessionRows(data?.sessions), error: null }); },
      (failure) => { if (active) setFolderSessions({ folderId, rows: [], error: asError(failure) }); },
    );
    return () => { active = false; };
  }, [token, folder?.id, runId]);

  const question = currentQuestion(conv);
  const currentOfficePrivacyState = officePrivacy.officeId === effectiveOfficeId ? officePrivacy : null;
  const privacyAreaId = selectedWorkflow
    ? (selectedBundleArea?.officeId === effectiveOfficeId ? selectedBundleArea.areaId : null)
    : officeArea;
  const currentOfficePrivacy = currentOfficePrivacyState?.data || null;
  const currentAreaPrivacy = officeAreaPrivacy(currentOfficePrivacy, privacyAreaId);
  const privacyRequiresLocal = unresolvedOfficeBundle
    || (Boolean(effectiveOfficeId) && officeAreaRequiresLocal(currentOfficePrivacy, privacyAreaId));
  const privacyReason = !privacyAreaId ? ""
    : currentAreaPrivacy?.data_class === "sensitive"
      ? "privacy.sensitive_reason"
      : currentAreaPrivacy?.data_class === "restricted"
        ? "privacy.local_only_reason"
        : currentAreaPrivacy && !officeAreaAllowsCloud(currentOfficePrivacy, privacyAreaId)
          ? "privacy.office_reason" : "";
  const cloudPermission = !unresolvedOfficeBundle
    && (!effectiveOfficeId || officeAreaAllowsCloud(currentOfficePrivacy, privacyAreaId));
  const currentWorkflowKey = selectedWorkflow ? [selectedWorkflow.bundle || "", selectedWorkflow.id].join("|") : "";
  // Also before the preview is asked for: the first paint of the summary must not say «ready», nor take a click that would do nothing.
  const previewing = previewAsked || (conv.phase === "confirm" && !previewError && (!preview || previewWorkflowKey !== currentWorkflowKey));
  // OFA-T19: who does the work of an office. The rest of the page reads the four values under it, which are the ones of the model
  // unless an app or the person does it. An app is never «only on this computer»: only the tick of the person, or the level of the
  // area, puts that in its request, and then the app is off.
  const whoAreaId = selectedWorkflow ? privacyAreaId
    : officeAreaForBundle(String(conv.area || "").split("|")[0], officesForBundle)?.areaId || officeArea;
  const whoArea = officeDetail?.id === officeId ? officeDetail.areas?.find((area) => area.id === whoAreaId) : null;
  const whoAreaName = whoArea ? whoArea.name || (currentMode() === "simple" ? t("new_session.unnamed_area") : whoArea.id)
    : (officeDetail?.id === officeId && officeDetail?.name) || t("new_session.office");
  if (currentWorkflowKey && previewWorkflowKey === currentWorkflowKey && !previewing && preview?.routing
    && promptSteps(preview.routing).every((step) => step.status !== "human_guided")) {
    modelRouting.current = { key: currentWorkflowKey, routing: preview.routing };
  }
  const knownModelRouting = modelRouting.current.key === currentWorkflowKey ? modelRouting.current.routing : null;
  const ownDevice = sensitiveTouched.current && sensitiveOwn.current;
  const whoList = officeId ? whoRows({ options: composerOptions.data, privacy: currentOfficePrivacy, areaId: whoAreaId, areaName: whoAreaName, mock,
    routing: knownModelRouting, ownDevice, localOnly: privacyRequiresLocal || (sensitiveTouched.current ? ownDevice
      : hasAvailableLocalModel(connections.data, knownModelRouting)) }) : [];
  const whoReady = !composerOptions.loading && Boolean(currentOfficePrivacyState) && !currentOfficePrivacyState.loading;
  const whoFailed = Boolean(composerOptions.error || currentOfficePrivacyState?.error);
  const who = !officeId ? null : pickedWho?.officeId === officeId ? pickedWho : firstWho(whoList, whoReady);
  const whoRow = (who && whoList.find((row) => row.id === who.id)) || null;
  const byApp = isApp(who?.id);
  const whoApp = byApp && whoRow ? appChoice(whoRow, who.model, whoEffort) : null;   // UX-T33: the model and the level that are sent
  const byOther = byApp || who?.id === HAND_ROW;
  const refusal = officeId ? appRefusal(currentOfficePrivacy, whoAreaId) : "";
  const refused = byApp && Boolean(refusal);
  // OFA-T26: the texts that the person added to this request. They leave the memory of the page only with the click on «Start».
  const officeTexts = useOfficeTexts({ officeId, areaId: whoAreaId || null, area: whoAreaName, refusal, token });
  const textPicker = useRef(null);
  useLayoutEffect(() => { setLaunchError(null); }, [officeTexts.items]);      // what the server refused was about the texts of before
  const mode = byOther ? "human_guided" : pickedMode;
  const automaticModel = pickedAutomatic && !byOther;
  const routingOverrides = byOther ? NO_ROUTES : pickedRoutes;
  const sensitiveSelection = byApp ? ownDevice || refused : sensitive || privacyRequiresLocal;
  const cloudAllowed = cloudPermission && !sensitiveSelection;
  // The menu of an office shows every app, also the ones that its privacy turns off. They are read again on entering and on leaving
  // an office, so out of it the chosen app is there from the start.
  const composerOptionsPath = "/gui/api/composer/options" + (effectiveOfficeId && !officeId && !cloudPermission ? "?local_only=true" : "");
  function refreshComposerOptions() {
    setComposerOptions({ data: null, loading: true, error: null });
    optionsRead.current?.();
    optionsRead.current = readRenewing(composerOptionsPath, token,
      (data) => setComposerOptions({ data, loading: false, error: null }),
      (failure) => setComposerOptions((current) => ({ ...current, loading: false, error: asError(failure) })));
  }
  useEffect(() => {
    if (runId) return undefined;
    refreshComposerOptions();
    return () => optionsRead.current?.();
  }, [composerOptionsPath, Boolean(officeId), token, runId]);
  const optionsRead = useRef(null);
  function renewComposerOptions() {          // USO-T18: the same for the apps of an office
    if (composerOptions.loading) return;
    optionsRead.current?.();
    optionsRead.current = readRenewing(composerOptionsPath, token,
      (data) => { if (alive.current) setComposerOptions({ data, loading: false, error: null }); });
  }
  const localModelKnown = Boolean(connections.data && !connections.loading && !connections.error
    && preview?.routing && previewWorkflowKey === currentWorkflowKey && !previewing && !previewError);
  const localModelAvailable = localModelKnown && hasAvailableLocalModel(connections.data, preview.routing);

  // Focus: the composer after every step; the summary card (never its «Lanzar» button) when it appears.
  useEffect(() => {
    if (view !== "chat") return;
    if (conv.phase === "confirm" && !officeId) { if (confirmBox.current) confirmBox.current.focus(); return; }
    if (firstFocus.current) { firstFocus.current = false; if (!finePointer()) return; }
    if (composer.current && !composer.current.disabled) composer.current.focus({ preventScroll: true });
  }, [view, conv.phase, conv.index, conv.messages.length]);
  // OFA-T17: in an office the box is always there, so the focus always goes back to it, also after an answer that adds nothing.
  useEffect(() => {
    if (busy || !sentInOffice.current) return;
    sentInOffice.current = false;
    if (view === "chat" && officeId && composer.current && !composer.current.disabled) composer.current.focus({ preventScroll: true });
  }, [busy]);

  useEffect(() => {
    if (view === "chat" && conv.messages.length > 0 && endMark.current && endMark.current.scrollIntoView) endMark.current.scrollIntoView({ block: "nearest" });
    followSummary.current = Boolean(officeId) && conv.phase === "confirm";
  }, [view, conv.messages.length, conv.phase]);
  // OFA-T17: a question that blocks the box of an office has to be seen, also when it adds nothing to the conversation or another one
  // was there. When it closes, the focus goes back to the box, now or when it is free again.
  const officeAsks = Boolean(officeId && (pendingCloud || pendingSecret || officeLevelQuestion || planDraft));
  const officeAsked = useRef(false), askBox = useRef(null);
  const holdAsk = (node) => { if (node) askBox.current = node; };
  useEffect(() => {
    if (officeAsks) {
      endMark.current?.scrollIntoView?.({ block: "nearest" });
      // The box that had the focus is off now: whoever was there goes to the question itself, never to its first button.
      const at = document.activeElement;
      if (!at || at === document.body || at === composer.current) askBox.current?.focus({ preventScroll: true });
    }
    else if (officeAsked.current && officeId) {
      if (busy) sentInOffice.current = true;
      else composer.current?.focus({ preventScroll: true });
    }
    officeAsked.current = officeAsks;
    askBox.current = null;
  }, [pendingCloud, pendingSecret, officeLevelQuestion, planDraft]);
  // OFA-T17: the summary grows once, when its preview arrives: «Start» must not end up under the box. Later changes do not scroll.
  // OFA-T19: with an app it also waits for whether that app can do it.
  const supportKey = officeId && byApp && conv.phase === "confirm" ? currentWorkflowKey + "|" + who.id : "";
  const appSupport = support.key === supportKey ? support : { key: supportKey, data: null, error: null, loading: true };
  const settling = previewing || Boolean(supportKey && appSupport.loading);
  useEffect(() => {
    if (settling || !followSummary.current) return;
    followSummary.current = false;
    endMark.current?.scrollIntoView?.({ block: "nearest" });
  }, [settling]);

  // «Continuar una ejecución»: the runs that can be picked up.
  useEffect(() => {
    if (conv.phase !== "continue") return undefined;
    let current = true;
    setRuns(null);
    apiGet("/gui/api/runs?limit=50", token)
      .then((list) => { if (current) setRuns(pickRuns(list)); })
      .catch((failure) => { if (current) setRuns({ error: asError(failure), runs: [] }); });
    return () => { current = false; };
  }, [conv.phase, token]);

  useJobs(runId ? null : conv.phase === "continue" ? runs?.runs : recentRuns.runs, token, 50, (list) => {
    setRecentRuns({ runs: recentOf(list), error: null });
    if (conv.phase === "continue") setRuns(pickRuns(list));
  });

  // The summary: the prompt of each step with these answers (nothing is executed or stored).
  useEffect(() => {
    if (conv.phase !== "confirm") return undefined;
    const mine = ++ticket.current;
    const body = runBody(conv, { mode, sensitive: sensitiveSelection });
    const knownRouting = automaticRouting.current.workflowKey === currentWorkflowKey
      ? automaticRouting.current.routing
      : previewWorkflowKey === currentWorkflowKey ? preview?.routing : null;
    const activeAutomaticPreferences = automaticModel
      ? automaticEffortPreferences(knownRouting, automaticEffort) : {};
    const routingPreferences = mergeRoutingPreferences(activeAutomaticPreferences, routingOverrides);
    setPreview(null); setPreviewWorkflowKey(""); setPreviewError(null); setPreviewing(true);
    apiPost("/gui/api/runs/preview", token, {
      workflow_id: body.workflow_id, bundle: body.bundle, inputs: body.inputs, execution_mode: mode,
      sensitive: sensitiveSelection, routing_preferences: routingPreferences,
    }).then(
      (result) => {
        if (mine === ticket.current) {
          if (automaticModel) {
            const values = automaticEffortPreferences(result.routing, automaticEffort);
            automaticRouting.current = { workflowKey: currentWorkflowKey, routing: result.routing };
            automaticPreferences.current = { workflowKey: currentWorkflowKey, effort: automaticEffort, values };
          }
          setPreview(result);
          setPreviewWorkflowKey([body.bundle || "", body.workflow_id].join("|"));
          setPreviewing(false);
        }
      },
      (failure) => { if (mine === ticket.current) { setPreviewError(asError(failure)); setPreviewing(false); } },
    );
    return () => { ticket.current += 1; };
  }, [conv.phase, conv.workflow, conv.answers, mode, sensitiveSelection, routingOverrides, automaticModel, automaticEffort, token]);

  const currentOfficeDetail = officeDetail?.id === officeId ? officeDetail : null;
  // OFA-T19: whether an app can do this job, as the server sees it now. Only reads; the click on «Start» asks it again.
  const readSupport = (workflow) => apiGet("/gui/api/app-step/support?bundle=" + encodeURIComponent(workflow.bundle || "")
    + "&workflow_id=" + encodeURIComponent(workflow.id) + "&executor_id=" + encodeURIComponent(who.id), token)
    .then((data) => ({ data, error: null }), (failure) => ({ data: null, error: asError(failure) }));
  useEffect(() => {
    if (!supportKey) return undefined;
    let active = true;
    setSupport({ key: supportKey, data: null, error: null, loading: true });
    readSupport(conv.workflow).then((answer) => { if (active) setSupport({ key: supportKey, ...answer, loading: false }); });
    return () => { active = false; };
  }, [supportKey, supportRead, token]);
  const sourceUpdateAvailable = Boolean(currentOfficeDetail?.source_update?.tracked
    && currentOfficeDetail.source_update.available && currentOfficeDetail.source_update.changed);
  useEffect(() => {
    let active = true;
    if (!sourceUpdateAvailable) {
      setOfficeSourceUpdateView(null);
      setSourceUpdateLoadFailed(false);
      return () => { active = false; };
    }
    setOfficeSourceUpdateView(null);
    setSourceUpdateLoadFailed(false);
    import("../extensions/offices/import.js").then(({ OfficeSourceUpdate }) => {
      if (active) setOfficeSourceUpdateView(() => OfficeSourceUpdate);
    }).catch(() => {
      if (active) setSourceUpdateLoadFailed(true);
    });
    return () => { active = false; };
  }, [officeId, sourceUpdateAvailable]);
  const currentOfficeScene = officeScene?.office?.id === officeId ? officeScene : null;
  const activeCatalog = officeId
    ? (currentOfficeDetail ? officeCatalog : { entries: [], loading: officeLoading, error: null })
    : catalog;
  // OFA-T17: until the areas were read a text has nowhere to go, so the box keeps it.
  const officeReading = Boolean(officeId) && !officeError && (!currentOfficeDetail || activeCatalog.loading);
  const officeSingle = Boolean(officeId && (officeArea || (!routeChanged && sessionKind === "single")));
  useEffect(() => {
    if (!selectedWorkflow) return;
    if (byApp) { if (!sensitiveTouched.current) setSensitiveState(false); }      // OFA-T19: the mark the page put for the model
    else if (privacyRequiresLocal) setSensitiveState(true);
    else if (localModelKnown && !sensitiveTouched.current) setSensitiveState(localModelAvailable);
  }, [selectedWorkflow?.bundle, selectedWorkflow?.id, privacyRequiresLocal, localModelKnown, localModelAvailable, byApp]);
  useEffect(() => {
    if (mode === "cloud" && !cloudAllowed) setMode("auto");
  }, [mode, cloudAllowed]);
  const officeName = currentOfficeDetail?.name || officeList.offices.find((item) => item.id === officeId)?.name
    || (currentMode() !== "simple" ? officeId : t(officeList.loading || officeLoading || officeError ? "new_session.office" : "new_session.unnamed_office"));
  // OFA-T17: what the office can do, by the names of its areas. On the page of an area that does one thing it is chosen already.
  const choicesOf = (entries) => officeChoices({ officeId, areas: currentOfficeDetail?.areas, entries,
    simple: currentMode() === "simple", only: officeArea });
  const choices = officeId ? choicesOf(activeCatalog.entries) : [];
  const pickedArea = (list) => choiceOf(list, store.current.area) || (officeArea && list.length === 1 ? list[0] : null);
  const chosenArea = pickedArea(choices);
  // OFA-T19: a text that comes back to its office goes to the area it came from, unless that area is gone or does several jobs.
  useEffect(() => {
    const wanted = followArea.current;
    if (!wanted || !officeId || officeReading || officeError || activeCatalog.error) return;
    followArea.current = null;
    const same = wanted.officeId === officeId ? choices.filter((choice) => choice.area === wanted.area) : [];
    if (same.length === 1 && !store.current.area && !store.current.messages.length) dispatch({ type: "area", key: same[0].key }, { keepDraft: true });
  }, [officeId, officeReading, officeError, choices.length]);
  // What a text does here. A command starts from zero, as it does out of an office, unless it only names an area.
  const officeTurnOf = (text, list, interpretation) => {
    const command = parseCommand(text);
    const fresh = command && !choiceNamed(list, command.rest)?.exact;
    return officeTurn(command ? command.rest : text, { conversation: fresh ? createConversation() : store.current, choices: list,
      chosen: pickedArea(list), single: Boolean(officeArea) || currentOfficeDetail?.areas?.length === 1 }, interpretation);
  };
  const selectedWorkflowArea = currentOfficeDetail?.areas?.find((area) => area.bundle === selectedWorkflow?.bundle);
  const selectedWorkflowDeclaration = selectedWorkflowArea?.workflow_declarations?.find(
    (item) => item.id === selectedWorkflow?.id,
  );
  const usesFileTools = Array.isArray(selectedWorkflowDeclaration?.file_tools)
    && selectedWorkflowDeclaration.file_tools.length > 0;
  const fileToolsMissing = usesFileTools && currentOfficeDetail?.file_tools_configured !== true;
  const fileToolsNotice = usesFileTools
    ? fileToolsMissing
      ? t("new_session.file_tools_missing")
      : t("new_session.file_tools_used")
    : "";
  // OFA-T19: whether the work of an office can start, in one place: what the summary says, its buttons and the click read the same.
  const startWith = (answer) => startState({ row: whoRow, model: whoApp?.model, area: whoAreaName, reading: !whoReady, failed: whoFailed, support: answer, mock, confirmReal,
    nobody: !whoList.some((row) => row.usable && row.id !== HAND_ROW), held: whoList.find((row) => row.ready && !row.usable) || null, unsent: Boolean(draft.trim()), previewing, previewError,
    routing: preview?.routing || null, fileToolsMissing, texts: { count: officeTexts.items.length, reading: officeTexts.reading, off: Boolean(refusal) } });
  const start = officeId && conv.phase === "confirm" ? startWith(appSupport) : null;
  const allowWhole = !ownRefusal(currentOfficePrivacy, whoAreaId);

  // Choosing who does it starts nothing and asks nothing: the summary says next what it needs.
  function chooseWho(choice) {
    setPickedWho({ officeId, ...choice });
    followSummary.current = store.current.phase === "confirm";      // what this choice needs next must not end up under the box
    setAllowSaid("");
    setLaunchError(null);
    setConfirmReal(false);
  }

  // The button that was used goes away with what it solved: the focus goes to the summary, never to another button.
  const summaryFocus = () => confirmBox.current?.focus?.({ preventScroll: true });

  function checkWho() {
    if (composerOptions.error || currentOfficePrivacyState?.error || !byApp || lowQuota(whoRow, whoApp?.model) || whoApp?.spent) {   // its quota may be back
      refreshConnections();
      refreshComposerOptions();
      setPrivacyRead((value) => value + 1);
    }
    setSupportRead((value) => value + 1);
  }

  // The click on «Allow» of the summary: it saves the permission and reads again what the app can do. «Start» stays for the person,
  // so the focus goes to the summary and never to that button.
  async function allowApp() {
    const turn = startTurn.current;                                     // not the page: taking the area away keeps this conversation
    if (allowTurn.current === turn || busy || !start?.ask) return;      // a double click asks once
    allowTurn.current = turn;
    setAllowing(true);
    setAllowSaid("");
    const { payload, error } = await allowApps({ officeId, areaId: whoAreaId, whole: allowWhole, token, post: apiPost, get: apiGet });
    if (!alive.current || turn !== startTurn.current) return;
    allowTurn.current = null;
    setAllowing(false);
    if (payload) setOfficePrivacy((current) => (current.officeId === officeId ? { officeId, data: payload, loading: false, error: null } : current));
    if (error) {
      const noSession = [error.code, error.details?.reason, error.details?.cause].some((code) => ["missing_or_invalid_session", "approval_session_unavailable"].includes(code));
      setAllowSaid(noSession ? t("runs.click.no_session") : t("new_session.office_allow_failed", { app: whoRow.label }));
      return;
    }
    setSupportRead((value) => value + 1);
    summaryFocus();
  }

  // A link to the page that solves something takes the place of this one: what the person wrote comes back with them.
  function keepOfficeText() {
    saveFollowUpDraft({ projectName: project, officeId, officeArea: whoAreaId || "", followUpText: joined(writtenSoFar(store.current), draft) });
  }

  const settledCatalog = async () => {
    const pending = officeId ? officeCatalogRun.current : catalogRun.current;
    return pending || { entries: activeCatalog.entries, error: (officeId && officeError) || activeCatalog.error };
  };
  const readFailedText = (error) => t(!officeId ? "new_session.workflow_list_failed"
    : officeError ? "new_session.office_failed" : "new_session.office_options_failed", { error: errorText(error) });
  const requestBody = (text, confirmCloud = false, approvalId = "", cloudModel = "") => {
    if (!officeId) return interpretBody(text, { confirmCloud, approvalId, cloudModel });
    const body = officeRequestBody(text, officeId, confirmCloud);
    if (confirmCloud && cloudModel) body.cloud_model = cloudModel;
    if (approvalId) body.approval_id = approvalId;
    return body;
  };
  const askModel = (text, confirm_cloud = false, approval_id = "", cloud_model = "") =>
    apiPost("/gui/api/new-session/interpret", token, requestBody(text, confirm_cloud, approval_id, cloud_model));
  async function interpretText(text, confirmCloud = false, approvalId = "", cloudModel = "") {
    const interpretation = await askModel(text, confirmCloud, approvalId, cloudModel);
    if (officeId && mock && interpretation?.reason === "disabled") {
      const plan = await apiPost("/gui/api/new-session/plan", token, requestBody(text, confirmCloud, approvalId, cloudModel));
      if (plan && plan.proposal) return { ...interpretation, reason: "plan_suggested", plan_draft: plan };
    }
    return interpretation;
  }

  function holdSecret(held, keptDraft) {
    heldSecretState = { officeId, sessionKind: "orchestrator", conv: store.current, draft: keptDraft, pendingSecret: held, decision: "", who: pickedWho };
    setPendingSecret(held);
  }

  function clearSecret() {
    if (heldSecretState?.officeId === officeId) heldSecretState = null;     // the one of another office stays for it
    setPendingSecret(null);
  }

  function secretInterpretationFromError(failure) {
    if (failure && failure.details && failure.details.reason === SECRET_REVIEW_REASON) {
      return {
        source: SOURCE_KEYWORDS,
        reason: SECRET_REVIEW_REASON,
        approval_id: failure.details.approval_id || "",
        proposal: null,
      };
    }
    return { source: SOURCE_KEYWORDS, reason: "model_error", proposal: null };
  }

  function showOfficeLevelRequired(failure, { startKey, retry, onResult, text: asked, requestText } = {}) {
    const text = officeLevelRequiredText(failure);
    if (!text) return false;
    const area = failure?.details?.area;
    if (currentMode() === "simple" && officeId && typeof area === "string" && retry && onResult) {
      const areaName = currentOfficeDetail?.areas?.find((item) => item.id === area)?.name || t("new_session.unnamed_area");
      setOfficeLevelNotice(null);
      setOfficeLevelQuestion({ area, areaName, officeId, routeKey: startKey, retry, onResult, text: asked, requestText });
      return true;
    }
    dispatch({ type: "notice", text }, { keepDraft: true });
    setOfficeLevelQuestion(null);
    setOfficeLevelNotice({ text: "", officeId });
    return true;
  }

  async function chooseOfficeLevel(chosen) {
    if (!officeLevelQuestion || busy) return;
    const pending = officeLevelQuestion;
    const startKey = officeRouteKey.current;
    const stale = () => replyIsStale(startKey) || startKey !== pending.routeKey || shownRoute.current !== routeKey;
    if (stale()) {
      setOfficeLevelQuestion(null);
      return;
    }
    setOfficeLevelQuestion(null);
    setOfficeLevelNotice(null);
    setBusy(true);
    try {
      const result = await askLevelOnce({
        token,
        officeId: pending.officeId,
        area: pending.area,
        post: apiPost,
        isStale: stale,
        retry: (question) => {
          if (question) return Promise.resolve(chosen);
          if (stale()) return Promise.resolve(null);
          return pending.retry();
        },
      });
      if (stale()) return;
      if (result !== null) pending.onResult(result);
    } catch (failure) {
      if (stale()) return;
      setOfficeLevelNotice({
        text: officeLevelRequiredText(failure) || errorText(asError(failure)),
        officeId: pending.officeId,
      });
    } finally {
      if (!stale()) setBusy(false);
    }
  }

  function cancelOfficeLevelQuestion() {
    setOfficeLevelQuestion(null);
  }

  function queuePendingCloud(question, startKey) {
    const pending = { ...question, routeKey: startKey };
    setPendingCloud(pending);
  }

  function finishInterpretation(text, entries, interpretation, keptDraft) {
    if (isPlanSuggested(interpretation)) {       // ARR3-T02: the draft card asks to confirm before anything is saved
      setLimitNotice(null);
      setPlanDraft(interpretation.plan_draft);
      dispatch({ type: "notice", text: t("new_session.plan_notice") }, { keepDraft: true });
      setDraft(keptDraft);
      return;
    }
    if (interpretation && (interpretation.reason === "limit_reached" || interpretation.limit)) {
      const notice = buildLimitNotice(
        interpretation.limit || { code: "limit_reached", resets_at: null, target: "", suggestions: [] },
        officeId ? officeConnectionData(connections.data, currentOfficeScene) : connections.data,
      );
      setLimitNotice(officeId ? officeLimitNotice(notice, currentOfficeScene) : notice);
      if (officeId) { finishOffice(text, entries, interpretation); return; }
      dispatch({ type: "send", text, catalog: entries, interpretation }, { keepDraft: true });
      setDraft(keptDraft);
      return;
    }
    setLimitNotice(null);
    if (officeId && (store.current.phase !== "ask" || parseCommand(text))) { finishOffice(text, entries, interpretation); return; }
    const before = store.current.messages.length;
    const next = dispatch({ type: "send", text, catalog: entries, interpretation }, { keepDraft: true });
    if (next.messages.length !== before) setDraft(prefillOf(next));      // accepted; an answer that is not accepted stays in the box
  }

  // OFA-T17: what an office does with a text (officeTurn decides it). An area the person chose takes it; else the one the local
  // model or the words point at; else the chat asks who prepares it, and one tap on an area (or its name in the box) goes on with
  // the same text.
  function finishOffice(text, entries, interpretation) {
    const command = parseCommand(text);
    if (command && command.name !== "workflow") {
      dispatch({ type: "command", name: command.name, rest: command.rest, echo: text, help: t("new_session.office_chat_help") });
      return;
    }
    const list = choicesOf(entries);
    if (list.length === 0) {
      dispatch({ type: "notice", text: t("new_session.office_chat_no_areas") }, { keepDraft: true });
      return;
    }
    const turn = command && !command.rest ? { ask: true, request: "" } : officeTurnOf(text, list, interpretation || null);
    if (turn.notice) dispatch({ type: "notice", echo: text, text: turn.notice });
    else if (turn.only) dispatch({ type: "area", key: turn.only.key });
    else if (turn.ask) dispatch({ type: "office_ask", text: turn.request, echo: text });
    else startOffice(turn.choice, turn.request, { ...turn, echo: text });
  }

  // The area reads its inputs and takes the request. Nothing runs: the summary waits for the person, and a new request asks
  // again to confirm a real run. The settings of the summary stay only while it is the same area. `area` makes it the chosen one,
  // and `keepDraft` leaves in the box what the person has not sent.
  async function startOffice(choice, request, { echo, line, inputs = {}, area, keepDraft = false }) {
    // A folder or a run of another office leaves its name as the project: here nobody chose it.
    const ofAnother = officeList.offices.some((item) => item.id !== officeId && item.name === project);
    const startKey = officeRouteKey.current;
    sentInOffice.current = true;
    setBusy(true);
    setLaunchError(null);
    setAllowSaid("");
    setConfirmReal(false);
    try {
      const spec = await apiGet(inputsPath(choice.entry), token);
      if (replyIsStale(startKey)) return;
      if (!store.current.workflow || entryKey(store.current.workflow) !== choice.key) {
        sensitiveTouched.current = false;
        setSensitiveState(false);
        setRoutingOverrides({});
      }
      dispatch({ type: "office_pick", workflow: { ...choice.entry, name: choice.label }, spec, request, echo, line, inputs, area,
        plain: currentMode() === "simple", project: officeProject(ofAnother ? "" : project, officeName) }, { keepDraft });
      setAreasOpen(null);
    } catch (failure) {
      if (replyIsStale(startKey)) return;
      dispatch({ type: "notice", text: t("new_session.office_chat_area_failed", { area: choice.label, error: errorText(asError(failure)) }) }, { keepDraft: true });
    } finally { if (!replyIsStale(startKey)) setBusy(false); }
  }

  // Touching an area only chooses it (touching it again leaves it). When the chat asked who prepares a text, it is the answer, with
  // what is written in the box; with the summary open, another area takes its request.
  function touchArea(choice) {
    if (busy) return;
    const waiting = store.current.pendingText, open = pendingCloud || pendingSecret || officeLevelQuestion;
    if (waiting || open) {                     // it also answers the question that was open about what is in the box
      setPendingCloud(null);
      clearSecret();
      setOfficeLevelQuestion(null);
      startOffice(choice, joined(waiting, open ? open.requestText : draft), { echo: (open ? open.text : draft).trim() || choice.label, line: chosenLine(choice) });
      return;
    }
    if (chosenArea?.key === choice.key) {        // the only area of its page has no other to go back to
      if (store.current.area) leaveArea(); else composer.current?.focus?.({ preventScroll: true });
      return;
    }
    if (store.current.phase === "confirm" && entryKey(store.current.workflow) !== choice.key) {
      startOffice(choice, requestOf(store.current), { echo: choice.label, line: chosenLine(choice), area: choice.key, keepDraft: true });
      return;
    }
    dispatch({ type: "area", key: choice.key }, { keepDraft: true });
    if (finePointer()) composer.current?.focus?.({ preventScroll: true });
  }

  function leaveArea() {
    if (!store.current.area && officeArea) {     // the area of the page: the whole office takes its place
      keepOfficeDraft.current = true;
      location.hash = officeHref(officeId);
      return;
    }
    dispatch({ type: "area", key: "" }, { keepDraft: true });
    composer.current?.focus?.({ preventScroll: true });
  }

  // «Edit» in an office: what was not sent goes after the request that is already there, and opens on it. An area that takes no
  // request has none to go after.
  function editAnswers() {
    const unsent = officeId ? draft.trim() : "";
    const next = dispatch({ type: "edit", at: unsent ? store.current.requestKey : "" });
    if (unsent) setDraft(store.current.requestKey ? joined(prefillOf(next), unsent) : unsent);
  }

  // What the user sent: a command, an answer or free text. The text stays in the box when the answer is not accepted.
  async function submit(text) {
    const trimmed = String(text).trim();
    const asking = store.current.phase === "ask";
    if (busy || pendingCloud || pendingSecret || officeLevelQuestion || (!asking && !trimmed)) return;
    if (parseClearCommand(trimmed)) { restart(); return; }          // UX-T34: the same command in every chat
    const startKey = officeRouteKey.current;
    sentInOffice.current = Boolean(officeId);
    // UX-T09: in simple mode a suggestion only writes its text in the box. Sending that exact text on the welcome screen runs
    // the starter, as the plus menu did, so its local command (workflows, continue a run, help) stays one press away.
    const starter = !asking && !officeSingle && store.current.phase === "welcome"
      && STARTERS.find((item) => item.label.toLowerCase() === trimmed.toLowerCase());
    if (starter) {
      if (await chooseStarter(starter)) setDraft("");
      return;
    }
    const command = parseCommand(trimmed);
    let entries = activeCatalog.entries;
    if (!asking && (!command || command.name === "workflow")) {
      setBusy(true);
      try {
        const loaded = await settledCatalog();
        if (replyIsStale(startKey)) return;
        entries = loaded.entries;
        if (entries.length === 0 && loaded.error) {
          dispatch({ type: "notice", text: readFailedText(loaded.error) }, { keepDraft: true });
          return;
        }
      } finally { if (!replyIsStale(startKey)) setBusy(false); }
    }
    let interpretation = null;
    // OFA-T17: in an office the box stays with the summary. No model is asked when what the person said decides by itself.
    const personChose = Boolean(officeId) && !asking && officeTurnOf(trimmed, choicesOf(entries)) !== null;
    if (!officeSingle && !asking && !personChose && (!command || (command.name === "workflow" && command.rest)) &&
        (officeId || !["confirm", "launched"].includes(store.current.phase)) && (entries.length > 0 || officeId)) {
      setBusy(true);
      try {
        interpretation = await interpretText(command ? command.rest : trimmed);
      } catch (failure) {
        if (replyIsStale(startKey)) return;
        const requestText = command ? command.rest : trimmed;
        if (showOfficeLevelRequired(failure, {
          startKey, text: trimmed, requestText,
          retry: () => interpretText(requestText),
          onResult: (answer) => {
            if (answer?.reason === "cloud_confirmation_required") {
              queuePendingCloud({ text: trimmed, requestText, entries, interpretation: answer }, startKey);
            } else if (isSecretReviewRequired(answer)) {
              holdSecret(createSecretReview({
                text: trimmed, requestText, confirmCloud: false, approvalId: answer.approval_id || "",
              }), String(text));
            } else {
              finishInterpretation(trimmed, entries, answer, String(text));
            }
          },
        })) return;
        interpretation = secretInterpretationFromError(failure);     // the words are compared instead on model error
      } finally { if (!replyIsStale(startKey)) setBusy(false); }
      if (replyIsStale(startKey)) return;
      if (interpretation && interpretation.reason === "cloud_confirmation_required") {
        setPendingCloud({ text: trimmed, requestText: command ? command.rest : trimmed, entries, interpretation,
                          routeKey: startKey });
        return;
      }
      if (isSecretReviewRequired(interpretation)) {
        holdSecret(createSecretReview({
          text: trimmed,
          requestText: command ? command.rest : trimmed,
          confirmCloud: false,
          approvalId: interpretation.approval_id || "",
        }), String(text));
        return;
      }
    }
    if (replyIsStale(startKey)) return;
    finishInterpretation(trimmed, entries, interpretation, String(text));
  }

  async function answerCloud(send) {
    if (!pendingCloud || busy) return;
    const { text, requestText, entries, interpretation: declined, routeKey: askedFor } = pendingCloud;
    setPendingCloud(null);
    const startKey = officeRouteKey.current;
    if (askedFor !== startKey) return;      // asked for another office, area or #new: never confirmed here
    let interpretation = declined;
    const cloudModel = String(declined?.model || "");      // the yes is for the model the question named
    if (send) {
      setBusy(true);
      try {
        interpretation = await interpretText(requestText, true, "", cloudModel);
      } catch (failure) {
        if (replyIsStale(startKey)) return;
        if (showOfficeLevelRequired(failure, {
          startKey, text, requestText,
          retry: () => interpretText(requestText, true, "", cloudModel),
          onResult: (answer) => {
            if (answer?.reason === "cloud_confirmation_required") {
              queuePendingCloud({ text, requestText, entries, interpretation: answer }, startKey);
            } else if (isSecretReviewRequired(answer)) {
              holdSecret(createSecretReview({
                text, requestText, confirmCloud: true, approvalId: answer.approval_id || "", cloudModel,
              }), draft);
            } else {
              finishInterpretation(text, entries, answer, draft);
            }
          },
        })) return;
        interpretation = secretInterpretationFromError(failure);
      } finally { if (!replyIsStale(startKey)) setBusy(false); }
      if (replyIsStale(startKey)) return;
      if (interpretation?.reason === "cloud_confirmation_required") {     // another model was chosen meanwhile: ask about that one
        queuePendingCloud({ text, requestText, entries, interpretation }, startKey);
        return;
      }
      if (isSecretReviewRequired(interpretation)) {
        holdSecret(createSecretReview({
          text,
          requestText,
          confirmCloud: true,
          cloudModel,
          approvalId: interpretation.approval_id || "",
        }), draft);
        return;
      }
    }
    if (replyIsStale(startKey)) return;
    finishInterpretation(text, entries, interpretation, draft);
  }

  async function resendSecret() {
    if (!pendingSecret || busy || officeReading) return;
    const current = pendingSecret;
    const startKey = officeRouteKey.current;
    setBusy(true);
    let entries = activeCatalog.entries;
    const req = secretResendRequest(current);
    let interpretation = null;
    try {
      const loaded = await settledCatalog();
      if (replyIsStale(startKey)) return;
      entries = loaded.entries;
      if (entries.length === 0 && loaded.error) {
        dispatch({ type: "notice", text: readFailedText(loaded.error) }, { keepDraft: true });
        return;
      }
      interpretation = await interpretText(req.text, req.confirmCloud, req.approvalId, req.cloudModel);
    } catch (failure) {
      if (replyIsStale(startKey)) return;
      if (showOfficeLevelRequired(failure, {
        startKey, text: current.text, requestText: current.requestText,
        retry: () => interpretText(req.text, req.confirmCloud, req.approvalId, req.cloudModel),
        onResult: (answer) => {
          if (answer?.reason === "cloud_confirmation_required") {
            clearSecret();
            queuePendingCloud({ text: current.text, requestText: current.requestText, entries,
                                interpretation: answer }, startKey);
          } else if (isSecretReviewRequired(answer)) {
            holdSecret(createSecretReview({
              text: current.text, requestText: current.requestText, confirmCloud: current.confirmCloud,
              cloudModel: current.cloudModel,
              approvalId: answer.approval_id || current.approvalId || "",
            }), draft);
          } else {
            clearSecret();
            finishInterpretation(current.text, entries, answer, draft);
          }
        },
      })) {
        clearSecret();
        return;
      }
      interpretation = secretInterpretationFromError(failure);
    } finally {
      if (!replyIsStale(startKey)) setBusy(false);
    }
    if (replyIsStale(startKey)) return;
    if (interpretation && interpretation.reason === "cloud_confirmation_required") {
      clearSecret();
      setPendingCloud({ text: current.text, requestText: current.requestText, entries, interpretation,
                        routeKey: startKey });
      return;
    }
    if (isSecretReviewRequired(interpretation)) {
      holdSecret(createSecretReview({
        text: current.text,
        requestText: current.requestText,
        confirmCloud: current.confirmCloud,
        cloudModel: current.cloudModel,
        approvalId: interpretation.approval_id || current.approvalId || "",
      }), draft);
      return;
    }
    clearSecret();
    finishInterpretation(current.text, entries, interpretation, draft);
  }

  function cancelSecret() {
    clearSecret();
  }

  useEffect(() => {
    if (!pendingSecret || !heldSecretState?.decision || heldSecretState.officeId !== officeId || officeReading) return;
    const decision = heldSecretState.decision;
    heldSecretState = { ...heldSecretState, decision: "" };
    if (decision === "approved") {
      resendSecret();
    } else if (decision === "rejected") {
      clearSecret();
      dispatch({ type: "notice", text: t("new_session.approval_rejected") }, { keepDraft: true });
    }
  }, [pendingSecret, officeReading]);

  // GUI5-T62: a chat emptied from its address or while its launch POST is open starts again here (startFreshChat below): what
  // it was using, for the route effect above (freshChat, only for the address change it asks for) and for the new screen
  // (freshChoice, until that screen takes it), and the newest read of its folder.
  const freshChat = useRef(null);
  const freshChoice = useRef(null);
  const freshFolderRead = useRef(0);
  // { folder, jobs }: who may keep editing after going back to read only. It stays while one of those chats is open.
  const [folderRunning, setFolderRunning] = useState(null);
  const [, setFreshCount] = useState(0);
  useEffect(() => {
    freshChat.current = null;
    if (runId || officeId) freshChoice.current = null;   // the person went elsewhere before the new screen took it
  }, [route]);

  // Returns whether the starter ran (UX-T09: sending a suggestion's text clears the box only then).
  async function chooseStarter(starter) {
    if (busy) return false;
    const startKey = officeRouteKey.current;
    let entries = activeCatalog.entries;
    if (starter.id === "workflow") {
      setBusy(true);
      try {
        const loaded = await settledCatalog();
        if (replyIsStale(startKey)) return false;
        entries = loaded.entries;
        if (entries.length === 0 && loaded.error) {
          dispatch({ type: "notice", text: readFailedText(loaded.error) }, { keepDraft: true });
          return false;
        }
      } finally { if (!replyIsStale(startKey)) setBusy(false); }
    }
    if (officeId && starter.id === "workflow") dispatch({ type: "office_ask", text: "", echo: starter.label }, { keepDraft: true });
    else dispatch({ type: "command", name: starter.id, rest: "", echo: starter.label, catalog: entries,
      help: officeId ? t("new_session.office_chat_help") : undefined }, { keepDraft: true });
    return true;
  }

  async function pick(entry) {
    if (busy) return;
    const startKey = officeRouteKey.current;
    setBusy(true);
    sensitiveTouched.current = false;
    setSensitiveState(false);
    setRoutingOverrides({});
    try {
      const spec = await apiGet(inputsPath(entry), token);
      if (replyIsStale(startKey)) return;
      dispatch({ type: "pick", workflow: entry, spec, project });
    } catch (failure) {
      if (replyIsStale(startKey)) return;
      dispatch({ type: "notice", text: t("new_session.workflow_inputs_failed", { id: entry.id, error: errorText(asError(failure)) }) }, { keepDraft: true });
    } finally { if (!replyIsStale(startKey)) setBusy(false); }
  }

  async function showAll() {
    const startKey = officeRouteKey.current;
    const loaded = await settledCatalog();
    if (!replyIsStale(startKey)) dispatch({ type: "show_all", catalog: loaded.entries });
  }

  async function launch() {
    const state = store.current;
    if (busy || starting.current || state.phase !== "confirm" || (!byOther && (!mock && !confirmReal))) return;
    if (previewing || previewError || !preview) return;
    if (officeId && !start?.ready) return;                   // OFA-T17: never without what the person has not sent; OFA-T19: nor with a reason not to
    const activeAutomaticPreferences = automaticModel
      && automaticPreferences.current.workflowKey === currentWorkflowKey
      && automaticPreferences.current.effort === automaticEffort
      ? automaticPreferences.current.values : {};
    // OFA-T17: an office shows no folder, so its run is linked to none, except the one that the person linked to this office.
    const runFolder = !officeId || (folder?.office_id === officeId && folder.available !== false) ? folder : null;
    if (runFolder && runFolder.available === false) return;
    // OFA-T19: the answer belongs to this click and this page. In another office, or in another page, it changes nothing there.
    const turn = ++startTurn.current;
    const mine = () => turn === startTurn.current && alive.current;
    starting.current = true;
    setBusy(true);
    setLaunchError(null);
    try {
      let stepModes = null;
      if (byApp) {                               // the office may have changed since the summary was read: nothing is created then
        const answer = await readSupport(state.workflow);
        if (!mine()) return;
        setSupport({ key: supportKey, ...answer, loading: false });
        if (!startWith({ ...answer, loading: false }).ready) return;
        stepModes = { [answer.data.step_id]: "human_guided" };
      }
      const body = {
        ...withFolder(runBody(state, { mode: byApp ? "auto" : mode, sensitive: sensitiveSelection, stepModes }), runFolder),   // GUI5-T26: linked to the folder
        routing_preferences: mergeRoutingPreferences(activeAutomaticPreferences, routingOverrides),
        ...(byApp && officeTexts.items.length ? { texts: officeTexts.items.map(({ name, text }) => ({ name, text })) } : {}),
      };
      const fingerprint = JSON.stringify(body);
      if (attempt.current.fingerprint !== fingerprint) attempt.current = { fingerprint, key: newKey() };
      const { key } = attempt.current;
      const run = await apiPost("/gui/api/runs", token, { ...body, idempotency_key: key });
      if (byApp) startAppStep({ runId: run.id, executorId: who.id, model: whoApp?.model || null, effort: whoApp?.effort, token, acceptQuota: Boolean(start.low) });   // this same click; it goes on by itself
      else if (who?.id === HAND_ROW) keepByHand(run.id);
      if (attempt.current.key === key) attempt.current = { fingerprint: "", key: "" };
      if (officeId) officeTexts.clear();         // the job has them now
      if (!mine()) return;
      dispatch({ type: "launched", runId: run.id });
      if (runFolder) saveFolderContext({   // GUI5-T27
        officeId, areaId: officeArea || "", project: body.project_name, mode: officeSingle ? "single" : "orchestrator",
      });
      location.hash = threadHref(run.id);
    } catch (failure) {
      if (!mine()) return;
      const error = asError(failure);
      setLaunchError(error);
      if (officeId && ["area_local_only", "area_protected", "level_required"].includes(error.details?.reason)) setPrivacyRead((value) => value + 1);   // its level changed
    } finally { if (mine()) { starting.current = false; setBusy(false); } }
  }

  function openForm() {
    if (sessionKind === "orchestrator" && Object.values(routingOverrides).some((override) => Object.keys(override).length > 0)) {
      setLaunchError(new ApiError({ message: t("new_session.form_routing_unsupported") }));
      return;
    }
    const seed = sessionKind === "orchestrator" ? formSeed(store.current, { mode, sensitive: sensitiveSelection }) : {
      bundle: "", workflowId: "ask_once", project: project || t("new_session.single_session"),
      values: { task: draft }, mode: "auto", sensitive: false,
    };
    const formContext = {
      connections: connections.data,
      ...(!officeList.loading && !officeList.error ? { offices: officeList.offices } : {}),
      officeId, privacy: currentOfficePrivacy, sensitiveTouched: sensitiveTouched.current,
    };
    setFormInitial(seed ? { ...seed, ...formContext, project: project || seed.project } : { ...formContext, project });
    setView("form");
  }

  function restart() {
    store.current = createConversation();
    setPendingCloud(null);
    setLimitNotice(null);
    setPlanDraft(null);
    clearSecret();
    if (officeId) { setOfficeLevelQuestion(null); setOfficeLevelNotice(null); officeTexts.clear(); }
    setRoutingOverrides({});
    automaticPreferences.current = { workflowKey: "", effort: "", values: {} };
    automaticRouting.current = { workflowKey: "", routing: null };
    setConv(store.current);
    setLaunchError(null);
    setFollowUpNotice(false);
    setDraft("");
  }

  function pickOrchestratorSuggestion(item) {
    if (officeId) {                              // OFA-T19: here a suggestion only chooses who does it
      const row = whoList.find((choice) => choice.id === (item?.kind === "executor" ? item.id : MODEL_ROW));
      if (row?.usable) chooseWho(whoOf(row));
      return;
    }
    const next = selectOrchestratorSuggestion(item, draft);
    if (item?.kind === "executor") {
      setSingleExecutorId(item.id);
      chooseMode("single");
      setSessionKind("single-executor");
      return;
    }
    setSelectedConnection(next.selectedConnection);
    setDraft(next.draft);
  }

  const typing = (value) => {
    setDraft(value);
    if (store.current.error) dispatch({ type: "typing" }, { keepDraft: true });      // the message was about the old text
  };

  function selectOffice(value) {
    setUnknownOfficeNotice(false);
    location.hash = value ? officeHref(value) : "#new";
  }

  // GUI5-T62: a clean chat with what the old one used. Its folder is looked up in the list as it is now; until it is found, and
  // when it cannot be, the «Folder» row says why and nothing is sent: never in another folder, nor without one unsaid.
  function startFreshChat(choice) {
    freshChoice.current = choice;
    folderRestored.current = true;                   // the folder remembered from before a reload never covers this one
    setSessionKind("single-executor");
    setDraft(choice.draft);
    setFolderNotice("");
    const folderId = choice.folderId;
    const read = ++freshFolderRead.current;
    const known = folder?.id === folderId ? folder : recentFolders.folders?.find((item) => item.id === folderId);
    const waiting = (note) => ({ id: folderId, name: known?.name || "", path: known?.path || "", available: false, note });
    setFolder(folderId ? waiting(t("new_session.recent_folders_loading")) : null);
    writeNewSessionFolder(folderId);
    if (location.hash === NEW_ADDRESS) {             // a launch without a name never left «#new»: only the screen changes
      routeChanges.current += 1;
      setFreshCount((count) => count + 1);
    } else {
      freshChat.current = choice;
      navigate(NEW_SECTION);
    }
    if (!folderId) return;
    apiGet(FOLDERS_PATH, token).then((data) => {
      if (read !== freshFolderRead.current) return;
      const found = (Array.isArray(data?.folders) ? data.folders : []).find((item) => item.id === folderId);
      setFolder(found || waiting(t("new_session.folder_error_missing")));
    }, (failure) => {
      if (read !== freshFolderRead.current) return;
      const error = asError(failure);
      setFolder(waiting(folderErrorText(error) || errorText(error)));
    });
  }

  if (runId && route.kind === "acp-new") return html`<${AcpStart} key=${runId + ":" + (route.agent || "")} token=${token} bundle=${runId} agent=${route.agent || ""} />`;
  if (runId && route.kind === "acp") return html`<${AcpThread} key=${runId} token=${token} threadId=${runId} agent=${route.agent || ""} />`;
  // GUI5-T39b: the chat of a launch of the single session with an executor, opened again from its address. It only reads
  // the launch; «Fresh chat» and another mode go back to «#new».
  if (runId && route.kind === "exec") return html`<${SingleExecutorSession} key=${runId} token=${token} mock=${mock} reopenId=${runId}
    connections=${null} connectionLoading=${false} connectionError=${null} onRetry=${refreshConnections}
    task="" onTaskChange=${() => {}} project="" projects=${[]} onProject=${() => {}}
    onFreshChat=${startFreshChat}
    onMode=${(value) => { chooseMode(value); navigate(NEW_SECTION); }} onForm=${() => {}} />`;
  if (runId) return html`<${RunThread} key=${runId} token=${token} runId=${runId} />`;

  if (view === "form") {
    return html`<${CreateRun} token=${token} mock=${mock} initial=${formInitial} headingLevel=${currentMode() === "simple" ? 2 : 3}
      onClose=${() => {
        setAutomaticModel(true);
        setAutomaticEffort("medium");
        automaticPreferences.current = { workflowKey: "", effort: "", values: {} };
        automaticRouting.current = { workflowKey: "", routing: null };
        setView("chat");
      }} onCreated=${(run) => navigate("runs", run.id)} />`;
  }
  const projectChoices = project && !projects.includes(project) ? [project, ...projects] : projects;
  const officeControl = html`<${OfficeSelector} offices=${officeList.offices} officeId=${officeId} officeArea=${officeArea} onSelect=${selectOffice} />`;
  const folderControl = html`<${FolderBar} token=${token} folder=${folder} onFolder=${chooseFolder}
    running=${folderRunning} onRunning=${setFolderRunning}
    onList=${(folders) => setRecentFolders({ folders, error: null })} onRemoved=${forgetFolder} />`;
  const folderBlocked = Boolean(folder) && folder.available === false;
  // GUI5-T27: the start screen to resume a folder: «Recent folders» while none is chosen, «In <folder>» once one is.
  const folderStart = folder && (folder.name || folder.path)
    ? html`<${FolderSessions} folder=${folder} state=${folderSessions} />`
    : html`<${RecentFolders} list=${recentFolders} offices=${officeList.offices} simple=${currentMode() === "simple"}
      busy=${Boolean(folderWork.kind)} notice=${folderNotice}
      opening=${folderWork.kind === "resume" ? t("new_session.resuming_folder", { name: folderWork.name })
        : folderWork.kind === "pick" ? t("new_session.folder_choosing") : ""}
      onResume=${resumeFolder} onChoose=${pickFolder} />`;
  // GUI5-T30: both single sessions draw the Coordinator's screen themselves (one .ns column, welcome while nothing is sent):
  // NewSession hands them its notices, the welcome lists (folders, then recent conversations) and the follow-up note.
  // UX-T09: in simple mode the lists are not drawn before the box: they come folded after it (the follow-up slot, which both
  // single sessions draw under their summary line), together with the suggestions.
  const simpleHome = currentMode() === "simple";
  const welcomeLists = html`${folderStart}<${RecentConversations} recent=${recentRuns} simple=${true} />`;
  const singleStart = simpleHome ? null : html`${folderStart}<${RecentConversations} recent=${recentRuns} simple=${false} />`;
  const waitingName = waitingOffice && (officeList.offices.find((item) => item.id === waitingOffice)?.name || t("new_session.unnamed_office"));
  const followUpLine = followUpNotice ? html`<p class="muted small ns-followup-note" role="status">${t("new_session.follow_up_ready")}</p>`
    : waitingOffice && html`<p class="muted small ns-followup-note" role="status">${t("new_session.office_text_waits", { office: waitingName })}
      ${" "}<a href=${officeHref(waitingOffice)}>${t("new_session.office_text_open")}</a></p>`;
  const startRefusal = officeId && String(launchError?.code || "").startsWith("bundle_scan_") ? { refused: "new_session.office_start_scan" }
    : { ...START_REFUSED, said: launchError && officeTexts.items.length ? startProblem(launchError, whoAreaName) : "" };   // OFA-T26
  const singleFollowUp = simpleHome
    ? html`${followUpLine}<${WelcomeAfter} token=${token} disabled=${false} onPick=${(starter) => setDraft(starter.label)}>${welcomeLists}<//>`
    : followUpLine;
  // OFA-T14: while the summary shows an error, the chat does not keep saying that the work is ready to start.
  const readyLine = conv.phase === "confirm" && (launchError || previewError || (start && !start.ready)) ? t("launch.ready", { workflow: workflowTitle(conv.workflow) }) : "";
  const shownMessages = readyLine ? conv.messages.filter((message) => message.role !== "assistant" || message.text !== readyLine) : conv.messages;
  const returned = html`<${ReturnedSends} blocked=${Boolean(draft.trim() || conv.messages.length)} onFresh=${startFreshChat} />`;   // GUI5-T81
  const officeListNotice = html`${officeList.error && html`<p class="message error small" role="alert">${t("new_session.office_list_failed", { error: errorText(officeList.error) })}</p>`}
    ${unknownOfficeNotice && html`<p class="message error small" role="alert">${t("new_session.office_unavailable")}</p>`}`;   // UX-T07: a resumed folder whose office is gone says so on the app screen too
  if (sessionKind === "single" && !officeId) return html`<${SingleSession} token=${token} mock=${mock} connections=${connections.data}
    task=${draft} onTaskChange=${setDraft} project=${project} projects=${projectChoices} onProject=${chooseProject}
    onMode=${chooseMode} onForm=${openForm} initialProvider=${singleProvider} officeControl=${officeControl}
    folder=${folder} folderControl=${folderControl} onLaunched=${() => saveFolderContext({ project, mode: "single" })}
    onSwitchExecutor=${(executorId, keptTask) => {
      setDraft(keptTask); setSingleExecutorId(executorId); setSessionKind("single-executor");
    }}
    notices=${html`${returned}${officeListNotice}
      ${officePrivacy.error && html`<p class="message error small" role="alert">${errorText(officePrivacy.error)}</p>`}`}
    start=${singleStart} followUp=${singleFollowUp} noApp=${noApp} onRenew=${renewConnections} />`;
  if (sessionKind === "single-executor" && !officeId) return html`<${SingleExecutorSession} key=${"live" + routeChanges.current} token=${token} mock=${mock}
    connections=${connections.data} connectionLoading=${connections.loading} connectionError=${connections.error}
    task=${draft} onTaskChange=${setDraft} project=${project} projects=${projectChoices} onProject=${chooseProject}
    onMode=${chooseMode} onForm=${openForm} initialExecutorId=${singleExecutorId}
    fresh=${freshChoice.current} onFreshTaken=${() => { freshChoice.current = null; }} onFreshChat=${startFreshChat} officeControl=${officeControl}
    folder=${folder} folderControl=${folderControl} onLaunched=${(left = false) => { if (!left) setFollowUpNotice(false); saveFolderContext({ mode: "single-executor" }, left); }}
    onSwitchModel=${(provider, keptTask) => {
      setDraft(keptTask); setSingleProvider(provider); setSessionKind("single");
    }} onRetry=${refreshConnections} onRenew=${renewConnections} onBack=${() => setSessionKind("single")}
    onNoApp=${() => { setNoApp(true); setSessionKind("single"); }}
    notices=${officeListNotice}
    start=${singleStart} followUp=${singleFollowUp} />`;

  const { n, total } = progress(conv);
  const suggestions = suggestedEntries(conv, activeCatalog.entries);
  const describedBy = question ? [question.description && "ns-q-desc", question.example && "ns-q-example"].filter(Boolean).join(" ") : "";
  const canSkip = question !== null && !question.required;
  const canBack = question !== null && conv.index > 0;
  const rows = question ? (question.kind === "long_text" ? 5 : 2) : 2;
  const placeholder = question ? exampleText({ example: question.example, type: question.kind }) || "" : t("new_session.free_placeholder");
  const label = question ? t("new_session.your_answer", { label: question.label }) : t("new_session.what_to_do");
  const status = activeCatalog.error || officeError ? "" : officeReading ? t("new_session.loading_office_options")
    : officeId ? t(choices.length === 1 ? "new_session.office_option_one" : "new_session.office_option_many", { count: choices.length })
      : activeCatalog.loading ? t("new_session.loading_workflows")
        : t(activeCatalog.entries.length === 1 ? "new_session.workflow_count_one" : "new_session.workflow_count_many", { count: activeCatalog.entries.length });
  const pickerHelp = {
    picker: html`<${Help} topic="chat.model_picker" compact=${true} />`,
    choice: html`<${Help} topic="chat.model_choice" compact=${true} />`,
    disconnected: html`<${Help} topic="chat.model_disconnected" compact=${true} />`,
    retry: html`<${Help} topic="chat.model_retry" compact=${true} />`,
    connect: html`<${Help} topic="chat.connect_other" compact=${true} />`,
  };
  const connectionData = withAppQuota(officeId && !cloudPermission
    ? officeConnectionData(connections.data, { areas: [{ data_class: "restricted" }] })
    : connections.data, composerOptions.data);   // USO-T20: with the pause that is saved now
  const activeLimitNotice = officeId ? officeLimitNotice(limitNotice, currentOfficeScene) : limitNotice;
  // OFA-T19: in an office, also in one of its areas, the place of the model says who does the work.
  const whoControl = officeId ? html`<${SinglePicker} key=${routeKey} kind="single" id="ns-who-trigger" popoverId="ns-who-popover"
    label=${t("new_session.office_who_label")} disabled=${busy} help=${helpFor("chat.office", { scope: "office-who" })}
    text=${html`<span class="sr-only">${t("new_session.office_who_label")}: </span>${who || whoReady ? whoLabel(whoList, who, whoEffort) : t("new_session.office_who_reading")}`}
    openRequest=${whoAsked} onOpen=${() => { setWhoAsked(false); setWhoEffort(readEffort()); renewComposerOptions(); }}
    content=${(close) => html`<${WhoMenu} rows=${whoList} who=${who} wanted=${whoEffort} officeId=${officeId} reading=${!whoReady} failed=${whoReady && whoFailed} disabled=${busy}
      auto=${currentMode() === "simple" ? null : { on: pickedAutomatic, effort: automaticEffort, onAuto: changeAutomaticModel, onEffort: setAutomaticEffort }}
      onChoose=${(row) => { chooseWho(whoOf(row)); close(true); }} onModel=${(model) => chooseWho({ id: who.id, model })}
      onEffort=${(level) => { writeEffort(level); setWhoEffort(level); }}
      onRetry=${checkWho} onLeave=${keepOfficeText} />`} />` : null;
  const modelControl = whoControl || html`<div class="ns-picker-slot">
    <${ModelPicker} key=${routeKey} connections=${connectionData} selectedId=${selectedConnection}
      onSelect=${setSelectedConnection} loading=${connections.loading || composerOptions.loading}
      error=${connections.error || composerOptions.error}
      onRetry=${() => { refreshConnections(); refreshComposerOptions(); }} onRenew=${() => { renewConnections(); renewComposerOptions(); }}
      onConnect=${() => { location.hash = routeHref("apps"); }} composerOptions=${composerOptions.data}
      onAutoChange=${changeAutomaticModel} onEffortChange=${setAutomaticEffort} onSelectExecutor=${chooseExecutor}
      help=${{ ...pickerHelp, picker: null, connect: null }}
      noModelLabel=${t("new_session.no_model_connect")}
      noModelNote=${`${t("new_session.connect_model_when_ready")} ${t("new_session.message_stays_local")}`}
      appsLink=${isRegisteredView("apps") && html`<div class="ns-row"><a class="ns-apps-link" href=${routeHref("apps")} ...${helpFor("chat.connect_other")}>
        ${t("new_session.apps_agents")} <span class="sr-only">${t("new_session.connect_another_short")}</span></a>
        ${pickerHelp.connect}</div>`} />
  </div>`;
  const currentOfficeArea = currentOfficeDetail?.areas?.find((area) => area.id === officeArea);
  const simpleMode = currentMode() === "simple";
  const whereAreaText = currentOfficeArea
    ? `${currentOfficeArea.name || (simpleMode ? t("new_session.unnamed_area") : currentOfficeArea.id)} (${currentAreaPrivacy?.data_class === "sensitive"
      ? t("new_session.privacy_sensitive") + " · " + t("new_session.privacy_local_only")
      : privacyRequiresLocal && !(byApp && currentAreaPrivacy?.data_class === "non_sensitive") ? t("new_session.privacy_local_only") : t("new_session.privacy_normal")})`
    : "";
  const welcome = conv.phase === "welcome" && !conv.messages.length;
  // OFA-T17: an office has its own order (a chat with the box last) and the rest of «New session» keeps its own; the parts are the same.
  const areasShown = choices.length > 0 && !["ask", "launched"].includes(conv.phase)
    && (areasOpen ?? (conv.phase === "welcome" || conv.phase === "choose"));
  const officeExtras = [
    { id: "texts", topic: "chat.office_texts", disabled: Boolean(busy || refusal || conv.phase === "launched"),
      label: [t("new_session.office_texts_add"), refusal && t("new_session.office_who_" + (refusal === "level_required" ? "level" : "protected"), { area: whoAreaName })].filter(Boolean).join(" · "),
      run: () => { if (finePointer()) composer.current?.focus?.({ preventScroll: true }); textPicker.current?.click?.(); } },
    ...(simpleMode && conv.phase === "welcome" ? STARTERS.filter((item) => item.id !== "workflow") : [])
      .map((item) => ({ id: item.id, label: item.label, run: () => chooseStarter(item) })),
  ];
  const officeBox = !officeId ? {} : {
    hidden: false, folderControl: null, folderBlocked: officeReading /* nothing is sent yet */, allowExecutor: false, allowForm: false, officeChosen: true,
    disabled: Boolean(busy || pendingCloud || pendingSecret || officeLevelQuestion || conv.phase === "launched"),
    placeholder: question ? placeholder : t(conv.messages.length ? "new_session.office_chat_reply" : "new_session.office_chat_write"),
    describedBy: [describedBy, chosenArea && !question ? AREA_TAG_ID : "", officeTexts.items.length ? TEXTS_ID : ""].filter(Boolean).join(" "),
    tag: html`${chosenArea && !question && html`<${AreaTag} choice=${chosenArea} disabled=${busy} onRemove=${leaveArea} />`}
      <${OfficeTexts} texts=${officeTexts} disabled=${busy} pickerRef=${textPicker} onEmpty=${() => composer.current?.focus?.({ preventScroll: true })} />`,
    extraMenu: officeExtras,
    menuTop: (close) => html`${officeControl}
      ${choices.length > 0 && !["ask", "launched"].includes(conv.phase) && html`<button type="button" class="ns-office-workflows-toggle" disabled=${busy}
        aria-expanded=${areasShown ? "true" : "false"} aria-controls=${AREAS_ID} ...${helpFor("chat.office", { scope: "office-workflows-toggle" })}
        onClick=${() => { close(); setAreasOpen(!areasShown); }}>${t("new_session.office_workflows_toggle")}</button>
        <${Help} topic="chat.office" compact=${true} scope="office-workflows-toggle" />`}`,
  };
  const topNotices = html`
    ${!officeId && returned}
    ${officeId && currentOfficeScene && !simpleMode && html`<p class="muted small" role="status">${t("new_session.highest_privacy", { level: officeLevelText(currentOfficeScene) })}</p>`}
    ${currentOfficePrivacyState?.error && html`<p class="message error small" role="alert">${errorText(currentOfficePrivacyState.error)}</p>`}
    ${effectiveOfficeId && currentOfficePrivacyState?.loading && html`<p class="muted small" role="status">${t("new_session.loading_office_options")}</p>`}
    ${effectiveOfficeId && !byOther && privacyReason && html`<p class="hint" role="status">${t(privacyReason)}</p>`}
    ${effectiveOfficeId && !officeId && privacyRequiresLocal && localModelKnown && !localModelAvailable
      && html`<p class="hint" role="status">${t("privacy.no_local_model")}</p>`}
    ${officeList.error && html`<p class="message error small" role="alert">${t("new_session.office_list_failed", { error: errorText(officeList.error) })}</p>`}
    ${unknownOfficeNotice && html`<p class="message error small" role="alert">${t("new_session.office_unavailable")}</p>`}`;
  const limitBanner = html`<${LimitBanner} notice=${activeLimitNotice} connections=${connectionData} busy=${busy} textStays=${!officeId}
      onSelectSuggestion=${pickOrchestratorSuggestion} onKeepWriting=${() => {
        if (conv.phase === "confirm" && !officeId) dispatch({ type: "edit" });
        else composer.current?.focus();
      }} />`;
  const sessionBox = html`<${SessionBox} hidden=${conv.phase === "confirm"} resetKey=${routeKey} task=${draft} onTask=${typing} onSubmit=${submit}
      disabled=${busy || pendingCloud || pendingSecret || officeLevelQuestion || conv.phase === "confirm" || conv.phase === "launched"} label=${label}
      placeholder=${placeholder} rows=${rows} mode=${officeSingle ? "single" : "orchestrator"} onMode=${chooseMode}
      folderControl=${folderControl} folderBlocked=${folderBlocked}
      officeControl=${officeControl} modelControl=${modelControl} modelHelp=${officeId ? html`<${Help} topic="chat.office" compact=${true} scope="office-who" />` : pickerHelp.picker}
      project=${project} projects=${projectChoices} onProject=${chooseProject}
      onExecutor=${() => chooseExecutor()} onForm=${openForm}
      showStarters=${conv.phase === "welcome" && !officeSingle} onStarter=${chooseStarter}
      showProject=${question?.source !== "project" && projectChoices.length > 0}
      error=${conv.error} describedBy=${describedBy} inputRef=${composer}
      onBack=${canBack ? () => dispatch({ type: "back" }) : null}
      onSkip=${canSkip ? () => dispatch({ type: "skip" }) : null} onClear=${conv.phase !== "welcome" ? restart : null} clearHint=${t("chat_switch.clear_command_here")} ...${officeBox} />`;
  // UX-T34: the same place in every chat. The button goes away with the conversation, so the focus goes to the box.
  const freshButton = conv.phase !== "welcome" && html`<${FreshChat} topic="chat.restart" disabled=${busy}
    onClick=${() => { restart(); setTimeout(() => composer.current?.focus?.(), 0); }} />`;
  const readError = officeError || activeCatalog.error;
  const catalogProblem = readError && html`<div class="ns-row"><p class="message error" role="alert">
      ${readFailedText(readError)}</p>
      <button type="button" class="btn secondary" ...${helpFor("chat.retry")} onClick=${() => { retryCatalog(); if (composer.current) composer.current.focus(); }}>${t("new_session.retry")}</button>
      <${Help} topic="chat.retry" compact=${true} /></div>`;
  // In an office what waits for an answer goes right above the box, which it blocks; the notices stay above the summary.
  const decisions = html`
    ${planDraft && html`<${PlanDraftCard} token=${token} draft=${planDraft} catalog=${activeCatalog.entries}
      onSaved=${(href) => { setPlanDraft(null); location.hash = href; }} onCancel=${() => setPlanDraft(null)} />`}
    ${officeLevelQuestion && html`<div class="ns-msg ns-bot notice" ref=${holdAsk} tabindex="-1" role=${officeId ? "alert" : "group"} aria-label=${t("new_session.privacy_question")}>
      <p>${t("new_session.privacy_question_text", { area: officeLevelQuestion.areaName })}</p>
      <div class="actions">
        ${LEVEL_OPTIONS.map((option) => html`<button key=${option.value} type="button" class="btn secondary"
          disabled=${busy} ...${helpFor("chat.office", { scope: "office-level-question" })}
          onClick=${() => chooseOfficeLevel(option.value)}>${QUESTION_LINES[option.value]}</button>`)}
        <button type="button" class="btn secondary" disabled=${busy}
          ...${helpFor("chat.office", { scope: "office-level-question" })} onClick=${cancelOfficeLevelQuestion}>${t("new_session.cancel")}</button>
        <${Help} topic="chat.office" compact=${true} scope="office-level-question" />
      </div>
    </div>`}`;
  const notices = html`
    ${officeLevelNotice && html`<div class="ns-msg ns-bot notice" role="alert">
      ${officeLevelNotice.text && html`<p>${officeLevelNotice.text}</p>`}
      ${officeLevelNotice.officeId && html`<a class="btn secondary small" href=${routeHref("offices", officeLevelNotice.officeId)}
        ...${helpFor("chat.office", { scope: "office-privacy-link" })}>${t("new_session.privacy")}</a>
        <${Help} topic="chat.office" compact=${true} scope="office-privacy-link" />`}
    </div>`}
    ${sourceUpdateAvailable && html`<div class="ns-msg ns-bot notice" role="status">
        <p>${t("new_session.office_update_available")}</p>
        ${OfficeSourceUpdateView && html`<${OfficeSourceUpdateView} key=${officeId} token=${token} officeId=${officeId}
          onDone=${(detail) => { if (detail?.id === officeId) setOfficeDetail(detail); }} />`}
        ${sourceUpdateLoadFailed && html`<p><a href=${routeHref("offices")} ...${helpFor("chat.office", { scope: "office-source-update-review" })}>
          ${t("new_session.open_offices_to_review_update")}</a></p>`}
        ${sourceUpdateLoadFailed && html`<${Help} topic="chat.office" compact=${true} scope="office-source-update-review" />`}
      </div>`}
    ${currentOfficeDetail?.source_update?.tracked && !currentOfficeDetail.source_update.available && html`
      <div class="ns-msg ns-bot notice" role="status">
        <p>${t("new_session.source_folder_unavailable")}</p>
      </div>`}`;
  // These two are direct children of the page: a fragment that empties while other blocks go makes the next ones lose their place.
  const cloudAsk = pendingCloud && html`<div class="ns-msg ns-bot" ref=${holdAsk} tabindex="-1" role=${officeId ? "alert" : "group"} aria-label=${t("new_session.cloud_send_confirmation")}>
      <p>${t("new_session.send_text_to_cloud_model", { model: pendingCloud.interpretation.model })}</p>
      <div class="actions">
        <button type="button" class="btn" disabled=${busy} ...${helpFor("chat.cloud_confirm")}
          onClick=${() => answerCloud(true)}>${t("new_session.send")}</button>
        <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("chat.cloud_confirm")}
          onClick=${() => answerCloud(false)}>${t("new_session.do_not_send")}</button>
        <${Help} topic="chat.cloud_confirm" compact=${true} />
      </div>
    </div>`;
  const secretAsk = pendingSecret && html`<div class="ns-msg ns-bot notice" ref=${holdAsk} tabindex="-1" role="alert" aria-label=${t("new_session.secret_review_required")}>
      <p>${t("new_session.secret_review_notice")}</p>
      <p><a href=${routeHref("approvals", pendingSecret.approvalId || undefined)}>${t("new_session.go_to_approvals")}</a></p>
      <div class="actions">
        <button type="button" class="btn" disabled=${busy || officeReading} ...${helpFor("chat.send", { scope: "secret-resend" })}
          onClick=${resendSecret}>${t("new_session.resend")}</button>
        <${Help} topic="chat.send" compact=${true} scope="secret-resend" />
        <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("chat.edit", { scope: "secret-edit" })}
          onClick=${cancelSecret}>${t("new_session.edit_message")}</button>
        <${Help} topic="chat.edit" compact=${true} scope="secret-edit" />
      </div>
    </div>`;
  // OFA-T19: the end of the summary of an office (OfficeStart draws it). The sentence of what will happen is not said of who cannot do it.
  const officeStart = start && { start, byOther, app: byApp && whoRow && !start.who ? whoRow.label : "", area: whoAreaName, mock, whole: allowWhole,
    line: start.who ? "" : startLine({ row: whoRow, area: whoAreaName }), asksReal: whoRow?.id === MODEL_ROW && whoRow.usable && !mock, confirmReal, setConfirmReal,
    chosen: Boolean(whoRow), starting: busy && starting.current, allowing, allowSaid, officeId, refused: startRefusal, failed: Boolean(launchError),
    texts: officeTexts.items.map((item) => item.name), onDropTexts: () => { officeTexts.clear(); summaryFocus(); },
    onAllow: allowApp, onRefuse: () => setAllowSaid(t("new_session.office_allow_refused", { app: whoRow.label })),
    onWho: () => setWhoAsked(true), onCheck: () => { checkWho(); summaryFocus(); }, onUntick: () => { setSensitive(false); summaryFocus(); }, onLeave: keepOfficeText };
  const steps = html`
    ${conv.phase === "continue" && html`<${RunsList} runs=${runs} inOffice=${Boolean(officeId)} />`}
    ${question && html`<${QuestionCard} question=${question} n=${n} total=${total} disabled=${busy} onChoose=${(choice) => submit(choice)} />`}
    ${conv.phase === "confirm" && html`<${ConfirmCard} conv=${conv} mock=${mock} busy=${busy} boxRef=${confirmBox}
      state=${{ mode, setMode, sensitive: sensitiveSelection, setSensitive, confirmReal, setConfirmReal, preview, previewError, previewing,
        routing: preview && preview.routing, routingError: previewError, routingLoading: previewing, launchError,
        routingOverrides, setRoutingOverrides, cloudAllowed, fileToolsNotice, fileToolsMissing,
        privacyReason: byApp && !["sensitive", "restricted"].includes(currentAreaPrivacy?.data_class) ? "" : privacyReason,
        localModelAvailable, localModelKnown: localModelKnown && !officeId, sensitiveLocked: byApp ? refused : privacyRequiresLocal,
        folderBlocked: folderBlocked && !officeId, office: officeStart }}
      onLaunch=${launch} onEdit=${editAnswers} onForm=${openForm} />`}`;
  const endLine = (conv.messages.length > 0 || conv.phase !== "welcome" || officeAsks) && html`<div class="ns-end" ref=${endMark}></div>`;
  // OFA-T17: the summary is under the conversation, so the answer to the last text is also next to the box. The conversation announces it.
  const answer = officeId && conv.phase === "confirm" ? lastAnswer(conv) : "";
  if (officeId) return html`<div class="ns ns-office-chat">
    <${OfficeHeader} name=${officeName} where=${whereAreaText} mock=${mock}>${freshButton}<//>
    ${topNotices}
    ${mock && !simpleMode && !byApp && html`<p class="muted small ns-mock-note">${t("new_session.mock_note")}</p>`}
    ${limitBanner}
    ${catalogProblem}
    <p class=${officeReading && !currentOfficePrivacyState?.loading ? "muted small" : "sr-only"} role="status" aria-live="polite">${conv.phase === "welcome" || conv.phase === "choose" ? status : ""}</p>
    <${Messages} messages=${officeMessages(shownMessages)} />
    ${areasShown && html`<${OfficeAreas} choices=${choices} chosen=${chosenArea?.key || ""} welcome=${welcome} disabled=${busy || officeLoading}
      onPick=${touchArea} />`}
    ${notices}
    ${steps}
    ${answer && html`<p class="hint">${answer}</p>`}
    ${decisions}
    ${cloudAsk}
    ${secretAsk}
    ${endLine}
    ${sessionBox}
  </div>`;
  return html`<div class=${"ns" + (welcome ? " ns-welcome" : "")}>
    ${welcome && !officeId && html`<${FirstStepsCard} token=${token} />`}
    ${topNotices}
    <div class=${"ns-intro" + (freshButton ? " ns-intro-chat" : "")}>
      <h1 class="ns-title">${t("new_session.home_title")}</h1>
      ${freshButton}
      ${welcome && html`<${HomeMark} />`}
      ${currentMode() === "advanced" && html`<p class="ns-lead">${t("new_session.chat_welcome")}</p>`}
      <${Help} topic="chat.welcome" />
    </div>
    ${limitBanner}
    ${welcome && !simpleMode && folderStart}
    ${welcome && !simpleMode && html`<${RecentConversations} recent=${recentRuns} simple=${false} />`}
    ${(conv.phase === "welcome" || conv.phase === "choose") && html`<p class=${currentMode() === "simple" ? "sr-only" : "muted small"} role="status" aria-live="polite">${status}</p>`}
    ${sessionBox}
    ${conv.phase !== "confirm" && html`<div class="ns-where" role="status" aria-label=${t("new_session.where")}>
      <span><strong>${t("new_session.where")}:</strong> ${project || t("new_session.no_office")}</span>
      ${folder && html`<span class="ns-where-separator" aria-hidden="true"></span>
      <span title=${folder.path}>${folderWhereText(folder)}</span>`}
      ${mock && html`<span class="ns-where-separator" aria-hidden="true"></span>
      <span>${t("new_session.test_run_no_cost")}</span>`}
    </div>`}
    ${welcome && followUpLine}
    ${welcome && simpleMode && html`<${WelcomeAfter} token=${token} disabled=${busy} onPick=${(starter) => { typing(starter.label); composer.current?.focus?.(); }}>
      ${folderStart}<${RecentConversations} recent=${recentRuns} simple=${true} /><//>`}
    ${mock && currentMode() === "advanced" && html`<p class="muted small ns-mock-note">${t("new_session.mock_note")}</p>`}
    ${catalogProblem}
    <${Messages} messages=${shownMessages} />
    ${decisions}
    ${notices}
    ${cloudAsk}
    ${secretAsk}
    ${conv.phase === "choose" && suggestions.length > 0 && html`<${Cards} items=${suggestions} source=${conv.source} disabled=${busy}
      canShowAll=${!conv.showAll && activeCatalog.entries.length > suggestions.length} onPick=${pick} onShowAll=${showAll} />`}
    ${steps}
    ${endLine}
  </div>`;
}
