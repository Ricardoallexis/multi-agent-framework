// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// «Who prepares it?» (OFA-T13, shared since PRY-T17): the configured model and the apps, as radio buttons, with the model and the level
// of the chosen app. The rules are in who-prepares-model.js. The screen gives what is its own: the ids, what a press does and the help.
// `help` is {who, whoMark, model, modelMark}: the attributes of the controls (helpFor) and the drawn marks (Help) of two topics, because
// each screen explains its own draft. The styles are the ones of «Create an office», which every page loads at start.
import { html, useEffect, useLayoutEffect, useState } from "../vendor/htm-preact-standalone.module.js";
import { apiGet } from "./api.js";
import { EffortControl } from "./effort-control.js";
import { t } from "./i18n.js";
import { modelLabel } from "./model-picker-model.js";
import { Wait } from "./ui/wait.js";
import { APPS_HREF } from "./who-prepares-model.js";

// The state of a chooser made with createWhoPrepares(), redrawn when it changes, and how to read it again. Who is ready is read each time
// the screen opens: also on the way back from «Apps and models».
export function useWhoPrepares(chooser, token) {
  const [state, setState] = useState(chooser.state);
  const read = (path) => apiGet(path, token);
  useLayoutEffect(() => {
    const update = () => setState(chooser.state);
    update();
    return chooser.subscribe(update);
  }, [chooser]);
  useEffect(() => { chooser.loadOptions(read); }, [chooser, token]);
  return [state, () => { chooser.retryOptions(read); }];
}

// USO-T20: what an option of a list of models says after its name, and whether it is off: a model without quota, until it comes back.
// MOD-T11: or the chosen one that is no longer in the app, which only the line of the button explains.
export const spentNote = (view, model) => (view.spent[model] ? " · " + view.spent[model] : "");
export const isOff = (view, model) => Boolean(view.spent[model]) || (view.gone && model === view.model);

// `who` is whoView() of the state. `scope` tells apart two choosers of one screen.
export function WhoPicker({ who, id, scope, disabled = false, help, onChoose, onModel, onEffort, onRetry }) {
  const select = who.models.length > 0 && html`<div class="offices-create-model">
    <label for=${id + "-model-" + scope}>${t("ext.offices.create.who.app_model", { app: who.app })}</label>
    <select id=${id + "-model-" + scope} value=${who.model} ...${help.model} onChange=${(event) => onModel(event.target.value)}>
      ${(who.own || who.needsModel) && html`<option value="" disabled=${isOff(who, "")} selected=${!who.model}>${t(who.needsModel ? "ext.offices.create.who.pick_model" : "ext.offices.create.who.app_default")}${spentNote(who, "")}</option>`}
      ${who.models.map((model) => html`<option key=${model} value=${model} disabled=${isOff(who, model)} selected=${model === who.model}>${modelLabel(model)}${spentNote(who, model)}</option>`)}
    </select>
    ${help.modelMark}
  </div>`;
  return html`<fieldset class="offices-create-who" disabled=${disabled}>
    <legend>${t("ext.offices.create.who.title")}</legend>
    ${help.whoMark}
    ${who.reading && html`<${Wait} label=${t("ext.offices.create.who.reading")} />`}
    ${who.failed && html`<div class="offices-create-actions" role="status">
      <p>${t("ext.offices.create.who.failed")}</p>
      <button type="button" class="btn secondary" ...${help.who} onClick=${onRetry}>${t("ext.offices.create.who.retry")}</button>
    </div>`}
    ${!who.reading && who.none && html`<p>${t("ext.offices.create.who.none")}</p>`}
    ${!who.reading && html`<div class="offices-create-choices">${who.rows.map((row) => html`<label key=${row.id} class="check-inline offices-create-choice">
      <input type="radio" name=${id + "-who-" + scope} value=${row.id} checked=${row.on} disabled=${!row.usable} ...${help.who}
        onChange=${() => onChoose(row.id)} />
      <span><span class="offices-create-choice-name">${row.label}</span>${row.note && html` <small class="muted">· ${row.note}</small>`}</span>
    </label>`)}</div>`}
    ${!who.reading && who.someOff && html`<div><a class="acp-consent-link" href=${APPS_HREF}>${who.none ? t("ext.offices.xa.apps_link") : t("ext.offices.create.who.fix")}</a></div>`}
    ${select && (who.needsModel ? select : html`<details class="offices-create-more" open=${isOff(who, who.model) || undefined}>
      <summary>${t("ext.offices.create.who.more")}</summary>
      ${select}
    </details>`)}
    ${who.effort && html`<${EffortControl} id=${id + "-effort-" + scope} efforts=${who.effort.efforts} note=${who.effort.note}
      help=${help.model} onChoose=${onEffort} />`}
  </fieldset>`;
}
