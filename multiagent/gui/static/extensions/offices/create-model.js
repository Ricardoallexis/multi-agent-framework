// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// «Create an office» (OFA-T11): the rules of the conversation that ends in an office draft. No DOM, no Preact and no network of its
// own (the caller gives `send`), so Node tests run them. createOfficeDraft() keeps the whole conversation in memory: what the person
// wrote, the draft, the question that waits and the installation card. It does not depend on a view, so an answer that arrives while
// the person is in another tab is kept, and nothing written is lost during the visit; a reload starts clean.
// The model only drafts: each request and the installation card start from a press of the person, one at a time, and an answer that
// the person stopped waiting for never replaces a newer one.
// OFA-T13: the person chooses who prepares it: the configured model or one of their apps. The choice is kept for the visit and only
// the person changes it; choosing sends nothing.
// OFA-T18: the conversation is kept turn by turn, with what each answer changed as the server compared it, and the texts of an area
// can be edited by hand. A request that ends without a draft adds nothing: the draft, the words and the conversation stay as they were.
// OFA-T24: the person decides which areas are private before installing. Only their press takes the mark off; an answer never does.
// OFA-T28: what they said counts for the next corrections while the area keeps its name and what it is asked for; see withSaid().
import { appName } from "../../js/app-names.js";
import { limitReachedText } from "../../js/new-session-model.js";
import { pickerGroups } from "../../js/model-picker-model.js";
import { appChoice } from "../../js/office-chat-model.js";
import { resetText } from "../../js/quota-text.js";
import { readEffort, writeEffort } from "../../js/shell-state.js";
import { t } from "../../js/i18n.js";
import { joinNames } from "./model.js";

export const OPTIONS_PATH = "/gui/api/composer/options";
export const DRAFT_MODEL_PATH = "/gui/api/settings/draft-model";
export const DRAFT_PATH = "/gui/api/offices/draft";
export const REVIEW_PATH = "/gui/api/offices/draft/review";
export const STAGE_PATH = "/gui/api/offices/draft/stage";
export const TEXT_MAX = 2000;
export const CORRECTION_MAX = 1000;
const APPS_HREF = "#apps";
const APPROVALS_HREF = "#approvals";

const text = (value) => (typeof value === "string" ? value : "");
const list = (value) => (Array.isArray(value) ? value : []);

// Counted as the server counts them (code points of the trimmed text), so what fits here fits there.
export const lengthOf = (value) => [...text(value).trim()].length;
export const fits = (value, max) => lengthOf(value) > 0 && lengthOf(value) <= max;
export const tooLongText = (value, max) => (lengthOf(value) > max ? t("ext.offices.create.too_long", { count: lengthOf(value), max }) : "");

// --- who prepares it ---

export const MODEL_CHOICE = "model";        // the configured model; any other choice is the id of an app
const NEEDS_MODEL = "copilot_cli";          // the one app that does not start without the name of a model
const OWN_REASONS = { consent_required: "ext.offices.create.who.not_searched", executor_unavailable: "ext.offices.create.who.not_ready" };

const limitLine = (words, resetsAt) => [words, resetText(resetsAt)].filter(Boolean).join(" · ");

// The model that prepares drafts (UX-T28): {name, provider, local, available}, or null when it could not be read.
export function modelInUse(answer) {
  const row = list(answer && answer.models).find((item) => item && item.id === answer.model);
  return row ? { name: text(row.name) || text(row.id), provider: text(row.provider), local: row.tier === "local", available: row.available === true } : null;
}

// The configured model first and then the apps, each one with whether it can be used now and why not. The model row names the model
// in use and where it runs. When that could not be read and Ollama is away, it may still be a remote one: the row stays open and says it.
export function choiceRows(options, inUse = null) {
  if (!Array.isArray(options)) return [{ id: MODEL_CHOICE, label: t("ext.offices.create.who.model"), note: "", usable: true, models: [] }];
  const groups = pickerGroups(null, { options });
  const raw = new Map(options.map((row) => [row && row.id, row]));
  const why = (item) => {
    const row = raw.get(item.id) || {};
    return row.pause ? text(item.reason) : item.limited ? limitLine(t("ext.offices.create.who.limit"), row.resets_at || row.paused_until || (row.limit && row.limit.resets_at))
      : OWN_REASONS[row.reason] ? t(OWN_REASONS[row.reason]) : text(item.reason);
  };
  const local = groups.local[0];
  const remote = groups.cloud.some((item) => item.selectable);
  const cloud = inUse && groups.cloud.find((item) => item.id === inUse.provider);
  const model = inUse && !inUse.local
    ? inUse.available && (!cloud || cloud.selectable) ? { usable: true, note: t("ext.offices.create.who.model_in_cloud", { model: inUse.name }) }
      : { usable: false, note: inUse.name + ": " + (cloud && !cloud.selectable ? why(cloud) : t("ext.offices.create.who.not_ready")) }
    : inUse && local && local.selectable ? { usable: true, note: t("ext.offices.create.who.model_here", { model: inUse.name }) }
    : local && local.selectable ? { usable: true, note: t("ext.offices.create.who.model_local") }
    : remote && !inUse ? { usable: true, note: t("ext.offices.create.who.model_remote") }
      : { usable: false, note: local ? "Ollama: " + why(local) : t("ext.offices.create.who.not_ready") };
  return [{ id: MODEL_CHOICE, label: t("ext.offices.create.who.model"), models: [], ...model },
    ...groups.apps.map((item) => ({ id: item.id, label: appName(item.id), usable: item.selectable, note: item.selectable ? "" : why(item),
      models: list(item.models).map(text).filter(Boolean), needsModel: item.id === NEEDS_MODEL, option: raw.get(item.id) }))];
}

// UX-T33: the app of a row with the model chosen for it and the level the person chose for every app: { models, own, model, level, choice }.
// `models` are the names to choose from, `own` whether it can also work with its usual one, `model` the one in view ("" for that one, or
// while the app waits for a name), and `choice` ({ model, effort }) what is sent, or null while a name is missing.
// USO-T20: `spent` has the reason of each model without quota ({ model: "no usage left · …" }). When it is the one in view it stays in view,
// nothing is sent (`choice` is null) and `why` says which ones do have.
function appPart(row, picked, wanted) {
  const { base, model, effort, panel, spent } = appChoice(row, picked, wanted);
  const named = panel.models.map((item) => item.value).filter(Boolean);
  const missing = row.needsModel && !row.models.includes(picked);
  return { models: named, own: named.length < panel.models.length, model: missing ? "" : base, missing, efforts: missing ? [] : panel.efforts, note: missing ? "" : panel.note,
    spent: Object.fromEntries(panel.models.filter((item) => item.spent).map((item) => [item.value, item.spent])), why: missing ? "" : spent,
    choice: missing || spent ? null : { model, ...(effort ? { effort } : {}) } };
}

// The model that prepares drafts when it is ready (a remote one still asks before it receives the text); without it, the only ready
// app; with several, nobody: the person says.
export function firstChoice(options, inUse = null) {
  if (!Array.isArray(options)) return "";
  if (inUse ? choiceRows(options, inUse)[0].usable : options.some((row) => row && row.id === "ollama" && row.selectable === true)) return MODEL_CHOICE;
  const ready = choiceRows(options, inUse).filter((row) => row.id !== MODEL_CHOICE && row.usable);
  return ready.length === 1 ? ready[0].id : "";
}

// Who a press would ask now: {id, name, model, effort} or null when nobody usable is chosen. `name` is "" for the configured model, and
// `effort` is only there when the model has levels.
export function chosen(state) {
  const row = choiceRows(state.options, state.inUse).find((item) => item.id === state.choice);
  if (!row || !row.usable) return null;
  if (row.id === MODEL_CHOICE) return { id: row.id, name: "", model: "" };
  const { choice } = appPart(row, state.models[row.id], state.effort);
  return choice && { id: row.id, name: row.label, ...choice };
}

// Everything the picker and the buttons say about the choice.
export function whoView(state) {
  const rows = choiceRows(state.options, state.inUse).map((row) => ({ ...row, on: row.id === state.choice }));
  const row = rows.find((item) => item.on) || null;
  const isApp = Boolean(row && row.id !== MODEL_CHOICE);
  const none = !rows.some((item) => item.usable);
  const needsModel = Boolean(isApp && row.usable && row.id === NEEDS_MODEL);
  const reading = !state.options && !state.optionsFailed;
  const part = isApp && row.usable ? appPart(row, state.models[row.id], state.effort) : null;
  return {
    reading, failed: state.optionsFailed, rows, none,
    someOff: rows.some((item) => !item.usable),
    app: isApp ? row.label : "",
    name: row ? row.label : "",
    models: part ? part.models : [], own: Boolean(part && part.own), model: part ? part.model : "", spent: part ? part.spent : {},
    effort: part && !part.missing ? { efforts: part.efforts, note: part.note } : null,
    needsModel,
    hint: reading || none || chosen(state) ? "" : part && part.why ? part.why : needsModel ? t("ext.offices.create.who.model_needed", { app: row.label }) : t("ext.offices.create.who.choose"),
  };
}

// A reviewer is another ready app. Choosing it, or its model, does not change who prepares or corrects the draft.
export function reviewerView(state) {
  const author = text(state.answer && state.answer.executor_id);
  const rows = choiceRows(state.options, state.inUse).filter((row) => row.id !== MODEL_CHOICE && row.id !== author)
    .map((row) => ({ ...row, on: row.id === state.reviewerChoice }));
  const current = rows.find((row) => row.on && row.usable);
  const part = current ? appPart(current, state.reviewerModel, state.effort) : null;
  const needsModel = Boolean(part && part.missing);
  return { rows, current, models: part ? part.models : [], own: Boolean(part && part.own), model: part ? part.model : "", spent: part ? part.spent : {}, choice: part && part.choice,
    effort: part && !part.missing ? { efforts: part.efforts, note: part.note } : null,
    none: !rows.some((row) => row.usable), ready: Boolean(part && part.choice),
    note: !current ? t("ext.offices.create.review.choose") : part.why ? part.why
      : t(needsModel ? "ext.offices.create.who.model_needed" : "ext.offices.create.review.note", { app: current.label }) };
}

export function reviewBody(request, draft, reviewer) {
  return { text: text(request).trim(), draft, executor_id: reviewer.id, ...(reviewer.model ? { model: reviewer.model } : {}),
    ...(reviewer.effort ? { effort: reviewer.effort } : {}) };
}

// The body of POST /offices/draft. A correction only goes with the draft it corrects; the confirmation of a remote model names that
// model, so the server honours it for that very one. A request to an app never carries what belongs to the configured model.
export function draftBody(request, { previous = null, correction = "", cloudModel = "", approvalId = "", who = null } = {}) {
  const body = { text: text(request).trim() };
  const fix = text(correction).trim();
  if (previous && fix) { body.previous = previous; body.correction = fix; }
  if (who && who.id !== MODEL_CHOICE) {
    body.executor_id = who.id;
    if (who.model) body.model = who.model;
    if (who.effort) body.effort = who.effort;
    return body;
  }
  if (cloudModel) { body.confirm_cloud = true; body.cloud_model = cloudModel; }
  if (approvalId) body.approval_id = approvalId;
  return body;
}

// "draft" when there is one, or the reason of the server. Anything else counts as model_error.
export function answerKind(answer) {
  if (!answer || typeof answer !== "object") return "model_error";
  if (!answer.reason && answer.draft && typeof answer.draft === "object" && list(answer.draft.areas).length > 0) return "draft";
  return text(answer.reason) || "model_error";
}

const NOTICES = {
  disabled: ["ext.offices.create.reason.disabled", "apps"],
  secret_review_required: ["ext.offices.xa.reason.secret_review_required", "approvals"],
  budget_cut: ["ext.offices.xa.reason.budget_cut", ""],
  refused: ["ext.offices.xa.reason.refused", ""],
  limit_reached: ["ext.offices.xa.reason.limit_reached", "apps"],
  invalid_output: ["ext.offices.create.reason.invalid_output", ""],
  model_error: ["ext.offices.create.reason.model_error", "apps"],
};
const APP_NOTICES = {
  limit_reached: ["ext.offices.create.reason.app_limit_next", "apps"],
  app_unavailable: ["ext.offices.create.reason.app_unavailable", "apps"],
  app_outdated: ["ext.offices.create.reason.app_outdated", "apps"],
  outside_folder: ["ext.offices.create.reason.app_outside", ""],
  waiting_turn: ["ext.offices.create.reason.app_busy", ""],
  timeout: ["ext.offices.create.reason.app_timeout", ""],
  invalid_output: ["ext.offices.create.reason.app_invalid", ""],
  secret_in_text: ["ext.offices.create.reason.app_secret", ""],
  app_needs_git: ["ext.offices.create.reason.app_git", ""],
  app_folder_configured: ["ext.offices.create.reason.app_folder", ""],
  draft_too_long: ["ext.offices.create.reason.app_long", ""],
};

// The sentence and the way out for an answer without a draft. A limit never changes the app or the model by itself.
export function noticeView(answer, reviewing = false) {
  const kind = answerKind(answer);
  const app = answer && answer.executor_id ? appName(answer.executor_id) : "";
  const [key, link] = app ? reviewing && kind === "invalid_output" ? ["ext.offices.create.reason.app_review_invalid", ""]
    : reviewing && kind === "draft_too_long" ? ["ext.offices.create.reason.app_review_long", ""]
      : APP_NOTICES[kind] || APP_NOTICES.app_unavailable : NOTICES[kind] || NOTICES.model_error;
  const limit = kind !== "limit_reached" ? "" : app
    ? limitLine(t("ext.offices.create.reason.app_limit", { app }), answer.limit && answer.limit.resets_at) : limitReachedText(answer.limit);
  return {
    kind,
    text: (limit && limit + ". ") + t(key, { app }),
    link: link === "apps" ? { href: APPS_HREF, label: t("ext.offices.xa.apps_link") }
      : link === "approvals" ? { href: APPROVALS_HREF, label: t("ext.offices.xa.approvals_link") } : null,
  };
}

// The question before a remote model gets the text: which model, what it receives and which local ones there are.
export function cloudView(pending) {
  const model = text(pending && pending.answer && pending.answer.model);
  const local = list(pending && pending.answer && pending.answer.local_models).map(text).filter(Boolean);
  return {
    model,
    text: t(pending && pending.correct ? "ext.offices.create.cloud_text_correction" : "ext.offices.create.cloud_text", { model }),
    localText: local.length ? t("ext.offices.create.cloud_local", { models: local.join(", ") }) : "",
    link: { href: APPS_HREF, label: t("ext.offices.xa.apps_link") },
    sendLabel: t("ext.offices.xa.cloud_send", { model }),
  };
}

// --- what an answer changed ---

const FIELDS = {
  purpose: "ext.offices.create.field.purpose", asks: "ext.offices.create.field.asks", delivers: "ext.offices.create.field.delivers",
  rules: "ext.offices.create.field.rules", sensitive: "ext.offices.create.field.sensitive",
};
const names = (value) => list(value).map(text).filter(Boolean);
const fieldNames = (value) => joinNames(names(value).filter((field) => Object.hasOwn(FIELDS, field)).map((field) => t(FIELDS[field])));

// The comparison of the server ({added, removed, modified}), or null when the answer brings none.
function changesOf(answer) {
  const changes = answer && answer.changes;
  if (!changes || typeof changes !== "object") return null;
  return { added: names(changes.added), removed: names(changes.removed),
    modified: list(changes.modified).filter((row) => row && text(row.area)).map((row) => ({ area: row.area, fields: names(row.fields) })) };
}

// The areas that are in both drafts, in the order of each one.
function sameOrder(before, after) {
  const read = (draft) => list(draft.areas).map((area) => text(area && area.name).toLowerCase());
  const old = read(before), now = read(after);
  return old.filter((name) => now.includes(name)).join("\n") === now.filter((name) => old.includes(name)).join("\n");
}

// What an answer says it did, line by line: [{key, text}]. The server compares the areas; the name, the description and the order are
// compared here, so a change in one of them is never told as «nothing changed». The order is only the one of the list: no area waits
// for another.
function changeLines(reply, before) {
  const after = reply.draft, count = list(after.areas).length;
  if (!before) return [{ key: "first", text: count === 1 ? t("ext.offices.create.talk.first_one") : t("ext.offices.create.talk.first", { count }) }];
  const changes = changesOf(reply);
  const lines = [];
  if (changes && changes.added.length) lines.push({ key: "added", text: t("ext.offices.create.talk.added", { areas: joinNames(changes.added) }) });
  if (changes && changes.removed.length) lines.push({ key: "removed", text: t("ext.offices.create.talk.removed", { areas: joinNames(changes.removed) }) });
  for (const row of changes ? changes.modified : []) {
    const fields = fieldNames(row.fields);
    lines.push({ key: "modified", text: fields ? t("ext.offices.create.talk.modified", { area: row.area, fields }) : t("ext.offices.create.talk.modified_area", { area: row.area }) });
  }
  if (text(before.name) !== text(after.name)) lines.push({ key: "name", text: t("ext.offices.create.talk.renamed", { name: text(after.name) }) });
  if (text(before.description) !== text(after.description)) lines.push({ key: "description", text: t("ext.offices.create.talk.described") });
  if (!sameOrder(before, after)) lines.push({ key: "order", text: t("ext.offices.create.talk.reordered") });
  return lines.length ? lines : [{ key: "none", text: t(changes ? "ext.offices.create.talk.nothing" : "ext.offices.create.talk.again") }];
}

// One turn of the conversation as it is shown: {kind: "person" | "note", text}, or the answer of an app or a model. The notes are what the
// app says of itself, so they go under its name; the warning is of the server. Everything is plain text.
export function turnView(turn) {
  if (turn.kind === "person") return { kind: "person", text: turn.text };
  if (turn.kind === "back") return { kind: "note", text: t("ext.offices.create.talk.back") };
  if (turn.kind === "edit") return { kind: "note", text: t("ext.offices.create.talk.edited", { area: turn.area }) };
  if (turn.kind === "private") return { kind: "note", text: t(turn.on ? "ext.offices.create.talk.marked" : "ext.offices.create.talk.unmarked", { areas: joinNames(turn.areas) }) };
  if (turn.kind === "review") return { kind: "review", author: appName(turn.reply.executor_id),
    suggestions: names(turn.reply.suggestions), empty: t("ext.offices.create.review.empty") };
  const reply = turn.reply;
  const author = reply.executor_id ? appName(reply.executor_id) : t("ext.offices.create.talk.ai");
  const limits = names(reply.limits);
  return {
    kind: "answer", author, lines: changeLines(reply, turn.before),
    notesTitle: reply.executor_id ? t("ext.offices.create.talk.not_done", { app: author }) : t("ext.offices.create.talk.not_done_ai"),
    notes: names(reply.notes),
    warning: limits.length ? t(limits.length === 1 ? "ext.offices.create.talk.limits_one" : "ext.offices.create.talk.limits", { areas: joinNames(limits) }) : "",
  };
}

// Whether an answer says something beside its changes: what was not done or a warning. The person reads it before the office.
export const hasAdvice = (answer) => names(answer && answer.notes).length + names(answer && answer.limits).length > 0;

// The mark of each area of an answer: "" when it is as it was. The server only gives names: of several equal ones, the last are the new.
function areaMarks(answer) {
  const changes = changesOf(answer) || { added: [], modified: [] };
  const byHand = list(answer.by_hand);
  const fresh = [...changes.added];
  const marks = list(answer.draft.areas).map((area) => text(area && area.name));
  for (let index = marks.length - 1; index >= 0; index -= 1) {
    const name = marks[index], at = fresh.indexOf(name);
    if (at >= 0) fresh.splice(at, 1);
    const row = at < 0 && changes.modified.find((item) => item.area === name);
    const fields = row ? fieldNames(row.fields) : "";
    marks[index] = byHand.includes(index) ? t("ext.offices.create.mark.by_hand") : at >= 0 ? t("ext.offices.create.mark.new")
      : fields ? t("ext.offices.create.mark.changed", { fields }) : row ? t("ext.offices.create.mark.changed_area") : "";
  }
  return marks;
}

// What the draft shows. Everything is plain text; the view draws it as text nodes.
export function draftView(answer) {
  if (answerKind(answer) !== "draft") return null;
  const marks = areaMarks(answer);
  const areas = list(answer.draft.areas).map((area, index) => ({
    name: text(area && area.name), purpose: text(area && area.purpose), asks: text(area && area.asks),
    delivers: text(area && area.delivers), rules: list(area && area.rules).map(text).filter(Boolean), isPrivate: Boolean(area && area.sensitive),
    mark: marks[index],
  }));
  const local = answer.tier === "local";
  return {
    name: text(answer.draft.name),
    description: text(answer.draft.description),
    madeText: answer.executor_id ? t("ext.offices.create.made_app", { app: appName(answer.executor_id) })
      : local ? t("ext.offices.create.made_local") : t("ext.offices.create.made_remote", { model: text(answer.model) }),
    areas,
    areaNames: joinNames(areas.map((area) => area.name)),
    hasPrivate: areas.some((area) => area.isPrivate),
  };
}

// What a correction left out, as the server compared it: the person sees it beside the draft, before using it.
export function lostView(answer) {
  const areas = names(answer && answer.missing_areas).join(", "), rules = names(answer && answer.fewer_rules).join(", ");
  return [areas && t("ext.offices.create.lost_areas", { areas }), rules && t("ext.offices.create.lost_rules", { areas: rules })].filter(Boolean);
}

// --- an area edited by hand ---

export const EDIT_FIELDS = ["name", "purpose", "asks", "delivers", "rules"];
const EDIT_MAX = { name: 120, purpose: 600, asks: 600, delivers: 600 };    // the limits of the server (OfficeDraftArea)
const RULE_MAX = 400, RULES_MAX = 6;
const ruleLines = (value) => text(value).split("\n").map((line) => line.trim()).filter(Boolean);

// What is wrong with the fields of an area, or "" when they can be saved. The rules go one per line.
export function editError(values) {
  for (const field of ["name", "purpose", "asks", "delivers"]) {
    if (!lengthOf(values[field])) return t("ext.offices.create.edit.empty", { field: t(EDIT_LABELS[field]) });
    if (lengthOf(values[field]) > EDIT_MAX[field]) {
      return t("ext.offices.create.edit.too_long", { field: t(EDIT_LABELS[field]), count: lengthOf(values[field]), max: EDIT_MAX[field] });
    }
  }
  const rules = ruleLines(values.rules);
  if (rules.length > RULES_MAX) return t("ext.offices.create.edit.many_rules", { count: rules.length, max: RULES_MAX });
  const long = Math.max(0, ...rules.map(lengthOf));
  return long > RULE_MAX ? t("ext.offices.create.edit.long_rule", { count: long, max: RULE_MAX }) : "";
}

export const EDIT_LABELS = {
  name: "ext.offices.create.edit.name", purpose: "ext.offices.create.edit.purpose", asks: "ext.offices.create.asks",
  delivers: "ext.offices.create.delivers", rules: "ext.offices.create.edit.rules",
};

// The answer with one area edited by hand. The private mark is not a text: it stays as it is here and has its own button.
function withEdit(answer, index, values) {
  const area = answer.draft.areas[index], name = text(values.name).trim();
  const next = { ...area, name, rules: ruleLines(values.rules) };
  for (const field of ["purpose", "asks", "delivers"]) next[field] = text(values[field]).trim();
  if (JSON.stringify(next) === JSON.stringify({ ...area, rules: list(area.rules) })) return null;
  const said = answer.not_private || {};
  return { ...answer, by_hand: [...new Set([...list(answer.by_hand), index])],
    not_private: said[index] === asksOf(area) ? { ...said, [index]: asksOf(next) } : said,      // the answer goes with what the person wrote
    draft: { ...answer.draft, areas: answer.draft.areas.map((item, at) => (at === index ? next : item)) } };
}

// --- what the person said about private data ---

const asksOf = (area) => text(area && area.asks).trim();
const nameKey = (area) => text(area && area.name).trim().toLowerCase();      // areas pair by name, as the server pairs them

// The answer with the private mark of some areas as the person says: one more edit by hand. `not_private` keeps, by position, what each
// area was asked for when the person said it has no private data: the button of an area and the question say it here.
function withPrivate(answer, indexes, on) {
  const said = { ...answer.not_private };
  for (const index of indexes) { if (on) delete said[index]; else said[index] = asksOf(answer.draft.areas[index]); }
  return { ...answer, by_hand: [...new Set([...list(answer.by_hand), ...indexes])], not_private: said,
    draft: { ...answer.draft, areas: answer.draft.areas.map((area, at) => (indexes.includes(at) ? { ...area, sensitive: on } : area)) } };
}

// The answer to a correction with what the person had said. Whoever corrects writes the whole draft again and may mark an area that the
// person declared without private data: while it keeps its name and what it is asked for, the mark goes off and is not told as a change.
// In any doubt (a new or repeated name, another request, an area nobody spoke about) the mark stays. `asked_why` keeps, by position,
// the reason to ask. Both go with their own draft, so going back brings them back, and never leave this page.
function withSaid(reply, previous) {
  const before = list(previous.draft.areas), after = reply.draft.areas, said = previous.not_private || {}, reasons = previous.asked_why || {};
  const times = (areas, name) => areas.filter((area) => nameKey(area) === name).length;
  const notPrivate = {}, why = {}, off = [];
  after.forEach((area, index) => {
    const name = nameKey(area), at = before.findIndex((item) => nameKey(item) === name);
    if (times(after, name) > 1 || times(before, name) > 1) { why[index] = "repeated"; return; }
    if (at < 0) { why[index] = "new"; return; }
    const spoken = Object.hasOwn(said, at), asks = asksOf(area);
    if (spoken) notPrivate[index] = said[at];
    if (asks !== asksOf(before[at]) || (spoken && asks !== said[at])) why[index] = "changed";
    else if (before[at].sensitive) { if (reasons[at]) why[index] = reasons[at]; }                // still without an answer: the same reason
    else if (spoken && area.sensitive) off.push(index);
  });
  const answer = { ...reply, not_private: notPrivate, asked_why: why };
  if (!off.length) return answer;
  const quiet = off.map((index) => nameKey(after[index]));
  const told = (row) => {
    if (!row || !quiet.includes(text(row.area).trim().toLowerCase())) return [row];
    const fields = list(row.fields).filter((field) => field !== "sensitive");
    return fields.length ? [{ ...row, fields }] : [];
  };
  const changes = reply.changes && { ...reply.changes, modified: list(reply.changes.modified).flatMap(told) };
  return { ...answer, ...(changes ? { changes } : {}),
    draft: { ...reply.draft, areas: after.map((area, index) => (off.includes(index) ? { ...area, sensitive: false } : area)) } };
}

// The areas marked as private that the person has not decided on, by their position: the question before using the draft is about
// them. It blocks nothing: without an answer they stay private.
export const privateAsked = (state) => list(state.answer && state.answer.draft.areas)
  .map((area, index) => (area && area.sensitive && !state.leftPrivate.includes(text(area.name)) ? index : -1)).filter((index) => index >= 0);

const WHY = { new: "ext.offices.create.private_ask.new", changed: "ext.offices.create.private_ask.changed", repeated: "ext.offices.create.private_ask.repeated" };

// Why the question is there after a correction, one line for each reason with its areas. A first draft has nothing to explain.
export function privateReasons(state) {
  const why = (state.answer && state.answer.asked_why) || {}, asked = privateAsked(state);
  return Object.entries(WHY).map(([reason, key]) => {
    const areas = new Set(asked.filter((index) => why[index] === reason).map((index) => text(state.answer.draft.areas[index].name)));
    return areas.size ? t(key, { areas: joinNames([...areas]) }) : "";
  }).filter(Boolean);
}

// The one main button of each moment. What is written comes first, the fields of an area or a correction: using the draft then would
// leave it out.
export function mainAction(state) {
  if (state.pending) return "cloud";
  if (state.editing) return "edit";
  if (!state.answer) return "prepare";
  return lengthOf(state.correction) > 0 ? "correct" : "use";
}

export const errorText = (error) => (error ? error.message || t(error.key, error.values) : "");

// Why a request to an app did not end in an answer. Without the click the app never started; after a lost connection nobody knows.
function appFailure(failure, app, reviewing = false) {
  const details = (failure && failure.details) || {};
  if ([failure && failure.code, details.reason, details.cause].some((value) => value === "approval_session_unavailable" || value === "missing_or_invalid_session")) {
    return { key: "runs.click.no_session" };
  }
  if (details.reason === "user_click_required") return { key: "ext.offices.create.error.app_click", values: { app } };
  if (failure && failure.code === "network_error") return { key: "ext.offices.create.error.app_network", values: { app } };
  return { key: reviewing ? "ext.offices.create.error.review" : "ext.offices.create.error.draft" };
}

const blank = () => ({
  open: false,
  text: "",             // what the person tells
  correction: "",       // what the person would change
  basis: "",            // the text the draft on screen was made from; a correction goes with it, not with later edits of the box
  answer: null,         // the last answer with a draft
  turns: [],            // the conversation: {kind: "person", text}, {kind: "answer", reply, before}, {kind: "back"}, {kind: "edit", area} or {kind: "private", areas, on}
  editing: null,        // {index, values}: the area whose fields are open
  leftPrivate: [],      // the names of the areas the person decided to leave private: they are not asked about again
  done: null,           // {id, name}: the office that was just installed, until the panel is closed
  phase: "",            // "" | "drafting" | "staging"
  where: "draft",       // the control the last request came from: "draft" | "correct" | "stage"; its outcome is shown beside it
  since: null,          // when the wait began
  pending: null,        // {answer, correct}: a remote model waits for the person's «yes»
  notice: null,         // an answer without a draft
  error: null,          // {key} or {message}
  card: null,           // the installation card
  other: null,          // {answer, basis, correction, newer}: the draft the one on screen replaced, or the newer one after going back
  asker: "",            // the name of the app that is preparing the answer; "" for the configured model
  options: null,        // the rows of GET /composer/options; null until they are read
  optionsFailed: false, // the last reading failed
  inUse: null,          // the model that prepares drafts, see modelInUse; null when it is not known
  choice: "",           // who prepares it: "" | MODEL_CHOICE | the id of an app; kept for the visit
  reviewerChoice: "",   // a second app, chosen by the person for one review
  reviewerModel: "",    // the model of that app for the review; the one it corrects with stays in `models`
  models: {},           // {app: the model the person chose for it}
  effort: readEffort(), // the level the person chose for every app
  confirmedModel: "",   // the remote model the person said yes to; forgotten when the panel is closed
  arrivals: 0,          // one more for each outcome: the view moves the focus to it
});

export function createOfficeDraft({ now = () => Date.now() } = {}) {
  let state = blank();
  let turn = 0;
  let reading = 0;
  let approval = { id: "", key: "" };    // the decision on a secret belongs to one exact request
  const listeners = new Set();
  const set = (change) => { state = { ...state, ...change }; for (const listener of [...listeners]) listener(state); };
  const arrive = (change) => set({ phase: "", since: null, ...change, arrivals: state.arrivals + 1 });

  // Something can be sent now: nothing else is on its way, somebody usable is chosen and the text has a valid length.
  const ready = (correct = false) => !state.phase && !state.editing && Boolean(chosen(state)) && fits(correct ? state.basis : state.text, TEXT_MAX)
    && (!correct || Boolean(state.answer && fits(state.correction, CORRECTION_MAX)));
  const reviewReady = () => !state.phase && !state.editing && Boolean(state.answer) && fits(state.basis, TEXT_MAX)
    && reviewerView(state).ready;

  async function ask(send, { correct = false } = {}) {
    if (!ready(correct)) return;
    const request = correct ? state.basis : state.text;
    const who = chosen(state);
    const app = who.name;
    const parts = { who, ...(correct ? { previous: state.answer.draft, correction: state.correction } : {}) };
    const key = JSON.stringify(draftBody(request, parts));
    if (approval.key !== key) approval = { id: "", key: "" };
    const mine = ++turn;
    set({ phase: "drafting", where: correct ? "correct" : "draft", since: now(), asker: app, pending: null, notice: null, error: null });
    let reply;
    try {
      reply = await send(DRAFT_PATH, draftBody(request, { ...parts, cloudModel: state.confirmedModel, approvalId: approval.id }));
    } catch (failure) {
      if (mine !== turn) return;
      if (failure && failure.status >= 400 && failure.status < 500) approval = { id: "", key: "" };    // the server no longer takes that decision
      arrive({ error: app ? appFailure(failure, app)
        : failure && failure.code === "network_error" && failure.message ? { message: failure.message } : { key: "ext.offices.create.error.draft" } });
      return;
    }
    if (mine !== turn) return;
    if (app) reply = { ...reply, executor_id: who.id };      // the app the person pressed for, also when the answer does not name it
    const kind = answerKind(reply);
    if (kind === "draft") {
      if (correct) reply = withSaid(reply, state.answer);
      approval = { id: "", key: "" };
      const other = state.answer ? { answer: state.answer, basis: state.basis, correction: correct ? state.correction : "", newer: false } : null;
      const turns = [...state.turns, { kind: "person", text: (correct ? state.correction : request).trim() },
        { kind: "answer", reply, before: correct ? state.answer.draft : null }];
      arrive({ answer: reply, basis: request, other, turns, ...(correct ? { correction: "" } : { leftPrivate: [] }) });
    } else if (kind === "cloud_confirmation_required" && !app) {
      arrive({ pending: { answer: reply, correct }, confirmedModel: "" });
    } else {
      if (kind === "secret_review_required" && text(reply.approval_id)) approval = { id: reply.approval_id, key };
      arrive({ notice: reply });
    }
  }

  return {
    get state() { return state; },
    subscribe(listener) { listeners.add(listener); return () => { listeners.delete(listener); }; },
    hasWork: () => Boolean(state.answer || state.card || state.phase || lengthOf(state.text) > 0),
    open() { set({ open: true, done: null }); },
    close() { set({ open: false, confirmedModel: "", done: null }); },
    setText(value) { if (!state.phase) set({ text: text(value) }); },
    setCorrection(value) { if (!state.phase) set({ correction: text(value) }); },
    // Reads who can prepare the draft. The first time it proposes one; after that only the person changes it, even if it is gone.
    async loadOptions(read) {
      const mine = ++reading;
      let change;
      try {
        const [answer, current] = await Promise.all([read(OPTIONS_PATH), Promise.resolve(read(DRAFT_MODEL_PATH)).catch(() => null)]);
        if (!answer || !Array.isArray(answer.options)) throw new Error("no options");
        change = { options: answer.options.filter((row) => row && typeof row === "object"), inUse: modelInUse(current), optionsFailed: false };
      } catch { change = { optionsFailed: true }; }
      if (mine === reading) set({ ...change, effort: readEffort(), choice: state.choice || firstChoice(change.options, change.inUse) });
    },
    retryOptions(read) { set({ optionsFailed: false }); return this.loadOptions(read); },
    // Choosing sends nothing. A question about a remote model that was open falls: it was about another choice.
    choose(id) {
      if (state.phase || !choiceRows(state.options, state.inUse).some((row) => row.id === id && row.usable)) return;
      set({ choice: id, ...(id === state.choice ? {} : { pending: null }) });
    },
    chooseModel(name) { if (!state.phase && state.choice) set({ models: { ...state.models, [state.choice]: text(name) } }); },
    chooseReviewer(id) {
      if (state.phase || state.editing || !reviewerView(state).rows.some((row) => row.id === id && row.usable)) return;
      set({ reviewerChoice: id, ...(id === state.reviewerChoice ? {} : { reviewerModel: "" }) });
    },
    // UX-T33: one level for every app, here and in the chats: the choice of who prepares it and of who reviews it follow it.
    chooseEffort(level) { if (!state.phase) { writeEffort(level); set({ effort: level }); } },
    chooseReviewerModel(name) {
      if (!state.phase && state.reviewerChoice) set({ reviewerModel: text(name) });
    },
    reviewReady,
    async review(send) {
      if (!reviewReady()) return;
      const reviewer = reviewerView(state);
      const who = { id: reviewer.current.id, name: reviewer.current.label, ...reviewer.choice };
      const mine = ++turn;
      set({ phase: "reviewing", where: "review", since: now(), asker: who.name, pending: null, notice: null, error: null });
      let reply;
      try { reply = await send(REVIEW_PATH, reviewBody(state.basis, state.answer.draft, who)); }
      catch (failure) {
        if (mine === turn) arrive({ error: appFailure(failure, who.name, true) });
        return;
      }
      if (mine !== turn) return;
      reply = { ...reply, executor_id: who.id };
      if (reply.reason) { arrive({ notice: reply }); return; }
      if (!Array.isArray(reply.suggestions) || reply.suggestions.length > 6 || !reply.suggestions.every((item) => typeof item === "string")) {
        arrive({ notice: { reason: "invalid_output", executor_id: who.id } });
        return;
      }
      arrive({ turns: [...state.turns, { kind: "review", reply }] });
    },
    // Below what is already written, once: several suggestions can go in one correction.
    applySuggestion(turnIndex, suggestionIndex) {
      const review = state.turns[turnIndex];
      const suggestion = review && review.kind === "review" && review.reply.suggestions[suggestionIndex];
      if (state.phase || state.editing || typeof suggestion !== "string" || ("\n" + state.correction + "\n").includes("\n" + suggestion + "\n")) return;
      set({ correction: lengthOf(state.correction) ? state.correction.trimEnd() + "\n" + suggestion : suggestion });
    },
    // The fields of one area at a time. Saving sends nothing: the edited draft goes with the next correction or to the installation card.
    startEdit(index) {
      const area = state.answer && state.answer.draft.areas[index];
      if (state.phase || state.editing || !area) return;
      set({ editing: { index, values: { name: text(area.name), purpose: text(area.purpose), asks: text(area.asks), delivers: text(area.delivers), rules: list(area.rules).join("\n") } } });
    },
    setEdit(field, value) {
      if (state.editing && EDIT_FIELDS.includes(field)) set({ editing: { ...state.editing, values: { ...state.editing.values, [field]: text(value) } } });
    },
    cancelEdit() { set({ editing: null }); },
    saveEdit() {
      if (!state.editing || editError(state.editing.values)) return;
      const { index, values } = state.editing;
      const answer = withEdit(state.answer, index, values);
      if (!answer) { set({ editing: null }); return; }
      const was = text(state.answer.draft.areas[index].name), area = answer.draft.areas[index].name;
      set({ editing: null, answer, turns: [...state.turns, { kind: "edit", area }], leftPrivate: state.leftPrivate.map((name) => (name === was ? area : name)) });
    },
    // The private mark of some areas, on or off, as the person presses. An area they marked themselves is not asked about.
    setPrivate(indexes, on) {
      if (state.phase || state.editing || !state.answer) return;
      const areas = state.answer.draft.areas, changed = indexes.filter((index) => areas[index] && Boolean(areas[index].sensitive) !== on);
      if (!changed.length) return;
      const said = changed.map((index) => text(areas[index].name));
      set({ answer: withPrivate(state.answer, changed, on), turns: [...state.turns, { kind: "private", areas: said, on }],
        leftPrivate: on ? [...state.leftPrivate, ...said] : state.leftPrivate.filter((name) => !said.includes(name)) });
    },
    // The answer to the question about the marked areas: they stay private, or none of them handles private data.
    answerPrivate(keep) {
      if (state.phase || state.editing) return;
      const asked = privateAsked(state);
      if (keep) set({ leftPrivate: [...state.leftPrivate, ...asked.map((index) => text(state.answer.draft.areas[index].name))] });
      else this.setPrivate(asked, false);
    },
    ready,
    ask,
    confirmCloud(send) {
      if (!state.pending || !ready(state.pending.correct)) return undefined;
      const { answer, correct } = state.pending;
      set({ confirmedModel: text(answer.model) });
      return ask(send, { correct });
    },
    cancelCloud() { if (!state.phase) set({ pending: null }); },
    // The person goes on without this answer; if it still arrives, it is left out.
    stopWaiting() { if (state.phase) { turn += 1; set({ phase: "", since: null }); } },
    // Back to the draft that a correction or a new draft replaced, or forward again. Both stay, with the correction between them.
    showOther() {
      if (state.phase || state.editing || !state.other) return;
      const { answer, basis, correction, newer } = state.other;
      const typed = lengthOf(state.correction) > 0 && !(newer && state.correction === correction);
      const note = newer ? state.turns.findLastIndex((item) => item.kind === "back") : -1;
      const turns = newer ? state.turns.filter((_, index) => index !== note) : [...state.turns, { kind: "back" }];    // going forward again takes the note away
      set({ answer, basis, turns, correction: typed ? state.correction : newer ? "" : correction, pending: null, notice: null, error: null,
        other: { answer: state.answer, basis: state.basis, correction, newer: !newer } });
    },
    async stage(send, language) {
      if (state.phase || state.editing || !state.answer) return;
      const mine = ++turn;
      set({ phase: "staging", where: "stage", since: now(), pending: null, notice: null, error: null });
      try {
        const card = await send(STAGE_PATH, { draft: state.answer.draft, language });
        if (mine === turn) arrive(card && card.stage_id ? { card } : { error: { key: "ext.offices.create.error.stage" } });
      } catch (failure) {
        if (mine === turn) arrive({ error: failure && failure.code === "network_error" && failure.message ? { message: failure.message } : { key: "ext.offices.create.error.stage" } });
      }
    },
    // Back from another tab: the card may have expired or changed (a scan that was decided), so it is read again.
    async reloadCard(read) {
      const stageId = state.card && state.card.stage_id;
      if (!stageId) return;
      let change;
      try { change = { card: await read("/gui/api/offices/stage/" + encodeURIComponent(stageId)) }; }
      catch (failure) {
        if (!(failure && failure.status >= 400 && failure.status < 500)) return;
        change = { card: null, where: "stage", error: { key: "ext.offices.create.error.stage_gone" } };
      }
      if (state.card && state.card.stage_id === stageId) set(change);
    },
    backToDraft(message = "") { arrive({ card: null, where: "stage", error: message ? { message } : null }); },
    // Installed: the conversation is over. Returns the name of the office for the notice. With its id the panel stays with the way in.
    finish(officeId = "") {
      const name = text(state.answer && state.answer.draft && state.answer.draft.name);
      turn += 1;
      approval = { id: "", key: "" };
      const { options, optionsFailed, inUse, choice, models } = state;       // who prepares it is kept for the visit
      const done = text(officeId) ? { id: officeId, name } : null;
      set({ ...blank(), options, optionsFailed, inUse, choice, models, arrivals: state.arrivals, open: Boolean(done), done });
      return name;
    },
  };
}
