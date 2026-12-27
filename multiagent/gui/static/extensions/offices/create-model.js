// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// «Create an office» (OFA-T11): the rules of the conversation that ends in an office draft. No DOM, no Preact and no network of its
// own (the caller gives `send`), so Node tests run them. createOfficeDraft() keeps the whole conversation in memory: what the person
// wrote, the draft, the question that waits and the installation card. It does not depend on a view, so an answer that arrives while
// the person is in another tab is kept, and nothing written is lost during the visit; a reload starts clean.
// The model only drafts: each request and the installation card start from a press of the person, one at a time, and an answer that
// the person stopped waiting for never replaces a newer one.
import { limitReachedText } from "../../js/new-session-model.js";
import { t } from "../../js/i18n.js";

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

// The body of POST /offices/draft. A correction only goes with the draft it corrects; the confirmation of a remote model names that
// model, so the server honours it for that very one.
export function draftBody(request, { previous = null, correction = "", cloudModel = "", approvalId = "" } = {}) {
  const body = { text: text(request).trim() };
  const fix = text(correction).trim();
  if (previous && fix) { body.previous = previous; body.correction = fix; }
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

// The sentence and the way out for an answer without a draft. A limit never changes the model by itself.
export function noticeView(answer) {
  const kind = answerKind(answer);
  const [key, link] = NOTICES[kind] || NOTICES.model_error;
  return {
    kind,
    text: (kind === "limit_reached" ? limitReachedText(answer.limit) + ". " : "") + t(key),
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
    madeText: local ? t("ext.offices.create.made_local") : t("ext.offices.create.made_remote", { model: text(answer.model) }),
    areas,
    hasPrivate: areas.some((area) => area.isPrivate),
  };
}

// The one main button of each moment. A correction that is written comes first: using the draft then would leave it out.
export function mainAction(state) {
  if (state.pending) return "cloud";
  if (!state.answer) return "prepare";
  return lengthOf(state.correction) > 0 ? "correct" : "use";
}

export const errorText = (error) => (error ? error.message || t(error.key) : "");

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
  confirmedModel: "",   // the remote model the person said yes to; forgotten when the panel is closed
  arrivals: 0,          // one more for each outcome: the view moves the focus to it
});

export function createOfficeDraft({ now = () => Date.now() } = {}) {
  let state = blank();
  let turn = 0;
  let approval = { id: "", key: "" };    // the decision on a secret belongs to one exact request
  const listeners = new Set();
  const set = (change) => { state = { ...state, ...change }; for (const listener of [...listeners]) listener(state); };
  const arrive = (change) => set({ phase: "", since: null, ...change, arrivals: state.arrivals + 1 });

  // Something can be sent now: nothing else is on its way and the text has a valid length.
  const ready = (correct = false) => !state.phase && fits(correct ? state.basis : state.text, TEXT_MAX)
    && (!correct || Boolean(state.answer && fits(state.correction, CORRECTION_MAX)));

  async function ask(send, { correct = false } = {}) {
    if (!ready(correct)) return;
    const request = correct ? state.basis : state.text;
    const parts = correct ? { previous: state.answer.draft, correction: state.correction } : {};
    const key = JSON.stringify(draftBody(request, parts));
    if (approval.key !== key) approval = { id: "", key: "" };
    const mine = ++turn;
    set({ phase: "drafting", where: correct ? "correct" : "draft", since: now(), pending: null, notice: null, error: null });
    let reply;
    try {
      reply = await send(DRAFT_PATH, draftBody(request, { ...parts, cloudModel: state.confirmedModel, approvalId: approval.id }));
    } catch (failure) {
      if (mine !== turn) return;
      if (failure && failure.status >= 400 && failure.status < 500) approval = { id: "", key: "" };    // the server no longer takes that decision
      arrive({ error: failure && failure.code === "network_error" && failure.message ? { message: failure.message } : { key: "ext.offices.create.error.draft" } });
      return;
    }
    if (mine !== turn) return;
    const kind = answerKind(reply);
    if (kind === "draft") {
      approval = { id: "", key: "" };
      arrive({ answer: reply, basis: request, ...(correct ? { correction: "" } : {}) });
    } else if (kind === "cloud_confirmation_required") {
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
      set({ ...blank(), arrivals: state.arrivals });
      return name;
    },
  };
}
