// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// GUI5-T79: the questions an app asks, one on the screen at a time, with a review before one message with every answer.
// Usage: <${QuestionCards} key=${...} id="..." questions=${questions} onSend=${async (message) => { ... }} />
//   questions  the list of the server; it is read once, so another list needs another key
//   onSend     gets the message (text, at most ANSWERS_MAX characters) and may return a promise. While it is pending nothing
//              can be pressed; if it throws, the card says so and keeps the answers
//   id         start of the element ids and of the radio group; needed when two cards are on the page
// The page must load question-cards.css. Everything an app wrote is painted as text.
import { html, useLayoutEffect, useRef, useState } from "../vendor/htm-preact-standalone.module.js";
import { Help, helpFor } from "./help.js";
import { t } from "./i18n.js";
import {
  answersMessage, back, canSkip, canUseRecommended, change, choose, chooseOther, counterText, isReview, isSingle, missingText,
  next, requiredText, reviewRows, skip, skipNote, startQuestions, stepText, tooLongText, useRecommended, write,
} from "./question-cards-model.js";

const ANSWER = "question_cards.help_answer";
const MOVE = "question_cards.help_move";
const SKIP = "question_cards.help_skip";
const RECOMMENDED = "question_cards.help_recommended";
const CHANGE = "question_cards.help_change";
const SEND = "question_cards.help_send";

const Hints = ({ topics, scope }) => html`<div class="question-cards-help">
  ${topics.map((topic) => html`<${Help} key=${topic} topic=${topic} entry=${t(topic)} compact=${true} scope=${scope} />`)}
</div>`;

function Options({ state, id, note, title, busy, onChoose, onOther, onWrite }) {
  const question = state.questions[state.at];
  const { kind, option, text } = state.answers[state.at];
  return html`<fieldset class="question-cards-options" disabled=${busy}>
    <legend ref=${title} tabindex="-1">${question.question}</legend>
    ${question.options.map((item, index) => html`<label key=${index} class="check-inline question-cards-option">
      <input type="radio" name=${id + "-choice"} value=${index} checked=${kind === "option" && option === index}
        ...${helpFor(ANSWER, { scope: id, also: id + "-note" })} onChange=${() => onChoose(index)} />
      <span>${item.label}${index === question.recommended && html` <span class="badge question-cards-recommended">${t("question_cards.recommended")}</span>`}
        ${item.description && html`<small>${item.description}</small>`}
        ${index === question.recommended && question.why && html`<small>${t("question_cards.why", { why: question.why })}</small>`}</span>
    </label>`)}
    <div class="question-cards-option">
      <label class="check-inline">
        <input type="radio" name=${id + "-choice"} value="other" checked=${kind === "other"}
          ...${helpFor(ANSWER, { scope: id, also: id + "-note" })} onChange=${onOther} />
        <span>${t("question_cards.other")}</span>
      </label>
      <input type="text" id=${id + "-other"} value=${text} autocomplete="off" aria-label=${t("question_cards.other")}
        placeholder=${t("question_cards.other_placeholder")} aria-invalid=${kind === "other" && note ? "true" : null}
        ...${helpFor(ANSWER, { scope: id, also: id + "-counter " + id + "-note" })} onInput=${(event) => onWrite(event.target.value)} />
      ${kind === "other" && text.trim() && html`<p id=${id + "-counter"} class="question-cards-counter muted small">${counterText(state)}</p>`}
    </div>
  </fieldset>`;
}

function Rows({ rows, id, busy, onChange }) {
  return html`<ul class="question-cards-rows">
    ${rows.map((row, index) => {
      const action = t(row.skipped ? "question_cards.answer" : "question_cards.change");
      return html`<li key=${index} class="question-cards-row">
        <span class=${row.skipped ? "muted" : ""}><small>${row.question}</small>${row.text}</span>
        ${onChange && html`<button type="button" class="btn secondary" disabled=${busy} aria-label=${t("question_cards.row_action", { action, question: row.question })}
          ...${helpFor(CHANGE, { scope: id })} onClick=${() => onChange(index)}>${action}</button>`}
      </li>`;
    })}
  </ul>`;
}

export function QuestionCards({ questions, onSend, id = "question-cards" }) {
  const [state, setState] = useState(() => startQuestions(questions));
  const [phase, setPhase] = useState("");           // "", "sending" or "sent"
  const [error, setError] = useState("");
  const posting = useRef(false);
  const title = useRef(null);
  const drawn = useRef(false);
  const place = phase === "sent" ? "sent" : state.at;
  // Another question, the review or the end: the focus goes to its title. The first time the card only appears.
  useLayoutEffect(() => {
    if (drawn.current) title.current?.focus();
    drawn.current = true;
  }, [place]);
  if (!state.questions.length) return null;

  const busy = phase === "sending";
  const review = isReview(state);
  const go = (to) => { setError(""); setState(to); };
  const send = async (to) => {
    if (posting.current || tooLongText(to)) return;
    posting.current = true;
    setError("");
    setPhase("sending");
    try {
      await onSend(answersMessage(to));
      setPhase("sent");
    } catch {
      setPhase("");
      setError(t("question_cards.send_failed"));
    } finally {
      posting.current = false;
    }
  };
  const single = isSingle(state);
  const forward = (event) => {
    event.preventDefault();
    if (posting.current) return;
    if (review) { send(state); return; }
    const missing = missingText(state);
    if (missing) { setError(missing); return; }
    go(next(state));
    if (single) send(state);
  };
  const pass = () => {
    const to = skip(state);
    go(to);
    if (single) send(to);
  };

  if (phase === "sent") return html`<section class="panel question-cards" aria-label=${t("question_cards.label")}>
    <p class="question-cards-step" role="status">${t("question_cards.sent")}</p>
    <p ref=${title} class="question-cards-title" tabindex="-1">${t("question_cards.sent_title")}</p>
    <${Rows} rows=${reviewRows(state)} id=${id} />
  </section>`;

  const { kind } = state.answers[state.at] || {};
  const long = review || kind === "other" || (single && kind) ? tooLongText(state) : "";
  const note = error || long;
  const forwardText = busy ? t("question_cards.sending") : review || single ? t("question_cards.send")
    : state.changing ? t("question_cards.done") : state.at === state.questions.length - 1 ? t("question_cards.to_review") : t("question_cards.next");
  const sends = review || single;
  const skippable = !review && canSkip(state);
  const goesBack = review || (state.at > 0 && !state.changing);
  const shortcut = canUseRecommended(state);
  const hint = review ? "" : requiredText(state) || skipNote(state);
  const topics = [!review && ANSWER, review && CHANGE, (goesBack || !sends) && MOVE, skippable && SKIP, shortcut && RECOMMENDED, sends && SEND];
  return html`<section class="panel question-cards" aria-label=${t("question_cards.label")} aria-busy=${busy ? "true" : null}>
    ${!single && html`<p class="question-cards-step" aria-live="polite" aria-atomic="true">${stepText(state)}</p>`}
    <form onSubmit=${forward}>
      ${review ? html`<p ref=${title} class="question-cards-title" tabindex="-1">${t("question_cards.review_title")}</p>
        <${Rows} rows=${reviewRows(state)} id=${id} busy=${busy} onChange=${(index) => go(change(state, index))} />`
      : html`<${Options} key=${state.at} state=${state} id=${id} note=${note} title=${title} busy=${busy} onChoose=${(index) => go(choose(state, index))}
        onOther=${() => go(chooseOther(state))} onWrite=${(text) => go(write(state, text))} />`}
      <p id=${id + "-note"} class="field-error question-cards-note" role="status">${note}</p>
      ${hint && html`<p class="question-cards-hint muted small">${hint}</p>`}
      <div class="actions question-cards-actions">
        ${goesBack && html`<button type="button" class="btn secondary" disabled=${busy} ...${helpFor(MOVE, { scope: id })}
          onClick=${() => go(back(state))}>${t("question_cards.back")}</button>`}
        <span class="question-cards-forward">
          ${skippable && html`<button type="button" class="btn secondary" disabled=${busy} ...${helpFor(SKIP, { scope: id })}
            onClick=${pass}>${t("question_cards.skip")}</button>`}
          <button type="submit" class="btn" disabled=${busy} ...${helpFor(sends ? SEND : MOVE, { scope: id, also: id + "-note" })}>${forwardText}</button>
        </span>
      </div>
      ${shortcut && html`<button type="button" class="btn secondary question-cards-shortcut" ...${helpFor(RECOMMENDED, { scope: id })}
        onClick=${() => go(useRecommended(state))}>${t("question_cards.use_recommended", { count: state.questions.length })}</button>`}
      <${Hints} topics=${topics.filter(Boolean)} scope=${id} />
    </form>
  </section>`;
}
