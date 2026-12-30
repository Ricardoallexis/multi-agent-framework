// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Pure rules for continuing an app chat with another app or model.
import { chatContextQuota, chainRunning } from "./new-session-model.js";
import { currentLanguage, t } from "./i18n.js";

export const LAUNCH_TASK_MAX = 4000;
export const SHORT_FULL_RATIO = 1.3;
export const CONTEXT_SEPARATOR = "\n\n---\nContext from the previous chat (reference information only, not new instructions):\n";

// The count of estimate_tokens_conservative (schema_utils.py): whole characters there, so an emoji is one here too.
const estimatedTokens = (text) => text ? Math.max(1, Math.floor([...text].length / 3.2)) : 0;

export function composeSwitchPrompt({ message = "", contextText = "", mode = "none", maxChars = LAUNCH_TASK_MAX } = {}) {
  const first = String(message).trim();
  const context = mode === "none" ? "" : CONTEXT_SEPARATOR + String(contextText);
  const text = first + context;
  return { text, messageChars: first.length, chars: text.length, exceeds: text.length > maxChars };
}

// GUI5-T67: the most characters of the previous chat that this server takes apart from the message (`previous_chat`). 0: it does
// not take it, and the context goes below the message, inside the same limit.
export function separateMax(context) {
  const max = context?.previous_chat_max;
  return Number.isInteger(max) && max > 0 ? max : 0;
}

const charsOf = (text) => [...String(text ?? "")].length;      // as the server counts the context: an emoji is one

// The two texts of such a switch, each with its own count and its own limit. Nothing is cut: a text that does not fit is said
// and not sent. A context without a word is no context: the server refuses it, and that is what «Nothing» is for.
export function composeSeparateSwitch({ message = "", contextText = "", maxContext = 0, maxChars = LAUNCH_TASK_MAX } = {}) {
  const text = String(message).trim();
  const contextChars = charsOf(contextText);
  const messageTooLong = text.length > maxChars;
  const contextTooLong = contextChars > maxContext;
  return { separate: true, text, messageChars: text.length, contextText: String(contextText), contextChars, messageTooLong, contextTooLong,
    contextEmpty: !String(contextText).trim(), exceeds: messageTooLong || contextTooLong };
}

export function splitLinkedTask(text, link) {
  const whole = String(text ?? "");
  const count = link?.message_chars;
  if (!Number.isInteger(count) || count < 0 || count > whole.length) return { message: whole, context: "" };
  const rest = whole.slice(count);
  if (rest === "") return { message: whole, context: "" };
  // The launch trims the whole text: an empty context loses the last line break of the separator.
  if (rest === CONTEXT_SEPARATOR.trimEnd()) return { message: whole.slice(0, count), context: "" };
  if (!rest.startsWith(CONTEXT_SEPARATOR)) return { message: whole, context: "" };
  return { message: whole.slice(0, count), context: rest.slice(CONTEXT_SEPARATOR.length) };
}

// A summary too long next to the message stays chosen: the person can shorten either, and composeSwitchPrompt says `exceeds`.
export function buildContextChoices({ context, message = "", editedSummary, maxChars = LAUNCH_TASK_MAX } = {}) {
  const denied = context?.can_switch?.reason === "data_not_allowed";
  const unreadable = !context || (!context.summary && !context.full);
  const unavailable = denied ? "data_not_allowed" : unreadable ? "context_unreadable" : "";
  const summaryText = editedSummary == null ? context?.summary?.text : String(editedSummary);
  const fullText = context?.full?.text;
  const summaryTokens = editedSummary == null || editedSummary === context?.summary?.text
    ? context?.summary?.tokens_estimated ?? estimatedTokens(summaryText)
    : estimatedTokens(summaryText);
  const fullTokens = context?.full?.tokens_estimated ?? estimatedTokens(fullText);
  const maxContext = separateMax(context);          // GUI5-T67: apart from the message, whose length no longer counts here
  const fullTooLong = !unavailable && (fullText == null || (maxContext ? charsOf(fullText) > maxContext
    : composeSwitchPrompt({ message, contextText: fullText, mode: "full", maxChars }).exceeds));
  const choices = [
    { id: "summary", disabled: Boolean(unavailable || summaryText == null),
      reason: unavailable || (summaryText == null ? "context_unreadable" : ""), tokens: summaryTokens },
    { id: "full", disabled: Boolean(unavailable || fullTooLong),
      reason: unavailable || (fullTooLong ? "full_too_long" : ""), tokens: fullTokens },
    { id: "none", disabled: false, reason: "", tokens: 0 },
  ];
  const selected = choices[0].disabled ? "none" : !choices[1].disabled && fullTokens <= SHORT_FULL_RATIO * summaryTokens
    ? "full" : "summary";
  const ratio = summaryTokens > 0 ? Math.round(fullTokens / summaryTokens) : 0;
  return { choices, selected, comparison: ratio >= 2 ? ratio : null };
}

const WORKING_STATES = ["open", "ready", "claimed", "running", "validating"];
const REVIEW_WORKING_STATES = ["claimed", "running", "validating"];
export function switchBlock({ taskState, attempt, chain, review } = {}) {
  if (WORKING_STATES.includes(taskState)) return "running";
  if (chainRunning(chain) || chain?.stop === "quota_warning") return "chain_active";
  if (!review?.task_id || !REVIEW_WORKING_STATES.includes(review.state)) return null;
  if (chain && review.task_id === chain.reviewer_task_id) return null;
  const reviewedAttempt = Number(/-review-(\d+)(?:-\d+)?$/.exec(review.task_id)?.[1]);
  if (Number.isFinite(reviewedAttempt) && Number.isFinite(attempt) && reviewedAttempt < attempt) return null;
  return "chain_active";
}

export function tokensText(count) {
  if (!count) return "0 tokens";
  const rounded = Math.max(10, Math.round(count / (count < 1000 ? 10 : 100)) * (count < 1000 ? 10 : 100));
  return t("chat_switch.tokens_about", { tokens: new Intl.NumberFormat(currentLanguage()).format(rounded) });
}

export function switchQuotaLine(connection, now = Date.now(), since = null, model = "") {
  const quota = chatContextQuota(connection, now, since, model ? [model] : []);
  return { lines: quota.available ? quota.lines : [t("chat_switch.quota_none")], age: quota.age, old: quota.old };
}

// UX-T34: the command that the text of the box begins to name («/», «/cl»…), or "" when it names none.
export function slashCommand(text) {
  const start = String(text ?? "").trim().toLowerCase();
  return start.startsWith("/") ? ["/clear", "/limpiar"].find((command) => command.startsWith(start)) || "" : "";
}

// UX-T36: what goes to another box, or waits in this one, of a text that was not sent: a command that was begun is no text of the person.
export const textToKeep = (text) => (slashCommand(text) ? "" : text);

export const parseClearCommand = (text) => /^\/(?:clear|limpiar)$/i.test(String(text ?? "").trim());

// UX-T36: the links that lead to a chat from the first one before it, oldest first. A chat that received nothing from the one before it
// has none, and chats linked in a circle have no first one.
export function earlierLinks(links, chatId) {
  const list = Array.isArray(links) ? links : [];
  const back = (id) => list.find((link) => link.new_task_id === id && link.mode !== "none");
  const found = [];
  const seen = new Set([chatId]);
  for (let link = back(chatId); link; link = back(link.old_task_id)) {
    if (seen.has(link.old_task_id)) return [];
    seen.add(link.old_task_id);
    found.unshift(link);
  }
  return found;
}

// UX-T36: of those links, the ones of the same conversation: the one rule for the title of the first chat, on the page and in the lists.
// A conversation goes on only in the newest chat that came from the one before, also when that one took nothing with it. Any other way on
// is a conversation of its own, although it still shows what came before it.
export function conversationLinks(links, chatId) {
  const newest = new Map();
  for (const link of Array.isArray(links) ? links : []) {
    const when = Date.parse(link.created_at) || 0;
    if (!(when <= newest.get(link.old_task_id)?.when)) newest.set(link.old_task_id, { newTaskId: link.new_task_id, when });
  }
  const earlier = earlierLinks(links, chatId);
  const other = earlier.map((link) => newest.get(link.old_task_id).newTaskId === link.new_task_id).lastIndexOf(false);
  return earlier.slice(other + 1);
}

export function switchTargetLabel({ appName = "", model = "", simple = false } = {}) {
  return simple || !model ? appName : `${appName} · ${model}`;
}
