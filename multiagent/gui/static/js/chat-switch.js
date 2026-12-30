// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// GUI5-T64: continuing an app chat with another app or model. The card that shows what the new app will receive, the rules of
// its state and the calls of a switch. Choosing sends nothing: only the card's button does. The screen (new-session.js) owns
// the state and the click gate; nothing is imported from there.
import { html, useEffect, useRef, useState } from "../vendor/htm-preact-standalone.module.js";
import { apiGet, apiPost } from "./api.js";
import { EXECUTOR_LAUNCH_EVENT, subscribe } from "./bus.js";
import { buildContextChoices, composeSeparateSwitch, composeSwitchPrompt, separateMax, splitLinkedTask, switchQuotaLine, tokensText,
  CONTEXT_SEPARATOR, LAUNCH_TASK_MAX } from "./chat-switch-model.js";
import { EffortControl } from "./effort-control.js";
import { Help, helpFor } from "./help.js";
import { TRACK_FINAL_STATES, chainRoundText, connectionPaused, effortLabel, executorOutcomeText, folderPermissionText, folderUnavailableText, followUpTurns,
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
// "" forgets it. `from` is the chat this one goes on from: the other ways on from it are conversations of their own from now on.
const conversationTitles = new Map();
const wentOnFrom = new Map();
export function rememberConversationTitle(id, title, from = "") {
  if (from) {
    for (const [other, old] of wentOnFrom) if (old === from) conversationTitles.delete(other);
    wentOnFrom.set(id, from);
  }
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

// The messages of a chat for reading: the person's, the app's answers and, as notes, the rounds its review asked for.
function previousMessages(data, link) {
  const turns = followUpTurns(data?.turns) || [{ role: "user", text: data?.request?.objective || "" },
    { role: "bot", outcome: "", summary: data?.latest_result?.summary || "" }];
  return turns.map((turn, index) => {
    if (turn.role === "bot") return { role: "bot", text: turn.summary || (turn.outcome && turn.outcome !== "submitted" ? executorOutcomeText(turn.outcome) : "") };
    const round = data?.chain ? chainRoundText(turn.text) : "";
    return { role: round ? "note" : "user", text: round || (index === 0 ? personMessage(turn.text, link) : turn.text) };
  }).filter((message) => message.text);
}

// Closed it reads nothing; the first opening reads the old chat once. One that could not be read is tried again at the next
// opening. The «?» is beside the <details>: inside it, a closed one would hide its explanation.
// UX-T36: `unfolded` begins open, for a chat that goes on in the same app: what came before is read and shown at once. `number` and
// `opening` (how that chat began) tell it apart from the other ones of the same block.
export function PreviousChatFold({ link, links, token, nameOf, unfolded = false, scope = "", number = 0, opening = "" }) {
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
    if (previousMessages(found, null).length > 0) { setData(found); return; }
    asked.current = false;
    setFailed(true);
  };
  useEffect(() => { if (unfolded) read(); }, [unfolded]);
  const messages = data ? previousMessages(data, links.find((item) => item.new_task_id === link.old_task_id)) : [];
  const name = t(count === 1 ? "chat_switch.before_summary_one" : "chat_switch.before_summary_other", { app, count });
  const title = (number ? number + ". " : "") + name + (opening ? " · " + opening : "");
  return html`<div class="ns-before">
    <details open=${unfolded} onToggle=${(event) => { if (event.currentTarget.open) read(); }}>
      <summary ...${helpFor("chat.switch_history", { scope })}>${title}</summary>
      <div class="ns-before-body">
        ${!data && !failed && html`<p class="ns-before-reading muted small" role="status">${t("panel.reading")}</p>`}
        ${failed && html`<p class="ns-before-failed" role="status">${t("chat_switch.reason_context_unreadable")}</p>`}
        ${messages.length > 0 && html`<div class="ns-before-list" role="group" aria-label=${title} tabindex="0">
          ${messages.map((message, index) => (message.role === "note" ? html`<p key=${index} class="ns-round-note muted small">${message.text}</p>`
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
// a read that failed is tried again at the next opening. UX-T36: `link.whole` is false when a full conversation left out something of
// the chats before it, and the heading says so; an older server does not say it.
export function SwitchMark({ link, task, model, simple, nameOf, token }) {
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
  const title = t("chat_switch.continued", { target: nameOf(link.new_executor_id, link.new_executor_label),
    what: t("chat_switch.what_" + (link.mode === "full" && link.whole === false ? "last" : ["summary", "full"].includes(link.mode) ? link.mode : "none")) });
  const tokens = context ? buildContextChoices({ context: { summary: { text: context } } }).choices[0].tokens : 0;
  const size = apart && context === null ? "" : tokensText(tokens);      // no figure for a text that was not read
  return html`<section class="ns-switch-mark" aria-label=${title}>
    ${simple ? html`<h3 class="ns-switch-mark-title">${title}</h3>` : html`<h4 class="ns-switch-mark-title">${title}</h4>`}
    ${link.old_wait === "stopped" && html`<p class="ns-switch-mark-wait">${t("chat_switch.wait_stopped_note")}</p>`}
    ${link.old_wait === "waiting" && html`<p class="ns-switch-mark-wait">${t("chat_switch.wait_kept_note")}</p>`}
    ${!simple && html`<p class="ns-switch-mark-facts muted small">${[t("new_session.model") + ": " + (model || t("new_session.chain_confirm_model_default")),
      size, link.task_sha256 ? "SHA-256: " + link.task_sha256.slice(0, 8) : ""].filter(Boolean).join(" · ")}</p>`}
    ${(apart || context) && html`<div class="ns-switch-mark-more">
      <button type="button" class="btn secondary" ...${helpFor("chat.switch_history", { scope: "mark" })} aria-expanded=${open ? "true" : "false"}
        aria-controls="ns-switch-sent" onClick=${toggle}>${t(open ? "chat_switch.hide_sent" : "chat_switch.show_sent")}</button>
      <${Help} topic="chat.switch_history" compact=${true} scope="mark" />
    </div>
    ${open && context === null && html`<p class="ns-switch-sent-state muted small" role="status">${t(failed ? "chat_switch.reason_context_unreadable" : "panel.reading")}</p>`}
    <div id="ns-switch-sent" class="ns-switch-sent ns-switch-exact" role="group" aria-label=${t("chat_switch.show_sent")} tabindex="0" hidden=${!open || context === null}>${context}</div>`}
  </section>`;
}

// In the old chat, which stays open for more: with whom it went on, and the way there.
export function ContinuedNote({ link, nameOf }) {
  return html`<div class="ns-continued notice" role="status">
    <p>${t("chat_switch.old_continued", { target: nameOf(link.new_executor_id, link.new_executor_label) })}</p>
    <a class="btn secondary" ...${helpFor("chat.switch_history", { scope: "next" })} href=${execThreadHref(link.new_task_id)}>${t("chat_switch.open_new")}</a>
    <${Help} topic="chat.switch_history" compact=${true} scope="next" />
  </div>`;
}
