// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// The box of one app in «Apps» (AGE-T01): its state, its quota, its models, its ways of use and one fold with the technical part.
// It only draws. index.js gives it the step and the details of each row, with the state they already had in their own card.
import "./i18n.js";
import { html, useRef, useState } from "../../vendor/htm-preact-standalone.module.js";
import { Help, helpFor } from "../../js/help.js";
import { t } from "../../js/i18n.js";
import { StatusChip } from "../../js/ui/status-chip.js";
import { boxLine } from "./agent-box-model.js";

const FIRST_MODELS = 3;

function Models({ box, models, defaults }) {
  const [all, setAll] = useState(false);
  if (!models.length && !defaults) return null;
  const listId = `apps-box-models-${box.id}`;
  const rest = models.length - FIRST_MODELS;
  return html`<section class="apps-box-section apps-box-models" aria-label=${models.length > 0 ? t("ext.apps.box.models", { count: models.length }) : defaults}>
    ${models.length > 0 && html`<h5 class="apps-box-title">${t("ext.apps.box.models", { count: models.length })}</h5>
    <div class="apps-box-model-row">
      <ul class="apps-box-model-list" id=${listId}>${(all ? models : models.slice(0, FIRST_MODELS)).map((name) => html`<li key=${name} class="apps-box-model">${name}</li>`)}</ul>
      ${rest > 0 && html`<button type="button" class="btn text apps-box-more secondary" aria-expanded=${all ? "true" : "false"} aria-controls=${listId}
        ...${helpFor("apps.box_models", { scope: box.id })} onClick=${() => setAll(!all)}>${all ? t("ext.apps.box.models_less") : t("ext.apps.box.models_more", { count: rest })}</button>
      <${Help} topic="apps.box_models" compact=${true} scope=${box.id} />`}
    </div>`}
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

// `rows` is a Map of row id -> { step(), details() }; `tech` and `setTech` are the one fold of the technical part, which a step may open.
export function AgentBox({ box, mode, models, defaults, rows, startOpen, tech, setTech, onService,
                           canOpenApp = false, openingApp = false, openNote = null, onOpenApp = null }) {
  const [moved, setMoved] = useState(null);   // what the person did with the fold; null until they touch it
  const opened = useRef(false);               // a box that asked for something stays open when that is done: it never folds by itself
  if (box.asks || startOpen) opened.current = true;
  const open = moved === null ? opened.current : moved;
  const bodyId = `apps-box-body-${box.id}`;
  const labels = { [box.chip.status]: box.chip };
  return html`<li class="apps-card apps-box" data-agent=${box.id}>
    <div class="apps-box-head">
      <button type="button" class="apps-box-toggle" aria-expanded=${open ? "true" : "false"} aria-controls=${bodyId}
        ...${helpFor("apps.box", { scope: box.id })} onClick=${() => setMoved(!open)}>
        <strong class="apps-card-name">${box.name}</strong>
        ${!open && html`<span class="apps-box-line">${boxLine(box, models)}</span>`}
      </button>
      <${StatusChip} status=${box.chip.status} labels=${labels} />
      <${Help} topic="apps.box" compact=${true} scope=${box.id} />
    </div>
    <div class="apps-box-body" id=${bodyId} hidden=${!open}>
      ${box.quota.length > 0 && html`<div class="apps-box-quota">${box.quota.map((line) => html`<p key=${line} class="apps-box-muted">${line}</p>`)}</div>`}
      ${box.warning && html`<p class="apps-notice" role="status">${box.warning}</p>`}
      ${box.notice && html`<p class="apps-notice apps-box-notice" role="status">${box.notice}</p>`}
      <${Models} box=${box} models=${models} defaults=${defaults} />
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
