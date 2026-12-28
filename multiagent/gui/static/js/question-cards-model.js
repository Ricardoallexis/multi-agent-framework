// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// GUI5-T79: the questions an app asks, answered one at a time, reviewed and sent as one message. No drawing here: every
// function takes the state and returns a new one, or a text; js/question-cards.js draws it.
//
// A question is { id, header, question, options: [{ label, description }], recommended, why, required }; recommended is the
// index of an option. The state is { questions, answers, at, changing }: at === questions.length is the review, and changing
// says that the open question came from it. An answer is { kind, option, text }, where kind is "" (nothing yet), "option",
// "other" or "skipped"; text is what the person wrote, kept as it was typed even when another option is chosen.
import { t } from "./i18n.js";

// The limit of a follow-up of a chat (FOLLOW_UP_MAX in new-session-model.js): the answers travel as one.
export const ANSWERS_MAX = 500;
const NAME_MAX = 60;

const oneLine = (value) => (typeof value === "string" ? value : "").replace(/\s+/g, " ").trim();

function readQuestion(raw, index) {
  const options = (Array.isArray(raw?.options) ? raw.options : [])
    .map((option) => ({ label: oneLine(option?.label), description: oneLine(option?.description) }));
  const recommended = Number.isInteger(raw?.recommended) && options[raw.recommended] ? raw.recommended : -1;
  return { id: oneLine(raw?.id) || String(index + 1), header: oneLine(raw?.header), question: oneLine(raw?.question),
    options, recommended, why: oneLine(raw?.why), required: raw?.required === true };
}

export function startQuestions(list) {
  const questions = (Array.isArray(list) ? list : []).map(readQuestion);
  return { questions, answers: questions.map(() => ({ kind: "", option: -1, text: "" })), at: 0, changing: false };
}

const last = (state) => state.questions.length - 1;
const recommendedLabel = (question) => question.options[question.recommended]?.label || "";
const answer = (state, index, change) => ({ ...state,
  answers: state.answers.map((item, at) => (at === index ? { ...item, ...change } : item)) });

// A single question has no review: it stays open and what follows is to send.
export const isSingle = (state) => state.questions.length === 1;
export const isReview = (state) => state.questions.length > 1 && state.at > last(state);
const leave = (state) => (isSingle(state) ? state
  : { ...state, at: state.changing ? state.questions.length : state.at + 1, changing: false });

export const choose = (state, option) => answer(state, state.at, { kind: "option", option });
export const chooseOther = (state) => answer(state, state.at, { kind: "other" });
export const write = (state, text) => answer(state, state.at, { kind: "other", text });

// What the person answered, in one line; "" when nothing yet, when it is blank or when it was skipped.
export function answerText(state, index) {
  const { kind, option, text } = state.answers[index];
  if (kind === "option") return state.questions[index].options[option]?.label || "";
  return kind === "other" ? oneLine(text) : "";
}

export const next = (state) => (answerText(state, state.at) ? leave(state) : state);
export const back = (state) => ({ ...state, at: Math.max(0, state.at - 1), changing: false });
export const change = (state, index) => ({ ...state, at: index, changing: true });

export function canSkip(state) {
  const question = state.questions[state.at];
  return !question.required || question.recommended >= 0;
}

export const skip = (state) => (canSkip(state) ? leave(answer(state, state.at, { kind: "skipped" })) : state);

export const canUseRecommended = (state) => state.questions.length > 1 && state.at === 0 && !state.changing
  && state.questions.every((question) => question.recommended >= 0);

export const useRecommended = (state) => ({ ...state, at: state.questions.length, changing: false,
  answers: state.answers.map((item, index) => ({ ...item, kind: "option", option: state.questions[index].recommended })) });

// --- What the card says ------------------------------------------------------------------------------------------------

export function stepText(state) {
  if (isSingle(state)) return "";
  return isReview(state) ? t("question_cards.review")
    : t("question_cards.step", { number: state.at + 1, total: state.questions.length });
}

export function missingText(state) {
  if (answerText(state, state.at)) return "";
  return canSkip(state) ? t("question_cards.missing") : t("question_cards.missing_required");
}

export const requiredText = (state) => (canSkip(state) ? "" : t("question_cards.required"));

// With a single question there is no review to say what a skipped answer does, so the card says it before.
export function skipNote(state) {
  if (!isSingle(state) || !canSkip(state)) return "";
  const answered = recommendedLabel(state.questions[0]);
  return answered ? t("question_cards.skip_note", { answer: answered }) : t("question_cards.skip_note_free");
}

export function reviewRows(state) {
  return state.questions.map((question, index) => {
    const skipped = state.answers[index].kind === "skipped";
    const used = recommendedLabel(question);
    const text = !skipped ? answerText(state, index)
      : used ? t("question_cards.skipped", { answer: used }) : t("question_cards.skipped_free");
    return { id: question.id, question: question.question, skipped, text };
  });
}

// --- The message --------------------------------------------------------------------------------------------------------

// The short name of a question. Uses the question text when the title is missing or repeats in the batch; only this name is
// ever shortened, never an answer.
function nameOf(question, questions = []) {
  const repeated = Boolean(question.header)
    && questions.filter((item) => item?.header && item.header.toLowerCase() === question.header.toLowerCase()).length > 1;
  const name = (!question.header || repeated ? question.question : question.header) || question.header || "";
  const letters = Array.from(name);
  return letters.length > NAME_MAX ? letters.slice(0, NAME_MAX - 1).join("").trimEnd() + "…" : name;
}

// One line for each question. A question still open counts as skipped, so the counter shows a likely length.
function messageLine(state, index) {
  const question = state.questions[index];
  const name = nameOf(question, state.questions);
  const text = answerText(state, index);
  if (text) return t("question_cards.message_answer", { question: name, answer: text });
  const used = recommendedLabel(question);
  return used ? t("question_cards.message_skipped", { question: name, answer: used })
    : t("question_cards.message_skipped_free", { question: name });
}

export function answersMessage(state) {
  const lines = state.questions.map((_question, index) => messageLine(state, index));
  const skipped = state.questions.some((_question, index) => !answerText(state, index));
  return [t("question_cards.message_title"), ...lines, ...(skipped ? [t("question_cards.message_not_permission")] : [])].join("\n");
}

// The limit is of characters, as the server and chat-switch-model.js count them: an emoji is one.
const characters = (text) => Array.from(text).length;
export const counterText = (state) => t("question_cards.counter", { used: characters(answersMessage(state)), max: ANSWERS_MAX });

// "" when the message fits; otherwise how long it is and which answer to shorten: the longest one, chosen, written or used
// because the question was skipped.
export function tooLongText(state) {
  const used = characters(answersMessage(state));
  if (used <= ANSWERS_MAX) return "";
  const lengths = state.questions.map((question, index) => characters(answerText(state, index) || recommendedLabel(question)));
  const longest = lengths.indexOf(Math.max(...lengths));
  return t(state.answers[longest].kind === "other" ? "question_cards.too_long_written" : "question_cards.too_long",
    { used, max: ANSWERS_MAX, question: nameOf(state.questions[longest], state.questions) });
}
