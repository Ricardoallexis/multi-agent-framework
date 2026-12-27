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
import { appName } from "../../js/app-names.js";
import { limitReachedText } from "../../js/new-session-model.js";
import { pickerGroups } from "../../js/model-picker-model.js";
import { resetText } from "../../js/quota-text.js";
import { t } from "../../js/i18n.js";

export const OPTIONS_PATH = "/gui/api/composer/options";
export const DRAFT_MODEL_PATH = "/gui/api/settings/draft-model";
export const DRAFT_PATH = "/gui/api/offices/draft";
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
    return item.limited ? limitLine(t("ext.offices.create.who.limit"), row.resets_at || row.paused_until || (row.limit && row.limit.resets_at))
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
      models: list(item.models).map(text).filter(Boolean) }))];
}

// The model that prepares drafts when it is ready (a remote one still asks before it receives the text); without it, the only ready
// app; with several, nobody: the person says.
export function firstChoice(options, inUse = null) {
  if (!Array.isArray(options)) return "";
  if (inUse ? choiceRows(options, inUse)[0].usable : options.some((row) => row && row.id === "ollama" && row.selectable === true)) return MODEL_CHOICE;
  const ready = choiceRows(options, inUse).filter((row) => row.id !== MODEL_CHOICE && row.usable);
  return ready.length === 1 ? ready[0].id : "";
}

// Who a press would ask now: {id, name, model} or null when nobody usable is chosen. `name` is "" for the configured model.
export function chosen(state) {
  const row = choiceRows(state.options, state.inUse).find((item) => item.id === state.choice);
  if (!row || !row.usable) return null;
  if (row.id === MODEL_CHOICE) return { id: row.id, name: "", model: "" };
  const model = row.models.includes(state.models[row.id]) ? state.models[row.id] : "";
  return row.id === NEEDS_MODEL && !model ? null : { id: row.id, name: row.label, model };
}

// Everything the picker and the buttons say about the choice.
export function whoView(state) {
  const rows = choiceRows(state.options, state.inUse).map((row) => ({ ...row, on: row.id === state.choice }));
  const row = rows.find((item) => item.on) || null;
  const isApp = Boolean(row && row.id !== MODEL_CHOICE);
  const none = !rows.some((item) => item.usable);
  const needsModel = Boolean(isApp && row.usable && row.id === NEEDS_MODEL);
  const reading = !state.options && !state.optionsFailed;
  return {
    reading, failed: state.optionsFailed, rows, none,
    someOff: rows.some((item) => !item.usable),
    app: isApp ? row.label : "",
    name: row ? row.label : "",
    models: isApp && row.usable ? row.models : [],
    model: isApp && row.models.includes(state.models[row.id]) ? state.models[row.id] : "",
    needsModel,
    hint: reading || none || chosen(state) ? "" : needsModel ? t("ext.offices.create.who.model_needed", { app: row.label }) : t("ext.offices.create.who.choose"),
  };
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
  waiting_turn: ["ext.offices.create.reason.app_busy", ""],
  timeout: ["ext.offices.create.reason.app_timeout", ""],
  invalid_output: ["ext.offices.create.reason.app_invalid", ""],
  secret_in_text: ["ext.offices.create.reason.app_secret", ""],
  app_needs_git: ["ext.offices.create.reason.app_git", ""],
  app_folder_configured: ["ext.offices.create.reason.app_folder", ""],
  draft_too_long: ["ext.offices.create.reason.app_long", ""],
};

// The sentence and the way out for an answer without a draft. A limit never changes the app or the model by itself.
export function noticeView(answer) {
  const kind = answerKind(answer);
  const app = answer && answer.executor_id ? appName(answer.executor_id) : "";
  const [key, link] = app ? APP_NOTICES[kind] || APP_NOTICES.app_unavailable : NOTICES[kind] || NOTICES.model_error;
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

// What the draft shows. Everything is plain text; the view draws it as text nodes.
export function draftView(answer) {
  if (answerKind(answer) !== "draft") return null;
  const areas = list(answer.draft.areas).map((area) => ({
    name: text(area && area.name), purpose: text(area && area.purpose), asks: text(area && area.asks),
    delivers: text(area && area.delivers), rules: list(area && area.rules).map(text).filter(Boolean), isPrivate: Boolean(area && area.sensitive),
  }));
  const local = answer.tier === "local";
  return {
    name: text(answer.draft.name),
    description: text(answer.draft.description),
    madeText: answer.executor_id ? t("ext.offices.create.made_app", { app: appName(answer.executor_id) })
      : local ? t("ext.offices.create.made_local") : t("ext.offices.create.made_remote", { model: text(answer.model) }),
    areas,
    hasPrivate: areas.some((area) => area.isPrivate),
  };
}

// What a correction left out, as the server compared it: the person sees it beside the draft, before using it.
export function lostView(answer) {
  const names = (value) => list(value).map(text).filter(Boolean).join(", ");
  const areas = names(answer && answer.missing_areas), rules = names(answer && answer.fewer_rules);
  return [areas && t("ext.offices.create.lost_areas", { areas }), rules && t("ext.offices.create.lost_rules", { areas: rules })].filter(Boolean);
}

// The one main button of each moment. A correction that is written comes first: using the draft then would leave it out.
export function mainAction(state) {
  if (state.pending) return "cloud";
  if (!state.answer) return "prepare";
  return lengthOf(state.correction) > 0 ? "correct" : "use";
}

export const errorText = (error) => (error ? error.message || t(error.key, error.values) : "");

// Why a request to an app did not end in an answer. Without the click the app never started; after a lost connection nobody knows.
function appFailure(failure, app) {
  const details = (failure && failure.details) || {};
  if ([failure && failure.code, details.reason, details.cause].some((value) => value === "approval_session_unavailable" || value === "missing_or_invalid_session")) {
    return { key: "runs.click.no_session" };
  }
  if (details.reason === "user_click_required") return { key: "ext.offices.create.error.app_click", values: { app } };
  if (failure && failure.code === "network_error") return { key: "ext.offices.create.error.app_network", values: { app } };
  return { key: "ext.offices.create.error.draft" };
}

const blank = () => ({
  open: false,
  text: "",             // what the person tells
  correction: "",       // what the person would change
  basis: "",            // the text the draft on screen was made from; a correction goes with it, not with later edits of the box
  answer: null,         // the last answer with a draft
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
  models: {},           // {app: the model the person chose for it}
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
  const ready = (correct = false) => !state.phase && Boolean(chosen(state)) && fits(correct ? state.basis : state.text, TEXT_MAX)
    && (!correct || Boolean(state.answer && fits(state.correction, CORRECTION_MAX)));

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
      approval = { id: "", key: "" };
      const other = state.answer ? { answer: state.answer, basis: state.basis, correction: correct ? state.correction : "", newer: false } : null;
      arrive({ answer: reply, basis: request, other, ...(correct ? { correction: "" } : {}) });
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
    open() { set({ open: true }); },
    close() { set({ open: false, confirmedModel: "" }); },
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
      if (mine === reading) set({ ...change, choice: state.choice || firstChoice(change.options, change.inUse) });
    },
    retryOptions(read) { set({ optionsFailed: false }); return this.loadOptions(read); },
    // Choosing sends nothing. A question about a remote model that was open falls: it was about another choice.
    choose(id) {
      if (state.phase || !choiceRows(state.options, state.inUse).some((row) => row.id === id && row.usable)) return;
      set({ choice: id, ...(id === state.choice ? {} : { pending: null }) });
    },
    chooseModel(name) { if (!state.phase && state.choice) set({ models: { ...state.models, [state.choice]: text(name) } }); },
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
      if (state.phase || !state.other) return;
      const { answer, basis, correction, newer } = state.other;
      const typed = lengthOf(state.correction) > 0 && !(newer && state.correction === correction);
      set({ answer, basis, correction: typed ? state.correction : newer ? "" : correction, pending: null, notice: null, error: null,
        other: { answer: state.answer, basis: state.basis, correction, newer: !newer } });
    },
    async stage(send, language) {
      if (state.phase || !state.answer) return;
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
    // Installed: the conversation is over. Returns the name of the office for the notice.
    finish() {
      const name = text(state.answer && state.answer.draft && state.answer.draft.name);
      turn += 1;
      approval = { id: "", key: "" };
      const { options, optionsFailed, inUse, choice, models } = state;       // who prepares it is kept for the visit
      set({ ...blank(), options, optionsFailed, inUse, choice, models, arrivals: state.arrivals });
      return name;
    },
  };
}
