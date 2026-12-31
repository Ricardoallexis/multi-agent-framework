// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// GUI5-T64: continuing an app chat with another app or model. The card that shows what the new app will receive, the rules of
// its state and the calls of a switch. Choosing sends nothing: only the card's button does. The screen (new-session.js) owns
// the state and the click gate; nothing is imported from there.
import { html, useEffect, useLayoutEffect, useRef, useState } from "../vendor/htm-preact-standalone.module.js";
import { apiGet, apiPost } from "./api.js";
import { EXECUTOR_LAUNCH_EVENT, subscribe } from "./bus.js";
import { buildContextChoices, composeSeparateSwitch, composeSwitchPrompt, earlierLinks, separateMax, splitLinkedTask, switchQuotaLine, tokensText,
  CONTEXT_SEPARATOR, LAUNCH_TASK_MAX } from "./chat-switch-model.js";
import { EffortControl } from "./effort-control.js";
import { Help, helpFor } from "./help.js";
import { TRACK_FINAL_STATES, chainRoundText, chatMessageSections, connectionPaused, effortLabel, executorOutcomeText, folderPermissionText, folderUnavailableText, followUpTurns,
  launchConfirmLines, launchConfirmReasons } from "./new-session-model.js";
import { execThreadHref } from "./route.js";
import { connectionReason, shownChoice } from "./model-picker-model.js";
import { relativeTime } from "./session-text.js";
import { t } from "./i18n.js";

// A new chat whose old one could not stop waiting says so once. The note is lost on a reload; the old row still says it waits.
const stopWaitingFailures = new Set();
export function rememberStopWaitingFailure(id) { stopWaitingFailures.add(id); }
export function consumeStopWaitingFailure(id) { return stopWaitingFailures.delete(id); }

// GUI5-T67: what the page knows of a new chat and the server cannot say yet: the app chosen for it, until it starts, and the
// message of a retry that found the first one already sent (the chat follows the first; the new text waits in its box).
const chosenApps = new Map();
export function rememberSwitchApp(id, app) { if (app) chosenApps.set(id, app); else chosenApps.delete(id); }
export const switchAppOf = (id) => chosenApps.get(id) || null;
const nameChosenApp = (link) => { const app = link.new_executor_id ? null : switchAppOf(link.new_task_id);
  return app ? { ...link, new_executor_id: app.id, new_executor_label: link.new_executor_label || app.label } : link; };
const unsentMessages = new Map();
export function rememberUnsentMessage(id, text) { unsentMessages.set(id, text); }
export function consumeUnsentMessage(id) { const text = unsentMessages.get(id) || ""; unsentMessages.delete(id); return text; }

// UX-T36: the title of the first chat of a conversation, for the chats that go on from it: the page already knows it when it goes on.
// "" forgets it. They only fill the wait for the links. With `goesOn` the chat has just gone on from another one, whose other ways on
// are conversations of their own from now on, so what the page knew before is forgotten.
const conversationTitles = new Map();
export function rememberConversationTitle(id, title, goesOn = false) {
  if (goesOn) conversationTitles.clear();
  conversationTitles.set(id, title);
}
export const conversationTitleOf = (id) => conversationTitles.get(id) || "";

export const saveSwitchLink = (path, token, body) => apiPost(path + "/continue-link", token, body);
// The server takes no empty model: without the field, it is the app's own.
export const switchContextPath = (path, { id, model }) => path + "/context?executor_id=" + encodeURIComponent(id)
  + (model ? "&model=" + encodeURIComponent(model) : "");
export const stopOldWait = (path, token, revision) =>
  apiPost(path + "/stop-waiting", token, { expected_revision: revision });

// The app's default model is "", null or no field at all: the three are the same choice.
export const sameSwitchChoice = (one, other) => (one?.executorId || "") === (other?.executorId || "")
  && (one?.model || "") === (other?.model || "");

export const BLOCKED_KEYS = { running: "chat_switch.blocked_running", chain_active: "chat_switch.blocked_chain" };

// --- the state of the card: { id, model, effort, message, seed, summary, edited, picked, mode, stopWait, context, folder,
// connection, reading, blocked, error, reread } ---

export const openSwitchCard = (target, message = "", kept = false) => ({ ...target, message, seed: message, kept, summary: "",
  edited: false, picked: "", mode: "none", stopWait: true, context: null, folder: null, connection: null, reading: true,
  blocked: "", error: "", reread: false, appsUnread: false });

export const switchCardTouched = (card) => card.message !== card.seed || card.edited || Boolean(card.picked);

const cardChoices = (card, context = card.context) => buildContextChoices({ context, message: card.message,
  editedSummary: card.edited ? card.summary : undefined });

// What was read joins the card as it is now, never as it was when the read began: the message, the edited summary and the
// option the person chose stay. A card that was closed meanwhile stays closed.
export function joinSwitchRead(card, read) {
  if (!card) return card;
  const next = { ...card, ...read, reading: false, summary: card.edited ? card.summary : read.context?.summary?.text || "" };
  const { choices, selected } = cardChoices(next);
  const chosen = choices.find((item) => item.id === card.picked);
  return { ...next, mode: chosen && !chosen.disabled ? card.picked : selected };
}

// Closing never loses the message: it goes to the box when the box takes it whole; if not, it waits for the next card of
// this chat (`kept`). `request` is a text for the box that must not replace what was there («Ask for a better summary»).
export function closedSwitchText(card, { box = "", takes = false, max = 0, request = "" } = {}) {
  const text = card?.message || "";
  const own = Boolean(box.trim()) && box !== card?.seed && box !== text && box !== request;   // written in the box, not in the card
  if (request) return { box: request, kept: [text, own ? box : ""].filter((item) => item.trim()).join("\n\n") };
  if (!text.trim() || text === box) return { box, kept: "" };
  if (text === card.seed && !card.kept) return { box, kept: "" };   // as it came: it is still where it was
  return takes && !own && text.length <= max ? { box: text, kept: "" } : { box, kept: text };
}

// GUI5-T67: with a server that takes the context apart, the message and the context are two texts with a limit each. With
// «Nothing», and with an older server, it is one text (GUI5-T64).
export function switchText(card) {
  const contextText = card.mode === "summary" ? card.summary : card.context?.full?.text || "";
  const maxContext = card.mode === "none" ? 0 : separateMax(card.context);
  return maxContext ? composeSeparateSwitch({ message: card.message, contextText, maxContext })
    : composeSwitchPrompt({ message: card.message, mode: card.mode, contextText });
}

const folderClosed = (folder) => Boolean(folder) && (folder.available === false || folder.unknown || folder.removed);

// UX-T34: an app that is turned off or waits for its quota would refuse the message, so the card says it instead of sending.
const appStopped = (row) => Boolean(row) && (row.enabled === false || connectionPaused(row));

export function switchCanSend(card) {
  if (!card || card.reading || card.blocked || !card.context?.revision || !card.message.trim() || folderClosed(card.folder)) return false;
  if (appStopped(card.connection)) return false;
  if (card.id === "copilot_cli" && !card.model) return false;   // Copilot always needs a model
  const sent = switchText(card);
  return !sent.exceeds && !sent.contextEmpty && !cardChoices(card).choices.find((item) => item.id === card.mode)?.disabled;
}

// UX-T34: whether a message may go on without showing this card: the app was read a moment ago and it can start.
export const switchAppReady = (card) => !card.appsUnread && card.connection?.available === true && card.connection.enabled !== false;

export const switchReasons = (card, choice = null) =>
  launchConfirmReasons({ folder: card.folder, connection: card.connection, choice });

// The launch of the new chat. Its POST may last the whole work of the app, so the new task is read meanwhile: the first sign
// that the app works (or the POST's answer) closes the old wait once, if the person asked for it, and gives the new chat. It
// needs no screen: when the person leaves, this goes on until the app works, the launch is refused or the new chat ends. A lost
// connection refuses nothing: `settle(failure)` gives the status of the task if it exists after all (GUI5-T67: with the reads of
// GUI5-T73), and its chat opens, because another try would launch the same work twice.
export function launchSwitch({ newId, launch, read, settle, stopWaiting = null, intervalMs }) {
  return new Promise((resolve, reject) => {
    let over = false;
    let timer = null;
    const end = () => { over = true; clearInterval(timer); };
    const works = (status) => ["running", "submitted"].includes(status?.task?.state);
    const arrive = async (id, status) => {
      if (over) return;
      end();
      if (stopWaiting && works(status)) {
        try { await stopWaiting(); } catch (_) { rememberStopWaitingFailure(id); }
      }
      resolve(id);
    };
    timer = setInterval(() => read().then((status) => {
      if (works(status)) arrive(newId, status);
      else if (TRACK_FINAL_STATES.includes(status?.task?.state)) clearInterval(timer);   // it ended without working: the POST tells why
    }, () => {}), intervalMs);                                                            // a 404: the task does not exist yet
    launch().then((result) => arrive(result.task_id || newId, result.status),
      async (failure) => {
        if (over) return;
        clearInterval(timer);
        const status = await settle(failure).catch(() => null);
        if (status) arrive(newId, status);
        else if (!over) { end(); reject(failure); }
      });
  });
}

// --- the card ---

const leftOut = (value) => Object.values(value || {}).some((item) => (Array.isArray(item) ? item.length > 0 : Boolean(item)));

function folderText(folder) {
  if (!folder) return t("new_session.folder_executor_none");
  if (folder.removed) return t("new_session.folder_error_missing");
  if (folder.unknown) return t("new_session.chain_confirm_folder_failed");
  if (folder.available === false) return folder.note || folderUnavailableText(folder);
  return `${folder.name || folder.path} (${folderPermissionText(folder)})`;
}

// `onChange` takes the fields that change; `stopReview` is the screen's own «Stop» of a review chain. In simple mode a model is
// named only when it is what changes (the same app). UX-T33: `levels` is { efforts, note } of the card's model and `onEffort` takes the
// level the person picks here, which the screen remembers for everything.
export function ChatSwitchCard({ card, source, target, sameApp, sameModel = false, simple, choice = null, busy, stopReview = null, levels = null,
  onChange, onEffort = null, onSend, onClose, onReread, onBetterSummary = null, titleRef, onKeyDown }) {
  const { context, folder, connection, mode } = card;
  const ran = shownChoice(card.id, card.model, card.effort);
  const options = cardChoices(card);
  const sent = switchText(card);
  const apart = separateMax(context) > 0;          // GUI5-T67: each text has its own count
  const quota = switchQuotaLine(connection, Date.now(), relativeTime, card.model);
  const reasons = launchConfirmLines(switchReasons(card, choice), { folder, connection, app: target });
  const title = t(sameApp && !sameModel ? "chat_switch.card_title_model" : "chat_switch.card_title", { target });
  const problem = card.blocked ? t(BLOCKED_KEYS[card.blocked]) : card.error
    || (context && context.can_switch?.reason === "data_not_allowed" ? t("chat_switch.reason_data_not_allowed")
      : context && !context.summary && !context.full ? t("chat_switch.reason_context_unreadable")
      : context && card.appsUnread ? t("chat_switch.apps_unread", { target })
      : appStopped(connection) ? t("chat_switch.app_stopped", { target, reason: connectionReason(connection) }) : "");
  const again = !card.reading && !busy && (card.blocked || card.reread || context?.unread || card.appsUnread || appStopped(connection) || folderClosed(folder));
  return html`<section class="ns-switch-card panel" aria-label=${title}
    aria-busy=${busy || card.reading ? "true" : "false"} onKeyDown=${onKeyDown}>
    <h4 class="ns-switch-title" tabindex="-1" ref=${titleRef}>${title}</h4>
    <p>${t(sameModel ? "chat_switch.honest_same" : sameApp ? "chat_switch.honest_model" : "chat_switch.honest_app", { source, target })}</p>
    ${card.reading && html`<p class="ns-switch-reading muted small" role="status">${t("panel.reading")}</p>`}
    ${context && html`<fieldset class="ns-switch-options" disabled=${busy} ...${helpFor("chat.switch_context")}>
      <legend>${t("chat_switch.choice_legend", { target })}</legend>
      ${options.choices.map((item) => html`<label key=${item.id} class="ns-executor-choice ns-switch-option">
        <input type="radio" name="ns-switch-context" value=${item.id} checked=${mode === item.id}
          disabled=${busy || item.disabled} ...${helpFor("chat.switch_context")}
          onChange=${() => onChange({ mode: item.id, picked: item.id })} />
        <span><strong>${t("chat_switch.opt_" + item.id)}</strong>${item.id === options.selected && html` <em>${t("chat_switch.recommended")}</em>`}
          <small>${[t("chat_switch.opt_" + item.id + "_desc"), !item.disabled || item.tokens ? tokensText(item.tokens) : "",
            item.id === "full" && options.comparison ? t("chat_switch.times_more", { times: options.comparison }) : ""].filter(Boolean).join(" · ")}</small>
          ${item.reason && html`<small class="ns-switch-reason">${t("chat_switch.reason_" + item.reason)}</small>`}</span>
      </label>`)}
      <${Help} topic="chat.switch_context" compact=${true} />
    </fieldset>`}
    ${context && mode !== "none" && html`<div class="ns-switch-preview">
      <label for="ns-switch-preview">${t(mode === "summary" ? "chat_switch.preview_edit" : "chat_switch.preview_read")}</label>
      <textarea id="ns-switch-preview" value=${mode === "summary" ? card.summary : context.full?.text || ""} readOnly=${mode !== "summary"}
        disabled=${busy} ...${helpFor("chat.switch_context")}
        onInput=${(event) => { if (mode === "summary") onChange({ summary: event.target.value, edited: true, picked: "summary" }); }}></textarea>
    </div>`}
    ${context?.masked > 0 && html`<p class="ns-switch-masked" role="status">${t(context.masked === 1 ? "chat_switch.masked_one" : "chat_switch.masked_other", { count: context.masked })}</p>`}
    ${mode === "summary" && leftOut(context?.summary?.left_out) && html`<p>${t("chat_switch.left_out")}</p>`}
    ${mode === "full" && context?.full?.whole === false && html`<p>${t("chat_switch.earlier_left_out")}</p>`}
    ${!simple && mode === "summary" && onBetterSummary && html`<button type="button" class="btn secondary" disabled=${busy} ...${helpFor("chat.switch")}
      onClick=${onBetterSummary}>${t("chat_switch.better_summary", { source })}</button>`}
    ${context?.hold && html`<fieldset class="ns-switch-wait" disabled=${busy} ...${helpFor("chat.switch")}>
      <legend>${t("chat_switch.wait_question", { source })}</legend>
      ${[["wait_stop", true], ["wait_keep", false]].map(([id, value]) => html`<label key=${id} class="ns-executor-choice ns-switch-option">
        <input type="radio" name="ns-switch-wait" value=${id} checked=${card.stopWait === value} disabled=${busy} ...${helpFor("chat.switch")}
          onChange=${() => onChange({ stopWait: value })} />
        <span><strong>${t("chat_switch." + id)}</strong> <small>${t("chat_switch." + id + "_desc")}</small></span></label>`)}
    </fieldset>`}
    <div class="ns-switch-message"><label for="ns-switch-message">${t("chat_switch.ask_label")}</label>
      <textarea id="ns-switch-message" value=${card.message} disabled=${busy} ...${helpFor("chat.switch")}
        onInput=${(event) => onChange({ message: event.target.value })}></textarea></div>
    ${levels?.efforts.length > 0 && html`<${EffortControl} id="ns-switch-effort" efforts=${levels.efforts} note=${levels.note} disabled=${busy}
      help=${helpFor("chat.switch")} onChoose=${onEffort} />`}
    ${context && html`<dl class="ns-answers ns-switch-facts">
      <div class="ns-answer"><dt>${t("chat_switch.preview_read")}</dt><dd class="ns-switch-exact" tabindex="0">${sent.text}</dd></div>
      ${sent.separate && html`<div class="ns-answer"><dt>${t("chat_switch.opt_" + mode)}</dt>
        <dd class="ns-switch-exact ns-switch-exact-context" tabindex="0">${sent.contextText}</dd></div>`}
      ${(sameApp || !simple) && html`<div class="ns-answer ns-switch-model"><dt>${t("new_session.model")}</dt><dd>${[
        ran.model || t("new_session.chain_confirm_model_default"), ran.effort ? effortLabel(ran.effort) : ""].filter(Boolean).join(" · ")}</dd></div>`}
      <div class="ns-answer ns-switch-quota"><dt>${t("new_session.remaining_quota")}</dt>${quota.lines.map((line) => html`<dd key=${line}>${line}</dd>`)}
        ${quota.age && html`<dd class="muted small">${quota.age}</dd>`}</div>
      <div class="ns-answer ns-switch-folder"><dt>${t("new_session.folder")}</dt><dd>${folderText(folder)}</dd></div>
    </dl>
    <p class="muted small" aria-live="polite">${tokensText(options.choices.find((item) => item.id === mode)?.tokens)} ${t("chat_switch.tokens_note")}</p>`}
    ${reasons.length > 0 && html`<ul class="ns-confirm-reasons">${reasons.map((line) => html`<li key=${line}>${line}</li>`)}</ul>`}
    ${!apart && sent.exceeds && html`<p class="message error" role="alert">${t("chat_switch.too_long_together", { used: sent.chars, max: LAUNCH_TASK_MAX })}</p>`}
    ${apart && sent.messageChars > LAUNCH_TASK_MAX && html`<p class="message error" role="alert">${t("chat_switch.too_long_message", { used: sent.messageChars, max: LAUNCH_TASK_MAX })}</p>`}
    ${sent.contextTooLong && html`<p class="message error" role="alert">${t("chat_switch.too_long_context", { used: sent.contextChars, max: separateMax(context) })}</p>`}
    ${sent.contextEmpty && html`<p class="message error" role="alert">${t("chat_switch.empty_context")}</p>`}
    ${problem && !card.reading && html`<p class="ns-switch-problem message error" role="alert">${problem}</p>`}
    ${!card.reading && stopReview}
    ${again && html`<button type="button" class="btn secondary" ...${helpFor("chat.switch")}
      onClick=${onReread}>${t("chat_switch.reread")}</button>`}
    <div class="ns-switch-actions"><button type="button" class="btn" disabled=${busy || !switchCanSend(card)} ...${helpFor("chat.switch")}
      onClick=${onSend}>${busy ? t("new_session.launching") : t("chat_switch.send_to", { target })}</button>
      <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("chat.switch")}
        onClick=${onClose}>${t("chat_switch.keep_current", { source })}</button></div>
    <${Help} topic="chat.switch" compact=${true} />
  </section>`;
}

// --- GUI5-T65: two linked chats, as the server keeps their links ---
// The new chat shows, folded, the chat it comes from, a heading for the change and the exact context its app received; the old
// one says with whom it went on. Nothing here is guessed from the texts or kept by the page, so a reload shows the same.

const LAUNCH_PATH = "/gui/api/executors/launch/";
const LINKS_PATH = "/gui/api/executors/launch-links?limit=200";   // the most the server gives: an old chat is not in the first ones

// Reads the links for `chatId` now, and again when the page hears of a launch those links do not name yet: a send that was
// still open when the person left and came back. No timer. `apply(links)` takes the list, the newest first; `apply(null)` says
// that nothing could be read (nobody is told). An answer older than the last one shown is dropped. Returns what ends it.
export function followChatLinks(chatId, token, apply) {
  let over = false;
  let asked = 0;
  let shown = 0;
  let named = [];
  const read = () => {
    const turn = asked += 1;
    apiGet(LINKS_PATH, token).then((data) => {
      if (over || turn < shown) return;
      shown = turn;
      const links = (Array.isArray(data?.links) ? data.links : []).filter((link) => link?.old_task_id && link.new_task_id).map(nameChosenApp);
      // GUI5-T67: a context sent apart has its link before the app starts. Such a link does not name its app yet, so the next
      // notice of that chat reads the links again.
      named = links.filter((link) => link.old_task_id === chatId && link.started !== false).map((link) => link.new_task_id);
      apply(links);
    }, () => { if (!over && !shown) apply(null); });
  };
  const off = subscribe((event) => {
    if (event.type === EXECUTOR_LAUNCH_EVENT && event.task_id && event.task_id !== chatId && !named.includes(event.task_id)) read();
  });
  read();
  return () => { over = true; off(); };
}

// What the person wrote in the first message of a linked chat. While the links are being read (`reading`) the context is not
// drawn as the person's words; without a link, or with a context that was sent apart, the text is the person's, whole.
export const personMessage = (text, link, reading = false) => (link ? link.separate ? text : splitLinkedTask(text, link).message
  : reading ? String(text ?? "").split(CONTEXT_SEPARATOR)[0] : text);

// UX-T43: the chats that are one thread with `chatId`: the ones before it, back to the first, while the same app goes on. `joined` are
// their links, oldest first. `opening` is the link that began the thread from another app, or from nothing: it keeps its block, and
// `older` are the chats before that one. `appId` is the app of `chatId`: a link does not name it until that chat starts.
export function chatThread(links, chatId, appId = "") {
  const joined = [];
  const seen = new Set([chatId]);
  const back = (id) => (Array.isArray(links) ? links : []).find((link) => link.new_task_id === id) || null;
  let app = appId;
  let link = back(chatId);
  while (link && link.mode !== "none" && link.old_executor_id && link.old_executor_id === (link.new_executor_id || app)) {
    if (seen.has(link.old_task_id)) return { joined, opening: null, older: [] };      // chats linked in a circle have no first one
    seen.add(link.old_task_id);
    joined.unshift(link);
    app = link.old_executor_id;
    link = back(link.old_task_id);
  }
  return { joined, opening: link, older: link ? earlierLinks(links, link.new_task_id).slice(0, -1) : [] };
}

// UX-T43: how the attempts of a chat that left no answer ended, each one with its place among the messages. The place comes from its
// date: a chat that goes on after a stop may use the same number again. `current` is the chat on the screen, where the line of its state
// tells the last one until the app works again. What the record does not say gets no line, and neither does an attempt that did not begin.
// Nobody is named: the attempt is also cancelled when the program closes.
const NOT_BEGUN = ["launch_refused: quota_below_launch_floor", "not_started: quota under the pause floor"];
const NO_ANSWER = ["timeout", "quota_exhausted", "permission_blocked", "blocked_open_session"];
function endText({ outcome, failure_kind: failure, notes }) {
  if (Array.isArray(notes) && notes.some((note) => NOT_BEGUN.includes(note))) return "";
  if (outcome === "failed" || (outcome === "cancelled" && failure)) return t("chat_switch.answer_failed");
  if (outcome === "cancelled") return t("chat_switch.answer_stopped");
  return NO_ANSWER.includes(outcome) ? t("chat_switch.no_answer", { reason: executorOutcomeText(outcome) }) : "";
}
export function attemptEnds(data, current = false) {
  const turns = (Array.isArray(data?.turns) ? data.turns : []).filter((turn) => turn && (turn.by === "person" || turn.by === "app"));
  const attempts = Array.isArray(data?.task?.attempts) ? data.task.attempts : [];
  const told = current && ["paused", "failed", "cancelled"].includes(data.task.state) ? attempts.length - 1 : -1;
  const ends = [];
  attempts.forEach((attempt, index) => {
    const when = Date.parse(attempt?.created_at);
    const text = index === told || !Number.isFinite(when) ? "" : endText(attempt);
    if (!text) return;
    const next = turns.findIndex((turn) => Date.parse(turn.at) > when);
    const at = Math.max(1, next < 0 ? turns.length : next);             // never before the message it was for
    if (ends[ends.length - 1]?.at !== at || ends[ends.length - 1].text !== text) ends.push({ at, text });      // once for each try in a row
  });
  return ends;
}

// The messages of a chat for reading: the person's, the app's answers and, as notes, the rounds its review asked for. UX-T43: and where
// an answer was stopped or failed.
function previousMessages(data, link) {
  const turns = followUpTurns(data?.turns) || [{ role: "user", text: data?.request?.objective || "" },
    { role: "bot", outcome: "", summary: data?.latest_result?.summary || "" }];
  const ends = attemptEnds(data);
  const endsAt = (last, index) => ends.filter((end) => (last ? end.at >= index : end.at === index)).map((end) => ({ role: "note", end: true, text: end.text }));
  return turns.flatMap((turn, index) => {
    const before = endsAt(false, index);
    if (turn.role === "bot") return [...before, { role: "bot", text: turn.summary || (turn.outcome && turn.outcome !== "submitted" ? executorOutcomeText(turn.outcome) : "") }];
    const round = data?.chain ? chainRoundText(turn.text) : "";
    return [...before, { role: round ? "note" : "user", text: round || (index === 0 ? personMessage(turn.text, link) : turn.text) }];
  }).concat(endsAt(true, turns.length)).filter((message) => message.text);
}
// A chat was read when it has a message: the lines of its attempts alone say nothing of it.
const wasRead = (data) => previousMessages(data, null).some((message) => !message.end);
const noteClass = (message) => "ns-round-note muted small" + (message.end ? " ns-answer-end" : "");

// Closed it reads nothing; the first opening reads the old chat once. One that could not be read is tried again at the next
// opening. The «?» is beside the <details>: inside it, a closed one would hide its explanation.
// UX-T36: `number` and `opening` (how that chat began) tell it apart from the other ones of the same block. UX-T43: a chat of the same app
// has no block (JoinedChats).
export function PreviousChatFold({ link, links, token, nameOf, scope = "", number = 0, opening = "" }) {
  const [data, setData] = useState(null);
  const [failed, setFailed] = useState(false);
  const asked = useRef(false);
  const alive = useRef(true);
  useEffect(() => () => { alive.current = false; }, []);
  const app = nameOf(link.old_executor_id, link.old_executor_label);
  const count = link.old_turns_count;
  const read = async () => {
    if (asked.current) return;
    asked.current = true;
    setFailed(false);
    const found = await apiGet(LAUNCH_PATH + encodeURIComponent(link.old_task_id), token).catch(() => null);
    if (!alive.current) return;
    if (wasRead(found)) { setData(found); return; }
    asked.current = false;
    setFailed(true);
  };
  const messages = data ? previousMessages(data, links.find((item) => item.new_task_id === link.old_task_id)) : [];
  const name = t(count === 1 ? "chat_switch.before_summary_one" : "chat_switch.before_summary_other", { app, count });
  const title = (number ? number + ". " : "") + name + (opening ? " · " + opening : "");
  return html`<div class="ns-before">
    <details onToggle=${(event) => { if (event.currentTarget.open) read(); }}>
      <summary ...${helpFor("chat.switch_history", { scope })}>${title}</summary>
      <div class="ns-before-body">
        ${!data && !failed && html`<p class="ns-before-reading muted small" role="status">${t("panel.reading")}</p>`}
        ${failed && html`<p class="ns-before-failed" role="status">${t("chat_switch.reason_context_unreadable")}</p>`}
        ${messages.length > 0 && html`<div class="ns-before-list" role="group" aria-label=${title} tabindex="0">
          ${messages.map((message, index) => (message.role === "note" ? html`<p key=${index} class=${noteClass(message)}>${message.text}</p>`
            : html`<div key=${index} class=${"ns-msg ns-" + message.role}><span class="sr-only">${message.role === "user"
              ? t("new_session.you_prefix") : app + ": "}</span>${message.text}</div>`))}
        </div>`}
        <a class="btn secondary" ...${helpFor("chat.switch_history", { scope })} href=${execThreadHref(link.old_task_id)}>${t("chat_switch.cleared_open_old")}</a>
      </div>
    </details>
    <${Help} topic="chat.switch_history" compact=${true} scope=${scope} />
  </div>`;
}

// UX-T36: the chats before the one just before, when they are two or more: one closed block with the block of each one, oldest first.
// Closed it reads nothing, and neither does opening it: each chat is read when its own block opens.
export function EarlierChats({ chats, links, token, nameOf }) {
  return html`<div class="ns-before ns-before-earlier">
    <details>
      <summary ...${helpFor("chat.switch_history", { scope: "earlier" })}>${t("chat_switch.earlier_chats", { count: chats.length })}</summary>
      <div class="ns-before-body">${chats.map((link, index) => html`<${PreviousChatFold} key=${link.old_task_id} link=${link} links=${links}
        token=${token} nameOf=${nameOf} scope=${link.old_task_id} number=${index + 1} opening=${link.old_title} />`)}</div>
    </details>
    <${Help} topic="chat.switch_history" compact=${true} scope="earlier" />
  </div>`;
}

// `task` is the whole first text of the new chat: what the button shows is cut from it, never written again. GUI5-T67: a context
// sent apart is not in that text: the server gives it back as it was sent. It is read once, the first time the button opens it;
// a read that failed is tried again at the next opening. UX-T43: the heading of a change of app and the thread of one app show it alike;
// `scope` and `id` tell them apart, and `children` go beside the button.
function SentContext({ link, task, model, simple, token, scope, id, children }) {
  const [open, setOpen] = useState(false);
  const [received, setReceived] = useState(null);
  const [failed, setFailed] = useState(false);
  const asked = useRef(false);
  const alive = useRef(true);
  useEffect(() => () => { alive.current = false; }, []);
  const apart = link.separate === true;
  const context = apart ? received : splitLinkedTask(task, link).context;
  const toggle = async () => {
    setOpen(!open);
    if (open || !apart || asked.current) return;
    asked.current = true;
    setFailed(false);
    const found = await apiGet(LAUNCH_PATH + encodeURIComponent(link.new_task_id) + "/sent-context", token).catch(() => null);
    if (!alive.current) return;
    if (typeof found?.text === "string") { setReceived(found.text); return; }
    asked.current = false;
    setFailed(true);
  };
  const tokens = context ? buildContextChoices({ context: { summary: { text: context } } }).choices[0].tokens : 0;
  const size = apart && context === null ? "" : tokensText(tokens);      // no figure for a text that was not read
  return html`${!simple && html`<p class="ns-switch-mark-facts muted small">${[t("new_session.model") + ": " + (model || t("new_session.chain_confirm_model_default")),
      size, link.task_sha256 ? "SHA-256: " + link.task_sha256.slice(0, 8) : ""].filter(Boolean).join(" · ")}</p>`}
    ${(apart || context) && html`<div class="ns-switch-mark-more">
      <button type="button" class="btn secondary" ...${helpFor("chat.switch_history", { scope })} aria-expanded=${open ? "true" : "false"}
        aria-controls=${id} onClick=${toggle}>${t(open ? "chat_switch.hide_sent" : "chat_switch.show_sent")}</button>
      ${children}
    </div>
    ${open && context === null && html`<p class="ns-switch-sent-state muted small" role="status">${t(failed ? "chat_switch.reason_context_unreadable" : "panel.reading")}</p>`}
    <div id=${id} class="ns-switch-sent ns-switch-exact" role="group" aria-label=${t("chat_switch.show_sent")} tabindex="0" hidden=${!open || context === null}>${context}</div>`}`;
}

const WAIT_NOTES = { stopped: "chat_switch.wait_stopped_note", waiting: "chat_switch.wait_kept_note" };

// The heading of the change of app. UX-T36: `link.whole` is false when a full conversation left out something of the chats before it, and
// the heading says so; an older server does not say it.
export function SwitchMark({ link, task, model, simple, nameOf, token }) {
  const title = t("chat_switch.continued", { target: nameOf(link.new_executor_id, link.new_executor_label),
    what: t("chat_switch.what_" + (link.mode === "full" && link.whole === false ? "last" : ["summary", "full"].includes(link.mode) ? link.mode : "none")) });
  return html`<section class="ns-switch-mark" aria-label=${title}>
    ${simple ? html`<h3 class="ns-switch-mark-title">${title}</h3>` : html`<h4 class="ns-switch-mark-title">${title}</h4>`}
    ${WAIT_NOTES[link.old_wait] && html`<p class="ns-switch-mark-wait">${t(WAIT_NOTES[link.old_wait])}</p>`}
    <${SentContext} link=${link} task=${task} model=${model} simple=${simple} token=${token} scope="mark" id="ns-switch-sent">
      <${Help} topic="chat.switch_history" compact=${true} scope="mark" />
    <//>
  </section>`;
}

// --- UX-T43: the chats before this one with the same app, in the same thread ---

const JOINED_SHOWN = 5;      // the newest ones; the others wait behind a button and are read when it opens
const SCROLL_KEYS = ["ArrowUp", "ArrowDown", "PageUp", "PageDown", "Home", "End", " ", "Tab"];
const firstText = (data) => data?.turns?.[0]?.text || data?.request?.objective || "";

// Between two chats of one thread: what became of a wait, a line when the app did not receive everything, and, folded, what it received
// with the way to the chat before. The «?» is beside the <details>, as above.
function JoinedStep({ link, task, model, simple, nameOf, token }) {
  const app = nameOf(link.new_executor_id || link.old_executor_id, link.new_executor_label || link.old_executor_label);
  const scope = "after-" + link.old_task_id;
  const received = link.mode === "summary" ? "chat_switch.joined_summary" : link.mode === "full" && link.whole === false ? "chat_switch.joined_part" : "";
  return html`<div class="ns-joined-step">
    ${WAIT_NOTES[link.old_wait] && html`<p class="ns-round-note muted small">${t(WAIT_NOTES[link.old_wait])}</p>`}
    ${received && html`<p class="ns-round-note muted small">${t(received, { app })}</p>`}
    <details>
      <summary ...${helpFor("chat.switch_history", { scope })}>${t("chat_switch.joined_received", { app })}</summary>
      <div class="ns-joined-sent">
        <${SentContext} link=${link} task=${task} model=${model} simple=${simple} token=${token} scope=${scope} id=${"ns-switch-sent-" + link.new_task_id} />
        <a class="btn secondary" ...${helpFor("chat.switch_history", { scope })} href=${execThreadHref(link.old_task_id)}>${t("chat_switch.cleared_open_old")}</a>
      </div>
    </details>
    <${Help} topic="chat.switch_history" compact=${true} scope=${scope} />
  </div>`;
}

// `thread` is what chatThread found, `task` and `model` are the ones of the chat on the screen. The chats stand before its messages, in the
// same log, so a screen reader finds them in order; reading them again is no news (`aria-live="off"`). The page opens where the chat on the
// screen begins, as before: once what comes before it is drawn it is brought back into view, unless the person already moved.
export function JoinedChats({ chatId, thread, links, token, nameOf, simple, task, model }) {
  const { joined, opening } = thread;
  const [chats, setChats] = useState({});      // by id: { data, failed, reading }
  const [all, setAll] = useState(null);        // null: the oldest ones were not asked for
  const asked = useRef(new Set());
  const alive = useRef(true);
  const nodes = useRef({});
  const toFocus = useRef("");
  const moved = useRef(false);
  const end = useRef(null);
  useEffect(() => () => { alive.current = false; }, []);
  const cut = Math.max(0, joined.length - JOINED_SHOWN);
  const shown = joined.slice(all === null ? cut : 0);
  const put = (id, value) => setChats((before) => ({ ...before, [id]: { ...before[id], ...value } }));
  const read = async (id) => {
    if (asked.current.has(id)) return;
    asked.current.add(id);
    put(id, { reading: true });
    const found = await apiGet(LAUNCH_PATH + encodeURIComponent(id), token).catch(() => null);
    if (!alive.current) return;
    const good = wasRead(found);
    if (!good) asked.current.delete(id);
    else if (nodes.current["retry:" + id] && nodes.current["retry:" + id] === document.activeElement) toFocus.current = id;      // its button goes away
    put(id, good ? { data: found, reading: false, failed: false } : { reading: false, failed: true });
  };
  useEffect(() => { shown.forEach((link) => read(link.old_task_id)); }, [shown.map((link) => link.old_task_id).join(" ")]);
  useEffect(() => {
    moved.current = false;
    if (typeof window === "undefined" || typeof window.addEventListener !== "function") return undefined;
    const move = (event) => { if (event.type !== "keydown" || SCROLL_KEYS.includes(event.key)) moved.current = true; };
    const kinds = ["wheel", "touchmove", "pointerdown", "keydown"];
    kinds.forEach((kind) => window.addEventListener(kind, move, { passive: true }));
    return () => kinds.forEach((kind) => window.removeEventListener(kind, move));
  }, [chatId]);
  useLayoutEffect(() => {
    const from = nodes.current["chat:" + toFocus.current];
    toFocus.current = "";
    if (from) from.focus?.({ preventScroll: true });
    const top = end.current?.getBoundingClientRect?.().top;
    if (!moved.current && Number.isFinite(top) && (top < 0 || top > window.innerHeight / 2)) end.current.scrollIntoView({ block: "start" });
  }, [chats, chatId]);
  const waiting = shown.find((link) => !chats[link.old_task_id]?.data && !chats[link.old_task_id]?.failed);
  const drawChat = (link, index) => {
    const id = link.old_task_id;
    const { data, failed, reading } = chats[id] || {};
    const app = nameOf(link.old_executor_id, link.old_executor_label);
    const label = t(link.old_turns_count === 1 ? "chat_switch.before_summary_one" : "chat_switch.before_summary_other", { app, count: link.old_turns_count });
    const rows = data ? chatMessageSections(previousMessages(data, links.find((item) => item.new_task_id === id))
      .map((message) => (message.role === "bot" ? { ...message, appId: link.old_executor_id, appName: app } : message))) : [];
    const next = index + 1 < joined.length ? chats[joined[index + 1].old_task_id]?.data : null;
    return html`<div class="ns-joined-chat" key=${id} role="group" aria-label=${label} tabindex="-1" ref=${(node) => { nodes.current["chat:" + id] = node; }}>
      ${index === 0 && opening && data && html`<${SwitchMark} link=${opening} task=${firstText(data)} model=${data.request?.model} simple=${simple} nameOf=${nameOf} token=${token} />`}
      ${link === waiting && html`<p class="ns-before-reading muted small" role="status">${t("panel.reading")}</p>`}
      ${failed && html`<div class="ns-joined-failed">
        <p class="ns-before-failed" role="status">${t(reading ? "panel.reading" : "chat_switch.reason_context_unreadable")}</p>
        <button type="button" class="btn secondary" ...${helpFor("chat.switch_history", { scope: "after-" + id })} ref=${(node) => { nodes.current["retry:" + id] = node; }}
          onClick=${() => read(id)}>${t("chat_switch.reread")}</button>
      </div>`}
      ${rows.map((message, place) => (message.role === "note" ? html`<p key=${place} class=${noteClass(message)}>${message.text}</p>`
        : html`${message.showName && html`<span class="ns-speaker" data-app=${message.colorKey}>${message.appName}</span>`}
          <div key=${place} class=${"ns-msg ns-" + message.role} data-app=${message.role === "user" ? null : message.colorKey}><span class="sr-only">${message.role === "user"
            ? t("new_session.you_prefix") : message.showName ? "" : app + ": "}</span>${message.text}</div>`))}
      ${(data || failed) && html`<${JoinedStep} link=${link} task=${index + 1 < joined.length ? firstText(next) : task} model=${index + 1 < joined.length ? next?.request?.model : model}
        simple=${simple} nameOf=${nameOf} token=${token} />`}
    </div>`;
  };
  return html`<div class="ns-joined" aria-live="off">
    ${cut > 0 && html`<button type="button" class="btn secondary" ...${helpFor("chat.switch_history", { scope: "joined" })} aria-expanded=${all ? "true" : "false"}
      aria-controls="ns-joined-older" onClick=${() => { moved.current = true; setAll(!all); }}>${t(all ? "chat_switch.earlier_hide" : "chat_switch.earlier_show")}</button>
    <${Help} topic="chat.switch_history" compact=${true} scope="joined" />`}
    ${cut > 0 && html`<div id="ns-joined-older" class="ns-joined-older" hidden=${!all}>${all !== null && joined.slice(0, cut).map(drawChat)}</div>`}
    ${joined.slice(cut).map((link, index) => drawChat(link, cut + index))}
    <div class="ns-joined-end" ref=${end}></div>
  </div>`;
}

// In the old chat, which stays open for more: with whom it went on, and the way there.
export function ContinuedNote({ link, nameOf }) {
  return html`<div class="ns-continued notice" role="status">
    <p>${t("chat_switch.old_continued", { target: nameOf(link.new_executor_id, link.new_executor_label) })}</p>
    <a class="btn secondary" ...${helpFor("chat.switch_history", { scope: "next" })} href=${execThreadHref(link.new_task_id)}>${t("chat_switch.open_new")}</a>
    <${Help} topic="chat.switch_history" compact=${true} scope="next" />
  </div>`;
}
