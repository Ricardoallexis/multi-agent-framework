// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// OFA-T17: what the chat of an office adds to «New session»: its header, the buttons of its areas and the tag of the chosen
// one. What they show comes from office-chat-model.js; what they do, from new-session.js. The row of the box where the model
// goes (`modelControl` of SessionBox) is the place for the choice of an app.
import { html } from "../vendor/htm-preact-standalone.module.js";
import { Help, helpFor } from "./help.js";
import { t } from "./i18n.js";

export const AREAS_ID = "ns-office-workflows";
export const AREA_TAG_ID = "ns-area-tag";

export function OfficeHeader({ name, where = "", mock = false }) {
  return html`<header class="ns-where ns-office-head">
    <h1 class="ns-title">${name}</h1>
    ${mock && html`<span class="badge ns-office-test" title=${t("shell.mock_title")}>${t("new_session.office_chat_test_mode")}</span>`}
    ${where && html`<p class="ns-office-place">${where}</p>`}
  </header>`;
}

// `welcome` adds the question of an empty chat; later the coordinator asks it in the conversation, or «＋» opened the list.
export function OfficeAreas({ choices, chosen = "", welcome = false, disabled = false, onPick }) {
  return html`<section id=${AREAS_ID} class=${"ns-office-areas" + (welcome ? " ns-office-welcome" : "")} aria-label=${t("new_session.office_workflows_aria")}>
    ${welcome && html`<h2 class="ns-need-title">${t("new_session.office_chat_need")}</h2>
      ${new Set(choices.map((choice) => choice.area)).size > 1 && html`<p class="ns-need-hint">${t("new_session.office_chat_need_hint")}</p>`}`}
    <div class="ns-area-grid">
      ${choices.map((choice) => html`<button key=${choice.key} type="button" class="ns-area" disabled=${disabled}
        aria-pressed=${choice.key === chosen ? "true" : "false"} ...${helpFor("chat.office", { scope: "office-areas" })}
        onClick=${() => onPick(choice)}>
        <span class="ns-area-name">${choice.name}</span>
        ${choice.flow && html`<span class="ns-area-flow">${choice.flow}</span>`}
        ${choice.description && html`<span class="ns-area-what">${choice.description}</span>`}
      </button>`)}
    </div>
    <${Help} topic="chat.office" compact=${true} scope="office-areas" />
  </section>`;
}

export function AreaTag({ choice, disabled = false, onRemove }) {
  return html`<div id=${AREA_TAG_ID} class="ns-area-tag">
    <span class="sr-only">${t("new_session.office_chat_chosen")}</span><span class="ns-area-tag-name">${choice.label}</span>
    <button type="button" disabled=${disabled} aria-label=${t("new_session.office_chat_remove_area", { area: choice.label })}
      title=${t("new_session.office_chat_remove_area", { area: choice.label })} onClick=${onRemove}><span class="ns-area-tag-x" aria-hidden="true"></span></button>
  </div>`;
}
