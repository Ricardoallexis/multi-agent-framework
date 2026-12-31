// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// «Create an office» (OFA-T11): a box where the person tells what they do and what work the team should handle. A model prepares a
// draft, the person corrects it as many times as they want, and «Use this draft» opens the installation card that importing already
// has, with its one approval. Nothing is installed or sent to a remote model without a press. The conversation lives in memory
// (create-model.js, pure and tested with Node): leaving the panel or the tab keeps it, and a reload starts clean. Every text of the
// model is drawn as a text node, never as markup.
// OFA-T13: the person chooses who prepares the draft. With an app the button names it and is the permission: launch-click.js asks the
// server for the one-use click of that press, and each press is one run.
// OFA-T18: with a draft the panel is a conversation (left) and the live card of the office (right): the coordinator on top, the areas
// below, each one with what the last answer changed in it. On a narrow screen they are two tabs.
// OFA-T24: the private mark of each area is decided here, before installing: a short question above «Use this draft» and a button in
// each area.
import { html, useEffect, useLayoutEffect, useRef, useState } from "../../vendor/htm-preact-standalone.module.js";
import { apiGet, apiPost } from "../../js/api.js";
import { EffortControl } from "../../js/effort-control.js";
import { Help, helpFor } from "../../js/help.js";
import { currentLanguage, t } from "../../js/i18n.js";
import { launchWithClick } from "../../js/launch-click.js";
import { modelLabel } from "../../js/model-picker-model.js";
import { officeHref } from "../../js/route.js";
import { Tabs } from "../../js/ui/tabs.js";
import { Wait } from "../../js/ui/wait.js";
import {
  CORRECTION_MAX, EDIT_FIELDS, EDIT_LABELS, MODEL_CHOICE, TEXT_MAX, chosen, cloudView, createOfficeDraft, draftView, editError, errorText, hasAdvice, lostView,
  mainAction, noticeView, privateAsked, privateReasons, reviewerView, tooLongText, turnView, whoView,
} from "./create-model.js";
import { ImportOffice } from "./import.js";
import { joinNames } from "./model.js";

export const officeDraft = createOfficeDraft();

// Redraws when what `read` returns changes; the page around the panel only reads whether it is open.
export function useOfficeDraft(read) {
  const [value, setValue] = useState(() => read(officeDraft.state));
  useLayoutEffect(() => {
    const update = () => setValue(() => read(officeDraft.state));
    update();
    return officeDraft.subscribe(update);
  }, []);
  return value;
}

// The focus may move to an answer only when the person is nowhere else: it was lost with a button that went away, or it is still on
// the button that asked.
export const focusIsFree = (asked = null) => { const at = document.activeElement; return !at || at === document.body || at === asked; };

const WIDE = "(min-width: 900px)";        // below it the page has one column: the conversation and the card take turns
function useNarrow() {
  const read = () => { try { return !window.matchMedia(WIDE).matches; } catch (_) { return false; } };
  const [narrow, setNarrow] = useState(read);
  useEffect(() => {
    let query = null;
    try { query = window.matchMedia(WIDE); } catch (_) { return undefined; }
    const update = () => setNarrow(!query.matches);
    update();
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);
  return narrow;
}

const button = (isMain) => "btn" + (isMain ? "" : " secondary");
const WAITS = { draft: "ext.offices.create.wait.draft", correct: "ext.offices.create.wait.correct", stage: "ext.offices.create.wait.stage" };
const APP_WAITS = { draft: "ext.offices.create.wait.app_draft", correct: "ext.offices.create.wait.app_correct", review: "ext.offices.create.wait.app_review" };
const APP_SLOW_MS = 60000;                // an app takes longer than a model; the server stops it after 3 minutes

// What came of the last request, beside the control it came from: the wait, the question about a remote model, a reason or an error.
// Each one has its key: Preact does not clear a ref when it draws the next one in the same node, and the focus would go to that node.
function Outcome({ at, state, send, outcome, onReturn }) {
  if (state.where !== at) return null;
  if (state.phase) {
    const app = APP_WAITS[at] ? state.asker : "";
    return html`<div key="wait" class="offices-create-wait">
      ${app ? html`<${Wait} label=${t(APP_WAITS[at], { app })} detail=${t("ext.offices.create.wait.app_detail")} hint=${t("ext.offices.create.wait.app_hint", { app })}
          slowAfterMs=${APP_SLOW_MS} since=${state.since} />`
        : html`<${Wait} label=${t(WAITS[at])} hint=${t("ext.offices.create.wait.hint")} since=${state.since} />`}
      <button type="button" class="btn secondary" ...${helpFor("offices.create_wait", { scope: at })}
        onClick=${() => { officeDraft.stopWaiting(); onReturn(); }}>${t("ext.offices.create.stop")}</button>
      <${Help} topic="offices.create_wait" compact=${true} scope=${at} />
    </div>`;
  }
  if (state.pending) {
    const cloud = cloudView(state.pending);
    return html`<div key="cloud" class="offices-create-notice" role="group" aria-label=${t("ext.offices.create.cloud_title")} tabIndex="-1" ref=${outcome}>
      <p><strong>${t("ext.offices.create.cloud_title")}</strong></p>
      <p>${cloud.text}</p>
      ${cloud.localText && html`<p>${cloud.localText} <a href=${cloud.link.href}>${cloud.link.label}</a></p>`}
      <div class="offices-create-actions">
        <button type="button" class="btn" disabled=${!officeDraft.ready(state.pending.correct)} ...${helpFor("offices.create_cloud", { scope: at })}
          onClick=${() => officeDraft.confirmCloud(send)}>${cloud.sendLabel}</button>
        <button type="button" class="btn secondary" ...${helpFor("offices.create_cloud", { scope: at })}
          onClick=${() => { officeDraft.cancelCloud(); onReturn(); }}>${t("ext.offices.cancel")}</button>
        <${Help} topic="offices.create_cloud" compact=${true} scope=${at} />
      </div>
    </div>`;
  }
  if (state.notice) {
    const notice = noticeView(state.notice, at === "review");
    return html`<div key="notice" class="offices-create-notice" role="alert" tabIndex="-1" ref=${outcome}>
      <p>${notice.text}${notice.link ? html` <a href=${notice.link.href}>${notice.link.label}</a>` : null}</p>
      <p>${t("ext.offices.create.kept")}</p>
    </div>`;
  }
  return state.error && html`<div key="error" class="message error small offices-create-error" role="alert" tabIndex="-1" ref=${outcome}>
    <p>${errorText(state.error)}</p><p>${t("ext.offices.create.kept")}</p>
  </div>`;
}

// USO-T20: what an option of a list of models says after its name, and whether it is off: a model without quota, until it comes back.
const spentNote = (view, model) => (view.spent[model] ? " · " + view.spent[model] : "");
const isSpent = (view, model) => Boolean(view.spent[model]);

// «Who prepares it?»: the configured model and the apps, as radio buttons. What cannot be used stays in view, off and with its reason.
function WhoPicker({ state, who, scope, onRetry }) {
  const select = who.models.length > 0 && html`<div class="offices-create-model">
    <label for=${"offices-create-model-" + scope}>${t("ext.offices.create.who.app_model", { app: who.app })}</label>
    <select id=${"offices-create-model-" + scope} value=${who.model} ...${helpFor("offices.create_model", { scope })}
      onChange=${(event) => officeDraft.chooseModel(event.target.value)}>
      ${(who.own || who.needsModel) && html`<option value="" disabled=${isSpent(who, "")} selected=${!who.model}>${t(who.needsModel ? "ext.offices.create.who.pick_model" : "ext.offices.create.who.app_default")}${spentNote(who, "")}</option>`}
      ${who.models.map((model) => html`<option key=${model} value=${model} disabled=${isSpent(who, model)} selected=${model === who.model}>${modelLabel(model)}${spentNote(who, model)}</option>`)}
    </select>
    <${Help} topic="offices.create_model" compact=${true} scope=${scope} />
  </div>`;
  return html`<fieldset class="offices-create-who" disabled=${Boolean(state.phase)}>
    <legend>${t("ext.offices.create.who.title")}</legend>
    <${Help} topic="offices.create_who" compact=${true} scope=${scope} />
    ${who.reading && html`<${Wait} label=${t("ext.offices.create.who.reading")} />`}
    ${who.failed && html`<div class="offices-create-actions" role="status">
      <p>${t("ext.offices.create.who.failed")}</p>
      <button type="button" class="btn secondary" ...${helpFor("offices.create_who", { scope })} onClick=${onRetry}>${t("ext.offices.create.who.retry")}</button>
    </div>`}
    ${!who.reading && who.none && html`<p>${t("ext.offices.create.who.none")}</p>`}
    ${!who.reading && html`<div class="offices-create-choices">${who.rows.map((row) => html`<label key=${row.id} class="check-inline offices-create-choice">
      <input type="radio" name=${"offices-create-who-" + scope} value=${row.id} checked=${row.on} disabled=${!row.usable} ...${helpFor("offices.create_who", { scope })}
        onChange=${() => officeDraft.choose(row.id)} />
      <span><span class="offices-create-choice-name">${row.label}</span>${row.note && html` <small class="muted">· ${row.note}</small>`}</span>
    </label>`)}</div>`}
    ${!who.reading && who.someOff && html`<p><a href="#apps">${who.none ? t("ext.offices.xa.apps_link") : t("ext.offices.create.who.fix")}</a></p>`}
    ${select && (who.needsModel ? select : html`<details class="offices-create-more" open=${isSpent(who, who.model) || undefined}>
      <summary>${t("ext.offices.create.who.more")}</summary>
      ${select}
    </details>`)}
    ${who.effort && html`<${EffortControl} id=${"offices-create-effort-" + scope} efforts=${who.effort.efforts} note=${who.effort.note}
      help=${helpFor("offices.create_model", { scope })} onChoose=${(level) => officeDraft.chooseEffort(level)} />`}
  </fieldset>`;
}

// Under the button: what is still missing to press it, or who receives the text.
function sendNote(state, who, correct) {
  if (state.editing) return t("ext.offices.create.edit.pending");
  if (who.hint) return who.hint;
  const now = chosen(state);
  if (!now) return "";
  if (now.id !== MODEL_CHOICE) return t(correct ? "ext.offices.create.who.app_note_correction" : "ext.offices.create.who.app_note", { app: now.name });
  return state.confirmedModel ? t("ext.offices.create.confirmed", { model: state.confirmedModel }) : t("ext.offices.create.model_note");
}

function TellForm({ state, main, who, send, box, onRetry, children }) {
  const long = tooLongText(state.text, TEXT_MAX);
  const waiting = Boolean(state.phase);
  const note = sendNote(state, who, false);
  const label = who.app ? t(state.answer ? "ext.offices.create.again_app" : "ext.offices.create.send_app", { app: who.app })
    : state.answer ? t("ext.offices.create.again") : t("ext.offices.create.send");
  return html`<form class="offices-create-form" onSubmit=${(event) => { event.preventDefault(); officeDraft.ask(send); }}>
    <label for="offices-create-text">${t("ext.offices.create.text_label")}</label>
    <textarea id="offices-create-text" ref=${box} value=${state.text} readOnly=${waiting} aria-invalid=${long ? "true" : "false"}
      ...${helpFor("offices.create_text", { also: "offices-create-example" + (long ? " offices-create-long" : "") })}
      onInput=${(event) => officeDraft.setText(event.target.value)}></textarea>
    <${Help} topic="offices.create_text" compact=${true} />
    <p id="offices-create-example" class="muted small">${t("ext.offices.create.example")}</p>
    ${long && html`<p id="offices-create-long" class="message error small" role="status">${long}</p>`}
    <${WhoPicker} state=${state} who=${who} scope="tell" onRetry=${onRetry} />
    <div class="offices-create-actions">
      <button type="submit" class=${button(main === "prepare")} disabled=${!officeDraft.ready()}
        ...${helpFor("offices.create_text", { also: note ? "offices-create-note" : "" })}>${label}</button>
    </div>
    ${note && html`<p id="offices-create-note" class="muted small">${note}</p>`}
    ${children}
  </form>`;
}

// One turn: what the person wrote, what an app or a model answered, or a line about something the person did in the panel.
// `lost` is what the draft in view left out: it goes with its answer, next to the way back.
function Turn({ turn, last, lost = null, turnIndex, locked, onApplied }) {
  if (turn.kind === "note") return html`<li class="offices-create-turn is-note muted small">${turn.text}</li>`;
  if (turn.kind === "person") return html`<li class="offices-create-turn is-person"><span class="sr-only">${t("ext.offices.create.talk.you")}: </span><p>${turn.text}</p></li>`;
  if (turn.kind === "review") return html`<li class="offices-create-turn is-answer" tabIndex="-1" ref=${last}>
    <p><strong>${t("ext.offices.create.review.suggests", { app: turn.author })}</strong></p>
    ${turn.suggestions.length ? html`<ul class="offices-create-suggestions">${turn.suggestions.map((suggestion, index) => html`<li key=${index}>
      <p>${suggestion}</p><button type="button" class="btn secondary" disabled=${locked} aria-label=${t("ext.offices.create.review.apply") + ": " + suggestion}
        ...${helpFor("offices.create_apply", { scope: "review-" + turnIndex + "-" + index })}
        onClick=${() => { officeDraft.applySuggestion(turnIndex, index); onApplied(); }}>${t("ext.offices.create.review.apply")}</button>
      <${Help} topic="offices.create_apply" compact=${true} scope=${"review-" + turnIndex + "-" + index} />
    </li>`)}</ul>` : html`<p>${turn.empty}</p>`}
  </li>`;
  const lines = lost ? turn.lines.filter((line) => line.key !== "removed") : turn.lines;    // the notice below says it
  return html`<li class="offices-create-turn is-answer" tabIndex="-1" ref=${last}>
    <p><strong>${turn.author}</strong></p>
    ${lines.map((line, index) => html`<p key=${index}>${line.text}</p>`)}
    ${turn.notes.length > 0 && html`<div class="offices-create-not-done">
      <p><strong>${turn.notesTitle}</strong></p>
      <ul>${turn.notes.map((note, index) => html`<li key=${index}>${note}</li>`)}</ul>
    </div>`}
    ${turn.warning && html`<p class="offices-create-warning">${turn.warning}</p>`}
    ${lost}
  </li>`;
}

function Coordinator({ areas }) {
  return html`<div class="offices-create-coordinator">
    <h5>${t("ext.offices.create.coordinator")}</h5>
    <p>${t("ext.offices.create.coordinator.does")}</p>
    <dl>
      <dt>${t("ext.offices.create.coordinator.areas")}</dt><dd>${areas}</dd>
      <dt>${t("ext.offices.create.coordinator.when")}</dt><dd>${t("ext.offices.create.coordinator.when_text")}</dd>
    </dl>
  </div>`;
}

function AreaFields({ index, values }) {
  const error = editError(values);
  const first = useRef(null);
  useLayoutEffect(() => { first.current?.focus(); }, []);
  const scope = "area-" + index;
  return html`<form class="offices-create-form offices-create-edit" onSubmit=${(event) => { event.preventDefault(); officeDraft.saveEdit(); }}>
    ${EDIT_FIELDS.map((field) => html`<div key=${field} class="offices-create-field">
      <label for=${"offices-create-edit-" + field}>${t(EDIT_LABELS[field])}</label>
      ${field === "name"
        ? html`<input type="text" id="offices-create-edit-name" ref=${first} value=${values.name} ...${helpFor("offices.create_edit", { scope })}
            onInput=${(event) => officeDraft.setEdit("name", event.target.value)} />`
        : html`<textarea id=${"offices-create-edit-" + field} value=${values[field]} ...${helpFor("offices.create_edit", { scope })}
            onInput=${(event) => officeDraft.setEdit(field, event.target.value)}></textarea>`}
    </div>`)}
    ${error && html`<p class="message error small" role="status">${error}</p>`}
    <div class="offices-create-actions">
      <button type="submit" class="btn" disabled=${Boolean(error)} ...${helpFor("offices.create_edit", { scope })}>${t("ext.offices.create.edit.save")}</button>
      <button type="button" class="btn secondary" ...${helpFor("offices.create_edit", { scope })} onClick=${() => officeDraft.cancelEdit()}>${t("ext.offices.cancel")}</button>
      <${Help} topic="offices.create_edit" compact=${true} scope=${scope} />
    </div>
  </form>`;
}

function AreaCard({ area, index, editing, locked }) {
  const scope = "area-" + index;
  const edit = useRef(null);
  const was = useRef(false);
  const open = Boolean(editing && editing.index === index);
  const markLabel = t(area.isPrivate ? "ext.offices.create.private_off" : "ext.offices.create.private_on");
  useLayoutEffect(() => { if (was.current && !open && focusIsFree()) edit.current?.focus(); was.current = open; }, [open]);
  return html`<li class=${"offices-create-area" + (area.mark ? " is-marked" : "")}>
    <div class="offices-create-area-head">
      <h5>${area.name}</h5>
      ${area.mark && html`<span class="offices-create-mark">${area.mark}</span>`}
      <span class=${"offices-create-private" + (area.isPrivate ? " is-private" : "")}>${area.isPrivate
        ? t("ext.offices.create.private") : t("ext.offices.create.not_private")}</span>
    </div>
    ${open ? html`<${AreaFields} index=${index} values=${editing.values} />` : html`<p>${area.purpose}</p>
    <details class="offices-create-more-area">
      <summary>${t("ext.offices.create.area_more")}</summary>
      <dl>
        <dt>${t("ext.offices.create.asks")}</dt><dd>${area.asks}</dd>
        <dt>${t("ext.offices.create.delivers")}</dt><dd>${area.delivers}</dd>
        ${area.rules.length > 0 && html`<dt>${t("ext.offices.create.rules", { count: area.rules.length })}</dt>
          <dd><ul>${area.rules.map((rule, at) => html`<li key=${at}>${rule}</li>`)}</ul></dd>`}
      </dl>
    </details>
    <div class="offices-create-actions">
      <button ref=${edit} type="button" class="btn secondary" disabled=${locked} aria-label=${t("ext.offices.create.edit.button_of", { area: area.name })}
        ...${helpFor("offices.create_edit", { scope })} onClick=${() => officeDraft.startEdit(index)}>${t("ext.offices.create.edit.button")}</button>
      <${Help} topic="offices.create_edit" compact=${true} scope=${scope} />
      <button type="button" class="btn secondary" disabled=${locked} aria-label=${markLabel + ": " + area.name}
        ...${helpFor("offices.create_private", { scope })} onClick=${() => officeDraft.setPrivate([index], !area.isPrivate)}>${markLabel}</button>
      <${Help} topic="offices.create_private" compact=${true} scope=${scope} />
    </div>`}
  </li>`;
}

// The short question about the areas marked as private and, after a correction, why it is asked. Either answer takes the focus to what
// is next: using the draft.
function PrivateQuestion({ areas, reasons, locked, onAnswered }) {
  const answer = (keep) => { officeDraft.answerPrivate(keep); onAnswered(); };
  return html`<div class="offices-create-notice offices-create-private-ask" role="group" aria-label=${t("ext.offices.create.private_ask.title")}>
    <p><strong>${t("ext.offices.create.private_ask.title")}</strong></p>
    <p>${t("ext.offices.create.private_ask.text", { areas })}</p>
    ${reasons.map((line) => html`<p key=${line}>${line}</p>`)}
    <div class="offices-create-actions">
      <button type="button" class="btn secondary" disabled=${locked} ...${helpFor("offices.create_private", { scope: "ask" })} onClick=${() => answer(true)}>${t("ext.offices.create.private_ask.keep")}</button>
      <button type="button" class="btn secondary" disabled=${locked} ...${helpFor("offices.create_private", { scope: "ask" })} onClick=${() => answer(false)}>${t("ext.offices.create.private_ask.none")}</button>
      <${Help} topic="offices.create_private" compact=${true} scope="ask" />
    </div>
  </div>`;
}

// After installing: the way into the new office. Leaving the page closes it; «Create an office» starts another one in its place.
function Installed({ office, onClose }) {
  useEffect(() => () => { if (officeDraft.state.done) officeDraft.close(); }, []);
  return html`<section class="offices-create-done" aria-label=${t("ext.offices.create.done_title")}>
    <p>${t("ext.offices.create.done")}</p>
    <div class="offices-create-actions">
      <a class="btn" href=${officeHref(office.id)} ...${helpFor("offices.create_open")}>${t("ext.offices.create.open_office", { name: office.name })}</a>
      <button type="button" class="btn secondary" ...${helpFor("offices.create_open")} onClick=${onClose}>${t("ext.offices.privacy.close")}</button>
      <${Help} topic="offices.create_open" compact=${true} />
    </div>
  </section>`;
}

export function CreateOffice({ token, focusFirst = false, onClose, onInstalled }) {
  const state = useOfficeDraft((current) => current);
  const [cardRead, setCardRead] = useState(() => !officeDraft.state.card);   // a card from before is read again before it is shown
  const narrow = useNarrow();
  // A correction is answered in the conversation, and so is a first draft with something to read beside its changes.
  const inTalk = state.where === "correct" || state.where === "review" || (state.where === "draft" && hasAdvice(state.answer));
  // The tab the person chose holds until the next answer, which shows itself in its own place. Coming back opens the office, unless
  // the last answer has something to read or an opinion is the last thing in the conversation.
  const [picked, setPicked] = useState(() => ({ tab: state.answer && !state.phase && !state.notice && !state.error && !hasAdvice(state.answer)
    && state.turns.at(-1)?.kind !== "review" ? "office" : "", at: state.arrivals }));
  const seen = useRef(state.arrivals);
  const outcome = useRef(null);
  const heading = useRef(null);
  const toHeading = useRef(false);
  const lastTurn = useRef(null);
  const box = useRef(null);
  const fix = useRef(null);
  const next = useRef(null);                // «Use this draft»
  const cardTitle = useRef(null);
  const told = useRef(null);
  const whoFold = useRef(null);
  const asked = useRef(null);               // the button that sent the request
  const wasDone = useRef(false);
  const waiting = Boolean(state.phase);
  // Starting over folds under the conversation; it opens for what comes of a request sent from there.
  const toldNow = Boolean(state.answer) && state.where === "draft" && Boolean(state.phase || state.pending || state.notice || state.error);
  const who = whoView(state);
  const reviewer = reviewerView(state);
  // Who corrects the draft folds under its name; it opens when there is something to choose: nobody can do it, or the last one did not.
  const whoNow = Boolean(state.answer) && (!chosen(state) || (state.where === "correct" && Boolean(state.notice || state.error)));
  const tab = picked.tab && picked.at === state.arrivals ? picked.tab : inTalk || toldNow ? "talk" : "office";
  const send = (path, body) => (body.executor_id ? launchWithClick(path, token, body) : apiPost(path, token, body));
  const readOptions = (path) => apiGet(path, token);

  useEffect(() => {
    let active = true;
    officeDraft.loadOptions(readOptions);              // also on the way back from «Apps and models»
    if (!cardRead) officeDraft.reloadCard((path) => apiGet(path, token)).then(() => { if (active) setCardRead(true); });
    return () => { active = false; };
  }, []);
  useLayoutEffect(() => { if (focusFirst && cardRead) (cardTitle.current || heading.current || box.current)?.focus(); }, [cardRead]);
  useLayoutEffect(() => { if (waiting) asked.current = document.activeElement; }, [waiting]);
  useLayoutEffect(() => { if (toldNow && told.current) told.current.open = true; }, [toldNow]);
  useLayoutEffect(() => { if (whoNow && whoFold.current) whoFold.current.open = true; }, [whoNow]);
  // An answer arrived: the focus goes to it, unless the person went somewhere else meanwhile: to the conversation or to the office.
  useLayoutEffect(() => {
    if (state.arrivals === seen.current) return;
    seen.current = state.arrivals;
    const free = focusIsFree(asked.current);
    if (told.current && state.where === "draft" && !toldNow) told.current.open = false;    // a new draft: it is what there is to read
    if (free) (cardTitle.current || outcome.current || (inTalk && lastTurn.current) || heading.current || box.current)?.focus();
  }, [state.arrivals]);
  // From the office that was just installed to a new one: the box is what there is to do.
  useLayoutEffect(() => { if (wasDone.current && !state.done) box.current?.focus(); wasDone.current = Boolean(state.done); }, [state.done]);
  // Back to the other draft: its name takes the focus once its tab is in view.
  useLayoutEffect(() => { if (toHeading.current) { toHeading.current = false; heading.current?.focus(); } });

  const back = () => (state.where === "correct" || state.where === "review" ? fix.current : state.where === "stage" ? heading.current : box.current)?.focus();
  if (state.done) return html`<${Installed} office=${state.done} onClose=${onClose} />`;
  if (state.card && !cardRead) return html`<section class="offices-create" aria-label=${t("ext.offices.create.button")}>
    <${Wait} label=${t("ext.offices.create.wait.open")} /></section>`;
  if (state.card) return html`<${ImportOffice} key=${state.card.stage_id} token=${token} initialCard=${state.card}
    title=${t("ext.offices.create.install_title")} titleRef=${cardTitle}
    onBack=${(message) => officeDraft.backToDraft(message)} onDone=${(result) => onInstalled(officeDraft.finish(result?.office?.id))} />`;

  const main = mainAction(state);
  const draft = state.answer ? draftView(state.answer) : null;
  const long = tooLongText(state.correction, CORRECTION_MAX);
  const result = (at) => html`<${Outcome} at=${at} state=${state} send=${send} outcome=${outcome} onReturn=${back} />`;
  const retry = () => { officeDraft.retryOptions(readOptions); };
  const tell = html`<${TellForm} state=${state} main=${main} who=${who} send=${send} box=${box} onRetry=${retry}>${result("draft")}<//>`;
  const head = html`<div class="offices-create-head">
    <h3>${t("ext.offices.create.button")}</h3>
    <button type="button" class="btn secondary" ...${helpFor("offices.create", { scope: "panel" })} onClick=${onClose}>${t("ext.offices.privacy.close")}</button>
    <${Help} topic="offices.create" compact=${true} scope="panel" />
  </div>`;
  if (!draft) return html`<section class="offices-create" aria-label=${t("ext.offices.create.button")}>
    ${head}
    <p>${t("ext.offices.create.intro")}</p>
    ${tell}
  </section>`;

  const lostLines = lostView(state.answer);
  const locked = waiting || Boolean(state.editing);
  const asksPrivate = joinNames(privateAsked(state).map((index) => draft.areas[index].name));
  const note = sendNote(state, who, true);
  const swap = state.other && html`<div class="offices-create-actions">
    <button type="button" class="btn secondary" disabled=${locked} ...${helpFor("offices.create_previous")}
      onClick=${() => { officeDraft.showOther(); setPicked({ tab: "office", at: state.arrivals }); toHeading.current = true; }}>${t(state.other.newer ? "ext.offices.create.newer" : "ext.offices.create.previous")}</button>
    <${Help} topic="offices.create_previous" compact=${true} />
  </div>`;
  const lost = lostLines.length > 0 && html`<div class="offices-create-notice offices-create-lost" role="group" aria-label=${t("ext.offices.create.lost_title")}>
    ${lostLines.map((line) => html`<p key=${line}>${line}</p>`)}
    ${swap && html`<p>${t("ext.offices.create.lost_way_out")}</p>`}
    ${swap}
  </div>`;
  const answers = state.turns.map((turn, index) => (turn.kind === "answer" ? index : -1)).filter((index) => index >= 0);
  const reviewLast = state.turns.at(-1)?.kind === "review" ? state.turns.length - 1 : -1;
  // The answer of the draft in view: after an edit by hand the draft is no longer the one of the answer, but it still comes from it.
  const current = state.other?.newer ? -1 : answers.at(-1);
  const conversation = html`<section class="offices-create-talk" aria-label=${t("ext.offices.create.talk.title")} hidden=${narrow && tab !== "talk"}>
    <ol class="offices-create-turns" role="log" aria-label=${t("ext.offices.create.talk.title")}>${state.turns.map((turn, index) => html`<${Turn} key=${index} turn=${turnView(turn)} turnIndex=${index}
      last=${index === (reviewLast >= 0 ? reviewLast : answers.at(-1)) ? lastTurn : null} lost=${index === current ? lost : null}
      locked=${locked} onApplied=${() => fix.current?.focus()} />`)}</ol>
    ${lost && current === -1 ? lost : null}
    <form class="offices-create-form offices-create-composer" onSubmit=${(event) => { event.preventDefault(); officeDraft.ask(send, { correct: true }); }}>
      <label for="offices-create-correction">${t("ext.offices.create.change_label")}</label>
      <textarea id="offices-create-correction" ref=${fix} value=${state.correction} readOnly=${waiting} aria-invalid=${long ? "true" : "false"}
        ...${helpFor("offices.create_change", { also: "offices-create-change-hint" + (long ? " offices-create-change-long" : "") })}
        onInput=${(event) => officeDraft.setCorrection(event.target.value)}></textarea>
      ${long && html`<p id="offices-create-change-long" class="message error small" role="status">${long}</p>`}
      <div class="offices-create-actions">
        <button type="submit" class=${button(main === "correct")} disabled=${!officeDraft.ready(true)}
          ...${helpFor("offices.create_change", { also: note ? "offices-create-change-note" : "" })}>
          ${who.app ? t("ext.offices.create.correct_app", { app: who.app }) : t("ext.offices.create.correct")}</button>
        <${Help} topic="offices.create_change" compact=${true} />
        <details class="offices-create-who-fold" ref=${whoFold}>
          <summary>${who.name ? t("ext.offices.create.who.now", { name: who.name }) : t("ext.offices.create.who.title")}</summary>
          <${WhoPicker} state=${state} who=${who} scope="correct" onRetry=${retry} />
        </details>
      </div>
      <p class="muted small"><span id="offices-create-change-hint">${t("ext.offices.create.change_hint")}</span>${note && html` <span id="offices-create-change-note">${note}</span>`}</p>
      ${result("correct")}
    </form>
    <fieldset class="offices-create-review" disabled=${Boolean(state.editing)}>
      <legend>${t("ext.offices.create.review.title")}</legend>
      <p class="muted small">${t("ext.offices.create.review.intro")}</p>
      <label for="offices-create-reviewer">${t("ext.offices.create.review.app")}</label>
      <select id="offices-create-reviewer" value=${reviewer.current ? reviewer.current.id : ""} disabled=${waiting} ...${helpFor("offices.create_review", { scope: "reviewer" })}
        onChange=${(event) => officeDraft.chooseReviewer(event.target.value)}>
        <option value="">${t("ext.offices.create.review.choose")}</option>
        ${reviewer.rows.map((row) => html`<option key=${row.id} value=${row.id} disabled=${!row.usable}>${row.label}${row.note ? " · " + row.note : ""}</option>`)}
      </select>
      <${Help} topic="offices.create_review" compact=${true} scope="reviewer" />
      ${reviewer.models.length > 0 && html`<div class="offices-create-model">
        <label for="offices-create-review-model">${t("ext.offices.create.who.app_model", { app: reviewer.current.label })}</label>
        <select id="offices-create-review-model" value=${reviewer.model} disabled=${waiting} ...${helpFor("offices.create_review", { scope: "model" })}
          onChange=${(event) => officeDraft.chooseReviewerModel(event.target.value)}>
          ${(reviewer.own || reviewer.current.needsModel) && html`<option value="" disabled=${isSpent(reviewer, "")}>${t(reviewer.current.needsModel ? "ext.offices.create.who.pick_model" : "ext.offices.create.who.app_default")}${spentNote(reviewer, "")}</option>`}
          ${reviewer.models.map((model) => html`<option key=${model} value=${model} disabled=${isSpent(reviewer, model)}>${modelLabel(model)}${spentNote(reviewer, model)}</option>`)}
        </select>
        <${Help} topic="offices.create_review" compact=${true} scope="model" />
      </div>`}
      ${reviewer.effort && html`<${EffortControl} id="offices-create-review-effort" efforts=${reviewer.effort.efforts} note=${reviewer.effort.note} disabled=${waiting}
        help=${helpFor("offices.create_review", { scope: "model" })} onChoose=${(level) => officeDraft.chooseEffort(level)} />`}
      ${reviewer.none ? html`<p><a href="#apps">${t("ext.offices.create.who.fix")}</a></p>` : html`<p class="muted small">${reviewer.note}</p>`}
      <div class="offices-create-actions">
        <button type="button" class="btn secondary" disabled=${!officeDraft.reviewReady()} ...${helpFor("offices.create_review", { scope: "send" })}
          onClick=${() => officeDraft.review(send)}>${t("ext.offices.create.review.ask")}</button>
        <${Help} topic="offices.create_review" compact=${true} scope="send" />
      </div>
      ${result("review")}
    </fieldset>
    <details class="offices-create-told" ref=${told}>
      <summary>${t("ext.offices.create.told")}</summary>
      ${tell}
    </details>
  </section>`;
  const office = html`<section class="offices-create-draft" aria-label=${t("ext.offices.create.draft_state")} hidden=${narrow && tab !== "office"}>
    <p class="muted small">${t("ext.offices.create.draft_state")} ${draft.madeText}</p>
    <h4 tabIndex="-1" ref=${heading}>${draft.name}</h4>
    <p>${draft.description}</p>
    ${!lost && swap}
    <${Coordinator} areas=${draft.areaNames} />
    <ul class="offices-create-areas" aria-label=${t("ext.offices.create.areas")}>${draft.areas.map((area, index) => html`<${AreaCard} key=${index} area=${area} index=${index}
      editing=${state.editing} locked=${locked} />`)}</ul>
    ${asksPrivate ? html`<${PrivateQuestion} areas=${asksPrivate} reasons=${privateReasons(state)} locked=${locked} onAnswered=${() => next.current?.focus()} />`
      : draft.hasPrivate && html`<p class="muted small">${t("ext.offices.create.private_note")}</p>`}
    <div class="offices-create-actions">
      <button ref=${next} type="button" class=${button(main === "use")} disabled=${locked} ...${helpFor("offices.create_use")}
        onClick=${() => officeDraft.stage(send, currentLanguage())}>${t("ext.offices.create.use")}</button>
      <${Help} topic="offices.create_use" compact=${true} />
    </div>
    <p class="muted small">${t("ext.offices.create.use_note")}</p>
    ${result("stage")}
  </section>`;
  return html`<section class="offices-create" aria-label=${t("ext.offices.create.button")}>
    ${head}
    ${narrow ? html`<${Tabs} id="offices-create" label=${t("ext.offices.create.button")} selected=${tab} onSelect=${(id) => setPicked({ tab: id, at: state.arrivals })}
        tabs=${[{ id: "talk", label: t("ext.offices.create.talk.title") }, { id: "office", label: t("ext.offices.create.office_tab"), count: draft.areas.length }]}
        after=${html`<${Help} topic="offices.create_tabs" compact=${true} />`} ...${helpFor("offices.create_tabs")}>${conversation}${office}<//>`
      : html`<div class="offices-create-split">${conversation}${office}</div>`}
  </section>`;
}
