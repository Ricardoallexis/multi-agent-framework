// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Conversation model of the guided "Nueva sesión" chat (GUI2-T03). Plain data and pure functions: no DOM, no Preact and
// only the pure quota-text helper, so a Node test can run it. new-session.js draws it; this file decides what happens.
//
// The flow is a small state machine (state.phase):
//   welcome   the greeting and the three starters
//   choose    workflow cards: the ones that match the text, or all of them
//   continue  the runs that can be picked up again
//   ask       one question at a time, one per workflow input, and the project name last
//   confirm   the summary card; only its «Lanzar» button creates a run
//   launched  the run was created; the run thread is shown in this same column
// Free text is read by a model on the server (GUI2-T17, POST /gui/api/new-session/interpret): new-session.js sends it and
// hands the answer to the reducer as `interpretation`. This file only validates what it is given: a proposal for a workflow
// that is in the catalog is shown as a card with its inputs prefilled; anything else (no model, an error, an invalid or
// empty answer) falls back to the deterministic matching of names and descriptions, and the chat says which one it used.
// Nothing here calls a model or the network, and nothing runs before «Lanzar».
// GUI5-T36: the quota row of each app in the executor picker reuses the pure limits-chip model (no DOM either).
// GUI5-T38: «nearly used up» is the «Uso» screen's threshold (usage-model.js, pure as well).
// GUI5-T39a: the token count of a finished run reads like the agents panel («18.5 k tokens», subagents-text.js).
import { formatQuotaLines, percentText, resetText } from "./quota-text.js";
import { appLimitRows } from "./limits-chip-model.js";
import { NEAR_LIMIT_PERCENT } from "./usage-model.js";
import { compactTokens } from "./subagents-text.js";
import { currentLanguage, t } from "./i18n.js";
import { readableName } from "./readable-name.js";
import { appName } from "./app-names.js";
import { modelLabel } from "./model-picker-model.js";   // MOD-T11: a cycle that is only used when a function is called

export const COMMANDS = ["workflow", "continuar", "ayuda"];
export const MAX_SUGGESTIONS = 4;
export const PROJECT_KEY = "@project";          // not an identifier, so it never clashes with an input name
export const PROJECT_MIN = 2;
export const PROJECT_MAX = 120;

// SES-T03: a single session can offer only a connected provider's model that the
// ask_once step admits in the system catalog. The server remains the final validator.
export function singleSessionModels(connections, routing) {
  const rows = Array.isArray(connections?.connections) ? connections.connections : [];
  const allowed = new Set(routing?.steps?.find((step) => step.step_id === "answer")?.model_options || []);
  const models = Array.isArray(routing?.catalog_models) ? routing.catalog_models : [];
  return rows.filter((row) => ["ollama", "gemini", "openai"].includes(row.id)).map((row) => {
    const matches = models.filter((model) => model.provider === row.id && allowed.has(model.id));
    const eligible = row.enabled === true && row.available === true;
    let reason = null;
    if (!eligible) {
      if (row.limit || row.reason === "limit_reached" || row.reason === "quota_paused") {
        reason = limitReachedText(row.limit || row.resets_at || row.paused_until);
      } else if (row.reason === "key_invalid") {
        reason = t("new_session.key_invalid");
      } else if (row.reason === "no_access") {
        reason = t("new_session.no_access");
      } else if (row.reason === "key_missing") {
        reason = t("new_session.key_missing");
      } else if (row.reason === "disabled") {
        reason = t("new_session.disabled");
      } else if (row.reason === "unreachable") {
        reason = t("new_session.unreachable");
      } else if (row.reason === "tls_certificate") {
        reason = t("new_session.tls_certificate");
      } else {
        reason = t("new_session.connection_unavailable");
      }
    } else if (!matches.length) {
      reason = t("new_session.model_not_in_catalog");
    }
    const status = row.id === "gemini" && eligible
      ? (row.verification === "verified" ? t("new_session.connected") : t("new_session.not_checked"))
      : null;
    const limit = !eligible && (row.limit || row.reason === "limit_reached" || row.reason === "quota_paused")
      ? buildLimitNotice(
        row.limit || { code: "limit_reached", resets_at: row.resets_at || row.paused_until || null, target: row.id, suggestions: [] },
        connections,
      )
      : null;
    return {
      provider: row.id,
      models: eligible ? matches : [],
      reason,
      status,
      quotaNote: row.id === "gemini" ? t("new_session.gemini_quota_unavailable") : null,
      limit,
    };
  });
}

export function singleSessionBody(task, model, confirmCloud = false, project = "") {
  return {
    workflow_id: "ask_once", bundle: null, project_name: String(project).trim() || t("new_session.single_session"),
    inputs: { task: String(task).trim() }, execution_mode: model === "cloud_fast" ? "cloud" : "local", sensitive: false,
    ...(confirmCloud ? { confirm_cloud: true } : {}),
  };
}

// SES-T04: explicit approval data for a single-session executor launch.
export function quotaRemainingLines(quota) {
  return formatQuotaLines(quota, { remaining: true });
}

// GUI5-T26: folderId is the project folder the person chose in «Folder»; the server checks it again before any task is made.
// GUI5-T39a: launchRef is the name the page gives this launch, so it can read the task while the POST is still open.
// UX-T16b: followUp = { taskId, mode } turns the body into a follow-up in the same task: it names the task (follow_up_of) and,
// only after a refused resume, «new_session». A follow-up never names a folder or a launch (the task keeps both).
export function executorLaunchBody(task, executorId, model, effort, acceptQuotaWarning = false, folderId = "", launchRef = "", followUp = null) {
  if (followUp?.taskId) {
    return {
      task: String(task).trim(), executor_id: executorId || "", model: model || null, effort: effort || null, confirmed: true,
      follow_up_of: followUp.taskId,
      ...(followUp.mode === "new_session" ? { follow_up_mode: "new_session" } : {}),
      ...(acceptQuotaWarning ? { accept_quota_warning: true } : {}),
    };
  }
  return {
    task: String(task).trim(), executor_id: executorId, model: model || null, effort: effort || null, confirmed: true,
    ...(acceptQuotaWarning ? { accept_quota_warning: true } : {}),
    ...(folderId ? { folder_id: folderId } : {}),
    ...(launchRef ? { launch_ref: launchRef } : {}),
  };
}

// GUI5-T39a: the chat is the tracking. The launch POST lasts the whole run, so the page names the launch itself (32
// lowercase hex, the server's task is «gui-executor-<ref>») and reads its status while the POST is open: never faster
// than every 4 s, and only until the task ends. The clock of the bubble moves every second on the page alone.
export const TRACK_POLL_MS = 4000;
export const TRACK_TICK_MS = 1000;
export const TRACK_FINAL_STATES = ["submitted", "accepted", "failed", "cancelled"];
const TRACK_WORKING_STATES = ["open", "ready", "claimed", "running"];

// Without a random source the launch goes unnamed, as before: the bubble still counts from the click.
export function newLaunchRef(source = globalThis.crypto) {
  if (!source || typeof source.getRandomValues !== "function") return "";
  const bytes = source.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

export const launchTaskId = (ref) => "gui-executor-" + ref;

// GUI5-T41: mirror the tasks view's canReview predicate in this shared, pure model.
export function acceptOffer(task) {
  if (Boolean(task) && task.state === "submitted" && task.label?.key === "review") {
    return { show: true, text: t("new_session.accept_prompt") };
  }
  if (task?.state === "accepted") return { show: true, text: t("new_session.accept_done") };
  return { show: false, text: "" };
}

// GUI5-T40: review by another app. The apps are [{id, label, models, available}] in the order of «Apps»; the author is
// {executorId, model}. An app that is off never reviews. The author's own app reviews only with another model; any other
// app uses its first model (an app with no model list uses its own default, except Copilot, which needs a model). EXA-T26: an app
// that lists models and also has its own (`ownModel`) starts with its own, "".
export function reviewChoices(apps, author) {
  const list = Array.isArray(apps) ? apps : [];
  const authorId = author?.executorId || "";
  const authorModel = author?.model || "";
  const choices = [];
  for (const app of list) {
    if (!app || !app.id || app.available === false) continue;
    const known = (Array.isArray(app.models) ? app.models : []).filter((model) => typeof model === "string" && model);
    if (app.id === authorId) {
      const others = known.filter((model) => model !== authorModel);
      if (others.length) choices.push({ id: app.id, label: app.label || app.id, models: others, model: others[0] });
    } else if (known.length) {
      const models = app.ownModel === true ? ["", ...known] : known;
      choices.push({ id: app.id, label: app.label || app.id, models, model: models[0] });
    } else if (app.id !== "copilot_cli") {
      choices.push({ id: app.id, label: app.label || app.id, models: [], model: "" });
    }
  }
  return choices;
}

export function defaultReviewer(apps, author) {
  const choices = reviewChoices(apps, author);
  const pick = choices.find((choice) => choice.id !== (author?.executorId || "")) || choices[0] || null;
  return pick ? { executorId: pick.id, model: pick.model } : null;
}

// What the chat offers for an author's result and its review. `task` is the complete task (state and label) the chat read;
// `review` is the author's `review` of launch_status: {task_id, state, executor_id, verdict}, or {reviews} on a reviewer.
const REVIEW_WORKING = ["ready", "claimed", "running"];
export function reviewOffer(task, review) {
  const none = { ask: false, running: false, decide: false, line: false, failed: false };
  if (!task || review?.reviews) return none;
  const state = review?.state || "";
  const open = task.state === "submitted" && task.label?.key === "review";
  return {
    ask: open && (!review || state === "open" || state === "cancelled"),
    running: open && REVIEW_WORKING.includes(state),
    decide: open && (state === "submitted" || state === "accepted"),
    line: Boolean(review) && !["", "open", "cancelled"].includes(state),
    failed: open && state === "failed",
  };
}

// The reviewer's line: «Copilot is reviewing…», «Copilot finished its review · Verdict: Needs changes» or «The review did not
// finish». `review` is {state, app, model, verdict}. The model shows only in advanced mode (simple = false).
const REVIEW_VERDICTS = ["ready", "needs_changes", "blocked", "failed"];
export function reviewLine(review, simple) {
  if (!review || !review.state) return null;
  const app = review.app || t("new_session.review_this_app");
  const name = !simple && review.model ? `${app} (${review.model})` : app;
  if (["failed", "cancelled"].includes(review.state)) return { phase: "failed", text: t("new_session.review_failed", { app: name }) };
  if (review.state === "submitted" || review.state === "accepted") {
    const verdict = typeof review.verdict === "string" && review.verdict
      ? (REVIEW_VERDICTS.includes(review.verdict) ? t("new_session.report.verdict." + review.verdict) : review.verdict) : "";
    const parts = [t("new_session.review_finished", { app: name }), verdict ? t("new_session.review_verdict", { verdict }) : ""];
    return { phase: "done", text: parts.filter(Boolean).join(" · ") };
  }
  return { phase: "running", text: t("new_session.review_running", { app: name }) };
}

// GUI5-T49: the decision is written in the box. Everything here is deterministic: the rule that suggests a review, what a
// typed sentence means, who reviews (app and model), how many rounds were asked for and the lines of a review chain.
const DECISION_MARKS = /[\u0300-\u036f]/g;
const plainWords = (text) => String(text == null ? "" : text).normalize("NFD").replace(DECISION_MARKS, "").toLowerCase()
  .replace(/[«»"“”'‘’¡!¿?;()]/g, " ").replace(/,/g, " , ").replace(/\.(?=\s|$)/g, " ").replace(/\s+/g, " ").trim();
const wordsOnly = (text) => plainWords(text).replace(/ , /g, " ").replace(/^, | ,$/g, "").replace(/\s+/g, " ").trim();
const ACCEPT_WORDS = new Set(["si", "si lo acepto", "lo acepto", "acepto", "si acepto", "yes", "yes i accept it", "yes i accept",
  "i accept it", "i accept", "accept", "accept it"]);
const CONFIRM_WORDS = new Set(["confirmar", "confirmo", "si confirmar", "si confirmo", "si", "confirm", "yes confirm", "yes"]);
// Only an explicit request asks for a review: "I have nothing to review" or "let me review the plan" stay messages to the app.
// The request opens the sentence, after polite words at most: "The review with Copilot was helpful" is no request.
const REVIEW_ASK = new RegExp("^(?:(?:please|por favor|could you|can you|would you|puedes|podrias|quiero|me gustaria) )*"
  + "(?:que (?:lo|la) revisen?|revisalo|revisenlo|revisarlo"
  + "|(?:pedirle|pidele|pide|pedir) (?:a [^ ]+ )?(?:una revision|revision|que (?:lo|la) revisen?)"
  + "|review (?:it |this )?(?:with|by)|review (?:it|this) (?:between you|among yourselves)|revis\\w+ (?:[^ ]+ ){0,3}entre ustedes"
  + "|(?:have|let) (?!me |us |to |i )(?:[^ ]+ ){1,3}review (?:it|this)"
  + "|ask (?!me |us )(?:[^ ]+ ){1,3}to review (?:it|this))\\b");
// A negation before the review verb is no request ("No quiero que lo revisen", "don't have Copilot review it").
const REVIEW_DENIED = /\b(?:no|not|don t|dont|never|nunca|ni|sin)\b.*\b(?:revis|review)/;
const asksReview = (words) => REVIEW_ASK.test(words) && !REVIEW_DENIED.test(words);
export const asksForReview = (text) => asksReview(wordsOnly(text));
// GUI5-T72: a whole sentence that answers agy's quota warning, one way or the other. It answers nothing: only the buttons do.
// A longer text («para el pie usa azul») is a message. The button's own words are read in both languages.
const WARNING_WORDS = new Set([...ACCEPT_WORDS, ...CONFIRM_WORDS, "aceptar", "aceptar el aviso", "acepto el aviso", "si acepto el aviso",
  "aceptar el aviso y seguir", "accept the warning", "i accept the warning", "yes i accept the warning", "accept the warning and go on",
  "ok", "okay", "vale", "de acuerdo", "adelante", "sigue", "seguir", "continua", "continuar", "continue", "go on", "go ahead",
  "no", "no acepto", "no lo acepto", "i do not accept", "i don t accept",
  ...["deten", "detener", "detente", "para", "parar", "cancela", "cancelar"].flatMap((word) => [word, word + " la revision"]),
  "detenla", "detenlo", "parala", "paralo", "cancelala", "cancelalo",
  ...["stop", "cancel"].flatMap((word) => [word, word + " it", word + " the review"])]);
export const warningAnswer = (text) => WARNING_WORDS.has(wordsOnly(text).replace(/^(?:por favor|please) | (?:por favor|please)$/g, ""));
// A question after a review asks the app something; it is no request for changes.
const QUESTION_START = /^(?:qué|cómo|por qué|cuál|cuáles|cuándo|dónde|quién|what|why|how|which|when|where|who)(?=\s|$)/;
const isQuestion = (text) => {
  const raw = String(text == null ? "" : text).trim().toLowerCase();
  return raw.endsWith("?") || raw.startsWith("¿") || QUESTION_START.test(raw);
};
const REVIEW_REQUEST_WORDS = /\b(?:revisa\w*|revision\w*|revise\w*|review\w*)\b/;
const ROUND_NUMBER = [/\b(?:hasta|maximo|max|up to|at most|maximum)\s+(\d+)\b/, /\b(\d+)\s+(?:vueltas?|veces|revisiones|rounds?|times|reviews)\b/];
const ROUND_PHRASE = /\b(?:entre ustedes|between you|among yourselves|vueltas?|veces|rounds?)\b/;
const ROUND_CUT = /\b(?:hasta|maximo|max|up to|at most|maximum|entre ustedes|between you|among yourselves)\b|\b\d+\s+(?:vueltas?|veces|revisiones|rounds?|times|reviews)\b|,/;
const MODEL_CONNECTORS = new Set(["con", "with", "using", "usando", "modelo", "model", "el", "the", "y", "and", "su", "its"]);
const NO_TARGET = new Set(["alguien", "otro", "otra", "otros", "alguna", "algun", "another", "someone", "somebody", "anyone", "una", "un",
  "app", "entre", "hasta", "maximo", "max", "up", "at", "it", "this", "por", "please", "ustedes", "con", "with", "a", "an", "the"]);
export const REVIEW_ROUNDS_MAX = 5;
// The causes a review chain stops for (multiagent/services/review_chain.py and the review route); each has its sentence.
export const CHAIN_STOP_REASONS = ["sensitive_path", "quota", "quota_warning", "permission", "out_of_plan", "no_read_only", "restart",
  "start_refused", "no_free_place", "reviewer_blocked", "reviewer_failed", "reviewer_unknown", "author_blocked", "author_failed",
  "author_questions", "stopped_by_person", "failed"];
const CHAIN_RUNNING_STEPS = ["reviewing", "analyzing", "applying"];
export const chainRunning = (chain) => Boolean(chain) && !chain.stop && CHAIN_RUNNING_STEPS.includes(chain.step);

// A review is suggested only when the folder could be edited, the app changed files and the work was long or large
// (10 minutes, a million tokens or five files of its report), or when the person's own message asked for a review.
export function reviewSuggestion({ permission = "", files = 0, minutes = 0, tokens = 0, request = "" } = {}) {
  const count = Number.isFinite(files) ? files : 0;
  const time = Number.isFinite(minutes) ? Math.floor(minutes) : 0;
  if (permission === "write" && count > 0 && (time >= 10 || tokens >= 1000000 || count >= 5)) {
    return { review: true, reason: "work", files: count, minutes: time };
  }
  if (REVIEW_REQUEST_WORDS.test(plainWords(request))) return { review: true, reason: "asked", files: count, minutes: time };
  return { review: false, reason: "", files: count, minutes: time };
}

// What a typed sentence is at each moment: "result" (the app finished), "decide" (its review is back), "confirm" (a review
// waits for its one confirmation) or "busy" (a chain runs). "message" goes to the app as before.
export function decisionIntent(text, stage) {
  const words = wordsOnly(text);
  if (!words || !stage) return "message";
  if (stage === "confirm" && CONFIRM_WORDS.has(words)) return "confirm";
  // After a review a question goes to the app, unless it is an explicit request in polite form ("Could you have ... review it?").
  if (stage === "decide" && isQuestion(text) && !asksReview(words)) return "message";
  if (ACCEPT_WORDS.has(words)) return "accept";
  if (stage === "decide") return "changes";
  return asksReview(words) ? "review" : "message";
}

// The rounds a sentence asks for: a number from 1 to 5, 1 when it names rounds without a number, 0 when it names none.
export function reviewRounds(text) {
  const words = wordsOnly(text);
  for (const pattern of ROUND_NUMBER) {
    const found = pattern.exec(words);
    if (found) {
      const asked = Number(found[1]);
      return { rounds: Math.min(REVIEW_ROUNDS_MAX, Math.max(1, asked)), defaulted: false, capped: asked > REVIEW_ROUNDS_MAX };
    }
  }
  return ROUND_PHRASE.test(words) ? { rounds: 1, defaulted: true, capped: false } : { rounds: 0, defaulted: false, capped: false };
}

const appAliases = (app) => {
  const names = new Set(String(app.label || "").toLowerCase().normalize("NFD").replace(DECISION_MARKS, "").split(/[^a-z0-9]+/)
    .filter((word) => word.length >= 3));
  const base = String(app.id).toLowerCase().replace(/[_-](cli|acp)$/, "");
  if (base.length >= 3) names.add(base);
  if (base === "antigravity") names.add("agy");   // USO-T19: its command, which the name no longer carries and a person may type
  return [...names];
};
const escapeWord = (word) => word.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

// GUI5-T70: an app that is turned on and waits for its quota is paused, not turned off: the chat asks to wait, not to turn it on.
// With less than 15 % or 10 % left agy only warns (`row.warning`) and can still be asked, so that is no pause; at 0 % it is.
const PAUSE_REASONS = ["limit_reached", "quota_paused", "quota_below_pause_floor"];
export const connectionPaused = (row) => Boolean(row) && row.enabled !== false && row.available !== true
  && (Boolean(row.limit) || PAUSE_REASONS.includes(row.reason));
// The first app that could review if it were available, for the line that says there is none: {label, paused} or null.
export const idleReviewer = (apps, author) => (Array.isArray(apps) ? apps : [])
  .find((app) => app?.available === false && app.id !== (author?.executorId || "")) || null;

// Who a typed request names. `apps` are [{id, label, models, available}] (every known app, also the ones that are off) and
// `author` is {executorId, model}. It answers {ok: true, executorId, model, label, rounds, defaulted, capped}, or
// {ok: false, problem, name, propose} with the app that can review instead (propose is null when there is none).
export function reviewRequest(text, apps, author) {
  const words = plainWords(text);
  const list = (Array.isArray(apps) ? apps : []).filter((app) => app && app.id);
  const choices = reviewChoices(list, author);
  const labelOf = (id) => list.find((app) => app.id === id)?.label || id;
  const fallback = defaultReviewer(list, author);
  const propose = fallback ? { executorId: fallback.executorId, model: fallback.model, label: labelOf(fallback.executorId) } : null;
  const inactive = idleReviewer(list, author);
  const fail = (problem, name = "") => (propose ? { ok: false, problem, name, propose }
    : { ok: false, problem: "none", name: inactive?.label || "", propose: null, ...(inactive?.paused ? { paused: true } : {}) });
  const rounds = reviewRounds(text);
  const named = [];
  for (const app of list) {
    let at = -1;
    let length = 0;
    for (const alias of appAliases(app)) {
      const found = new RegExp("(?:^| )" + escapeWord(alias) + "(?= |$)").exec(words);
      if (found && (at < 0 || found.index < at)) { at = found.index; length = found[0].length; }
    }
    if (at >= 0) named.push({ app, at, end: at + length });
  }
  named.sort((a, b) => a.at - b.at);
  if (named.length > 1) return fail("two_reviewers");
  if (!named.length) {
    const target = /\b(?:que (?:lo|la) revisen?|revisalo con|revisenlo con|review (?:it |this )?(?:with|by)|have|ask) ([^ ,]+)/.exec(words);
    if (target && !NO_TARGET.has(target[1]) && !/^\d+$/.test(target[1])) return fail("unknown_app", target[1]);
    return propose ? { ok: true, ...propose, ...rounds } : fail("none");
  }
  const { app, end } = named[0];
  const choice = choices.find((item) => item.id === app.id);
  if (!choice) return fail(app.available === false ? (app.paused ? "app_paused" : "app_unavailable") : "same_model", app.label || app.id);
  const rest = words.slice(end).split(ROUND_CUT)[0].trim().split(" ").filter(Boolean);
  let asked = false;
  while (rest.length && MODEL_CONNECTORS.has(rest[0])) { asked = asked || ["con", "with", "using", "usando", "modelo", "model"].includes(rest[0]); rest.shift(); }
  let model = choice.model;
  const known = (Array.isArray(app.models) ? app.models : []).filter((item) => typeof item === "string" && item);
  // A model may follow the app with no connector ("Copilot gpt-9"): a word with a digit or a hyphen, or part of a listed model.
  const shaped = (word) => /[\d-]/.test(word);
  const wanted = asked ? rest : rest.filter((word) => shaped(word) || (word.length >= 3 && known.some((item) => item.toLowerCase().includes(word))));
  if (wanted.length) {
    const joined = [wanted.join(" "), wanted.join("-")];
    const exact = known.filter((item) => joined.includes(item.toLowerCase()));
    const partial = known.filter((item) => wanted.every((word) => item.toLowerCase().includes(word)));
    const hit = exact.length === 1 ? exact[0] : partial.length === 1 ? partial[0] : "";
    if (hit && !choice.models.includes(hit)) return fail("same_model", app.label || app.id);
    if (hit) model = hit;
    else if (asked || wanted.some(shaped)) return fail("unknown_model", wanted.join(" "));   // a model the app does not list launches nothing
  }
  return { ok: true, executorId: app.id, model, label: app.label || app.id, ...rounds };
}

// What a chain may spend: one turn for the review, one for the author's analysis and two for each round.
export const chainTurns = (analyze, rounds) => 1 + (analyze ? 1 : 0) + 2 * Math.max(0, Number(rounds) || 0);

// The one line a person confirms: who reviews, what happens after and the most it can spend.
export function chainPlanText({ reviewer = "", author = "", rounds = 0, defaulted = false, capped = false, analyze = true } = {}) {
  const facts = { reviewer, author, rounds, turns: chainTurns(analyze, rounds) };
  return [
    t(rounds > 1 ? "new_session.chain_plan_rounds" : rounds === 1 ? "new_session.chain_plan_round" : "new_session.chain_plan", facts),
    defaulted ? t("new_session.chain_plan_defaulted") : "",
    capped ? t("new_session.chain_plan_capped", { max: REVIEW_ROUNDS_MAX }) : "",
    t("new_session.chain_plan_turns", facts),
  ].filter(Boolean).join(" ");
}

// GUI5-T70: the line of a confirmation that still waits names only what is being read («Reading the folder and the quota…»).
export function chainReadingText(pending) {
  const what = ["folder", "quota", "settings"].filter((name) => (Array.isArray(pending) ? pending : []).includes(name))
    .map((name) => t("new_session.chain_confirm_reading_" + name));
  return t("new_session.chain_confirm_reading", { what: new Intl.ListFormat(currentLanguage(), { type: "conjunction" }).format(what) });
}

// GUI5-T70: who can edit in a review and when. The reviewer never edits; the author does only in a round of changes and only
// with a folder that allows it. "" while that permission is not known.
// GUI5-T72: a work launched read-only stays so when its folder is opened later (executors.py, `_effective_permission`), so the
// author edits only if the work also started with that permission. `startedToEdit` is null while that is not known: "" then too.
function chainEditsText(rounds, folder, author, startedToEdit = true) {
  if (!rounds) return t("new_session.chain_confirm_edits_none");
  if (folder === undefined || folder?.unknown || folder?.available === false) return "";
  if (folder && folder.permission !== "write") return t("new_session.chain_confirm_edits_read");
  if (startedToEdit === null) return "";
  return startedToEdit ? t("new_session.chain_confirm_edits_author", { author }) : t("new_session.chain_confirm_edits_started_read");
}

// GUI5-T56: everything one chain confirmation covers, in both modes. `author` and `reviewer` are {executorId, model, name};
// the analysis runs with the author's app and model. `folder` is the folder row the task works in: null (a new folder),
// undefined (still being read) or an object; one marked `unknown` could not be read, so its permission is «Unavailable» and
// never a guessed one; one also marked `removed` is no longer in the list, and no read can bring it back (GUI5-T60).
// `connections` is the apps' read ({connections: [...]}), undefined or null while it is read. Each app's quota is told
// once, with every measured window (`lines`, one each, GUI5-T70) and the age of its measurement (`chatContextQuota`, GUI5-T55;
// "" without a measured figure: «Not available» says it all). `editsText` is who can edit and when. `ready` is false while
// something is read or the folder could not be read; `pending` says what: "folder", "folder_unknown", "folder_removed",
// "quota".
// ORQ-T73b: `settings` is how the two settings of the quota warning were read ({state: "reading" | "read" | "unknown"}); left
// out, nothing changes. While they are read it waits ("settings"); one that could not be read is «Not available» and blocks
// the confirmation ("settings_unknown") until «Read again» reads them.
export function chainConfirmSummary({ author = null, reviewer = null, rounds = 0, analyze = true, folder, connections,
  now = Date.now(), since = null, nameOf = null, settings, startedToEdit = true } = {}) {
  const named = (who) => (typeof who?.name === "string" && who.name)
    || (typeof nameOf === "function" && who?.executorId && nameOf(who.executorId)) || t("app.name.unknown");   // never the raw id
  const modelText = (model) => (!model ? t("new_session.chain_confirm_model_default")
    : model === "local_default" ? t("new_session.local_default_model") : String(model));
  const role = (key, who) => ({ role: key, appId: who?.executorId || "", app: named(who), model: who?.model || "",
    label: t("new_session.chain_confirm_" + key), text: named(who) + " · " + modelText(who?.model) });
  const roles = [role("author", author)];
  if (analyze) roles.push(role("analysis", author));
  roles.push(role("reviewer", reviewer));
  const pending = [];
  let place;
  if (folder === undefined) {
    place = { state: "reading", name: "", path: "", permission: "" };
    pending.push("folder");
  } else if (folder === null) {
    place = { state: "none", name: t("new_session.folder_executor_none"), path: "", permission: "" };
  } else if (folder.unknown) {
    place = { state: "unknown", name: "", path: "", permission: t("new_session.folder_unavailable") };
    pending.push(folder.removed ? "folder_removed" : "folder_unknown");
  } else {
    place = { state: "read", name: folder.name || folder.path || "", path: folder.path || "", permission: folderPermissionText(folder) };
  }
  const quotas = [];
  if (connections == null) pending.push("quota");
  else {
    const rows = Array.isArray(connections?.connections) ? connections.connections : [];
    for (const who of [author, reviewer]) {
      const id = who?.executorId || "";
      if (!id || quotas.some((item) => item.appId === id)) continue;   // one app, one quota row, whatever its roles
      const models = [author, reviewer].filter((item) => item?.executorId === id).map((item) => item.model);
      const read = chatContextQuota(rows.find((item) => item?.id === id) || null, now, since, models);
      quotas.push({ appId: id, app: named(who), label: t("new_session.chain_confirm_quota", { app: named(who) }), text: read.text,
        lines: read.lines, age: read.age, available: read.available });
    }
  }
  let read = null;
  if (settings !== undefined && settings !== null) {
    if (settings.state === "read") read = { state: "read", text: "" };
    else if (settings.state === "unknown") {
      read = { state: "unknown", text: t("new_session.chain_confirm_settings_none") };
      pending.push("settings_unknown");
    } else {
      read = { state: "reading", text: "" };
      pending.push("settings");
    }
  }
  const asked = Math.trunc(Number(rounds)) || 0;
  const count = Math.min(REVIEW_ROUNDS_MAX, Math.max(0, asked));
  const turns = chainTurns(analyze, count);
  return { ready: pending.length === 0, pending, roles, folder: place, quotas, rounds: count, turns, settings: read,
    editsText: chainEditsText(count, folder, named(author), startedToEdit), roundsText: t("new_session.chain_confirm_rounds_value", { rounds: count, turns }) };
}

// Why a chain stopped and what the person can do, in plain words. An unknown cause reads as the general failure.
// GUI5-T68: under 10 % agy stays paused after a click for one step, so its next step in the chain stops it: the line says so
// instead of promising another question. `unreviewed`: the limit came after a change that no reviewer has read.
// GUI5-T72: a sentence offers another review only while the chat can ask for one. `next` says what can be done: "ask" (or
// left out: the sentences of always), "decide" (this result has its review, or takes no other), "apply" (the changes of a
// round wait) or "none" (nothing in the chat yet: only the cause). `chainCauseText` is that cause with what comes next.
const CAUSE_REASONS = ["quota", "quota_other", "quota_other_unnamed", "quota_not_named", "permission", "out_of_plan", "no_read_only",
  "restart", "start_refused", "no_free_place", "reviewer_failed", "stopped_by_person", "failed"];
export function chainCauseText(reason, next, names = {}, unreviewed = false) {
  const plain = !next || next === "ask";
  const bare = !plain && CAUSE_REASONS.includes(reason) && (reason !== "stopped_by_person" || next === "apply");
  return [t("new_session." + (bare ? "chain_cause." : "chain_stop.") + reason, names),
    unreviewed ? t("new_session.chain_stop.quota_unreviewed", { author: names.author || "" }) : "",
    next === "apply" || (bare && next === "decide") ? t("new_session.chain_next." + next) : ""].filter(Boolean).join(" ");
}
// GUI5-T80: `answered`: the questions the chain stopped at are no longer on the screen, so the sentence stops asking for them.
export function chainStopText(chain, { author = "", reviewer = "", unreviewed = false, next = "", answered = false } = {}) {
  const reason = CHAIN_STOP_REASONS.includes(chain?.stop) ? chain.stop : "failed";
  if (reason === "author_questions" && answered) {
    return [t("new_session.chain_cause.author_questions", { author }),
      ["apply", "decide"].includes(next) ? t("new_session.chain_next." + next) : ""].filter(Boolean).join(" ");
  }
  if (reason === "quota_warning") {      // ORQ-T73a: agy's quota warning; the band says how little is left, accepting is for this step
    const band = chain?.quota_warning?.band;
    return [t("new_session.chain_stop.quota_warning"),
      ["launch_floor", "pause_floor"].includes(band) ? t("new_session.chain_quota_" + band) : "",
      t(band === "pause_floor" ? "new_session.chain_quota_once_paused" : "new_session.chain_quota_once")].filter(Boolean).join(" ");
  }
  const path = reason === "sensitive_path" ? (typeof chain?.detail === "string" && chain.detail) || (chain?.sensitive || [])[0] || "" : "";
  return chainCauseText(reason === "sensitive_path" && !path ? "sensitive_path_unnamed" : reason, next, { author, reviewer, path },
    reason === "quota" && unreviewed);
}

// The line of an automatic step, or of the stop. `clock` says the step counts its time on the page.
export function chainLine(chain, names = {}) {
  if (!chain || !chain.step) return null;
  if (chain.stop || chain.step === "stopped") return { phase: "stopped", text: chainStopText(chain, names), clock: false };
  const facts = { author: names.author || "", reviewer: names.reviewer || "", round: chain.round || 0, rounds: chain.rounds || 0 };
  if (chain.step === "analyzing") return { phase: "running", text: t("new_session.chain_analyzing", facts), clock: true };
  if (chain.step === "applying") return { phase: "running", text: t("new_session.chain_applying", facts), clock: false };
  if (chain.step === "reviewing" && facts.round > 0) return { phase: "running", text: t("new_session.chain_reviewing_again", facts), clock: false };
  return null;
}

// GUI5-T70: the request that starts a round of a chain is kept as the sentence review_chain.py writes, in English and as a turn
// of the person. It is read only to draw it: a line of the chat, in the language of the page. Any other text answers "".
export function chainRoundText(text) {
  const found = /^Round (\d+) of (\d+), confirmed by the person at (\d{2}:\d{2}) \(event \d+\)$/.exec(typeof text === "string" ? text : "");
  return found ? t("new_session.chain_round_turn", { round: found[1], rounds: found[2], time: found[3] }) : "";
}

// GUI5-T60: what a quota warning before the changes means for the author's last attempt, the one agy refused. "answer": the
// paused author waits for the person at the `applying` step because of that same attempt, so it is no failure. "goes_on": the
// chain is applying (or the app resumed the held task by itself), so that refused attempt says nothing about the one that
// runs or is about to. "" otherwise: only an attempt a warning refused is excused, by the notes review_chain.py reads, so
// any other failure is told as one at once, also if the chain never hears of it.
const QUOTA_REFUSAL_NOTES = ["launch_refused: quota_below_launch_floor", "not_started: quota under the pause floor"];
export function chainAttemptState(chain, taskId, attempt, taskState = "") {
  if (TRACK_FINAL_STATES.includes(taskState)) return "";
  const warning = chain?.stop === "quota_warning" ? chain.quota_warning : null;
  if (warning?.step === "applying" && warning.task_id === taskId && Number.isFinite(attempt?.seq) && warning.attempt_seq === attempt.seq) {
    return taskState === "paused" ? "answer" : "goes_on";
  }
  const refused = Array.isArray(attempt?.notes) && attempt.notes.some((note) => QUOTA_REFUSAL_NOTES.includes(note));
  return refused && chainRunning(chain) && chain.step === "applying" ? "goes_on" : "";
}

// UX-T16b: the chat goes on in the same task. A follow-up has up to 500 characters; the counter shows from 400.
export const FOLLOW_UP_MAX = 500;
export const FOLLOW_UP_COUNTER_FROM = 400;

// The observed section is the last heading that reached the reading line.
export function readingTopicAt(headings, initialTopic) {
  const visible = [...headings].filter((heading) => heading.getBoundingClientRect().top <= 100);
  return visible.length ? visible[visible.length - 1].textContent.trim() : initialTopic;
}

// GUI5-T52: a visible name starts each consecutive run of an app. A topic heading starts only when the topic changes.
export const chatAppColor = (id) => ({ codex_cli: "codex", copilot_cli: "copilot", claude_cli: "claude",
  agy: "agy", agy_cli: "agy", antigravity_cli: "agy" })[id] || "other";

export function chatMessageSections(messages) {
  let previousApp = "";
  let previousTopic = "";
  return messages.map((message) => {
    if (message.role === "user") {
      previousApp = "";
      const topicStart = Boolean(previousTopic && message.topic && previousTopic !== message.topic);
      if (message.topic) previousTopic = message.topic;
      return { ...message, showName: false, topicStart, colorKey: "" };
    }
    const appId = message.appId || "";
    const topic = message.topic || "";
    const topicStart = Boolean(previousTopic && topic && previousTopic !== topic);
    const showName = Boolean(message.appName) && (previousApp !== appId || topicStart);
    previousApp = appId;
    if (topic) previousTopic = topic;
    return { ...message, showName, topicStart, colorKey: chatAppColor(appId) };
  });
}

// GUI5-T55: the context of an app chat, as one card under its heading: the apps of THIS chat (the author and, in a review,
// the reviewer and the author's analysis), what each one does now in a closed list of words, and each app's quota with the
// age of its reading. Plain data from the author's launch_status (its task, its review and its chain) and, once read, the
// connections. An app this chat never used is not named, an id is never shown as a name, and a step that has not started
// is «planned», never «in progress». The view passes the one map of app names (`nameOf`, app-names.js) and the age wording
// of the sessions list (`since`, session-text.js), so this file keeps its imports.
export const CHAT_CONTEXT_ROLES = ["work", "review", "analysis"];
export const CHAT_CONTEXT_STATES = ["planned", "working", "waiting", "done", "stopped"];
// A quota reading older than this may no longer be right: the card says so next to its age.
export const QUOTA_FRESH_MS = 30 * 60 * 1000;

const CONTEXT_TASK_STATES = {
  open: "planned", ready: "planned", claimed: "working", running: "working", validating: "working",
  needs_changes: "waiting", paused: "waiting", blocked: "waiting", submitted: "done", accepted: "done",
  failed: "stopped", cancelled: "stopped",
};
const contextTaskState = (state, fallback) => CONTEXT_TASK_STATES[state] || fallback;

// USO-T20: some apps have a quota for each group of models, and a week of its own for some model. The server says which windows count
// for each model and what they leave (`model_quota` of an app: quota_groups.py); no page has a list of groups or of models.
// `row`: a row of GET /composer/options or /composer/executors, or a connection that withAppQuota joined with one.
// The entry of a model: {state: "ok" | "low" | "least" | "spent", remaining_percent, resets_at, windows}, or null when the app has one
// quota for all its models. The level that agy carries in the id («gemini-3-flash-high») is not another quota. A model that is not in
// the list counts with every window, as the app's own model ("") does: its name is not known here.
const VARIANT_LEVEL = /-(?:low|medium|high|xhigh|max)$/;
function quotaKey(all, model) {
  if (Object.hasOwn(all, model)) return model;
  return Object.keys(all).find((name) => name.replace(VARIANT_LEVEL, "") === model.replace(VARIANT_LEVEL, "")) ?? "";
}
export function modelQuota(row, model = "") {
  const all = row?.model_quota;
  return (all && typeof all === "object" && all[quotaKey(all, String(model || ""))]) || null;
}

// Why a model cannot be chosen now, «no usage left · resets 5 Jan, 07:00»; "" when it can. Of a model whose name is not known here one of
// the windows ran out, and nobody says that it is its own: «may have no usage left».
export function modelSpentText(row, model = "") {
  const entry = modelQuota(row, model);
  if (entry?.state !== "spent") return "";
  const known = quotaKey(row.model_quota, String(model || "")) !== "";
  return [t(known ? "new_session.model_no_quota" : "new_session.own_model_no_quota"), resetText(entry.resets_at)].filter(Boolean).join(" · ");
}

// A connection as the chosen model finds it: its warning, the windows that count for it and, when they ran out, an app that cannot
// start. Every rule of the page that asks about a connection answers about the model with it.
export function rowForModel(row, model = "") {
  const entry = modelQuota(row, model);
  if (!entry) return row;
  const mine = { ...row, chosenQuota: entry, warning: ["low", "least"].includes(entry.state)
    ? { remaining_percent: entry.remaining_percent, resets_at: entry.resets_at } : null };
  const spent = modelSpentText(row, model);
  return !spent || row.available === false ? mine : { ...mine, available: false, reason: "quota_paused", modelSpent: { model, state: spent },
    limit: { code: "limit_reached", target: row.id, resets_at: entry.resets_at, suggestions: [] } };
}
const sameWindow = (one, other) => one?.window === other?.window && (one?.group ?? null) === (other?.group ?? null);
const quotaOfWindows = (list, item) => list.some((other) => sameWindow(item, other));
export function countedWindows(row) {
  const windows = Array.isArray(row?.quota?.windows) ? row.quota.windows : [];
  const mine = row?.chosenQuota?.windows;
  return Array.isArray(mine) ? windows.filter((item) => quotaOfWindows(mine, item)) : windows;
}

// MOD-T11: the one place that decides whether the chosen model of an app is gone, and its sentence; "" while it is there. Nobody puts
// another in its place: it stays chosen, nothing is sent with it, and the sentence leaves if the list has it again. ctx: { executorId,
// models: the ones the app offers, modelRetired: the ones it does not have any more, modelRefused: the ones it refused in its version,
// label: the name of a recipe }.
// A name in none of the three is one the person typed. agy has a model while any of its levels (`base-level`) is offered.
export function goneModelText(ctx, model) {
  const { executorId = "", label, models, modelRetired, modelRefused } = ctx || {}, app = label || appName(executorId);
  const offered = Array.isArray(models) ? models : [], has = (list) => Array.isArray(list) && list.includes(model);
  if (!model || has(offered)) return "";
  const agy = executorId === "antigravity_cli", name = agy ? model.replace(VARIANT_LEVEL, "") : model;
  const retired = agy ? offered.length > 0 && !offered.some((item) => item.replace(VARIANT_LEVEL, "") === name) : has(modelRetired);
  if (retired) return t("new_session.model_retired", { model: modelLabel(name), app });
  return !agy && has(modelRefused) ? t("new_session.model_refused_note", { model: modelLabel(name), app }) : "";
}

// The same for a connection that withAppQuota joined with the list of apps.
export const goneForRow = (row, model) => goneModelText({ executorId: row?.id, models: row?.offered_models, modelRetired: row?.model_retired,
  modelRefused: row?.model_refused }, model);

// The connections with what the list of apps (GET /composer/executors) says of each one: what its quota leaves to each model, and the
// pause that is saved now, which may be newer than the last check of the connection. MOD-T11: and which of its models are gone.
export function withAppQuota(payload, choices) {
  if (!Array.isArray(payload?.connections)) return payload;
  const list = Array.isArray(choices) ? choices : choices?.options || choices?.executors;
  const byId = new Map((Array.isArray(list) ? list : []).map((item) => [item?.executor_id || item?.id, item]));
  return { ...payload, connections: payload.connections.map((row) => {
    const { model_quota: quota, pause, models: offered, model_retired: retired, model_refused: refused } = byId.get(row?.id) || {};
    const gone = offered?.length > 0 && (retired?.length > 0 || refused?.length > 0 || row?.id === "antigravity_cli");
    return !quota && !pause && !gone ? row : { ...row, ...(quota ? { model_quota: quota } : {}),
      ...(gone ? { offered_models: offered, model_retired: retired || [], model_refused: refused || [] } : {}),
      ...(pause ? { pause, available: false, reason: "quota_paused" } : {}) };
  }) };
}

// A saved pause is not «limit reached»: another model of the app may have quota, and the app is stopped all the same. The day goes with
// the time, because it may not be today.
const PAUSE_TIME_FORMATS = Object.fromEntries(["en", "es"].map((language) => [language, new Intl.DateTimeFormat(language, {
  day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23" })]));
export function pauseText(pause) {
  const until = typeof pause?.until === "string" && pause.until.trim() ? new Date(pause.until) : null;
  return until && !Number.isNaN(until.getTime())
    ? t("new_session.paused_by_limit", { time: PAUSE_TIME_FORMATS[currentLanguage()].format(until) }) : t("new_session.paused_by_limit_no_time");
}

// GUI5-T70: one line per measured quota window; the windows the chosen `models` draw from say so. A model that is not known, or an app
// with one quota for all its models, marks nothing.
export function quotaWindowLines(row, models = []) {
  const windows = Array.isArray(row?.quota?.windows) ? row.quota.windows : [];
  const counted = models.flatMap((model) => modelQuota(row, model)?.windows || []);
  return quotaRemainingLines(row?.quota).map((line, index) => (quotaOfWindows(counted, windows[index])
    ? line + " · " + t("new_session.chain_confirm_quota_model") : line));
}

// One app's quota for the card: only windows with a measured figure («Not available» otherwise, never «0 %») and the age
// of the reading itself (`quota.observed_at`, never the row's `checked_at`). A clock ahead of the server is «just now».
// `since(iso, now)` words the age («3 hours ago»); without it the age is told as unknown, never guessed.
export function chatContextQuota(connection, now = Date.now(), since = null, models = []) {
  const quota = connection?.quota;
  const windows = (Array.isArray(quota?.windows) ? quota.windows : [])
    .filter((item) => typeof item?.used_percent === "number" && Number.isFinite(item.used_percent));
  const none = t("new_session.chat_context_quota_none");
  if (!windows.length) return { available: false, text: none, lines: [none], age: "", old: false };
  const text = formatQuotaLines({ windows }, { remaining: true }).join(" · ");
  const lines = quotaWindowLines({ ...connection, quota: { windows } }, models);
  const measured = stampOf(quota?.observed_at);
  if (measured === null || typeof since !== "function") return { available: true, text, lines, age: t("new_session.chat_context_age_unknown"), old: true };
  const at = Math.min(measured, now);
  const old = now - at > QUOTA_FRESH_MS;
  const age = since(new Date(at).toISOString(), now);
  return { available: true, text, lines, age: t(old ? "new_session.chat_context_measured_old" : "new_session.chat_context_measured", { age }), old };
}

export function chatContext({ appId = "", appName: ownName = "", task = null, chain = null, review = null, stopped = false,
  connections, now = Date.now(), nameOf = null, since = null } = {}) {
  const named = (id) => (typeof nameOf === "function" && nameOf(id)) || t("app.name.unknown");   // never the raw id
  if (!appId || !task) return { rows: [], summary: "" };
  const byApp = new Map();
  const add = (id, role, state) => {
    if (!id) return;   // an app nobody named is not invented
    if (!byApp.has(id)) byApp.set(id, []);
    byApp.get(id).push({ role, state });
  };
  // The person stopped this chat's app: what it was doing is stopped; a finished result stays finished.
  let own = contextTaskState(task?.state, "waiting");
  if (stopped && own !== "done") own = "stopped";
  if (review?.reviews) add(appId, "review", own);            // the reviewer's own chat
  else if (review?.analyzes) add(appId, "analysis", own);    // the author's analysis, in its own chat
  else {
    add(appId, "work", own);
    if (chain && typeof chain === "object") {
      const plan = chain.plan || {};
      // GUI5-T60: a quota warning does not stop the chain, it waits for the person at that step; the next ones are planned.
      const waits = chain.stop === "quota_warning";
      const step = (waits && chain.quota_warning?.step) || chain.step || "";
      const halted = !waits && (Boolean(chain.stop) || step === "stopped");
      const current = review?.task_id && review.task_id === chain.reviewer_task_id ? review : null;
      // The app the review really runs on (a fallback may have changed it) wins over the plan's.
      const reviewer = current?.executor_id || plan.reviewer?.executor_id || "";
      let reviewState = step === "reviewing" ? contextTaskState(current?.state, "planned")
        : step === "applying" ? "planned"
        : ["analyzing", "waiting_person", "stopped"].includes(step) ? contextTaskState(current?.state, "done")
        : "planned";
      if (waits && step === "reviewing") reviewState = "waiting";
      if (halted && reviewState !== "done") reviewState = "stopped";
      add(reviewer, "review", reviewState);
      // The analysis runs with the author's app, as the plan says.
      if (plan.analyze && plan.author?.executor_id) {
        const analysed = Boolean(chain.analysis_result) || (Boolean(chain.analysis_task_id) && !halted);
        let analysisState = step === "analyzing" ? (waits ? "waiting" : "working")
          : ["waiting_person", "stopped"].includes(step) && analysed ? "done" : "planned";
        if (halted && analysisState !== "done") analysisState = "stopped";
        add(plan.author.executor_id, "analysis", analysisState);
      }
    } else if (review?.task_id) {
      add(review.executor_id, "review", contextTaskState(review.state, "planned"));
    }
  }
  const list = connections?.connections || (Array.isArray(connections) ? connections : null);
  const rows = [...byApp].map(([id, roles]) => {
    const ordered = [...roles].sort((a, b) => CHAT_CONTEXT_ROLES.indexOf(a.role) - CHAT_CONTEXT_ROLES.indexOf(b.role));
    return {
      appId: id, name: (id === appId && ownName) || named(id), colorKey: chatAppColor(id),
      roles: ordered.map((item) => ({ ...item, text: t("new_session.chat_context_role." + item.role,
        { state: t("new_session.chat_context_state." + item.state) }) })),
      quota: list ? chatContextQuota(list.find((item) => item?.id === id) || null, now, since) : null,
    };
  });
  const working = rows.filter((row) => row.roles.some((item) => item.state === "working")).map((row) => row.name);
  return { rows, summary: working.length ? t("new_session.chat_context_now", { apps: working.join(", ") }) : t("new_session.chat_context_idle") };
}

export const questionAttemptKey = (taskId, attempt, resultRef) => taskId && Number.isInteger(attempt) && resultRef
  ? taskId + ":" + attempt + ":" + resultRef : "";

// The turns of launch_status in order: [{role: "user", text} | {role: "bot", attempt, outcome, summary}], or null when the
// status has none (a chat read before turns existed is drawn as before).
export function followUpTurns(turns) {
  if (!Array.isArray(turns) || turns.length === 0) return null;
  const list = turns.filter((turn) => turn && (turn.by === "person" || turn.by === "app")).map((turn) => (turn.by === "person"
    ? { role: "user", text: typeof turn.text === "string" ? turn.text : "" }
    : { role: "bot", attempt: turn.attempt ?? null, outcome: typeof turn.outcome === "string" ? turn.outcome : "",
      summary: typeof turn.summary === "string" ? turn.summary : "" }));
  return list.length > 0 ? list : null;
}

// A status read after an approved POST lost the network. `null` is a confirmed 404 for a new launch;
// `undefined` is an unreadable status. A follow-up is received when its recorded turns or attempt grew.
export function cutReceipt(kind, data, before = null) {
  if (data === undefined) return "unknown";
  if (kind === "launch") return data?.task ? "received" : "not_received";
  if (!data?.task || !before?.task) return "unknown";
  const turns = Array.isArray(data.turns) ? data.turns.length : 0;
  const previousTurns = Array.isArray(before.turns) ? before.turns.length : 0;
  return turns > previousTurns || (data.task.attempt ?? 0) > (before.task.attempt ?? 0) ? "received" : "not_received";
}

const APP_CANNOT_RESUME = ["resume_not_supported", "session_not_created_by_framework"];
// Why the app cannot go on with this session, in a plain sentence (the server's reason codes of 409 resume_unavailable).
// No reason (a chat read again after a reload, the follow-up still waiting): the plain «saved, but it did not go on».
export const resumeReasonKey = (reason) => (reason === "" ? "new_session.resume_waiting" : reason === "session_open_in_app"
  ? "new_session.resume_open_in_app" : APP_CANNOT_RESUME.includes(reason) ? "new_session.resume_not_supported" : "new_session.resume_no_session");
// GUI5-T80: why a follow-up was refused because its session cannot go on; "" for any other refusal. The route has its own code
// (resume_unavailable), but what the app's adapter or the store say comes in their envelope: 422 invalid_request with the reason
// in details.code (agy, a Copilot session of another program), 409 invalid_state with it in details.reason.
const NO_SESSION = [...APP_CANNOT_RESUME, "no_stored_session", "session_retired", "session_open_in_app"];
export function resumeRefused(error) {
  const found = [error?.details?.code, error?.details?.reason, error?.code].find((reason) => NO_SESSION.includes(reason));
  return found || (error?.code === "resume_unavailable" ? error.details?.reason || "unknown" : "");
}

// An attempt's usage as {total, input, output} (the shape compactTokens reads), or null: no figure is ever shown as 0.
const tokenCount = (value) => (typeof value === "number" && Number.isFinite(value) && value > 0 ? value : null);
export function attemptTokens(usage) {
  if (!usage || typeof usage !== "object" || Array.isArray(usage)) return null;
  const tokens = { total: tokenCount(usage.total_tokens), input: tokenCount(usage.input_tokens), output: tokenCount(usage.output_tokens) };
  return tokens.total === null && tokens.input === null && tokens.output === null ? null : tokens;
}

export function attemptTokensText(usage) {
  const tokens = attemptTokens(usage);
  return tokens ? compactTokens(tokens) : "";
}

// «5 s», «3 min 12 s», «1 h 2 min»; a clock behind the server's never shows a negative time.
export function elapsedClock(ms) {
  const total = Math.floor((Number.isFinite(ms) && ms > 0 ? ms : 0) / 1000);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = total % 60;
  if (hours > 0) return t("new_session.track_clock_hours", { hours, minutes });
  if (minutes > 0) return t("new_session.track_clock_minutes", { minutes, seconds });
  return t("new_session.track_clock_seconds", { seconds });
}

const stampOf = (value) => {
  const parsed = typeof value === "string" ? Date.parse(value) : NaN;
  return Number.isFinite(parsed) ? parsed : null;
};

// When the run began: the attempt's start (the last routing) or, before the task exists, the click; null when neither is known.
export function trackStart(task, clickedAt) {
  const routings = Array.isArray(task?.routings) ? task.routings : [];
  return stampOf(routings[routings.length - 1]?.created_at) ?? (Number.isFinite(clickedAt) ? clickedAt : null);
}

// UX-T17b: the step codes of ``executor.progress`` (closed list) and how old a progress may be to still say «now».
const STEP_KEYS = {
  reading: "new_session.step.reading", editing: "new_session.step.editing", running_command: "new_session.step.running_command",
  searching: "new_session.step.searching", thinking: "new_session.step.thinking", writing_answer: "new_session.step.writing_answer",
  waiting_approval: "new_session.step.waiting_approval",
};
export const PROGRESS_FRESH_MS = 60000;

// The live step of the status (``progress``: {step, tokens_in, tokens_out, at}) as {step, name, tokens}, or null when there is none,
// it is older than a minute, or the code is «unknown» or not on the list. The words come only from the fixed names, never from the
// event: nothing the app printed can reach the line. A figure that is not a number is no figure.
export function liveStep(progress, now) {
  if (!progress || typeof progress !== "object" || Array.isArray(progress)) return null;
  const { step } = progress;
  if (typeof step !== "string" || !Object.hasOwn(STEP_KEYS, step)) return null;
  const at = stampOf(progress.at);
  if (at === null || !(now - at < PROGRESS_FRESH_MS)) return null;
  return { step, name: t(STEP_KEYS[step]), tokens: attemptTokensText({ input_tokens: progress.tokens_in, output_tokens: progress.tokens_out }) };
}

// The line of the app's bubble: {phase, text, clock}. The time counts from the attempt's start (the last routing) or,
// before the task exists, from the click; «Done» adds how long it took and the tokens when there is a figure. A failure
// is today's sentence (failed); a state that is neither working nor done says its plain name. UX-T17b: while it works and the
// status brings a fresh ``progress``, the text is «Working · Reading files · 12 k tokens»; ``step`` and ``announce`` («Working ·
// Reading files», what a screen reader hears) come only then. Approval and a stalled run win over the step.
export function executorTrackLine({ task = null, launch = null, failed = "", clickedAt = null, now = Date.now(), usage = null,
  progress = null, folder = true } = {}) {
  if (failed) return { phase: "failed", text: failed, clock: "" };
  const attempts = Array.isArray(task?.attempts) ? task.attempts : [];
  const started = trackStart(task, clickedAt);
  const state = task?.state || (launch?.outcome === "submitted" ? "submitted" : "");
  if (state === "submitted" || state === "accepted") {
    const latest = attempts[attempts.length - 1] || null;
    const ended = stampOf(latest?.created_at);
    const tokens = attemptTokensText(latest?.usage) || attemptTokensText(usage);
    const parts = [t("new_session.track_done"), started !== null && ended !== null ? elapsedClock(ended - started) : "", tokens];
    return { phase: "done", text: parts.filter(Boolean).join(" · "), clock: "" };
  }
  if (task && !TRACK_WORKING_STATES.includes(task.state)) return { phase: "other", text: executorTaskStateText(task), clock: "" };
  const attention = task?.continuity?.attention;
  if (attention?.kind === "approval_pending") return { phase: "approval", text: t("new_session.track_approval"), clock: "" };
  if (attention?.kind === "stalled") {
    const quiet = stampOf(attention.last_output_at) ?? started ?? now;
    const minutes = Math.max(1, Math.floor((now - quiet) / 60000));
    return { phase: "stalled", text: t("new_session.track_stalled", { minutes }), clock: "" };
  }
  const clock = started === null ? "" : elapsedClock(now - started);
  const live = liveStep(progress, now);
  if (live === null) return { phase: "working", text: t("new_session.track_working"), clock };
  // UX-T34: without a folder the only file the app reads is the message it was given.
  const name = live.step === "reading" && !folder ? t("new_session.step.reading_message") : live.name;
  const announce = t("new_session.track_working") + " · " + name;
  return { phase: "working", text: live.tokens ? announce + " · " + live.tokens : announce, clock, step: live.step, announce };
}

// GUI5-T36: the executor picker is a list of apps with their models. UX-T33: and, apart from them, one control of effort.
// Effort levels go from the lightest to the heaviest; a value this list does not know goes last, in alphabetical order.
export const EFFORT_ORDER = ["none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"];
const EFFORT_LABELS = {
  low: "model_picker.effort_low", medium: "model_picker.effort_medium", high: "model_picker.effort_high",
  xhigh: "model_picker.effort_xhigh", max: "model_picker.effort_max", ultra: "model_picker.effort_ultra",
};
// UX-T33: the level a person who never chose one starts with.
export const DEFAULT_EFFORT = "medium";

export function orderEfforts(efforts) {
  const list = [...new Set((Array.isArray(efforts) ? efforts : []).filter((item) => typeof item === "string" && item))];
  const rank = (value) => (EFFORT_ORDER.includes(value) ? EFFORT_ORDER.indexOf(value) : EFFORT_ORDER.length);
  return list.sort((a, b) => rank(a) - rank(b) || (a < b ? -1 : a > b ? 1 : 0));
}

// The level's name where there is one (Low, Normal, High…); otherwise the raw value.
export const effortLabel = (value) => (Object.hasOwn(EFFORT_LABELS, value) ? t(EFFORT_LABELS[value]) : String(value));

// UX-T33: the person chooses the level once, for every app and model. A model that does not have it uses the nearest one below, and
// without one below the lowest it has; "" when it gives no level this list knows. The server has the same rule (effort_levels.py).
export function fitEffort(levels, wanted) {
  const list = orderEfforts(levels);
  if (list.includes(wanted)) return wanted;
  const goal = EFFORT_ORDER.indexOf(EFFORT_ORDER.includes(wanted) ? wanted : DEFAULT_EFFORT);
  const known = list.filter((level) => EFFORT_ORDER.includes(level));
  return known.filter((level) => EFFORT_ORDER.indexOf(level) <= goal).pop() || known[0] || "";
}

// UX-T33: the levels of one model of an app. EXA-T27: `modelEfforts` is {model: [levels]} when the app itself says them; then a model
// it does not name (the app's own, or one a person typed) only gets the levels that every model has.
export function modelLevels({ model = "", efforts = [], modelEfforts = {}, refused = [] } = {}) {
  const map = modelEfforts && typeof modelEfforts === "object" ? modelEfforts : {};
  const lists = Object.values(map).filter(Array.isArray);
  const own = Object.hasOwn(map, model) && Array.isArray(map[model]) ? map[model]
    : lists.length ? lists.reduce((all, list) => all.filter((level) => list.includes(level))) : efforts;
  return orderEfforts(own).filter((level) => !refused.includes(level));
}

// UX-T33: what the control says under its levels: why there is only one, or none, or why the one in use is not the one the person chose.
// `wanted` is "" where nothing was adjusted (the chat that already runs).
export function effortNote({ levels = [], used = "", wanted = "" } = {}) {
  if (!levels.length) return t("new_session.effort_own");
  const lines = [];
  if (levels.length === 1) lines.push(t("new_session.effort_single"));
  else if (used && wanted && used !== wanted) {
    lines.push(used === levels[levels.length - 1] ? t("new_session.effort_up_to", { level: effortLabel(used) })
      : t("new_session.effort_missing", { level: effortLabel(wanted), used: effortLabel(used) }));
  }
  if (used === "ultra") lines.push(t("new_session.effort_ultra_note"));
  return lines.join(" ");
}

// EXA-T21c: the CLI recipes the person activated, as rows of the app menu: {id, label, kind: "executor", selectable}. They come from
// the composer's list (``GET /gui/api/composer/executors``: only an app that is on has a row, and ``available`` says it has models and
// levels); the name is the one the server gives (the recipe's own), or its id. Anything that is not a recipe row is left out.
export function recipeChoices(composerOptions) {
  const list = Array.isArray(composerOptions) ? composerOptions : composerOptions?.options;
  if (!Array.isArray(list)) return [];
  return list
    .filter((row) => row && typeof row === "object" && row.surface === "recipe_cli" && row.available === true
      && typeof row.executor_id === "string" && row.executor_id !== "")
    .map((row) => ({ id: row.executor_id, label: typeof row.label === "string" && row.label.trim() ? row.label.trim() : row.executor_id,
      kind: "executor", selectable: true }));
}

// The chosen app goes first; the others keep their order.
export function orderExecutorChoices(choices, firstId) {
  const list = Array.isArray(choices) ? choices : [];
  return [...list.filter((item) => firstId && item?.id === firstId), ...list.filter((item) => !firstId || item?.id !== firstId)];
}

// agy puts the level inside the model id (`base-level`); variants come from groupAgyModels.
const agyParts = (model) => ({ base: model.replace(VARIANT_LEVEL, ""), level: (VARIANT_LEVEL.exec(model)?.[0] || "").slice(1) });
function splitVariant(variants, model) {
  for (const item of variants) {
    if (model === item.base) return { base: item.base, level: "" };
    for (const level of item.efforts) if (model === `${item.base}-${level}`) return { base: item.base, level };
  }
  const parts = agyParts(String(model || ""));      // MOD-T11: only that level is gone; the model is still there
  return variants.some((item) => item.base === parts.base) ? parts : null;
}

// EXA-T20d: the shape of a model name a person may type (the server's rule: letters, digits and . _ : @ / + -, 80 at most, no «..»).
const MODEL_NAME = /^[A-Za-z0-9][A-Za-z0-9._:@\/+-]{0,79}$/;
export const validModelName = (value) => typeof value === "string" && MODEL_NAME.test(value) && !value.includes("..");

// ctx: { executorId, models, efforts, modelEfforts, variants, selected: { executorId, model, effort }, wanted, effortStates, effortRefused,
// modelStates, modelRefused, modelRetired, available, ownDefault } for one app row. OFA-T17: an active app that gives no list of models uses its
// own: the model is "" (sent as null) and says «App's default». Copilot is the exception: it always needs a model. EXA-T26: with
// `ownDefault` the app has a list and also its own model, which goes first and is the one a new chat starts with. EXA-T20b: effortStates is {level: "checked" | "unverified"} and effortRefused is
// {model: [levels the app refused]}. EXA-T20d: modelStates is {model: "checked" | "unverified"} and modelRefused is [models the
// app refused in its version]; an app that sends modelStates (and has no grouped models) also takes a model the person types.
// UX-T33: `wanted` is the level the person chose for everything, and the row uses the nearest one its model has; without it (the chat
// that already runs) the level is the one in `selected`, as it is.
// USO-T20: `modelQuota` is what the quota of the app leaves to each model (`model_quota` of its row): a model without quota stays in the
// list with its reason in `spent`, cannot be chosen, and the one that was chosen is never changed.
// MOD-T11: the chosen model that is gone (goneModelText) stays the one of the row, and cannot be sent or chosen again.
function pickerContext(ctx) {
  const { executorId = "", models = [], efforts = [], modelEfforts = {}, variants = [], selected = {}, wanted = "", effortStates = {},
    effortRefused = {}, modelStates = {}, modelRefused = [], modelQuota: quotaByModel = null, available = false, ownDefault = false } = ctx || {};
  const grouped = Array.isArray(variants) && variants.length > 0;
  const mine = Boolean(executorId) && selected?.executorId === executorId;
  const list = Array.isArray(models) ? models : [];
  const refusedMap = effortRefused && typeof effortRefused === "object" ? effortRefused : {};
  const stateMap = modelStates && typeof modelStates === "object" ? modelStates : {};
  const refusedModels = Array.isArray(modelRefused) ? modelRefused : [];
  const allowOther = !grouped && Object.keys(stateMap).length > 0;
  const ownModel = Boolean(executorId) && executorId !== "copilot_cli" && available === true && !grouped && (ownDefault === true || list.length === 0);
  const first = ownModel ? "" : list[0] || "";
  // A model the launch may send: one of the app's list, or (a person's typed name) one of a valid shape that was not refused.
  const usable = (model) => (grouped ? Boolean(splitVariant(variants, model)) : list.includes(model) || (ownModel && model === "")
    || (allowOther && validModelName(model) && !goneModelText(ctx, model)));
  const gone = mine ? goneModelText(ctx, selected.model) : "";
  const refusedOf = (model) => (Array.isArray(refusedMap[model]) ? refusedMap[model] : []);
  return {
    grouped, mine, selected: selected || {}, wanted, variants: grouped ? variants : [],
    models: list, levelsOf: (model) => (goneModelText(ctx, model) ? [] : modelLevels({ model, efforts, modelEfforts, refused: refusedOf(model) })),
    states: effortStates && typeof effortStates === "object" ? effortStates : {},
    modelStates: stateMap, refusedModels, allowOther, ownModel, usable, first, gone,
    refusedOf, spentOf: (model) => modelSpentText({ model_quota: quotaByModel }, model),
    // The model of the row: the chosen one, or the one the app starts with.
    shown: () => (gone || (mine && usable(selected.model)) ? selected.model : first),
    current: grouped && mine ? splitVariant(variants, selected.model) : null,
  };
}

// EXA-T20d: true when the launch may send this model for the app row of ctx (the one place that rule lives).
export const usableModel = (ctx, model) => pickerContext(ctx).usable(model);

// UX-T33: what a launch sends and the button shows for `model` (without it, the chosen one, or the one the app starts with) with the
// level the person chose for everything: { model, effort, base, level }. agy carries the level in the id of the model (`base-level`),
// so its `effort` is "". The one place that rule lives.
export function settleChoice(ctx, model) {
  const c = pickerContext(ctx);
  if (c.grouped) {
    const own = model === undefined ? c.current : splitVariant(c.variants, model);
    const item = c.variants.find((entry) => entry.base === own?.base) || (model === undefined && !c.gone ? c.variants[0] : null);
    if (!item) return { model: model ?? c.selected.model, effort: "", ...agyParts(model ?? c.selected.model) };
    const level = c.wanted ? fitEffort(item.efforts, c.wanted) : own?.level || "";
    return { model: level ? `${item.base}-${level}` : item.base, effort: "", base: item.base, level };
  }
  const name = model ?? c.shown();
  const level = c.wanted ? fitEffort(c.levelsOf(name), c.wanted) : c.mine ? c.selected.effort || "" : "";
  return { model: name, effort: level, base: name, level };
}

// The models of one app and the levels of its chosen model: { grouped, model, models: [{ value, label, checked }],
// efforts: [{ value, label, checked }], used, note, gone }. agy shows each base model once. MOD-T11: `gone` is the sentence of a chosen
// model that is gone, or ""; that model is the last one of the list, chosen and with the same sentence.
export function executorPanel(ctx) {
  const c = pickerContext(ctx);
  const settled = settleChoice(ctx);
  const levels = c.grouped ? orderEfforts(c.variants.find((item) => item.base === settled.base)?.efforts) : c.levelsOf(settled.model);
  const efforts = levels.map((value) => ({ value, label: effortLabel(value), checked: c.mine && value === settled.level,
    unverified: !c.grouped && c.states[value] === "unverified" }));
  const effort = { efforts, used: settled.level, note: c.gone ? "" : effortNote({ levels, used: settled.level, wanted: c.wanted }), gone: c.gone };
  const goneRow = c.gone ? [{ value: settled.base, label: settled.base, checked: true, gone: c.gone }] : [];
  const spent = (model) => (c.spentOf(model) ? { spent: c.spentOf(model) } : {});
  if (c.grouped) {
    return { grouped: true, model: settled.base, refused: [], ...effort,
      models: [...c.variants.map((item) => ({ value: item.base, label: item.base, checked: item.base === c.current?.base, ...spent(item.base) })), ...goneRow] };
  }
  // EXA-T20d: a model a person typed stays in the panel, chosen and «not checked», until the app's own list has it. A model the
  // app has not confirmed carries `unverified`; the models it refused in this version are in `refusedModels` (never offered).
  const typed = c.allowOther && c.mine && c.selected.model && !c.models.includes(c.selected.model) && c.usable(c.selected.model)
    ? [c.selected.model] : [];
  return {
    grouped: false, model: settled.model, refused: c.refusedOf(settled.model), other: c.allowOther, refusedModels: c.refusedModels, ...effort,
    models: [...(c.ownModel ? [{ value: "", label: t("new_session.app_model"), checked: c.mine && !c.selected.model, ...spent("") }] : []),
      ...[...c.models, ...typed].map((value) => ({ value, label: value, checked: c.mine && value === c.selected.model,
        ...(c.modelStates[value] === "unverified" || typed.includes(value) ? { unverified: true } : {}), ...spent(value) })), ...goneRow],
  };
}

// What a radio chooses: { model, effort, level, done } or null for a value the row does not have. A model keeps the level the person
// chose, or its nearest one, and `done` is false while there is a level to look at. A level is of the chosen model: `level` names it,
// so the caller remembers it for every app, and it closes the menu.
export function pickExecutorChoice(ctx, kind, value) {
  const c = pickerContext(ctx);
  if (kind === "model") {
    if (c.grouped ? !c.variants.some((item) => item.base === value) : !c.usable(value)) return null;   // EXA-T20d: also a valid name a person typed
    if (c.spentOf(value)) return null;
    const { model, effort } = settleChoice({ ...ctx, wanted: c.wanted || DEFAULT_EFFORT }, value);
    const levels = c.grouped ? c.variants.find((item) => item.base === value).efforts : c.levelsOf(value);
    return { model, effort, level: "", done: !levels.length };
  }
  const panel = kind === "effort" ? executorPanel(ctx) : null;
  if (!panel?.efforts.some((item) => item.value === value) || (!panel.model && !c.ownModel)) return null;
  return { model: c.grouped ? `${panel.model}-${value}` : panel.model, effort: c.grouped ? "" : value, level: value, done: true };
}

// The gray «model · level» of the chosen app: the current choice, or the one the app starts with.
export function executorChoiceParts(ctx) {
  const c = pickerContext(ctx);
  const { base, level } = settleChoice(ctx);
  if (!base && !c.ownModel) return [];
  return [base || t("new_session.app_model"), ...(level ? [effortLabel(level)] : [])];
}

// The short quota line of an app row, «72 % used (28 % left)», from the window closest to its limit (the limits chip's
// rule). null only when the app reports no percentage (never an invented «0 %»); a limit still shows its real figure beside the
// row's own limit text.
export function executorQuotaShort(connection) {
  const row = appLimitRows({ connections: connection ? [{ ...connection, quota: { windows: countedWindows(connection) } }] : [] })[0];
  if (!row) return null;
  return { used: row.used, text: t("limits.detail_summary", { used: percentText(row.used), left: percentText(row.remaining) }) };
}

// GUI5-T38: with an executor, «↑» (or Enter) is the person's approval and launches at once. The confirmation card still shows
// when at least one of these holds, in this order: the task can edit the chosen folder; a quota window of the app is at 90 % or
// more, or at its limit; the app brings a quota warning (agy's 15 % floor). A fixed app notice (agy's «each launch requires
// approval») is information, not a risk: the send is that approval. facts: { folder, connection (the row of GET /gui/api/connections), choice (the picker's row) }.
// USO-T20: with a connection of rowForModel, both reasons are about the chosen model and not about the app.
const nearlyUsed = (item) => item?.state === "limit_reached"
  || (typeof item?.used_percent === "number" && Number.isFinite(item.used_percent) && item.used_percent >= NEAR_LIMIT_PERCENT);

export function launchConfirmReasons({ folder = null, connection = null, choice = null } = {}) {
  const reasons = [];
  if (folder && folder.available !== false && folder.permission === "write") reasons.push("folder_write");
  if (countedWindows(connection).some(nearlyUsed)) reasons.push("quota_near");
  if (connection?.warning || (!connection?.chosenQuota && choice?.warning)) reasons.push("app_warning");
  return reasons;
}

export const needsLaunchConfirm = (facts) => launchConfirmReasons(facts).length > 0;

// One plain line per reason, for the card. The quota line names the real figure («92 % used (8 % left)») or none at all.
// GUI5-T57: a folder that could not be read has no name; its line says so instead of ending in an empty one.
// GUI5-T70: a folder that is no longer in the list (`removed`) was read: its line says that, not that it could not be read.
// GUI5-T68: `asksLater`: this confirmation does not accept the app's quota warning; the chat asks when the step meets it.
export function launchConfirmLines(reasons, { folder = null, connection = null, app = "", asksLater = false } = {}) {
  const place = [folder?.name, folder?.path].find((value) => typeof value === "string" && value.trim());
  const lines = {
    folder_write: () => (place ? t("new_session.confirm_reason_write", { name: place })
      : t(folder?.removed ? "new_session.confirm_reason_write_removed" : "new_session.confirm_reason_write_unread")),
    quota_near: () => {
      const quota = executorQuotaShort(connection);
      return quota ? t("new_session.confirm_reason_quota", { quota: quota.text }) : t("new_session.confirm_reason_quota_plain");
    },
    app_warning: () => t(asksLater ? "new_session.confirm_reason_warning_ask" : "new_session.confirm_reason_warning", { app }),
  };
  return (Array.isArray(reasons) ? reasons : []).filter((code) => Object.hasOwn(lines, code)).map((code) => lines[code]());
}

// GUI5-T26: the «Folder» row of the box. The warning codes of a project folder are read here in plain words, and a code with
// no words is left out: the screen never shows a code. The warnings explain a risk; none of them blocks the choice.
const FOLDER_WARNING_KEYS = {
  wide_folder: "new_session.folder_warning_wide",
  cloud_synced: "new_session.folder_warning_cloud",
  no_git_history: "new_session.folder_warning_no_git",
  framework_folder: "new_session.folder_warning_framework",
  contains_framework: "new_session.folder_warning_contains_framework",
};
// GUI5-T34: the same codes in a few words, for the one-line summary that folds the warnings on a phone.
const FOLDER_WARNING_SHORT_KEYS = {
  wide_folder: "new_session.folder_warning_short_wide",
  cloud_synced: "new_session.folder_warning_short_cloud",
  no_git_history: "new_session.folder_warning_short_no_git",
  framework_folder: "new_session.folder_warning_short_framework",
  contains_framework: "new_session.folder_warning_short_contains_framework",
};
const FRAMEWORK_WARNINGS = new Set(["framework_folder", "contains_framework"]);
const warningCodes = (value) => (Array.isArray(value?.warnings) ? value.warnings : []).map((item) => item?.code);

export function folderWarningLines(folder) {
  return [...new Set(warningCodes(folder))].filter((code) => FOLDER_WARNING_KEYS[code]).map((code) => t(FOLDER_WARNING_KEYS[code]));
}

export function folderWarningShort(folder) {
  return [...new Set(warningCodes(folder))].filter((code) => FOLDER_WARNING_SHORT_KEYS[code]).map((code) => t(FOLDER_WARNING_SHORT_KEYS[code]));
}

// A folder (or the answer of a write request) that is, or holds, the framework: the write note adds the framework risk.
export function folderFrameworkRisk(value) {
  return warningCodes(value).some((code) => FRAMEWORK_WARNINGS.has(code));
}

export function folderPermissionText(folder) {
  if (folder?.available === false) return t("new_session.folder_unavailable");
  return folder?.permission === "write" ? t("new_session.folder_can_edit") : t("new_session.folder_read_only");
}

export function folderButtonText(folder) {
  return folder ? t("new_session.folder_label", { name: folder.name || folder.path }) : t("new_session.folder_none");
}

// GUI5-T27: Coordinator and Single session only link their conversation to the folder (the run keeps folder_id as data);
// their agents neither work nor write there. Only an executor works in the folder, so only its summary shows the permission.
export function folderLinkText(folder) {
  return folder?.available === false ? t("new_session.folder_unavailable") : t("new_session.folder_link_note");
}

export function folderWhereText(folder) {
  return folder ? t("new_session.folder_where", { name: folder.name || folder.path, note: folderLinkText(folder) }) : "";
}

// GUI5-T30: an executor works in the folder, so its «Where» line names the permission instead of the Coordinator's note.
export function folderExecutorWhereText(folder) {
  return folder ? t("new_session.folder_where", { name: folder.name || folder.path, note: folderPermissionText(folder) }) : "";
}

// GUI5-T30: the executor tracking card says where the task is in plain words; the raw task.state, task.status and attempt
// outcome stay under «Technical details». The status (blocked, ready, claimed…) is the finer one, so it is read first.
const ATTEMPT_OUTCOME_TEXT = {
  get started() { return t("new_session.attempt.started"); },
  get running() { return t("new_session.attempt.running"); },
  get submitted() { return t("new_session.attempt.submitted"); },
  get failed() { return t("new_session.attempt.failed"); },
  get timeout() { return t("new_session.attempt.timeout"); },
  get cancelled() { return t("new_session.attempt.cancelled"); },
  get quota_exhausted() { return t("new_session.attempt.quota_exhausted"); },
  get blocked_open_session() { return t("new_session.attempt.blocked_open_session"); },
  get permission_blocked() { return t("new_session.attempt.permission_blocked"); },
  get secret_review_required() { return t("new_session.attempt.secret_review_required"); },
  get waiting_turn() { return t("new_session.attempt.waiting_turn"); },
};
// The same words as the plan thread's task states (plans.taskState.*, CHT-T06); an «open» task is one nobody claimed yet.
const TASK_STATE_KEYS = {
  blocked: "plans.taskState.blocked", ready: "plans.taskState.ready", claimed: "plans.taskState.claimed",
  running: "plans.taskState.running", paused: "plans.taskState.paused", validating: "plans.taskState.validating",
  needs_changes: "plans.taskState.needsChanges", submitted: "plans.taskState.submitted", accepted: "plans.taskState.accepted",
  failed: "plans.taskState.failed", cancelled: "plans.taskState.cancelled", open: "plans.taskState.ready",
};
const own = (map, key) => typeof key === "string" && Object.prototype.hasOwnProperty.call(map, key);

export function executorTaskStateText(task) {
  const key = own(TASK_STATE_KEYS, task?.status) ? TASK_STATE_KEYS[task.status]
    : own(TASK_STATE_KEYS, task?.state) ? TASK_STATE_KEYS[task.state] : "new_session.task_state_unknown";
  return t(key);
}

export function executorOutcomeText(outcome) {
  return own(ATTEMPT_OUTCOME_TEXT, outcome) ? ATTEMPT_OUTCOME_TEXT[outcome] : t("new_session.attempt.other");
}

// GUI5-T27: «New session» as the start screen to resume a folder. The modes a folder remembers; anything else is not a mode.
export const FOLDER_MODES = ["orchestrator", "single", "single-executor"];
const FOLDER_MODE_KEYS = {
  single: "new_session.single_session",
  "single-executor": "new_session.single_executor_session",
};

// UX-T42: simple mode has no «Coordinator»: with an office it is the whole office, and without one the page goes on as the chat with an app.
// An office that is not in the list (not read yet, or no longer installed) says nothing: which of the two it will be is not known.
// A folder last used with one area says only the name of the office: that chat was not with the whole office.
function folderModeText(folder, simple, office) {
  if (folder?.mode === "orchestrator") {
    if (!simple || (office && !folder.area_id)) return t(simple ? "new_session.coordinator_mode_simple" : "new_session.coordinator_mode");
    return folder.office_id ? "" : t("new_session.single_executor_session");
  }
  const key = FOLDER_MODE_KEYS[folder?.mode];
  return key ? t(key) : "";
}

// The line under a recent folder: its last office (by name; an id only in advanced mode, never in simple) and its last mode.
export function folderContextText(folder, offices = [], simple = true) {
  const office = (Array.isArray(offices) ? offices : []).find((item) => item?.id === folder?.office_id);
  const officeText = office ? office.name || (simple ? t("new_session.unnamed_office") : office.id)
    : folder?.office_id && !simple ? folder.office_id : "";
  return [officeText, folderModeText(folder, simple, office)].filter(Boolean).join(" · ");
}

// What one click on a recent folder brings back. An office that is no longer installed is dropped (offices === null: the list
// is not read yet, so the office route checks it); an area only counts with its office; executors are not offered inside an
// office, so a folder last used there with an executor goes back to Single session. No executor is ever chosen here.
export function folderResumePlan(folder, offices = null) {
  const wanted = typeof folder?.office_id === "string" ? folder.office_id : "";
  const known = offices === null || (Array.isArray(offices) && offices.some((item) => item?.id === wanted));
  const officeId = wanted && known ? wanted : "";
  const mode = FOLDER_MODES.includes(folder?.mode) ? folder.mode : "";
  return {
    officeId,
    areaId: officeId && typeof folder?.area_id === "string" ? folder.area_id : "",
    mode: officeId && mode === "single-executor" ? "single" : mode,
    project: typeof folder?.project_name === "string" ? folder.project_name : "",
    officeGone: Boolean(wanted) && !officeId,
  };
}

// The context a launch used, saved on its folder (PATCH /gui/api/project-folders/{id}); null clears a field. An executor
// task has no project, so its body leaves the folder's project as it was.
export function folderContextBody({ officeId = "", areaId = "", project, mode }) {
  return {
    office_id: officeId || null,
    area_id: officeId && areaId ? areaId : null,
    ...(project === undefined ? {} : { project_name: String(project || "").trim().slice(0, 200) || null }),
    mode: FOLDER_MODES.includes(mode) ? mode : null,
    touch: true,
  };
}

// The rows of «In this folder»: the sessions of the CLI apps (to «Sessions») and the framework's runs (to their thread). A
// subagent belongs to its session and is not listed; a run is named by its project, never by its workflow key.
const SESSION_SOURCES = { claude: "Claude", codex: "Codex", copilot: "Copilot", antigravity: "Antigravity" };

export function folderSessionRows(sessions) {
  return (Array.isArray(sessions) ? sessions : []).filter((item) => item && typeof item.id === "string" && !item.parent_id)
    .map((item) => {
      const run = item.source === "framework";
      const kind = run ? t("new_session.conversation") : SESSION_SOURCES[item.source] || "";
      const title = run ? item.project_title || item.project_name || kind
        : item.title || t("new_session.untitled_session");
      return { id: item.id, run, runId: run ? String(item.native_id || item.id.slice("framework:".length)) : "",
        title, kind: kind === title ? "" : kind, status: item.status || "unknown", when: item.updated_at || item.created_at || "" };
    });
}

// The run body names the chosen folder (the server links the run to it); a body without a folder is left as it was.
export function withFolder(body, folder) {
  return folder?.id ? { ...body, folder_id: folder.id } : body;
}

// Plain words for what the folder routes and the one-use approval answer; null when the answer is about something else.
const FOLDER_ERROR_KEYS = {
  folder_link_forbidden: "new_session.folder_error_link",
  folder_unavailable: "new_session.folder_error_unavailable",
  folder_invalid: "new_session.folder_error_invalid",
  desktop_dialog_unavailable: "new_session.folder_error_dialog_unavailable",
  dialog_already_open: "new_session.folder_error_dialog_open",
  workdir_conflict: "new_session.folder_error_conflict",
  person_required: "new_session.folder_error_person",
  approval_session_unavailable: "new_session.folder_error_session",
  missing_or_invalid_session: "new_session.folder_error_session",
  invalid_or_expired_code: "new_session.folder_error_expired",
  folder_changed: "new_session.folder_error_changed",
};

// Why a chosen folder is unavailable now, in plain words: a path that became a link or is no longer a usable folder says
// so; anything else (a drive or folder that is missing) asks to connect it or choose another one.
const UNAVAILABLE_KEYS = {
  folder_link_forbidden: "new_session.folder_error_link",
  folder_invalid: "new_session.folder_error_invalid",
};

export function folderUnavailableText(folder) {
  const key = UNAVAILABLE_KEYS[folder?.unavailable_reason];
  return key ? t(key) : t("new_session.folder_unavailable_note", { name: folder?.name || folder?.path || "" });
}

export function folderErrorText(failure) {
  const details = failure && typeof failure.details === "object" && failure.details ? failure.details : {};
  const key = FOLDER_ERROR_KEYS[details.reason] || FOLDER_ERROR_KEYS[details.cause];
  if (key) return t(key);
  if (failure?.status === 404 && details.folder_id) return t("new_session.folder_error_missing");
  return null;
}

// CUO-T06: pure limit-notice, agy floor warning and suggestion selection helpers (no DOM, no network).
const CONNECTION_LABELS = {
  gemini: "Gemini",
  openai: "OpenAI",
  ollama: "Ollama",
  claude_cli: "Claude",
  codex_cli: "Codex",
  copilot_cli: "Copilot",
  antigravity_cli: "Antigravity",
};
const MODEL_PROVIDER_IDS = new Set(["gemini", "openai", "ollama"]);
const EXECUTOR_PROVIDER_IDS = new Set(["claude_cli", "codex_cli", "copilot_cli", "antigravity_cli"]);

const LIMIT_TIME_FORMATS = Object.fromEntries(["en", "es"].map((language) => [language, new Intl.DateTimeFormat(language, {
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
})]));

export function connectionLabel(id) {
  return CONNECTION_LABELS[id] || String(id || "");
}

export function limitTimeText(resetsAt) {
  if (typeof resetsAt !== "string" && !(resetsAt instanceof Date)) return "";
  if (typeof resetsAt === "string" && !resetsAt.trim()) return "";
  const date = resetsAt instanceof Date ? resetsAt : new Date(resetsAt);
  if (Number.isNaN(date.getTime())) return "";
  return LIMIT_TIME_FORMATS[currentLanguage()].format(date);
}

export function limitReachedText(limitOrResetsAt) {
  const raw = limitOrResetsAt && typeof limitOrResetsAt === "object" && !(limitOrResetsAt instanceof Date)
    ? limitOrResetsAt.resets_at
    : limitOrResetsAt;
  const hhmm = limitTimeText(raw);
  return hhmm ? t("new_session.limit_resets_at", { time: hhmm }) : t("new_session.limit_no_reset");
}

export function quotaWarningText(warning) {
  if (!warning || typeof warning.remaining_percent !== "number" || !Number.isFinite(warning.remaining_percent)) {
    return null;
  }
  const leftValue = Math.min(Math.max(warning.remaining_percent, 0), 100);
  const usedValue = Math.round((100 - leftValue) * 10) / 10;
  const decimal = currentLanguage() === "es" ? "," : ".";
  const format = (value) => String(Math.round(value * 10) / 10).replace(".", decimal);
  return t("new_session.quota_warning", { used: format(usedValue), left: format(leftValue) });
}

export function buildLimitNotice(limit, connectionsPayload = null) {
  if (!limit || typeof limit !== "object") return null;
  const rows = Array.isArray(connectionsPayload?.connections) ? connectionsPayload.connections : [];
  const byId = new Map(rows.map((row) => [row.id, row]));
  const stopped = byId.get(limit.target);
  const rawSuggestions = Array.isArray(limit.suggestions) ? limit.suggestions : [];
  const suggestions = [];
  for (const id of rawSuggestions) {
    if (!id || suggestions.some((item) => item.id === id) || id === limit.target) continue;
    const row = byId.get(id);
    if (row && (row.available !== true || row.enabled !== true)) continue;
    suggestions.push({
      id,
      label: connectionLabel(id),
      kind: MODEL_PROVIDER_IDS.has(id) ? "model" : EXECUTOR_PROVIDER_IDS.has(id) ? "executor" : "other",
    });
    if (suggestions.length >= 3) break;
  }
  return {
    code: limit.code || "limit_reached",
    target: limit.target || "",
    resetsAt: limit.resets_at || null,
    text: stopped?.pause && stopped.available !== true ? pauseText(stopped.pause) : limitReachedText(limit),
    suggestions,
  };
}

export function selectOrchestratorSuggestion(suggestion, draft) {
  return {
    selectedConnection: suggestion?.id || null,
    draft: String(draft === null || draft === undefined ? "" : draft),
    sent: false,
  };
}

export function selectSingleModelSuggestion(suggestion, choices, task) {
  const keptTask = String(task === null || task === undefined ? "" : task);
  if (!suggestion || !suggestion.id) return { target: "single", model: "", confirmCloud: false, task: keptTask, sent: false };
  if (suggestion.kind === "executor") {
    return { target: "single-executor", executorId: suggestion.id, task: keptTask, sent: false };
  }
  const match = (choices || []).find((choice) => choice.provider === suggestion.id && choice.models?.length);
  return {
    target: "single",
    model: match ? match.models[0].id : "",
    confirmCloud: false,
    task: keptTask,
    sent: false,
  };
}

export function selectSingleExecutorSuggestion(suggestion, task) {
  const keptTask = String(task === null || task === undefined ? "" : task);
  if (!suggestion || !suggestion.id) return { target: "single-executor", executorId: "", task: keptTask, sent: false };
  if (suggestion.kind === "model") {
    return { target: "single", provider: suggestion.id, task: keptTask, sent: false };
  }
  return { target: "single-executor", executorId: suggestion.id, task: keptTask, sent: false };
}

// SEC-T04: secret review holding and resending with approval_id for POST /gui/api/new-session/interpret.
export const SECRET_REVIEW_REASON = "secret_review_required";
export const secretReviewNotice = () => t("new_session.secret_review_notice");

export function isSecretReviewRequired(interpretation) {
  return Boolean(interpretation && interpretation.reason === SECRET_REVIEW_REASON);
}

// UX-T28: cloudModel is the model the person said yes to; the server asks again when another one is in use by then.
export function interpretBody(text, { confirmCloud = false, approvalId = "", cloudModel = "" } = {}) {
  const body = { text: String(text || ""), confirm_cloud: Boolean(confirmCloud) };
  if (confirmCloud && cloudModel) body.cloud_model = String(cloudModel);
  if (approvalId) body.approval_id = String(approvalId);
  return body;
}

export function officeOptions(payload, mode = "advanced") {
  const offices = Array.isArray(payload?.offices) ? payload.offices : [];
  return [{ value: "", label: t("new_session.no_office") }, ...offices
    .filter((office) => office && typeof office.id === "string" && office.id)
    .map((office) => ({
      value: office.id,
      label: String(office.name || (mode === "simple" ? t("new_session.unnamed_office") : office.id)),
    }))];
}

export function officeRequestBody(text, office, confirmCloud = false) {
  return {
    text: String(text || ""),
    confirm_cloud: Boolean(confirmCloud),
    approval_id: null,
    office: String(office || ""),
  };
}

// The words of the «Oficinas» view (extensions/offices/model.js, LEVEL_TEXT); shared code cannot import a view.
export const OFFICE_LEVEL_TEXT = Object.freeze({
  get non_sensitive() { return t("new_session.privacy_normal"); },
  get sensitive() { return t("new_session.privacy_sensitive"); },
  get restricted() { return t("new_session.privacy_local_only"); },
  get none() { return t("new_session.privacy_no_level"); },
});

// The strictest level among the areas of the scene.
export function officeLevelText(scene) {
  const classes = Array.isArray(scene?.areas) ? scene.areas.map((area) => area?.data_class) : [];
  for (const level of ["restricted", "sensitive", "non_sensitive"]) {
    if (classes.includes(level)) return OFFICE_LEVEL_TEXT[level];
  }
  return OFFICE_LEVEL_TEXT.none;
}

export function officeAllowsCloud(scene) {
  const areas = Array.isArray(scene?.areas) ? scene.areas : [];
  return areas.length > 0 && areas.every((area) => area?.data_class === "non_sensitive");
}

export function officeAreaForBundle(bundle, offices) {
  const name = String(bundle || "");
  const matches = (Array.isArray(offices) ? offices : [])
    .map((office) => String(office?.id || ""))
    .filter(Boolean)
    .sort((left, right) => right.length - left.length);
  const officeId = matches.find((id) => name.startsWith(id + "__"));
  return officeId ? { officeId, areaId: name.slice(officeId.length + 2) } : null;
}

export function officeAreaPrivacy(privacy, areaId) {
  return (Array.isArray(privacy?.areas) ? privacy.areas : [])
    .find((area) => area?.id === areaId) || null;
}

export function officeAreaAllowsCloud(privacy, areaId) {
  const area = officeAreaPrivacy(privacy, areaId);
  return area?.data_class === "non_sensitive" && area.cloud_effective === true;
}

export function officeAreaRequiresLocal(privacy, areaId) {
  return !officeAreaAllowsCloud(privacy, areaId);
}

export function hasAvailableLocalModel(connections, routing) {
  const localConnection = (Array.isArray(connections?.connections) ? connections.connections : [])
    .some((connection) => connection?.id === "ollama" && connection.enabled === true && connection.available === true);
  if (!localConnection) return false;
  const localModels = new Set((Array.isArray(routing?.catalog_models) ? routing.catalog_models : [])
    .filter((model) => model?.provider === "ollama")
    .map((model) => model.id));
  const allowedModels = new Set((Array.isArray(routing?.steps) ? routing.steps : [])
    .flatMap((step) => Array.isArray(step?.model_options) ? step.model_options : []));
  return [...localModels].some((model) => allowedModels.has(model));
}

export function officeConnectionData(payload, scene) {
  if (!payload || typeof payload !== "object") return payload;
  const cloudAllowed = officeAllowsCloud(scene);
  const connections = Array.isArray(payload.connections) ? payload.connections : [];
  return {
    ...payload,
    connections: connections.filter((item) =>
      item?.id === "ollama" || (cloudAllowed && MODEL_PROVIDER_IDS.has(item?.id))),
  };
}

export function officeLimitNotice(notice, scene) {
  if (!notice || typeof notice !== "object") return notice;
  const cloudAllowed = officeAllowsCloud(scene);
  return {
    ...notice,
    suggestions: (Array.isArray(notice.suggestions) ? notice.suggestions : []).filter((item) =>
      item?.kind === "model" && (cloudAllowed || item.id === "ollama")),
  };
}

export function officeModelOptions(step, routing, cloudAllowed = true) {
  const options = Array.isArray(step?.model_options) ? step.model_options : [];
  if (cloudAllowed) return options;
  const local = new Set((Array.isArray(routing?.catalog_models) ? routing.catalog_models : [])
    .filter((model) => model?.provider === "ollama")
    .map((model) => model.id));
  return options.filter((model) => local.has(model));
}

export function officeModelValue(step, overrides, routing, cloudAllowed = true) {
  const override = overrides && overrides[step?.step_id];
  const selected = override && Object.prototype.hasOwnProperty.call(override, "model")
    ? override.model || ""
    : step?.model || "";
  return officeModelOptions(step, routing, cloudAllowed).includes(selected) ? selected : "";
}

export function officeExecutionModes(modes, cloudAllowed = true) {
  const choices = Array.isArray(modes) ? modes : [];
  return cloudAllowed ? choices : choices.filter((value) => value !== "cloud");
}

export const OFFICE_LEVEL_REQUIRED_TEXT = "new_session.office_level_required";

export function officeLevelRequiredText(failure) {
  return failure?.details?.reason === "office_level_required" ? t(OFFICE_LEVEL_REQUIRED_TEXT) : "";
}

export function createSecretReview({ text, requestText, confirmCloud = false, approvalId = "", cloudModel = "" }) {
  return {
    text: String(text || ""),
    requestText: String(requestText || ""),
    confirmCloud: Boolean(confirmCloud),
    approvalId: String(approvalId || ""),
    cloudModel: String(cloudModel || ""),
  };
}

export function secretResendRequest(pending) {
  return {
    text: pending ? pending.requestText : "",
    confirmCloud: Boolean(pending && pending.confirmCloud),
    approvalId: pending ? String(pending.approvalId || "") : "",
    cloudModel: pending ? String(pending.cloudModel || "") : "",
  };
}

export const STARTERS = [
  { id: "workflow", get label() { return t("new_session.starter_workflow"); } },
  { id: "continuar", get label() { return t("new_session.starter_continue"); } },
  { id: "ayuda", get label() { return t("new_session.starter_help"); } },
];
export const SOURCE_MODEL = "model";
export const SOURCE_KEYWORDS = "keywords";
export const RESUMABLE = ["waiting_human", "interrupted", "paused", "running", "queued"];   // in the order they are listed

// --- text matching ----------------------------------------------------------------------------------------------

const NAME_WEIGHT = 3;
const TEXT_WEIGHT = 1.5;
const STOPWORDS = new Set(("de del la las el los un una unos unas y o u e en a al ante con para por que se lo le les me mi mis tu tus " +
  "su sus es son ser fue sobre como mas muy ya hay quiero quiere necesito necesitas quisiera hacer haz trabajar trabajo workflow " +
  "workflows flujo flujos the of and or to for in on with an is are my want need make do it this that").split(" "));

// Lower case without accents: «Reunión» and «reunion» are the same word.
export function normalize(text) {
  return String(text === null || text === undefined ? "" : text).normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
}

function wordsOf(text) {
  const found = [];
  for (const word of normalize(text).split(/[^a-z0-9]+/)) if (word.length >= 2 && !found.includes(word)) found.push(word);
  return found;
}

// The words of what the user wrote that can say something: no filler words, no repeats.
export function keywords(text) {
  return wordsOf(text).filter((word) => !STOPWORDS.has(word));
}

// 1 for the same word; 0.6 for words that share a stem (resumir/resumen, documento/documentos); 0.5 when the query is
// the start of a longer word (a name typed halfway); 0 otherwise.
function wordScore(query, word) {
  if (query === word) return 1;
  const shorter = Math.min(query.length, word.length);
  let common = 0;
  while (common < shorter && query[common] === word[common]) common += 1;
  if (common >= 5 || (common >= 4 && common === shorter)) return 0.6;
  if (query.length >= 3 && word.startsWith(query)) return 0.5;
  return 0;
}

const compare = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
export const entryKey = (entry) => (entry.bundle || "") + "|" + entry.id;
const byOrigin = (a, b) => compare(a.bundle || "", b.bundle || "") || compare(a.id, b.id);

export function originLabel(entry) {
  return entry.bundle ? t("new_session.bundle_origin", { name: readableName(entry.bundle) }) : t("new_session.framework_origin");
}

// The line a workflow card shows under its name.
export function cardDescription(entry) {
  if (entry.description) return entry.description;
  if (entry.unreadable) return t("new_session.workflow_unreadable");
  return entry.described ? t("new_session.workflow_no_description") : t("new_session.reading_description");
}

// Workflows that match the text, best first: [{ entry, score, matched }]. The name weighs double the description.
// Same input, same order: ties break by origin and id.
export function matchWorkflows(text, catalog, { limit = Infinity } = {}) {
  const query = keywords(text);
  if (!query.length) return [];
  const found = [];
  for (const entry of catalog || []) {
    const nameWords = wordsOf(String(entry.id).replace(/[_-]+/g, " "));
    const textWords = wordsOf(entry.description);
    let score = 0;
    const matched = [];
    for (const word of query) {
      let best = 0;
      for (const candidate of nameWords) best = Math.max(best, NAME_WEIGHT * wordScore(word, candidate));
      for (const candidate of textWords) best = Math.max(best, TEXT_WEIGHT * wordScore(word, candidate));
      if (best > 0) { score += best; matched.push(word); }
    }
    if (matched.length === 0) continue;
    if (matched.length === query.length) score += 1;       // everything the user said is covered
    found.push({ entry, score, matched });
  }
  found.sort((a, b) => b.score - a.score || byOrigin(a.entry, b.entry));
  return found.slice(0, limit);
}

export const sortCatalog = (catalog) => [...catalog].sort(byOrigin);
const everyone = (catalog) => sortCatalog(catalog || []).map((entry) => ({ key: entryKey(entry), matched: [] }));

// --- commands ---------------------------------------------------------------------------------------------------

// "/workflow", "/continuar" and "/ayuda" (and "/workflows"), with optional text after them. Anything else that starts
// with a slash is not a command: it is an answer or free text (a path, for instance).
export function parseCommand(text) {
  const match = /^\/(workflows?|continuar|ayuda)(?:\s+([\s\S]*))?$/i.exec(String(text || "").trim());
  if (!match) return null;
  const name = match[1].toLowerCase();
  return { name: name === "workflows" ? "workflow" : name, rest: (match[2] || "").trim() };
}

// --- questions --------------------------------------------------------------------------------------------------

function derivedDescription(item) {
  const parts = [t("new_session.derived_input")];
  if (item.used_in && item.used_in.length) parts.push(t("new_session.input_used_in", { locations: item.used_in.join(", ") }));
  if (item.prompt_line) parts.push(t("new_session.input_prompt_line", { line: item.prompt_line }));
  return parts.join(" ");
}

const PROJECT_QUESTION = {
  key: PROJECT_KEY, source: "project", name: "project", get label() { return t("new_session.project"); }, kind: "text", choices: [], required: true,
  get description() { return t("new_session.project_description"); },
  get example() { return t("new_session.project_example"); },
};

// One question per input of the workflow, in the order the server sends them, and the project name last. The optional
// extra-context inputs («..._context») are not asked: they stay in the form. `plain` (an office in simple mode): an input without
// a description is only its name, never the pieces inside that use it.
export function buildQuestions(spec, plain = false) {
  const questions = [];
  for (const item of (spec && spec.inputs) || []) {
    if (item.context && !item.required) continue;
    const choices = item.type === "choice" ? [...(item.choices || [])] : [];
    questions.push({
      key: item.name, source: "input", name: item.name, label: item.label || item.name,
      kind: choices.length ? "choice" : item.type === "long_text" ? "long_text" : "text", choices,
      required: Boolean(item.required),
      description: item.description || (plain ? "" : derivedDescription(item)),
      example: item.type === "choice" ? "" : item.example || "",
    });
  }
  questions.push({ ...PROJECT_QUESTION });
  return questions;
}

// { value } when the answer is acceptable (trimmed, and the exact spelling of a choice), { error } when it is not.
export function validateAnswer(question, raw) {
  const value = String(raw === null || raw === undefined ? "" : raw).trim();
  if (question.source === "project") {
    if (value.length < PROJECT_MIN) return { error: t("new_session.project_too_short", { count: PROJECT_MIN }) };
    if (value.length > PROJECT_MAX) return { error: t("new_session.project_too_long", { count: PROJECT_MAX }) };
    return { value };
  }
  if (!value) return question.required ? { error: t("new_session.required_answer") } : { value: "" };
  if (question.kind === "choice") {
    const hit = question.choices.find((choice) => normalize(choice) === normalize(value));
    return hit === undefined ? { error: t("new_session.choose_from_options", { choices: question.choices.join(", ") }) } : { value: hit };
  }
  return { value };
}

// --- the conversation -------------------------------------------------------------------------------------------

export function createConversation() {
  return {
    phase: "welcome", messages: [], nextId: 1,
    suggestions: [], source: "", showAll: false,          // choose: [{ key, matched }], who proposed them ("model", "keywords", ""), full list or not
    proposal: null,                                       // the model's proposal that is on screen: { key, inputs, project }
    workflow: null, questions: [], inputNames: [], answers: {}, pendingPrefill: [], index: 0, error: "",
    area: "", pendingText: "",                            // OFA-T17, in an office: the area the person chose (its key), and the text that waits for one
    requestKey: "", request: "",                          // OFA-T17: the answer that is the request, and the request when its area takes no text
  };
}

function say(state, role, text) {
  return { ...state, messages: [...state.messages, { id: state.nextId, role, text }], nextId: state.nextId + 1 };
}

// OFA-T14 / OFA-T17: how the chat and the summary name what will run: the area of an office, or the readable name; never the id.
export const workflowTitle = (workflow) => workflow?.name || readableName(workflow?.id);

const clearWorkflow = (state) => ({ ...state, proposal: null, workflow: null, questions: [], inputNames: [], answers: {}, pendingPrefill: [], index: 0, error: "", pendingText: "" });

// OFA-T17: the request of the summary of an office, as the person left it.
export const requestOf = (state) => (state.requestKey ? state.answers[state.requestKey] : state.request) || "";
// In an office the project is the office's own, so going back does not ask for it, unless there is nothing else to change.
const answeredProject = (state) => (state.workflow?.name && state.questions.length > 1 ? [PROJECT_KEY] : []);

export const currentQuestion = (state) => (state.phase === "ask" ? state.questions[state.index] || null : null);
export const progress = (state) => {
  const asked = state.questions.filter((question) => !state.pendingPrefill.includes(question.key));
  const current = asked.findIndex((question) => question.key === currentQuestion(state)?.key);
  return { n: current + 1, total: asked.length };
};

function questionLine(state) {
  const question = state.questions[state.index];
  const { n, total } = progress(state);
  return t("new_session.question_line", {
    number: n, total, label: question.label, optional: question.required ? "" : " " + t("new_session.optional_parenthetical"),
  });
}

export const helpMessageText = () => t("new_session.help_message");

// Lower-cases the first letter so the numbered question line reads inside a sentence in either language.
function lowerFirst(text) { return text.replace(/^./, (c) => c.toLowerCase()); }

function helpMessage(state, help = t("new_session.help_message")) {
  const question = currentQuestion(state);
  if (!question) return help;
  return t("new_session.help_message_with_question", {
    help, question: lowerFirst(questionLine(state)),
    optional_action: question.required ? "." : t("new_session.optional_skip_suffix"),
  });
}

// Why the model was not used, for the line that tells the operator the words were compared instead.
const FALLBACK_REASONS = {
  disabled: "new_session.fallback_disabled",
  no_workflows: "new_session.fallback_no_workflows",
  office_not_normal: "new_session.fallback_office_not_normal",
  model_error: "new_session.fallback_model_error",
  refused: "new_session.fallback_refused",
  cloud_confirmation_required: "new_session.fallback_cloud_confirmation",
  limit_reached: "new_session.fallback_limit",
  budget_cut: "new_session.fallback_budget",
  budget_unknown_cost: "new_session.fallback_budget_unknown",
  invalid_output: "new_session.fallback_invalid_output",
  no_match: "new_session.fallback_no_match",
};
export const fallbackReason = (reason) => t(FALLBACK_REASONS[reason] || "new_session.fallback_unavailable");

// The proposal of the server when it is usable here: its workflow is in the catalog. Inputs are kept as text; the ones the
// workflow does not ask are ignored when the workflow is picked.
function usableProposal(interpretation, catalog) {
  if (!interpretation || interpretation.source !== SOURCE_MODEL || !interpretation.proposal) return null;
  const proposal = interpretation.proposal;
  const entry = (catalog || []).find((item) => item.id === proposal.workflow_id && (item.bundle || null) === (proposal.bundle || null));
  if (!entry) return null;
  const inputs = {};
  for (const [name, value] of Object.entries(proposal.inputs || {})) if (typeof value === "string" && value.trim()) inputs[name] = value.trim();
  return { entry, key: entryKey(entry), inputs, project: String(proposal.project_name || "").trim(), explanation: String(proposal.explanation || "").trim() };
}

// Proposes workflows for a text: the model's choice when there is a valid one, otherwise by comparing the text with their
// names and descriptions.
function suggest(state, text, catalog, interpretation) {
  const all = sortCatalog(catalog || []);
  if (all.length === 0) {
    return { ...say(state, "assistant", t("new_session.no_workflows_form")), phase: "choose", suggestions: [], source: "", proposal: null, showAll: true };
  }
  const proposed = usableProposal(interpretation, all);
  if (proposed) {
    const filled = Object.keys(proposed.inputs).length;
    const note = (proposed.explanation ? " " + proposed.explanation : "") +
      (filled ? " " + t(filled === 1 ? "new_session.prefilled_one" : "new_session.prefilled_many", { count: filled }) : "");
    return { ...say(state, "assistant", t("new_session.model_proposal", { id: proposed.entry.id, note })),
      phase: "choose", suggestions: [{ key: proposed.key, matched: [] }], source: SOURCE_MODEL, showAll: false,
      proposal: { key: proposed.key, inputs: proposed.inputs, project: proposed.project } };
  }
  const why = !interpretation ? "" : " (" + fallbackReason(interpretation.source === SOURCE_KEYWORDS ? interpretation.reason : "invalid_output") + ")";
  const found = matchWorkflows(text, all, { limit: MAX_SUGGESTIONS });
  const source = SOURCE_KEYWORDS;
  const how = interpretation ? t("new_session.compared_words", { reason: why }) + " " : "";
  if (found.length === 0) {
    return { ...say(state, "assistant", how + t("new_session.no_matching_workflow")),
      phase: "choose", suggestions: everyone(all), source: "", proposal: null, showAll: true };
  }
  return { ...say(state, "assistant", how + t(found.length === 1 ? "new_session.match_one" : "new_session.match_many")),
  phase: "choose", suggestions: found.map((item) => ({ key: entryKey(item.entry), matched: item.matched })), source, proposal: null, showAll: false };
}

function listAll(state, catalog) {
  const all = sortCatalog(catalog || []);
  const message = all.length === 0
    ? t("new_session.no_workflows_form")
    : t("new_session.all_workflows");
  return { ...say(state, "assistant", message), phase: "choose", source: "", suggestions: everyone(all), showAll: true };
}

function onCommand(state, action) {
  const echoed = say(state, "user", action.echo || "/" + action.name + (action.rest ? " " + action.rest : ""));
  if (action.name === "ayuda") return say(echoed, "assistant", helpMessage(state, action.help));
  const fresh = clearWorkflow(echoed);
  if (action.name === "continuar") return { ...say(fresh, "assistant", t("new_session.runs_to_continue")), phase: "continue", suggestions: [], source: "" };
  return action.rest ? suggest(fresh, action.rest, action.catalog, action.interpretation) : listAll(fresh, action.catalog);
}

function advance(state, value, echo) {
  const question = state.questions[state.index];
  let next = say({ ...state, answers: { ...state.answers, [question.key]: value },
    pendingPrefill: state.pendingPrefill.filter((key) => key !== question.key), error: "" }, "user", echo);
  let following = state.index + 1;
  while (following < state.questions.length && next.pendingPrefill.includes(state.questions[following].key)) following += 1;
  if (following < state.questions.length) {
    next = { ...next, index: following };
    return say(next, "assistant", questionLine(next));
  }
  return say({ ...next, phase: "confirm" }, "assistant", t("launch.ready", { workflow: workflowTitle(state.workflow) }));
}

function onAnswer(state, text) {
  const question = currentQuestion(state);
  if (!question) return state;
  const checked = validateAnswer(question, text);
  if (checked.error) return { ...state, error: checked.error };
  return advance(state, checked.value, checked.value || t("new_session.no_answer"));
}

function onSkip(state) {
  const question = currentQuestion(state);
  if (!question || question.required) return state;
  return advance(state, "", t("new_session.skipped"));
}

function onBack(state) {
  if (state.phase !== "ask" || state.index === 0) return state;
  const back = { ...state, index: state.index - 1, pendingPrefill: answeredProject(state), error: "" };
  return say(back, "assistant", t("new_session.previous_question_message", { question: lowerFirst(questionLine(back)) }));
}

// `at` is the question to open first (the first one when it is not there).
function onEdit(state, at = "") {
  if (state.phase !== "confirm") return state;
  const index = Math.max(0, state.questions.findIndex((question) => question.key === at));
  const back = { ...state, phase: "ask", index, pendingPrefill: answeredProject(state), error: "" };
  return say(say(back, "assistant", t("new_session.edit_answers")), "assistant", questionLine(back));
}

// The answers a model proposal gives for this workflow: only inputs it asks, each one checked like an answer typed by hand.
function prefilledAnswers(state, workflow, questions) {
  if (!state.proposal || state.proposal.key !== entryKey(workflow)) return {};
  const answers = {};
  for (const question of questions) {
    const raw = question.source === "project" ? state.proposal.project : state.proposal.inputs[question.name];
    if (!raw) continue;
    const checked = validateAnswer(question, raw);
    if (!checked.error && checked.value) answers[question.key] = checked.value;
  }
  return answers;
}

function onPick(state, action) {
  const spec = action.spec || { inputs: [] };
  const workflow = action.workflow;
  const questions = buildQuestions(spec);
  const answers = prefilledAnswers(state, workflow, questions);
  const prefilled = Object.keys(answers).length;
  // GUI3-T06: the project chosen in the box fills its answer, and its question stays in the flow to confirm it. A project
  // that only the model proposed is checked in the summary, as before.
  const fromBox = String(action.project || "").trim();
  if (fromBox) answers[PROJECT_KEY] = fromBox;
  const confirmFromBox = (key) => Boolean(fromBox) && key === PROJECT_KEY;
  const next = say(say(state, "user", t("new_session.choose_workflow_echo", { id: workflow.id })), "assistant",
    prefilled ? t(prefilled === 1 ? "new_session.prefill_confirm_one" : "new_session.prefill_confirm_many", { count: prefilled })
      : t("new_session.ask_one_at_a_time"));
  const first = questions.findIndex((question) => question.required && (confirmFromBox(question.key) || !answers[question.key]));
  const started = {
    ...next, phase: first === -1 && prefilled ? "confirm" : "ask", index: first === -1 ? 0 : first, error: "", answers,
    pendingPrefill: Object.keys(answers).filter((key) => !confirmFromBox(key)),
    workflow: { id: workflow.id, bundle: workflow.bundle || null, description: spec.description || workflow.description || "" },
    questions, inputNames: (spec.inputs || []).map((item) => item.name),
  };
  if (started.phase === "confirm") return say(started, "assistant", t("launch.ready", { workflow: workflowTitle(started.workflow) }));
  return say(started, "assistant", questionLine(started));
}

// OFA-T17: in an office what the person wrote is the request, so it answers the first required text of the area (or its first
// text) and the project has the office's name: only what is required and still missing is asked. A proposal of the local model
// fills the other answers. A text no input takes is said, never dropped in silence. `area` changes the area the person chose,
// together with the summary: when an area cannot be opened both stay as they were.
function onOfficePick(state, action) {
  const spec = action.spec || { inputs: [] };
  const questions = buildQuestions(spec, action.plain);
  const answers = {};
  const fill = (question, raw) => {
    const checked = validateAnswer(question, raw);
    if (!checked.error && checked.value) answers[question.key] = checked.value;
  };
  for (const question of questions) if (question.source === "input") fill(question, action.inputs?.[question.name]);
  const texts = questions.filter((question) => question.source === "input" && question.kind !== "choice");
  const target = texts.find((question) => question.required) || texts[0];
  if (target) fill(target, action.request);
  answers[PROJECT_KEY] = action.inputs?.[PROJECT_KEY] || action.project;
  const missing = questions.filter((question) => question.required && !answers[question.key]);
  let next = action.echo ? say(clearWorkflow(state), "user", action.echo) : clearWorkflow(state);
  if (action.line) next = say(next, "assistant", action.line);
  if (!target) next = say(next, "assistant", t("new_session.office_chat_text_unused", { area: workflowTitle(action.workflow) }));
  const started = {
    ...next, phase: missing.length ? "ask" : "confirm", index: missing.length ? questions.indexOf(missing[0]) : 0, answers,
    suggestions: [], source: "", showAll: false, pendingText: "", area: action.area ?? state.area,
    requestKey: target?.key || "", request: String(action.request || ""),
    pendingPrefill: questions.filter((question) => !missing.includes(question)).map((question) => question.key),
    workflow: { id: action.workflow.id, bundle: action.workflow.bundle || null, name: action.workflow.name || "",
      description: spec.description || action.workflow.description || "" },
    questions, inputNames: (spec.inputs || []).map((item) => item.name),
  };
  return say(started, "assistant", missing.length ? questionLine(started) : t("launch.ready", { workflow: workflowTitle(started.workflow) }));
}

// OFA-T17: it is not clear who takes the request: the chat asks, and the areas are the answer. The text waits for one, and
// until then no area is the chosen one.
const onOfficeAsk = (state, action) => ({
  ...say(say(clearWorkflow(state), "user", action.echo), "assistant", t("new_session.office_chat_who")),
  phase: "choose", suggestions: [], source: "", showAll: false, pendingText: String(action.text || ""),
  area: action.text ? "" : state.area,
});

// Every change of the conversation goes through here. Actions:
//   reset                               back to the greeting
//   send   { text, catalog, interpretation? } what the user typed: a command, an answer or free text, depending on the phase;
//                                       interpretation is the answer of the server's model (see above)
//   command{ name, rest, echo, catalog }a starter chip (echo is the chip label)
//   pick   { workflow, spec }           a workflow card was chosen and its inputs were read
//   office_pick { workflow, spec, request, echo, line, project, inputs, area?, plain? }  OFA-T17: an area of the office takes the request
//   office_ask  { text, echo }          OFA-T17: «Who prepares it?»; the text waits for an area
//   area   { key }                      OFA-T17: the area the person chose, or "" for none; it says nothing in the chat
//   show_all { catalog }                the full list of workflows
//   skip | back | edit                  buttons of the question and of the summary
//   launched { runId }                  the run was created
//   notice { text }                     a message from the assistant (an error, for instance)
//   typing                              the user changed the text: the message about the previous one goes away
export function reduce(state, action) {
  switch (action.type) {
    case "reset": return createConversation();
    case "send": {
      const text = String(action.text === null || action.text === undefined ? "" : action.text).trim();
      const command = parseCommand(text);
      if (command) return onCommand(state, { ...action, ...command, echo: text });
      if (state.phase === "ask") return onAnswer(state, text);
      if (!text) return state;
      if (state.phase === "confirm" || state.phase === "launched") {
        return say(say(state, "user", text), "assistant", t("new_session.use_summary_buttons"));
      }
      return suggest(clearWorkflow(say(state, "user", text)), text, action.catalog, action.interpretation);
    }
    case "command": return onCommand(state, action);
    case "pick": return onPick(state, action);
    case "office_pick": return onOfficePick(state, action);
    case "office_ask": return onOfficeAsk(state, action);
    case "area": return { ...state, area: String(action.key || "") };
    case "project": {
      const project = String(action.project || "").trim();
      const next = { ...state, answers: { ...state.answers, [PROJECT_KEY]: project } };
      if (state.phase === "confirm" && !project) {
        return { ...next, phase: "ask", index: state.questions.findIndex((question) => question.key === PROJECT_KEY), error: "" };
      }
      return next;
    }
    case "show_all": {
      const shown = say(state, "assistant", t("new_session.all_workflows_shown"));
      return { ...shown, phase: "choose", source: "", proposal: null, suggestions: everyone(action.catalog), showAll: true };
    }
    case "skip": return onSkip(state);
    case "back": return onBack(state);
    case "edit": return onEdit(state, action.at);
    case "launched": return say({ ...state, phase: "launched", runId: action.runId }, "assistant", t("new_session.run_created"));
    case "notice": return say(action.echo ? say(state, "user", action.echo) : state, "assistant", String(action.text || ""));
    case "typing": return state.error ? { ...state, error: "" } : state;
    default: return state;
  }
}

// --- what the screen shows and sends ----------------------------------------------------------------------------

// The cards of the choose phase: the entries of the catalog the suggestions point at, with the words that matched.
export function suggestedEntries(state, catalog) {
  const known = new Map((catalog || []).map((entry) => [entryKey(entry), entry]));
  return state.suggestions.filter((item) => known.has(item.key)).map((item) => ({ entry: known.get(item.key), matched: item.matched }));
}

// Rows of the summary: every question with its answer; an empty optional one says so.
export function answerRows(state) {
  return state.questions.map((question) => {
    const value = state.answers[question.key] || "";
    return { key: question.key, label: question.label, value, empty: value === "" };
  });
}

// The body of POST /gui/api/runs (without the idempotency key): the same one the form sends. Every input of the workflow
// goes, the ones that were not asked (extra context) and the skipped ones as empty text.
// `stepModes` says who does a step (OFA-T19: the step an app writes waits for a person's text); without it the body has no such field.
export function runBody(state, { mode = "auto", sensitive = false, stepModes = null } = {}) {
  const inputs = {};
  for (const name of state.inputNames) inputs[name] = state.answers[name] || "";
  return {
    workflow_id: state.workflow.id, bundle: state.workflow.bundle || null,
    project_name: (state.answers[PROJECT_KEY] || "").trim(), inputs, execution_mode: mode, sensitive: Boolean(sensitive),
    ...(stepModes && Object.keys(stepModes).length ? { step_modes: stepModes } : {}),
  };
}

// Only a step with a profile takes an effort: the server refuses a preference for any other step (OFA-T14).
export function automaticEffortPreferences(routing, effort) {
  if (!["medium", "high", "max"].includes(effort)) return {};
  const steps = Array.isArray(routing?.steps) ? routing.steps : [];
  return Object.fromEntries(steps
    .filter((step) => step?.step_id && step.profile_id && step.status !== "function"
      && Array.isArray(step.effort_options) && step.effort_options.includes(effort))
    .map((step) => [step.step_id, { effort }]));
}

// What «Ver como formulario» hands to the existing form so it opens with the same workflow and answers (null: nothing yet).
export function formSeed(state, { mode = "auto", sensitive = false } = {}) {
  if (!state.workflow) return null;
  const values = {};
  for (const name of state.inputNames) values[name] = state.answers[name] || "";
  return {
    bundle: state.workflow.bundle || "", workflowId: state.workflow.id, project: state.answers[PROJECT_KEY] || "",
    values, mode, sensitive: Boolean(sensitive),
  };
}

// Runs to offer in «Continuar una ejecución»: the ones that can be picked up (a person is awaited, interrupted, paused,
// running or queued), the ones that wait for the person first; with none of those, the most recent ones.
export function pickRuns(runs) {
  const list = Array.isArray(runs) ? runs : [];
  const open = list.filter((run) => RESUMABLE.includes(run.status));
  open.sort((a, b) => RESUMABLE.indexOf(a.status) - RESUMABLE.indexOf(b.status));
  return open.length ? { resumable: true, runs: open.slice(0, 8) } : { resumable: false, runs: list.slice(0, 5) };
}

// --- reading the workflows --------------------------------------------------------------------------------------

export const workflowsPath = (bundle) => "/gui/api/workflows" + (bundle ? "?bundle=" + encodeURIComponent(bundle) : "");
export const inputsPath = (entry) =>
  "/gui/api/workflows/" + encodeURIComponent(entry.id) + "/inputs" + (entry.bundle ? "?bundle=" + encodeURIComponent(entry.bundle) : "");

// The catalog the chat matches against: every workflow of every origin with its description. The list endpoint gives
// only the ids, so the description comes from the inputs endpoint of each one (a few at a time). `get(path)` is the GET
// call (injected, so a test needs no server); `onUpdate(entries)` is called with the names first and again as the
// descriptions arrive. A workflow whose description cannot be read stays in the catalog and still matches by name.
export async function loadCatalog({ get, onUpdate = () => {}, concurrency = 4, bundles = null }) {
  const origins = Array.isArray(bundles)
    ? bundles.filter((bundle) => typeof bundle === "string" && bundle)
    : [null].concat((await get("/gui/api/bundles") || []).map((item) => item.name));
  if (!origins.length) {
    onUpdate([]);
    return [];
  }
  const results = await Promise.all(origins.map((origin) => get(workflowsPath(origin)).then((list) => ({ list }), (error) => ({ error }))));
  if (results.every((result) => result.error)) throw results[0].error;
  let entries = [];
  results.forEach((result, index) => {
    for (const item of result.list || []) entries.push({ id: item.id, bundle: item.bundle || origins[index] || null, description: "", described: false, unreadable: false });
  });
  entries = sortCatalog(entries);
  onUpdate(entries.slice());
  let next = 0;
  async function worker() {
    while (next < entries.length) {
      const at = next;
      next += 1;
      let description = "";
      let unreadable = false;
      try {
        const spec = await get(inputsPath(entries[at]));
        description = String((spec && spec.description) || "").trim();
      } catch (_) { unreadable = true; }       // the workflow stays in the catalog and matches by name
      entries[at] = { ...entries[at], description, described: true, unreadable };
      onUpdate(entries.slice());
    }
  }
  await Promise.all(Array.from({ length: Math.min(concurrency, entries.length) }, worker));
  return entries;
}

// SIM-T03: the «＋» menu and the origin line, by mode. Simple has no «Ver como formulario» (it shows workflow ids) and no origin.
export const plusMenuEntries = (mode) => (mode === "simple" ? ["executor"] : ["executor", "form"]);
export const cardOrigin = (entry, mode) => (mode === "simple" ? "" : originLabel(entry));
