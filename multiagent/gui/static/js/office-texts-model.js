// Copyright 2026 contributors
// SPDX-License-Identifier: Apache-2.0
// OFA-T26: the rules of the texts that a person adds to a request, and every sentence that is said of them. The limits are the ones of
// services/office_texts.py, which checks them all again; here they only save a trip. Nothing is cut: what does not fit is refused by name.
import { currentLanguage, t } from "./i18n.js";

export const TEXTS_MAX = 5;
export const CHARS_MAX = 14000;
export const FILE_MAX_MB = 10;
export const ACCEPT = ".txt,.md,.csv,.docx";
export const ANSWER_ABOUT = 6000;      // how long the answer of an app can be, more or less

const PROBLEMS = { text_format: "bad_format", text_too_large: "too_large", text_unreadable: "unreadable", text_empty: "empty", text_too_long: "too_long",
  texts_too_many: "too_many", text_repeated: "repeated", secret_in_text: "secret" };
const AREA = ["area_protected", "level_required"];

const amount = (value) => new Intl.NumberFormat(currentLanguage()).format(value);
const same = (one, two) => one.toLocaleLowerCase() === two.toLocaleLowerCase();
export const totalChars = (items) => items.reduce((total, item) => total + item.chars, 0);

// Why a file cannot be added to the ones that are there, before it is read: a reason of the server, or "".
export function refusedFile({ name, size }, items) {
  if (!ACCEPT.split(",").some((end) => name.toLowerCase().endsWith(end))) return "text_format";
  if (items.length >= TEXTS_MAX) return "texts_too_many";
  if (items.some((item) => same(item.name, name))) return "text_repeated";
  return size > FILE_MAX_MB * 1024 * 1024 ? "text_too_large" : "";
}

// And once it was read, with the text and the name that the server gave: { reason, count }.
export function refusedText(text, items) {
  const count = totalChars(items) + text.chars;
  if (items.some((item) => same(item.name, text.name))) return { reason: "text_repeated" };
  if (items.length >= TEXTS_MAX) return { reason: "texts_too_many" };          // another batch was read at the same time
  return count > CHARS_MAX ? { reason: "text_too_long", count } : { reason: "" };
}

// One sentence for each file that was not added. A reason that nobody knows gets the general one, never its code.
export function problemText({ reason, name, count = 0, area = "" }) {
  if (AREA.includes(reason)) return t("new_session.office_texts_area_off", { area });
  return t("new_session.office_texts_" + (PROBLEMS[reason] || "failed"), { name, count: amount(count), limit: amount(reason === "texts_too_many" ? TEXTS_MAX : CHARS_MAX) });
}

export const sizeText = (items) => t("new_session.office_texts_size", { count: amount(totalChars(items)), limit: amount(CHARS_MAX) });

// What the summary says before «Start»: which texts go, to whom, that they leave the computer, and how long an answer can be.
export const sentText = (names, app) => t("new_session.office_texts_sent", { app, names: names.join(", ") })
  + " " + t("new_session.office_texts_answer_short", { app, count: amount(ANSWER_ABOUT) });

// What a refusal of the start says when it is about the texts; "" for any other. Nothing was sent, and they stay where they are.
export function startProblem(error, area) {
  const { reason = "", name = "" } = error?.details || {};
  if (reason === "request_too_long") return t("new_session.office_texts_no_room");
  if (AREA.includes(reason)) return t("new_session.office_texts_area_off", { area });
  if (reason === "texts_need_app") return t("new_session.office_texts_only_app");
  return name && PROBLEMS[reason] ? t("new_session.office_texts_refused", { name }) : "";
}
