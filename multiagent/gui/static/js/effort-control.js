// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// UX-T33: the one effort control of the chat, the offices and the form that creates an office. It draws the levels of the chosen model
// and says why the one in use is not the one the person chose; which levels those are is decided in new-session-model.js. Touching the
// level that is already in use chooses nothing: it may be only the nearest one, and the one the person wanted has to stay. A menu that
// closes with a choice also closes then: `onConfirm`.
import { html } from "../vendor/htm-preact-standalone.module.js";
import { modeKey } from "./gui-mode.js";
import { effortRows } from "./model-picker-model.js";
import { t } from "./i18n.js";

export function EffortControl({ id, efforts = [], note = "", disabled = false, help = null, onChoose, onConfirm = null }) {
  return html`<fieldset id=${id} class="ns-effort" disabled=${disabled}>
    <legend>${t("new_session.effort")}</legend>
    ${efforts.length > 1 && html`<p class="ns-effort-help">${t(modeKey("new_session.effort_help"))}</p>`}
    <div class="ns-effort-levels">${effortRows(efforts).map((item) => html`<label key=${item.value} class="ns-executor-choice">
      <input type="radio" name=${id + "-choice"} data-kind="effort" data-value=${item.value} checked=${item.checked} disabled=${disabled} ...${help}
        onClick=${() => (item.checked ? onConfirm?.(item.value) : onChoose(item.value))} />
      <span>${item.label}</span>${item.tag && html`<small>${item.tag}</small>`}
    </label>`)}</div>
    ${efforts.some((item) => item.unverified) && html`<p class="ns-effort-help ns-effort-untried">${t("new_session.effort_unverified")}</p>`}
    <p class="ns-effort-note" role="status">${note}</p>
  </fieldset>`;
}
