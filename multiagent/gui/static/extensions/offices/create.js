// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// «Create an office» (OFA-T11): a box where the person tells what they do and what work the team should handle. A model prepares a
// draft, the person corrects it as many times as they want, and «Use this draft» opens the installation card that importing already
// has, with its one approval. Nothing is installed or sent to a remote model without a press. The conversation lives in memory
// (create-model.js, pure and tested with Node): leaving the panel or the tab keeps it, and a reload starts clean. Every text of the
// model is drawn as a text node, never as markup.
// OFA-T13: the person chooses who prepares the draft. With an app the button names it and is the permission: launch-click.js asks the
// server for the one-use click of that press, and each press is one run.
import { html, useEffect, useLayoutEffect, useRef, useState } from "../../vendor/htm-preact-standalone.module.js";
import { apiGet, apiPost } from "../../js/api.js";
import { Help, helpFor } from "../../js/help.js";
import { currentLanguage, t } from "../../js/i18n.js";
import { launchWithClick } from "../../js/launch-click.js";
import { Wait } from "../../js/ui/wait.js";
import {
  CORRECTION_MAX, MODEL_CHOICE, TEXT_MAX, chosen, cloudView, createOfficeDraft, draftView, errorText, lostView, mainAction, noticeView, tooLongText, whoView,
} from "./create-model.js";
import { ImportOffice } from "./import.js";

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

const button = (isMain) => "btn" + (isMain ? "" : " secondary");
const WAITS = { draft: "ext.offices.create.wait.draft", correct: "ext.offices.create.wait.correct", stage: "ext.offices.create.wait.stage" };
const APP_WAITS = { draft: "ext.offices.create.wait.app_draft", correct: "ext.offices.create.wait.app_correct" };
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
    const notice = noticeView(state.notice);
    return html`<div key="notice" class="offices-create-notice" role="alert" tabIndex="-1" ref=${outcome}>
      <p>${notice.text}${notice.link ? html` <a href=${notice.link.href}>${notice.link.label}</a>` : null}</p>
      <p>${t("ext.offices.create.kept")}</p>
    </div>`;
  }
  return state.error && html`<div key="error" class="message error small offices-create-error" role="alert" tabIndex="-1" ref=${outcome}>
    <p>${errorText(state.error)}</p><p>${t("ext.offices.create.kept")}</p>
  </div>`;
}

// «Who prepares it?»: the configured model and the apps, as radio buttons. What cannot be used stays in view, off and with its reason.
function WhoPicker({ state, who, scope, onRetry }) {
  const select = who.models.length > 0 && html`<div class="offices-create-model">
    <label for=${"offices-create-model-" + scope}>${t("ext.offices.create.who.app_model", { app: who.app })}</label>
    <select id=${"offices-create-model-" + scope} value=${who.model} ...${helpFor("offices.create_model", { scope })}
      onChange=${(event) => officeDraft.chooseModel(event.target.value)}>
      <option value="" selected=${!who.model}>${t(who.needsModel ? "ext.offices.create.who.pick_model" : "ext.offices.create.who.app_default")}</option>
      ${who.models.map((model) => html`<option key=${model} value=${model} selected=${model === who.model}>${model}</option>`)}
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
    ${select && (who.needsModel ? select : html`<details class="offices-create-more">
      <summary>${t("ext.offices.create.who.more")}</summary>
      ${select}
    </details>`)}
  </fieldset>`;
}

// Under the button: what is still missing to press it, or who receives the text.
function sendNote(state, who, correct) {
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

function AreaCard({ area }) {
  return html`<li class="offices-create-area">
    <div class="offices-create-area-head">
      <h5>${area.name}</h5>
      <span class=${"offices-create-private" + (area.isPrivate ? " is-private" : "")}>${area.isPrivate
        ? t("ext.offices.create.private") : t("ext.offices.create.not_private")}</span>
    </div>
    <p>${area.purpose}</p>
    <dl>
      <dt>${t("ext.offices.create.asks")}</dt><dd>${area.asks}</dd>
      <dt>${t("ext.offices.create.delivers")}</dt><dd>${area.delivers}</dd>
    </dl>
    ${area.rules.length > 0 && html`<details class="offices-create-rules">
      <summary>${t("ext.offices.create.rules", { count: area.rules.length })}</summary>
      <ul>${area.rules.map((rule, index) => html`<li key=${index}>${rule}</li>`)}</ul>
    </details>`}
  </li>`;
}

export function CreateOffice({ token, focusFirst = false, onClose, onInstalled }) {
  const state = useOfficeDraft((current) => current);
  const [cardRead, setCardRead] = useState(() => !officeDraft.state.card);   // a card from before is read again before it is shown
  const seen = useRef(state.arrivals);
  const outcome = useRef(null);
  const heading = useRef(null);
  const box = useRef(null);
  const fix = useRef(null);
  const cardTitle = useRef(null);
  const told = useRef(null);
  const whoFold = useRef(null);
  const asked = useRef(null);               // the button that sent the request
  const waiting = Boolean(state.phase);
  // What the person told folds under a draft; it opens for what comes of a request sent from there.
  const toldNow = Boolean(state.answer) && state.where === "draft" && Boolean(state.phase || state.pending || state.notice || state.error);
  const who = whoView(state);
  // Who corrects the draft folds under its name; it opens when there is something to choose: nobody can do it, or the last one did not.
  const whoNow = Boolean(state.answer) && (!chosen(state) || (state.where === "correct" && Boolean(state.notice || state.error)));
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
  // An answer arrived: the focus goes to it, unless the person went somewhere else meanwhile.
  useLayoutEffect(() => {
    if (state.arrivals === seen.current) return;
    seen.current = state.arrivals;
    const free = focusIsFree(asked.current);
    if (told.current && state.where === "draft" && !toldNow) told.current.open = false;    // a new draft: it is what there is to read
    if (free) (cardTitle.current || outcome.current || heading.current || box.current)?.focus();
  }, [state.arrivals]);

  const back = () => (state.where === "correct" ? fix.current : state.where === "stage" ? heading.current : box.current)?.focus();
  if (state.card && !cardRead) return html`<section class="offices-create" aria-label=${t("ext.offices.create.button")}>
    <${Wait} label=${t("ext.offices.create.wait.open")} /></section>`;
  if (state.card) return html`<${ImportOffice} key=${state.card.stage_id} token=${token} initialCard=${state.card}
    title=${t("ext.offices.create.install_title")} titleRef=${cardTitle}
    onBack=${(message) => officeDraft.backToDraft(message)} onDone=${() => onInstalled(officeDraft.finish())} />`;

  const main = mainAction(state);
  const draft = state.answer ? draftView(state.answer) : null;
  const long = tooLongText(state.correction, CORRECTION_MAX);
  const result = (at) => html`<${Outcome} at=${at} state=${state} send=${send} outcome=${outcome} onReturn=${back} />`;
  const retry = () => { officeDraft.retryOptions(readOptions); };
  const tell = html`<${TellForm} state=${state} main=${main} who=${who} send=${send} box=${box} onRetry=${retry}>${result("draft")}<//>`;
  const lost = draft ? lostView(state.answer) : [];
  const note = sendNote(state, who, true);
  const swap = state.other && html`<div class="offices-create-actions">
    <button type="button" class="btn secondary" disabled=${waiting} ...${helpFor("offices.create_previous")}
      onClick=${() => { officeDraft.showOther(); heading.current?.focus(); }}>${t(state.other.newer ? "ext.offices.create.newer" : "ext.offices.create.previous")}</button>
    <${Help} topic="offices.create_previous" compact=${true} />
  </div>`;
  return html`<section class="offices-create" aria-label=${t("ext.offices.create.button")}>
    <div class="offices-create-head">
      <h3>${t("ext.offices.create.button")}</h3>
      <button type="button" class="btn secondary" ...${helpFor("offices.create", { scope: "panel" })} onClick=${onClose}>${t("ext.offices.privacy.close")}</button>
      <${Help} topic="offices.create" compact=${true} scope="panel" />
    </div>
    ${!draft && html`<p>${t("ext.offices.create.intro")}</p>${tell}`}
    ${draft && html`<section class="offices-create-draft" aria-label=${t("ext.offices.create.draft_state")}>
      <p class="muted small">${t("ext.offices.create.draft_state")} ${draft.madeText}</p>
      <h4 tabIndex="-1" ref=${heading}>${draft.name}</h4>
      <p>${draft.description}</p>
      ${lost.length > 0 ? html`<div class="offices-create-notice offices-create-lost" role="group" aria-label=${t("ext.offices.create.lost_title")}>
        ${lost.map((line) => html`<p key=${line}>${line}</p>`)}
        ${swap && html`<p>${t("ext.offices.create.lost_way_out")}</p>`}
        ${swap}
      </div>` : swap}
      <ul class="offices-create-areas" aria-label=${t("ext.offices.create.areas")}>${draft.areas.map((area, index) => html`<${AreaCard} key=${index} area=${area} />`)}</ul>
      ${draft.hasPrivate && html`<p class="muted small">${t("ext.offices.create.private_note")}</p>`}
      <form class="offices-create-form" onSubmit=${(event) => { event.preventDefault(); officeDraft.ask(send, { correct: true }); }}>
        <label for="offices-create-correction">${t("ext.offices.create.change_label")}</label>
        <textarea id="offices-create-correction" ref=${fix} value=${state.correction} readOnly=${waiting} aria-invalid=${long ? "true" : "false"}
          ...${helpFor("offices.create_change", { also: "offices-create-change-hint" + (long ? " offices-create-change-long" : "") })}
          onInput=${(event) => officeDraft.setCorrection(event.target.value)}></textarea>
        <p id="offices-create-change-hint" class="muted small">${t("ext.offices.create.change_hint")}</p>
        ${long && html`<p id="offices-create-change-long" class="message error small" role="status">${long}</p>`}
        <details class="offices-create-who-fold" ref=${whoFold}>
          <summary>${who.name ? t("ext.offices.create.who.now", { name: who.name }) : t("ext.offices.create.who.title")}</summary>
          <${WhoPicker} state=${state} who=${who} scope="correct" onRetry=${retry} />
        </details>
        <div class="offices-create-actions">
          <button type="submit" class=${button(main === "correct")} disabled=${!officeDraft.ready(true)}
            ...${helpFor("offices.create_change", { also: note ? "offices-create-change-note" : "" })}>
            ${who.app ? t("ext.offices.create.correct_app", { app: who.app }) : t("ext.offices.create.correct")}</button>
          <${Help} topic="offices.create_change" compact=${true} />
        </div>
        ${note && html`<p id="offices-create-change-note" class="muted small">${note}</p>`}
        ${result("correct")}
      </form>
      <div class="offices-create-actions">
        <button type="button" class=${button(main === "use")} disabled=${waiting} ...${helpFor("offices.create_use")}
          onClick=${() => officeDraft.stage(send, currentLanguage())}>${t("ext.offices.create.use")}</button>
        <${Help} topic="offices.create_use" compact=${true} />
      </div>
      <p class="muted small">${t("ext.offices.create.use_note")}</p>
      ${result("stage")}
    </section>
    <details class="offices-create-told" ref=${told}>
      <summary>${t("ext.offices.create.told")}</summary>
      ${tell}
    </details>`}
  </section>`;
}
