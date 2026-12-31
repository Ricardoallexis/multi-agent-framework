// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// «Who prepares it?» (PRY-T17): the rules of the one chooser that «Create an office», «New project» and «Add a stage» share. The person
// chooses the configured model or one of their apps, with its model and its level. No DOM and no network of its own (the caller gives
// `read`), so Node tests run it; who-prepares.js draws it.
// Choosing sends nothing, and nobody is changed by itself: what cannot be used stays in view, off and with its reason.
// Its words are the ones of «Create an office» (extensions/offices/i18n.js). They are imported here, so the chooser also has them in a
// page that never opened that screen.
import "../extensions/offices/i18n.js";
import { appName } from "./app-names.js";
import { t } from "./i18n.js";
import { pickerGroups } from "./model-picker-model.js";
import { appChoice } from "./office-chat-model.js";
import { resetText } from "./quota-text.js";
import { readEffort, writeEffort } from "./shell-state.js";

export const OPTIONS_PATH = "/gui/api/composer/options";
export const DRAFT_MODEL_PATH = "/gui/api/settings/draft-model";
export const APPS_HREF = "#apps";
export const APP_SLOW_MS = 60000;           // an app takes longer than a model; the server stops it after 3 minutes
export const MODEL_CHOICE = "model";        // the configured model; any other choice is the id of an app
const NEEDS_MODEL = "copilot_cli";          // the one app that does not start without the name of a model
const OWN_REASONS = { consent_required: "ext.offices.create.who.not_searched", executor_unavailable: "ext.offices.create.who.not_ready" };

const text = (value) => (typeof value === "string" ? value : "");
const list = (value) => (Array.isArray(value) ? value : []);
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
// nothing is sent (`choice` is null) and `why` says which ones do have. MOD-T11: the same for a model that is no longer in the app: it is
// the last of `models`, `gone` says it is that one and `why` is its sentence.
export function appPart(row, picked, wanted) {
  const { base, model, effort, panel, spent } = appChoice(row, picked, wanted);
  const named = panel.models.map((item) => item.value).filter(Boolean);
  const missing = row.needsModel && !row.models.includes(picked) && !panel.gone;
  return { models: named, own: named.length < panel.models.length, model: missing ? "" : base, missing, efforts: missing ? [] : panel.efforts, note: missing ? "" : panel.note,
    spent: Object.fromEntries(panel.models.filter((item) => item.spent).map((item) => [item.value, item.spent])), why: missing ? "" : spent, gone: Boolean(panel.gone),
    choice: missing || spent ? null : { model, ...(effort ? { effort } : {}) } };
}

// UX-T37: the app the person left marked in «Apps and models» (`app`), also when it cannot be used now: nobody takes its place.
// Without a mark, the model that prepares drafts when it is ready (a remote one still asks before it receives the text); without it,
// the only ready app; with several, nobody: the person says.
export function firstChoice(options, inUse = null, app = "") {
  if (!Array.isArray(options)) return "";
  if (app) return app;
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
  // UX-T37: the chosen app cannot be used now. The button says why, and the person chooses another one.
  const off = isApp && !row.usable && row.note ? `${row.label}: ${row.note.replace(/[.\s]+$/, "")}. ` : "";
  return {
    reading, failed: state.optionsFailed, rows, none,
    someOff: rows.some((item) => !item.usable),
    app: isApp ? row.label : "",
    name: row ? row.label : "",
    models: part ? part.models : [], own: Boolean(part && part.own), model: part ? part.model : "", spent: part ? part.spent : {}, gone: Boolean(part && part.gone),
    effort: part && !part.missing && !part.gone ? { efforts: part.efforts, note: part.note } : null,
    needsModel,
    hint: reading || none || chosen(state) ? "" : part && part.why ? part.why : needsModel ? t("ext.offices.create.who.model_needed", { app: row.label }) : off + t("ext.offices.create.who.choose"),
  };
}

// --- the choice, kept for the visit ---

// What a screen keeps of the chooser, beside its own state or in createWhoPrepares().
export const blankWho = () => ({
  options: null,        // the rows of GET /composer/options; null until they are read
  optionsFailed: false, // the last reading failed
  inUse: null,          // the model that prepares drafts, see modelInUse; null when it is not known
  choice: "",           // who prepares it: "" | MODEL_CHOICE | the id of an app; kept for the visit
  models: {},           // {app: the model the person chose for it}
  effort: readEffort(), // the level the person chose for every app
});

// What the person can do with the chooser, over the state of whoever has it: `get` and `set` are its own. While `busy` nothing changes,
// and `changed` gives what else falls when somebody else is chosen.
export function whoActions({ get, set, busy = () => false, changed = () => ({}) }) {
  let reading = 0;
  let marked = null;    // UX-T37: the app marked in «Apps and models» at the last reading, "" for none; null until it was read
  let proposed = "";    // the last choice that was proposed here, so one the person pressed is told apart
  let presses = 0;
  // Reads who can prepare the draft. The first time it proposes one; after that only the person changes it, even if it is gone: here, or
  // with another mark in «Apps and models», which is read each time the screen opens.
  // The mark is a saved setting and comes at once, while who is ready may take seconds to measure. So a new mark moves the choice as the
  // screen opens and never later: a press, a request or a question that is open by then keeps whom it was for.
  async function loadOptions(read) {
    const mine = ++reading, before = presses;
    const measured = Promise.resolve(read(OPTIONS_PATH)).catch(() => null);
    const current = await Promise.resolve(read(DRAFT_MODEL_PATH)).catch(() => null);
    if (mine !== reading) return;
    const app = current ? text(current.app) : null, inUse = modelInUse(current), { options: known, choice } = get();
    if (app !== null && !busy()) {
      if ((known || choice) && app !== (marked || "") && (marked !== null || choice === proposed) && presses === before) {
        proposed = firstChoice(known, inUse, app);
        if (proposed !== choice) set({ choice: proposed, ...changed() });
      }
      marked = app;
    }
    const answer = await measured;
    if (mine !== reading) return;
    const options = answer && Array.isArray(answer.options) ? answer.options.filter((row) => row && typeof row === "object") : null;
    if (options && !get().choice) proposed = firstChoice(options, inUse, app || "");
    set({ ...(options ? { options, inUse, optionsFailed: false } : { optionsFailed: true }), effort: readEffort(), choice: get().choice || (options ? proposed : "") });
  }
  return {
    loadOptions,
    retryOptions(read) { set({ optionsFailed: false }); return loadOptions(read); },
    // Choosing sends nothing.
    choose(id) {
      const state = get();
      if (busy() || !choiceRows(state.options, state.inUse).some((row) => row.id === id && row.usable)) return;
      presses += 1;
      set({ choice: id, ...(id === state.choice ? {} : changed()) });
    },
    chooseModel(name) { const state = get(); if (!busy() && state.choice) set({ models: { ...state.models, [state.choice]: text(name) } }); },
    // UX-T33: one level for every app, here and in the chats.
    chooseEffort(level) { if (!busy()) { writeEffort(level); set({ effort: level }); } },
  };
}

// The chooser of a screen that has no state of its own for it. It lives in the page: a reload starts clean.
export function createWhoPrepares() {
  let state = blankWho();
  const listeners = new Set();
  const set = (change) => { state = { ...state, ...change }; for (const listener of [...listeners]) listener(state); };
  return {
    get state() { return state; },
    subscribe(listener) { listeners.add(listener); return () => { listeners.delete(listener); }; },
    ...whoActions({ get: () => state, set }),
  };
}

// --- what is sent and what came of it ---

// The part of a request that says who does it. Nothing for the configured model: without an app the server uses it.
export const whoBody = (who) => (!who || who.id === MODEL_CHOICE ? {}
  : { executor_id: who.id, ...(who.model ? { model: who.model } : {}), ...(who.effort ? { effort: who.effort } : {}) });

const NOTICES = {
  limit_reached: ["ext.offices.create.reason.app_limit_next", "apps"],
  app_unavailable: ["ext.offices.create.reason.app_unavailable", "apps"],
  app_outdated: ["ext.offices.create.reason.app_outdated", "apps"],
  outside_folder: ["ext.offices.create.reason.app_outside", ""],
  waiting_turn: ["ext.offices.create.reason.app_busy", ""],
  timeout: ["ext.offices.create.reason.app_timeout", ""],
  secret_in_text: ["ext.offices.create.reason.app_secret", ""],
  app_needs_git: ["ext.offices.create.reason.app_git", ""],
  app_folder_configured: ["ext.offices.create.reason.app_folder", ""],
  draft_too_long: ["ext.offices.create.reason.app_long", ""],
};

// The sentence and the way out for an app that gave no draft: {text, link}. `own` has the ones that speak of what the screen prepares,
// with the same shape as NOTICES. A limit says when it ends and never changes the app or the model by itself.
export function appNotice(kind, answer, own = {}) {
  const app = appName(answer.executor_id);
  const [key, link] = own[kind] || NOTICES[kind] || NOTICES.app_unavailable;
  const limit = kind === "limit_reached" ? limitLine(t("ext.offices.create.reason.app_limit", { app }), answer.limit && answer.limit.resets_at) + ". " : "";
  return { text: limit + t(key, { app }), link: link === "apps" ? { href: APPS_HREF, label: t("ext.offices.xa.apps_link") } : null };
}

// Why a request to an app did not end in an answer: the {key, values} of its text, or `fallback` for any other failure. Without the
// click the app never started; after a lost connection nobody knows.
export function appFailure(failure, app, fallback = null) {
  const details = (failure && failure.details) || {};
  if ([failure && failure.code, details.reason, details.cause].some((value) => value === "approval_session_unavailable" || value === "missing_or_invalid_session")) {
    return { key: "runs.click.no_session" };
  }
  if (details.reason === "user_click_required") return { key: "ext.offices.create.error.app_click", values: { app } };
  if (failure && failure.code === "network_error") return { key: "ext.offices.create.error.app_network", values: { app } };
  return fallback;
}
