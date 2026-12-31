// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// The box of one app in «Apps» (AGE-T01): its state, its quota, its models, its ways of use and one fold with the technical part.
// It only draws. index.js gives it the step and the details of each row, with the state they already had in their own card.
import "./i18n.js";
import { html, useEffect, useRef, useState } from "../../vendor/htm-preact-standalone.module.js";
import { Help, helpFor } from "../../js/help.js";
import { t } from "../../js/i18n.js";
import { StatusChip } from "../../js/ui/status-chip.js";
import { boxLine, modelsView } from "./agent-box-model.js";

const FIRST_MODELS = 3;

// `onRefresh` is there when the server can read the models of the app; `note` is the sentence of an app whose models are not read.
function Models({ box, view, note, defaults, onRefresh }) {
  const [all, setAll] = useState(false);
  const { items, retired, waits } = view;
  const title = view.title || (note && t("ext.apps.box.models_title"));
  if (!title && !defaults) return null;
  const listId = `apps-box-models-${box.id}`;
  const rest = items.length - FIRST_MODELS;
  return html`<section class="apps-box-section apps-box-models" aria-label=${title || defaults}>
    ${title && html`<div class="apps-box-models-head">
      <h5 class="apps-box-title">${title}</h5>
      ${view.read && html`<span key="read" class="apps-box-muted">${" · " + view.read}</span>`}
      ${onRefresh && html`<span key="refresh" class="apps-box-models-ask"><span class="apps-box-muted">${" · "}</span>
        <button type="button" class="btn text apps-box-refresh secondary" aria-disabled=${waits ? "true" : undefined}
          ...${helpFor("apps.box_models_refresh", { scope: box.id })} onClick=${() => { if (!waits) onRefresh(); }}>${waits ? t("ext.apps.box.models_reading") : t("ext.apps.box.models_refresh")}</button>
        <${Help} topic="apps.box_models_refresh" compact=${true} scope=${box.id} />
        <span class="apps-status-line muted" role="status" aria-live="polite">${view.updated ? t("ext.apps.box.models_updated") : ""}</span></span>`}
    </div>`}
    ${view.error && html`<p class="message error apps-status-line apps-box-models-error" role="alert">${view.error}</p>`}
    ${items.length > 0 && html`<div class="apps-box-model-row">
      <ul class="apps-box-model-list" id=${listId}>${(all ? items : items.slice(0, FIRST_MODELS)).map((item) => html`<li key=${item.name} class="apps-box-model">${item.name}${item.isNew && html` <span class="badge tone-attention apps-box-model-badge">${t("ext.apps.box.models_new")}</span>`}</li>`)}</ul>
      ${rest > 0 && html`<button type="button" class="btn text apps-box-more secondary" aria-expanded=${all ? "true" : "false"} aria-controls=${listId}
        ...${helpFor("apps.box_models", { scope: box.id })} onClick=${() => setAll(!all)}>${all ? t("ext.apps.box.models_less") : t("ext.apps.box.models_more", { count: rest })}</button>
      <${Help} topic="apps.box_models" compact=${true} scope=${box.id} />`}
    </div>`}
    ${retired.length > 0 && html`<p class="apps-box-muted apps-box-retired">${t("ext.apps.box.models_retired", { names: retired.join(", ") })}</p>`}
    ${note && html`<p class="apps-box-muted">${note}</p>`}
    ${defaults && html`<p class="apps-box-muted">${defaults}</p>`}
  </section>`;
}

function WayLine({ box, way, step, onService, canOpenApp, openingApp, openNote, onOpenApp }) {
  return html`<li class="apps-way" data-way=${way.kind}>
    <div class="apps-way-text">
      <span class="apps-way-head"><strong class="apps-way-name">${way.name}</strong>
        ${way.recommended && html`<span class="badge apps-way-recommended">${t("ext.apps.box.recommended")}</span>`}</span>
      <span class="apps-way-why">${way.why}</span>
      ${way.openable && canOpenApp && way.mayOpenInstaller && html`<span class="apps-way-why">${t("ext.apps.box.open_installer")}</span>`}
    </div>
    <div class="apps-way-side">
      ${way.state && !(way.openable && canOpenApp) && html`<span class=${"apps-way-state" + (way.state.on ? " apps-way-on" : "")}>${way.state.on && html`<span aria-hidden="true">✓ </span>`}${way.state.text}</span>`}
      ${step}
      ${way.openable && canOpenApp && html`<div class="apps-actions">
        <button type="button" class="btn secondary" disabled=${openingApp} ...${helpFor("apps.box_open_app", { scope: box.id })}
          onClick=${() => onOpenApp(box.id)}>${openingApp ? t("ext.apps.box.opening") : t("ext.apps.box.open_app")}</button>
        <${Help} topic="apps.box_open_app" compact=${true} scope=${box.id} />
        ${openNote && html`<p class=${"apps-status-line" + (openNote.ok ? " muted" : " message error")} role=${openNote.ok ? "status" : "alert"}>${openNote.text}</p>`}
      </div>`}
      ${way.service && html`<div class="apps-actions">
        <button type="button" class="btn secondary" ...${helpFor("apps.box_key", { scope: box.id })} onClick=${() => onService(way.service.id)}>${t("ext.apps.box.key_go", { name: way.service.label })}</button>
        <${Help} topic="apps.box_key" compact=${true} scope=${box.id} />
      </div>`}
    </div>
  </li>`;
}

// USO-T21: the saved pause of the app and the button of the person who lifts it. The question opens here, in the same place, and
// `note` ({ok, text}) says what came of it. An app that is paused again says only that.
function PausePanel({ box, note, onLift, onAsking, question, titleRef }) {
  const { pause } = box;
  const canLift = Boolean(pause?.canLift && onLift);
  const [phase, setPhase] = useState("idle");   // idle | confirm | working
  const liftRef = useRef(null), confirmRef = useRef(null);
  const sending = useRef(false);                // a double click sends one request
  const closed = useRef(false);                 // the question just closed: the focus goes to its button, or to the title without one
  const asking = canLift && phase !== "idle";

  useEffect(() => {
    if (!asking || !onAsking) return undefined;
    onAsking((list) => [...list, "lift-pause"]);
    return () => onAsking((list) => list.filter((item) => item !== "lift-pause"));
  }, [asking]);

  useEffect(() => {
    if (phase === "confirm") confirmRef.current?.focus();
    if (phase !== "idle" || !closed.current) return;
    closed.current = false;
    (liftRef.current || titleRef.current)?.focus();
  }, [phase]);

  // The pause ended somewhere else while the question was open.
  useEffect(() => {
    if (phase === "confirm" && !canLift) close();
  }, [phase, canLift]);

  function close() {
    closed.current = true;
    setPhase("idle");
  }

  async function confirm() {
    if (sending.current) return;
    sending.current = true;
    setPhase("working");
    await onLift(pause.id);
    sending.current = false;
    close();
  }

  const said = note && !(note.ok && pause) ? note : null;
  if (!pause && !said) return null;
  const ask = t("ext.apps.box.lift_pause.question", { name: box.name });
  const last = !question || question.row === pause?.id && question.name === "lift-pause";
  return html`<div class="apps-step apps-box-pause">
    ${pause && html`<p class="apps-notice" role="status">${pause.text}</p>`}
    ${canLift && !asking && html`<div class="apps-actions">
      <button type="button" ref=${liftRef} class=${!box.primaryId && !question ? "btn" : "btn secondary"}
        ...${helpFor("apps.box_lift_pause", { scope: box.id })} onClick=${() => setPhase("confirm")}>${t("ext.apps.box.lift_pause")}</button>
      <${Help} topic="apps.box_lift_pause" compact=${true} scope=${box.id} />
    </div>`}
    ${asking && html`<div class="apps-confirm" role="group" aria-label=${ask}>
      <p class="apps-step-title">${ask}</p>
      <p>${t("ext.apps.box.lift_pause.confirm_text")}</p>
      <div class="apps-actions">
        <button type="button" ref=${confirmRef} class=${last ? "btn" : "btn secondary"} data-help-exempt="confirm" disabled=${phase === "working"}
          onClick=${confirm}>${phase === "working" ? t("ext.apps.box.lift_pause.working") : t("ext.apps.box.lift_pause.confirm")}</button>
        <button type="button" class="btn secondary" data-help-exempt="confirm" disabled=${phase === "working"} onClick=${close}>${t("ext.apps.cancel")}</button>
      </div>
    </div>`}
    ${said && html`<p class=${"message apps-status-line " + (said.ok ? "ok" : "error")} role=${said.ok ? "status" : "alert"}>${said.text}</p>`}
  </div>`;
}

// `rows` is a Map of row id -> { step(), details() }; `tech` and `setTech` are the one fold of the technical part, which a step may open.
// `reader` and `modelsNote`: see modelsView and Models (MOD-T12).
export function AgentBox({ box, mode, models, defaults, reader = null, modelsNote = "", rows, startOpen, tech, setTech, onService,
                           canOpenApp = false, openingApp = false, openNote = null, onOpenApp = null,
                           pauseNote = null, onLiftPause = null, onPauseAsking = null, question = null }) {
  const [moved, setMoved] = useState(null);   // what the person did with the fold; null until they touch it
  const opened = useRef(false);               // a box that asked for something stays open when that is done: it never folds by itself
  const titleRef = useRef(null);
  if (box.asks || startOpen) opened.current = true;
  const open = moved === null ? opened.current : moved;
  const bodyId = `apps-box-body-${box.id}`;
  const labels = { [box.chip.status]: box.chip };
  const view = modelsView({ name: box.name, models, reader });
  return html`<li class="apps-card apps-box" data-agent=${box.id}>
    <div class="apps-box-head">
      <button type="button" class="apps-box-toggle" ref=${titleRef} aria-expanded=${open ? "true" : "false"} aria-controls=${bodyId}
        ...${helpFor("apps.box", { scope: box.id })} onClick=${() => setMoved(!open)}>
        <strong class="apps-card-name">${box.name}</strong>
        ${!open && html`<span class="apps-box-line">${boxLine(box, view.items)}</span>`}
      </button>
      <${StatusChip} status=${box.chip.status} labels=${labels} />
      <${Help} topic="apps.box" compact=${true} scope=${box.id} />
    </div>
    <div class="apps-box-body" id=${bodyId} hidden=${!open}>
      ${box.quota.length > 0 && html`<div class="apps-box-quota">${box.quota.map((line) => html`<p key=${line} class="apps-box-muted">${line}</p>`)}</div>`}
      <${PausePanel} box=${box} note=${pauseNote} onLift=${onLiftPause} onAsking=${onPauseAsking} question=${question} titleRef=${titleRef} />
      ${box.warning && html`<p class="apps-notice" role="status">${box.warning}</p>`}
      ${box.notice && html`<p class="apps-notice apps-box-notice" role="status">${box.notice}</p>`}
      <${Models} box=${box} view=${view} note=${modelsNote} defaults=${defaults} onRefresh=${reader?.onRefresh} />
      <section class="apps-box-section" aria-label=${t("ext.apps.box.ways")}>
        <h5 class="apps-box-title">${t("ext.apps.box.ways")}</h5>
        <ul class="apps-box-ways">${box.ways.map((way) => html`<${WayLine} key=${way.id} box=${box} way=${way} onService=${onService}
          canOpenApp=${canOpenApp} openingApp=${openingApp} openNote=${openNote} onOpenApp=${onOpenApp}
          step=${way.item && !way.quiet ? rows.get(way.item.id)?.step() : null} />`)}</ul>
      </section>
      ${box.items.length > 0 && html`<div class="apps-box-tech">
        <details class="apps-card-details" open=${tech} onToggle=${(event) => setTech(event.currentTarget.open)}>
          <summary class="apps-card-summary" ...${helpFor("apps.box_details", { scope: box.id })}>${t("ext.apps.console.technical_details")}</summary>
          <div class="apps-card-body">${box.ways.filter((way) => way.item).map((way) => html`<section key=${way.id} class="apps-box-part" data-way=${way.kind} aria-label=${way.name}>
            <div class="apps-box-part-head">
              <h6 class="apps-box-part-title">${mode === "simple" ? way.name : `${way.name} · ${way.item.label}`}</h6>
              ${mode !== "simple" && !way.item.limited && rows.get(way.item.id)?.chip()}
            </div>
            ${rows.get(way.item.id)?.details()}
          </section>`)}</div>
        </details>
        <${Help} topic="apps.box_details" compact=${true} scope=${box.id} />
      </div>`}
    </div>
  </li>`;
}
