// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// «Create an office» (OFA-T11): a box where the person tells what they do and what work the team should handle. A model prepares a
// draft, the person corrects it as many times as they want, and «Use this draft» opens the installation card that importing already
// has, with its one approval. Nothing is installed or sent to a remote model without a press. The conversation lives in memory
// (create-model.js, pure and tested with Node): leaving the panel or the tab keeps it, and a reload starts clean. Every text of the
// model is drawn as a text node, never as markup.
import { html, useEffect, useLayoutEffect, useRef, useState } from "../../vendor/htm-preact-standalone.module.js";
import { apiGet, apiPost } from "../../js/api.js";
import { Help, helpFor } from "../../js/help.js";
import { currentLanguage, t } from "../../js/i18n.js";
import { Wait } from "../../js/ui/wait.js";
import {
  CORRECTION_MAX, TEXT_MAX, cloudView, createOfficeDraft, draftView, errorText, mainAction, noticeView, tooLongText,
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

// What came of the last request, beside the control it came from: the wait, the question about a remote model, a reason or an error.
// Each one has its key: Preact does not clear a ref when it draws the next one in the same node, and the focus would go to that node.
function Outcome({ at, state, send, outcome, onReturn }) {
  if (state.where !== at) return null;
  if (state.phase) {
    return html`<div key="wait" class="offices-create-wait">
      <${Wait} label=${t(WAITS[at])} hint=${t("ext.offices.create.wait.hint")} since=${state.since} />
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

function TellForm({ state, main, send, box, children }) {
  const long = tooLongText(state.text, TEXT_MAX);
  const waiting = Boolean(state.phase);
  return html`<form class="offices-create-form" onSubmit=${(event) => { event.preventDefault(); officeDraft.ask(send); }}>
    <label for="offices-create-text">${t("ext.offices.create.text_label")}</label>
    <textarea id="offices-create-text" ref=${box} value=${state.text} readOnly=${waiting} aria-invalid=${long ? "true" : "false"}
      ...${helpFor("offices.create_text", { also: "offices-create-example" + (long ? " offices-create-long" : "") })}
      onInput=${(event) => officeDraft.setText(event.target.value)}></textarea>
    <${Help} topic="offices.create_text" compact=${true} />
    <p id="offices-create-example" class="muted small">${t("ext.offices.create.example")}</p>
    ${long && html`<p id="offices-create-long" class="message error small" role="status">${long}</p>`}
    <p class="muted small">${state.confirmedModel ? t("ext.offices.create.confirmed", { model: state.confirmedModel })
      : t("ext.offices.create.model_note")}</p>
    <div class="offices-create-actions">
      <button type="submit" class=${button(main === "prepare")} disabled=${!officeDraft.ready()} ...${helpFor("offices.create_text")}>
        ${state.answer ? t("ext.offices.create.again") : t("ext.offices.create.send")}</button>
    </div>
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
  const asked = useRef(null);               // the button that sent the request
  const waiting = Boolean(state.phase);
  // What the person told folds under a draft; it opens for what comes of a request sent from there.
  const toldNow = Boolean(state.answer) && state.where === "draft" && Boolean(state.phase || state.pending || state.notice || state.error);
  const send = (path, body) => apiPost(path, token, body);

  useEffect(() => {
    let active = true;
    if (!cardRead) officeDraft.reloadCard((path) => apiGet(path, token)).then(() => { if (active) setCardRead(true); });
    return () => { active = false; };
  }, []);
  useLayoutEffect(() => { if (focusFirst && cardRead) (cardTitle.current || heading.current || box.current)?.focus(); }, [cardRead]);
  useLayoutEffect(() => { if (waiting) asked.current = document.activeElement; }, [waiting]);
  useLayoutEffect(() => { if (toldNow && told.current) told.current.open = true; }, [toldNow]);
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
  const tell = html`<${TellForm} state=${state} main=${main} send=${send} box=${box}>${result("draft")}<//>`;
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
      <ul class="offices-create-areas" aria-label=${t("ext.offices.create.areas")}>${draft.areas.map((area, index) => html`<${AreaCard} key=${index} area=${area} />`)}</ul>
      ${draft.hasPrivate && html`<p class="muted small">${t("ext.offices.create.private_note")}</p>`}
      <form class="offices-create-form" onSubmit=${(event) => { event.preventDefault(); officeDraft.ask(send, { correct: true }); }}>
        <label for="offices-create-correction">${t("ext.offices.create.change_label")}</label>
        <textarea id="offices-create-correction" ref=${fix} value=${state.correction} readOnly=${waiting} aria-invalid=${long ? "true" : "false"}
          ...${helpFor("offices.create_change", { also: "offices-create-change-hint" + (long ? " offices-create-change-long" : "") })}
          onInput=${(event) => officeDraft.setCorrection(event.target.value)}></textarea>
        <p id="offices-create-change-hint" class="muted small">${t("ext.offices.create.change_hint")}${state.confirmedModel
          ? " " + t("ext.offices.create.confirmed", { model: state.confirmedModel }) : ""}</p>
        ${long && html`<p id="offices-create-change-long" class="message error small" role="status">${long}</p>`}
        <div class="offices-create-actions">
          <button type="submit" class=${button(main === "correct")} disabled=${!officeDraft.ready(true)} ...${helpFor("offices.create_change")}>
            ${t("ext.offices.create.correct")}</button>
          <${Help} topic="offices.create_change" compact=${true} />
        </div>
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
