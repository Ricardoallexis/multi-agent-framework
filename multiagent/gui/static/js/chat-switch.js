// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// GUI5-T64: continuing an app chat with another app or model. The card that shows what the new app will receive, the rules of
// its state and the calls of a switch. Choosing sends nothing: only the card's button does. The screen (new-session.js) owns
// the state and the click gate; nothing is imported from there.
import { html } from "../vendor/htm-preact-standalone.module.js";
import { apiPost } from "./api.js";
import { buildContextChoices, composeSwitchPrompt, switchQuotaLine, tokensText, LAUNCH_TASK_MAX } from "./chat-switch-model.js";
import { Help, helpFor } from "./help.js";
import { TRACK_FINAL_STATES, effortLabel, folderPermissionText, folderUnavailableText, launchConfirmLines,
  launchConfirmReasons } from "./new-session-model.js";
import { relativeTime } from "./session-text.js";
import { t } from "./i18n.js";

// A new chat whose old one could not stop waiting says so once. The note is lost on a reload; the old row still says it waits.
const stopWaitingFailures = new Set();
export function rememberStopWaitingFailure(id) { stopWaitingFailures.add(id); }
export function consumeStopWaitingFailure(id) { return stopWaitingFailures.delete(id); }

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
  blocked: "", error: "", reread: false });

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

export const switchText = (card) => composeSwitchPrompt({ message: card.message, mode: card.mode,
  contextText: card.mode === "summary" ? card.summary : card.context?.full?.text || "" });

const folderClosed = (folder) => Boolean(folder) && (folder.available === false || folder.unknown || folder.removed);

export function switchCanSend(card) {
  if (!card || card.reading || card.blocked || !card.context?.revision || !card.message.trim() || folderClosed(card.folder)) return false;
  if (card.id === "copilot_cli" && !card.model) return false;   // Copilot always needs a model
  return !switchText(card).exceeds && !cardChoices(card).choices.find((item) => item.id === card.mode)?.disabled;
}

export const switchReasons = (card, choice = null) =>
  launchConfirmReasons({ folder: card.folder, connection: card.connection, choice });

// The launch of the new chat. Its POST may last the whole work of the app, so the new task is read meanwhile: the first sign
// that the app works (or the POST's answer) closes the old wait once, if the person asked for it, and gives the new chat. It
// needs no screen: when the person leaves, this goes on until the app works, the launch is refused or the new chat ends. A lost
// connection refuses nothing: if the new task exists, its chat opens, because another try would launch the same work twice.
export function launchSwitch({ newId, launch, read, stopWaiting = null, intervalMs }) {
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
        const status = failure?.status === 0 ? await read().catch(() => null) : null;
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
// named only when it is what changes (the same app).
export function ChatSwitchCard({ card, source, target, sameApp, simple, choice = null, busy, stopReview = null,
  onChange, onSend, onClose, onReread, onBetterSummary = null, titleRef, onKeyDown }) {
  const { context, folder, connection, mode } = card;
  const options = cardChoices(card);
  const sent = switchText(card);
  const quota = switchQuotaLine(connection, Date.now(), relativeTime, card.model);
  const reasons = launchConfirmLines(switchReasons(card, choice), { folder, connection, app: target });
  const title = t(sameApp ? "chat_switch.card_title_model" : "chat_switch.card_title", { target });
  const problem = card.blocked ? t(BLOCKED_KEYS[card.blocked]) : card.error
    || (context && context.can_switch?.reason === "data_not_allowed" ? t("chat_switch.reason_data_not_allowed")
      : context && !context.summary && !context.full ? t("chat_switch.reason_context_unreadable") : "");
  const again = !card.reading && !busy && (card.blocked || card.reread || context?.unread || folderClosed(folder));
  return html`<section class="ns-switch-card panel" aria-label=${title}
    aria-busy=${busy || card.reading ? "true" : "false"} onKeyDown=${onKeyDown}>
    <h4 class="ns-switch-title" tabindex="-1" ref=${titleRef}>${title}</h4>
    <p>${t(sameApp ? "chat_switch.honest_model" : "chat_switch.honest_app", { source, target })}</p>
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
    ${context && html`<dl class="ns-answers ns-switch-facts">
      <div class="ns-answer"><dt>${t("chat_switch.preview_read")}</dt><dd class="ns-switch-exact" tabindex="0">${sent.text}</dd></div>
      ${(sameApp || !simple) && html`<div class="ns-answer ns-switch-model"><dt>${t("new_session.model")}</dt><dd>${[
        card.model || t("new_session.chain_confirm_model_default"), card.effort ? effortLabel(card.effort) : ""].filter(Boolean).join(" · ")}</dd></div>`}
      <div class="ns-answer ns-switch-quota"><dt>${t("new_session.remaining_quota")}</dt>${quota.lines.map((line) => html`<dd key=${line}>${line}</dd>`)}
        ${quota.age && html`<dd class="muted small">${quota.age}</dd>`}</div>
      <div class="ns-answer ns-switch-folder"><dt>${t("new_session.folder")}</dt><dd>${folderText(folder)}</dd></div>
    </dl>
    <p class="muted small" aria-live="polite">${tokensText(options.choices.find((item) => item.id === mode)?.tokens)} ${t("chat_switch.tokens_note")}</p>`}
    ${reasons.length > 0 && html`<ul class="ns-confirm-reasons">${reasons.map((line) => html`<li key=${line}>${line}</li>`)}</ul>`}
    ${sent.exceeds && html`<p class="message error" role="alert">${t("chat_switch.too_long_together", { used: sent.chars, max: LAUNCH_TASK_MAX })}</p>`}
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
