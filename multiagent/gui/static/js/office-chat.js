// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// OFA-T17: what the chat of an office adds to «New session»: its header, the buttons of its areas and the tag of the chosen
// one. What they show comes from office-chat-model.js; what they do, from new-session.js.
// OFA-T19: the menu of who does the work (in the row of the box where the model goes) and what the summary asks before it starts.
import { html } from "../vendor/htm-preact-standalone.module.js";
import { EffortControl } from "./effort-control.js";
import { modeKey } from "./gui-mode.js";
import { Help, helpFor } from "./help.js";
import { AUTO_EFFORTS, modelLabel, pickerListKeys } from "./model-picker-model.js";
import { folderErrorText } from "./new-session-model.js";
import { HAND_ROW, MODEL_ROW, appChoice, isApp, whoOf, whoQuota } from "./office-chat-model.js";
import { sentText } from "./office-texts-model.js";
import { routeHref } from "./route.js";
import { errorParts } from "./text.js";
import { t } from "./i18n.js";

export const AREAS_ID = "ns-office-workflows";
export const AREA_TAG_ID = "ns-area-tag";

export function OfficeHeader({ name, where = "", mock = false, children = null }) {
  return html`<header class="ns-where ns-office-head">
    <h1 class="ns-title">${name}</h1>
    ${mock && html`<span class="badge ns-office-test" title=${t("shell.mock_title")}>${t("new_session.office_chat_test_mode")}</span>`}
    ${where && html`<p class="ns-office-place">${where}</p>`}
    ${children}
  </header>`;
}

// `welcome` adds the question of an empty chat; later the coordinator asks it in the conversation, or «＋» opened the list.
export function OfficeAreas({ choices, chosen = "", welcome = false, disabled = false, onPick }) {
  return html`<section id=${AREAS_ID} class=${"ns-office-areas" + (welcome ? " ns-office-welcome" : "")} aria-label=${t("new_session.office_workflows_aria")}>
    ${welcome && html`<h2 class="ns-need-title">${t("new_session.office_chat_need")}</h2>
      ${new Set(choices.map((choice) => choice.area)).size > 1 && html`<p class="ns-need-hint">${t(modeKey("new_session.office_chat_need_hint"))}</p>`}`}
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

// --- Who does it (OFA-T19) -----------------------------------------------------------------------------------------------
const placeHref = (link, officeId) => (link === "privacy" ? routeHref("offices", officeId) : routeHref(link));

// The page that solves a reason. It takes the place of this one, so `onLeave` keeps first what the person wrote; in a new tab nothing
// is left behind.
function PlaceLink({ link, officeId, scope, onLeave }) {
  return html`<a class="btn secondary" href=${placeHref(link, officeId)} ...${helpFor("chat.office", { scope })}
    onClick=${(event) => { if (!(event.ctrlKey || event.metaKey || event.shiftKey || event.button)) onLeave(); }}>${t("thread.office.link." + link)}</a>`;
}

// Every row is always there: one that cannot do the work is off and says why. `auto` is what the advanced mode sets for the model.
// UX-T33: `wanted` is the level the person chose for every app; `onEffort` takes a new one.
export function WhoMenu({ rows, who = null, officeId, reading = false, failed = false, disabled = false, auto = null, wanted, onChoose, onModel, onEffort, onRetry, onLeave }) {
  const links = [...new Set(rows.filter((row) => !row.usable && row.link).map((row) => row.link))];
  const chosen = rows.find((row) => row.id === who?.id);
  const app = isApp(chosen?.id) ? appChoice(chosen, who.model, wanted) : null;
  const quotaOf = (row) => whoQuota(row, row.id === who?.id ? who.model : whoOf(row).model);
  const none = !reading && !failed && !rows.some((row) => row.ready || (row.usable && row.id !== HAND_ROW));
  return html`<div class="ns-who-menu" onKeyDown=${pickerListKeys}>
    ${reading && html`<p class="ns-auto-note" role="status">${t("new_session.office_who_reading")}</p>`}
    ${failed && html`<p class="message error small" role="alert">${t("new_session.office_who_failed")}</p>`}
    ${none && html`<p class="ns-auto-note">${t("new_session.office_who_none")}</p>`}
    <div class="ns-auto-group" role="group" aria-label=${t("new_session.office_who_label")}>
      ${rows.map((row) => html`<button key=${row.id} type="button" class="ns-auto-option" disabled=${disabled || !row.usable}
        aria-pressed=${row.id === who?.id ? "true" : "false"} ...${helpFor("chat.office", { scope: "office-who" })} onClick=${() => onChoose(row)}>
        <span><strong>${row.label}</strong>${(row.why || row.note) && html`<small>${row.why || row.note}</small>`}</span>
        ${row.usable && (quotaOf(row) || row.id === who?.id) && html`<span class="ns-auto-quota">${quotaOf(row)}${row.id === who?.id
          && html`<span aria-hidden="true"> ✓</span>`}</span>`}
      </button>`)}
    </div>
    ${app && chosen.models.length > 0 && html`<div class="ns-box-select">
      <label for="ns-who-model">${t("new_session.office_who_app_model", { app: chosen.label })}</label>
      <select id="ns-who-model" value=${app.base} disabled=${disabled || !chosen.usable} ...${helpFor("chat.office", { scope: "office-who" })}
        onChange=${(event) => onModel(event.target.value)}>
        ${app.panel.models.map((item) => html`<option key=${item.value} value=${item.value} disabled=${Boolean(item.spent || item.gone)}>${item.value ? modelLabel(item.value) : item.label}${item.spent ? " · " + item.spent : ""}</option>`)}
      </select></div>`}
    ${app?.spent && chosen.usable && html`<p class="ns-auto-note" role="status">${app.spent}</p>`}
    ${app && chosen.usable && !app.panel.gone && html`<${EffortControl} id="ns-who-effort" efforts=${app.panel.efforts} note=${app.panel.note} disabled=${disabled}
      help=${helpFor("chat.office", { scope: "office-who" })} onChoose=${onEffort} />`}
    ${auto && who?.id === MODEL_ROW && html`<div class="ns-who-auto">
      <div class="ns-auto-switch-row"><div><strong>${t("model_picker.auto")}</strong><small>${t(modeKey("model_picker.auto_description"))}</small></div>
        <button type="button" class=${"switch" + (auto.on ? " on" : "")} role="switch" aria-checked=${auto.on ? "true" : "false"} disabled=${disabled}
          aria-label=${t("model_picker.auto")} ...${helpFor("chat.office", { scope: "office-who" })} onClick=${() => auto.onAuto(!auto.on)}></button></div>
      ${auto.on && html`<p class="ns-effort-help">${t(modeKey("new_session.effort_help"))}</p>
      <div class="ns-auto-efforts" role="group" aria-label=${t("model_picker.effort")}>
        ${AUTO_EFFORTS.map((value) => html`<button key=${value} type="button" class=${auto.effort === value ? "active" : ""} disabled=${disabled}
          aria-pressed=${auto.effort === value ? "true" : "false"} ...${helpFor("chat.office", { scope: "office-who" })}
          onClick=${() => auto.onEffort(value)}>${t("model_picker.effort_" + value)}</button>`)}</div>`}
    </div>`}
    ${(links.length > 0 || failed) && html`<div class="actions">
      ${failed && html`<button type="button" class="btn secondary" ...${helpFor("chat.office", { scope: "office-who" })} onClick=${onRetry}>${t("new_session.office_who_retry")}</button>`}
      ${links.map((link) => html`<${PlaceLink} key=${link} link=${link} officeId=${officeId} scope="office-who" onLeave=${onLeave} />`)}
    </div>`}
  </div>`;
}

// A launch that failed: the sentence is announced, and what the server said waits with its code in closed «Details». OFA-T26: `refused.said`
// is a sentence that already says what to do, so there is nothing else to read.
export function LaunchError({ error, refused = {} }) {
  const folder = folderErrorText(error);
  const { text, detail } = errorParts(error, refused);
  return html`<div class="ns-launch-error">
    <p class="message error" role="alert">${refused.said || folder || text}</p>
    ${!refused.said && !folder && detail && html`<details><summary>${t("new_session.office_start_detail")}</summary><p class="muted small">${detail}</p></details>`}
  </div>`;
}

// The permission that is missing, asked in the place of «Start». It says what else it opens and where to undo it. Yes starts nothing.
function AppPermission({ app, area, whole, busy, said, onAllow, onRefuse }) {
  return html`<div class="confirm ns-allow" role="group" aria-label=${whole ? t("new_session.office_allow_yes") : t("new_session.office_allow_yes_area")}>
    <p>${whole ? t("new_session.office_allow_question", { app }) : t("new_session.office_allow_area", { area })}</p>
    <p class="hint">${t(whole ? "new_session.office_allow_note" : "new_session.office_allow_note_area")}</p>
    <p class="ns-allow-said" role="status">${busy ? t("new_session.office_allow_busy") : said}</p>
    <div class="actions">
      <button type="button" class="btn" disabled=${busy} ...${helpFor("chat.office", { scope: "office-allow" })}
        onClick=${onAllow}>${t(whole ? "new_session.office_allow_yes" : "new_session.office_allow_yes_area")}</button>
      <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("chat.office", { scope: "office-allow" })}
        onClick=${onRefuse}>${t("new_session.office_allow_no")}</button>
      <${Help} topic="chat.office" compact=${true} scope="office-allow" />
    </div>
  </div>`;
}

// The end of the summary of an office, the same in both modes: what will happen, what is missing with its way out, and the buttons.
// `office` comes from new-session.js; its `start` (startState) decides all of it.
export function OfficeStart({ office, busy, onLaunch, onEdit }) {
  const { start, app, area, mock, whole } = office;
  const scope = "office-start";
  return html`<div class="ns-office-start">
    ${office.line && !(start.ask && whole) && html`<p>${office.line}</p>`}
    ${app && html`<p class="hint">${t("new_session.office_start_limits")} ${t("new_session.office_start_quota", { app })}</p>`}
    ${app && office.texts.length > 0 && html`<p class="hint">${sentText(office.texts, app)}</p>`}
    ${app && mock && html`<p class="hint">${t("new_session.office_start_app_real", { app })}</p>`}
    ${office.asksReal && html`<div class="notice check"><label><input type="checkbox" checked=${office.confirmReal} disabled=${busy} ...${helpFor("create.confirm_real")}
      onChange=${(event) => office.setConfirmReal(event.target.checked)} /> ${t("new_session.office_start_confirm")}</label>
      <${Help} topic="create.confirm_real" compact=${true} /></div>`}
    ${start.ask && html`<${AppPermission} app=${app} area=${area} whole=${whole} busy=${office.allowing} said=${office.allowSaid}
      onAllow=${office.onAllow} onRefuse=${office.onRefuse} />`}
    ${(start.reason || (start.ready && (start.low || !office.failed))) && html`<p id="ns-blockers" class="hint" role="status">${start.ready ? start.low || t("new_session.office_start_ready")
      : start.checking ? start.reason : t("new_session.office_start_not_yet", { reason: start.reason })}</p>`}
    <div class="actions">
      ${!office.chosen && !start.checking && start.who
        ? html`<button type="button" class="btn" disabled=${busy} ...${helpFor("chat.office", { scope })} onClick=${office.onWho}>${t("new_session.office_who_choose")}</button>`
        : !start.ask && html`<button type="button" class="btn" disabled=${busy || !start.ready} ...${helpFor("chat.launch", { also: "ns-blockers" })}
            onClick=${onLaunch}>${t("new_session.office_start_" + (office.starting ? "going" : start.low ? "anyway" : "go"))}</button>`}
      ${start.untick && html`<button type="button" class="btn secondary" disabled=${busy} ...${helpFor("chat.office", { scope })}
        onClick=${office.onUntick}>${t("new_session.office_start_untick", { option: t("privacy.local_only") })}</button>`}
      ${start.dropTexts && html`<button type="button" class="btn secondary" disabled=${busy} ...${helpFor("chat.office", { scope })}
        onClick=${office.onDropTexts}>${t("new_session.office_texts_drop")}</button>`}
      ${start.retry && html`<button type="button" class="btn secondary" disabled=${busy} ...${helpFor("chat.office", { scope })}
        onClick=${office.onCheck}>${t("new_session.office_who_retry")}</button>`}
      ${office.chosen && (start.who || (start.ask && office.allowSaid)) && html`<button type="button" class="btn secondary" disabled=${busy} ...${helpFor("chat.office", { scope })}
        onClick=${office.onWho}>${t("new_session.office_who_change")}</button>`}
      ${start.link && html`<${PlaceLink} link=${start.link} officeId=${office.officeId} scope=${scope} onLeave=${office.onLeave} />`}
      <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("chat.edit")} onClick=${onEdit}>${t("new_session.office_start_change")}</button>
      <${Help} topic="chat.launch" compact=${true} />
      <${Help} topic="chat.edit" compact=${true} />
      <${Help} topic="chat.office" compact=${true} scope=${scope} />
    </div>
  </div>`;
}

// The summary of the simple mode: the area, one sentence and the buttons. Ids, routes and settings stay in the advanced one.
export function OfficeSummary({ title, office, busy, error, previewError, refused, onLaunch, onEdit, boxRef }) {
  return html`<section class="ns-confirm panel" aria-label=${t("new_session.summary_before_launch")} tabindex="-1" ref=${boxRef}>
    <p class="ns-confirm-title"><strong>${title}</strong></p>
    ${(error || previewError) && html`<${LaunchError} error=${error || previewError} refused=${refused} />`}
    <${OfficeStart} office=${office} busy=${busy} onLaunch=${onLaunch} onEdit=${onEdit} />
  </section>`;
}
