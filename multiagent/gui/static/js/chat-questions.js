// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// GUI5-T80: the questions that an app left with its answer, in the chat of that app. They belong to one result of one attempt
// and only the task has them (launch_status does not say it), so the chat reads the task when the answer arrives. While
// questions wait, or it is not known whether there are any, the chat offers no decision about that answer.
import { html, useEffect, useRef, useState } from "../vendor/htm-preact-standalone.module.js";
import { apiGet } from "./api.js";
import { Help, helpFor } from "./help.js";
import { t } from "./i18n.js";
import { questionAttemptKey } from "./new-session-model.js";
import { QuestionCards } from "./question-cards.js";

const READ_MS = 4000;   // the same pace as the chat's own reads
const page = typeof window === "undefined" ? null : window;

// Where the focus goes when what had it is gone; a person who already moved it is left alone.
function focusFirst(...selectors) {
  setTimeout(() => {
    if (document.activeElement && document.activeElement !== document.body) return;
    for (const selector of selectors) {
      const node = document.querySelector?.(selector);
      node?.focus?.();
      if (node && document.activeElement === node) return;
    }
  }, 0);
}

// `state` is the one the chat shows. `isWriting()` tells whether the person is using the box when the questions arrive, and
// `onMoved()` that the work went on somewhere else (another window), so the chat reads its status again; it answers whether it could.
// A failed read is tried again every 4 s and when the window gets the focus, one at a time; a 4xx only with the button.
export function useChatQuestions({ taskId, attempt, resultRef, state, token, isWriting, onMoved, hooks = { useEffect, useRef, useState } }) {
  const key = questionAttemptKey(taskId, attempt, resultRef);
  const resting = ["submitted", "needs_changes"].includes(state);
  const [read, setRead] = hooks.useState(null);
  const [turn, setTurn] = hooks.useState(0);
  const latest = hooks.useRef(null);
  latest.current = { isWriting, onMoved };
  const current = key && read?.key === key ? read : null;
  const patch = (change) => setRead((old) => {        // `change` gets what is known of this answer and gives null when nothing is new
    const before = old?.key === key ? old : { key };
    const next = change(before);
    return next ? { ...before, ...next } : old;
  });

  hooks.useEffect(() => {
    if (!key || !resting) return undefined;
    let active = true;
    let reading = false;
    let agreed = "";                                     // what the task said when the status was read again and told otherwise
    let timer = 0;                                       // it starts after a first read that leaves something to look at again
    const repeat = () => { if (active && !timer) timer = setInterval(look, READ_MS); };
    const look = () => {
      if (!active || reading) return;
      reading = true;
      apiGet("/gui/api/tasks/" + encodeURIComponent(taskId), token).then((task) => {
        reading = false;
        if (!active) return;
        const said = [task?.attempt, task?.state].join(":");
        if (agreed !== said && (task?.attempt > attempt || (task?.state && task.state !== state))) {
          repeat();
          Promise.resolve(latest.current.onMoved?.()).then((done) => { if (active && done) { agreed = said; look(); } });
          return;
        }
        const result = task?.result?.attempt === attempt ? task.result : null;
        const questions = Array.isArray(result?.questions) ? result.questions : [];
        patch((before) => (before.known ? null : { known: true, questions, empty: Array.isArray(result?.questions) && !questions.length,
          writing: Boolean(latest.current.isWriting?.()), checking: false, recovered: Boolean(before.failed) }));
        if (!questions.length || state !== "submitted") stop();        // the chat itself follows a task that waits for changes
        else repeat();
      }, (failure) => {
        reading = false;
        if (!active) return;
        patch((before) => (before.known ? null : { failed: true, checking: false }));   // what was read stays
        if (failure?.status >= 400 && failure.status < 500 && ![408, 429].includes(failure.status)) stop();
        else repeat();
      });
    };
    page?.addEventListener?.("focus", look);
    const stop = () => { clearInterval(timer); page?.removeEventListener?.("focus", look); };
    look();
    return () => { active = false; stop(); };
  }, [key, state, token, turn]);

  const known = Boolean(current?.known);
  const asked = known && current.questions.length > 0;
  const submitted = state === "submitted";
  const open = submitted && asked && !current.manual;
  return { key, asked, questions: asked ? current.questions : [], open,
    listed: submitted && asked && Boolean(current.manual),     // the person writes: the questions stay in view, as text
    empty: submitted && Boolean(current?.empty),
    failed: submitted && !known && Boolean(current?.failed),
    checking: Boolean(current?.checking),
    recovered: Boolean(current?.recovered),            // the first read that worked came after one that did not
    hold: Boolean(key) && submitted && (!known || asked),      // no «Accept» and no «Ask for a review»
    locked: open && !current.writing,                  // the box waits for «Answer with a message», unless it was in use
    write: () => patch(() => ({ manual: true })),
    back: () => patch(() => ({ manual: false, writing: Boolean(latest.current.isWriting?.()) })),
    retry: () => { if (current?.checking) return; patch(() => ({ checking: true })); setTurn((value) => value + 1); } };
}

// `stuck`: the app cannot go on with this conversation, so the answers stay in view but cannot be changed or sent again here.
// `hidden`: a message waits for the person's confirmation, which shows it whole. The cards stay mounted while they are not in
// view: that keeps what was answered when a send does not go through. onSend answers true only if the server took the message.
export function ChatQuestions({ batch, app, stuck = false, hidden = false, onSend, onWrite }) {
  const id = "chat-questions-" + String(batch.key).replace(/[^a-zA-Z0-9_-]/g, "-");
  const cards = batch.asked && !hidden && (batch.open || stuck);
  const listed = batch.listed && !hidden && !stuck;
  const tried = useRef(false);
  useEffect(() => {
    if (!tried.current || batch.failed) return;
    tried.current = false;
    focusFirst(`#${id} legend`, "#ns-composer-input");
  }, [batch.failed]);
  const send = async (message) => {
    if (await onSend(message)) return;
    focusFirst(`#${id} button[type=submit]`, ".ns-follow-resume button");
    throw new Error("The answers were not sent");      // the card says it and keeps them
  };
  return html`<div class="chat-questions" id=${id} hidden=${!cards && !listed && !batch.failed && !batch.empty}>
    ${batch.failed ? html`<p role="status">${t(batch.checking ? "chat_questions.checking" : "chat_questions.unread", { app })}</p>
      <button type="button" class="btn secondary" ...${helpFor("chat.questions_retry")}
        onClick=${() => { tried.current = true; batch.retry(); }}>${t("chat_questions.try_again")}</button>
      <${Help} topic="chat.questions_retry" compact=${true} />` : null}
    ${batch.empty ? html`<p class="muted small" role="status">${t("chat_questions.unavailable")}</p>` : null}
    ${batch.asked ? html`<p>${t("chat_questions.from_app", { app })}</p>` : null}
    ${listed ? html`<ul class="question-cards-rows">${batch.questions.map((item) => html`<li class="question-cards-row" key=${item.id}>
        <span>${item.question}<small>${item.options.map((option) => option.label).join(" · ")}</small></span></li>`)}</ul>
      <button type="button" class="btn secondary" ...${helpFor("chat.questions_back")}
        onClick=${() => { batch.back(); focusFirst(`#${id} legend`, `#${id} .question-cards-title`); }}>${t("chat_questions.back")}</button>
      <${Help} topic="chat.questions_back" compact=${true} />` : null}
    ${batch.asked ? html`<div hidden=${!cards}>
      ${stuck ? null : html`<p class="muted small">${t("chat_questions.reload_note")}</p>`}
      <fieldset class="question-cards-options" disabled=${stuck}>
        <${QuestionCards} key=${batch.key} id=${id + "-card"} questions=${batch.questions} onSend=${send} />
      </fieldset>
      ${stuck ? null : html`<button type="button" class="btn secondary" ...${helpFor("chat.questions_write")}
          onClick=${onWrite}>${t("chat_questions.write")}</button>
        <${Help} topic="chat.questions_write" compact=${true} />`}</div>` : null}
  </div>`;
}
