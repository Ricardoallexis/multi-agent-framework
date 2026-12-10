// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// The card «Search for apps on this computer» of «Apps y agentes» (EXA-T05). Only the person's press writes the answer: «Search once»,
// «Not now» or «Withdraw consent». Opening the screen measures nothing. Every text is plain text drawn by the template.
// EXA-T20a: the separate question «Read the effort levels in the help» has its own three buttons and the same single PUT.
import "./i18n.js";
import { html, useState } from "../../vendor/htm-preact-standalone.module.js";
import { ApiError, apiPut } from "../../js/api.js";
import { Help, helpFor } from "../../js/help.js";
import { errorText } from "../../js/text.js";
import { t } from "../../js/i18n.js";
import { DISCOVERY_PATH, answerBody, discoveryView, helpReadBody } from "./discovery-model.js";

export function DiscoveryCard({ discovery, mode, token, onAnswered }) {
  const [working, setWorking] = useState(null);   // the answer being saved
  const [error, setError] = useState(null);

  async function send(answer, body = answerBody(answer)) {
    if (working) return;
    setWorking(answer);
    setError(null);
    try {
      const saved = await apiPut(DISCOVERY_PATH, token, body);
      onAnswered(saved);
    } catch (failure) {
      setError(failure instanceof ApiError ? failure : new ApiError({ message: String(failure) }));
    } finally {
      setWorking(null);
    }
  }

  const sendHelp = (answer) => send("help:" + answer, helpReadBody(answer));   // EXA-T20a

  const view = discoveryView(discovery, mode);
  if (!view) return null;
  const byId = Object.fromEntries(view.buttons.map((button) => [button.id, button]));
  const help = view.helpRead;
  const helpById = Object.fromEntries(help.buttons.map((button) => [button.id, button]));
  return html`<section class=${"apps-step apps-discovery apps-discovery-" + view.state} aria-label=${view.title}>
    <p class="apps-step-title">${view.title}<${Help} topic="apps.discovery" compact=${true} /></p>
    <p class="apps-step-text">${view.summary}</p>
    <p class="apps-step-text muted">${view.scope}</p>
    ${view.lines.map((line, index) => line.kind === "reads"
      ? html`<div key=${"r" + index} class="apps-discovery-reads">
          <p class="apps-step-text">${line.title}</p>
          <ul class="apps-discovery-commands">${line.commands.map((command) => html`<li key=${command}><code>${command}</code></li>`)}</ul>
        </div>`
      : html`<p key=${"l" + index} class="apps-step-text muted">${line.text}</p>`)}
    <p class="apps-notice">${view.note}</p>
    ${view.answered && html`<p class="apps-status-line muted">${view.answered}</p>`}
    <div class="apps-actions">
      ${byId.accept && html`<button type="button" class="btn" disabled=${Boolean(working)} ...${helpFor("apps.discovery_accept")}
        onClick=${() => send(byId.accept.answer)}>${working === "accepted" ? t("ext.apps.discovery.working") : byId.accept.label}</button>
        <${Help} topic="apps.discovery_accept" compact=${true} />`}
      ${byId.decline && html`<button type="button" class="btn secondary" disabled=${Boolean(working)} ...${helpFor("apps.discovery_decline")}
        onClick=${() => send(byId.decline.answer)}>${working === "declined" ? t("ext.apps.discovery.saving") : byId.decline.label}</button>
        <${Help} topic="apps.discovery_decline" compact=${true} />`}
      ${byId.withdraw && html`<button type="button" class="btn secondary" disabled=${Boolean(working)} ...${helpFor("apps.discovery_withdraw")}
        onClick=${() => send(byId.withdraw.answer)}>${working === "declined" ? t("ext.apps.discovery.saving") : byId.withdraw.label}</button>
        <${Help} topic="apps.discovery_withdraw" compact=${true} />`}
    </div>
    ${help.visible && html`<div class=${"apps-discovery-help apps-discovery-help-" + help.state}>
      <p class="apps-step-title">${help.title}<${Help} topic="apps.help_read" compact=${true} /></p>
      <p class="apps-step-text">${help.summary}</p>
      ${help.commands.length > 0 && html`<div class="apps-discovery-reads">
          <p class="apps-step-text">${help.readsTitle}</p>
          <ul class="apps-discovery-commands">${help.commands.map((command) => html`<li key=${command}><code>${command}</code></li>`)}</ul>
        </div>`}
      ${help.waiting && html`<p class="apps-step-text muted">${help.waiting}</p>`}
      <p class="apps-notice">${help.note}</p>
      ${help.answered && html`<p class="apps-status-line muted">${help.answered}</p>`}
      ${help.levels.length > 0 && html`<ul class="apps-discovery-commands">${help.levels.map((line) => html`<li key=${line.app}>${line.text}</li>`)}</ul>`}
      <div class="apps-actions">
        ${helpById.help_accept && html`<button type="button" class="btn" disabled=${Boolean(working)} ...${helpFor("apps.help_read_accept")}
          onClick=${() => sendHelp(helpById.help_accept.answer)}>${working === "help:accepted" ? t("ext.apps.help_read.working") : helpById.help_accept.label}</button>
          <${Help} topic="apps.help_read_accept" compact=${true} />`}
        ${helpById.help_decline && html`<button type="button" class="btn secondary" disabled=${Boolean(working)} ...${helpFor("apps.help_read_decline")}
          onClick=${() => sendHelp(helpById.help_decline.answer)}>${working === "help:declined" ? t("ext.apps.discovery.saving") : helpById.help_decline.label}</button>
          <${Help} topic="apps.help_read_decline" compact=${true} />`}
        ${helpById.help_withdraw && html`<button type="button" class="btn secondary" disabled=${Boolean(working)} ...${helpFor("apps.help_read_withdraw")}
          onClick=${() => sendHelp(helpById.help_withdraw.answer)}>${working === "help:declined" ? t("ext.apps.discovery.saving") : helpById.help_withdraw.label}</button>
          <${Help} topic="apps.help_read_withdraw" compact=${true} />`}
      </div>
    </div>`}
    ${view.answer === "accepted" && view.presets.length > 0 && html`<div class="apps-discovery-presets">
      ${view.presetsTitle && html`<p class="apps-step-text">${view.presetsTitle}</p>`}
      <ul class="apps-discovery-commands">
        ${view.presets.map((preset) => html`<li key=${preset.app}>${preset.command ? html`${preset.name}: <code>${preset.command}</code>` : preset.text}${preset.source
          ? html`<span class="muted"> ${t("ext.apps.discovery.preset_source", { source: preset.source, date: preset.sourceDate || "" })}</span>` : ""}</li>`)}
      </ul>
      <p class="apps-status-line muted">${view.presetsNote}</p>
    </div>`}
    ${error && html`<p class="message error apps-status-line" role="alert">${errorText(error)}</p>`}
  </section>`;
}
