// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// UX-T34: «Fresh chat», the one button that starts over, beside the title of every chat (an app, an office, the coordinator).
import { html } from "../vendor/htm-preact-standalone.module.js";
import { Help, helpFor } from "./help.js";
import { t } from "./i18n.js";

export function FreshChat({ topic, disabled = false, onClick }) {
  return html`<button type="button" class="btn secondary small ns-fresh-chat" disabled=${disabled} ...${helpFor(topic)} onClick=${onClick}>
      <svg viewBox="0 0 20 20" width="16" height="16" aria-hidden="true"><path d="M10 4H5a1.500 1.500 0 0 0-1.500 1.500V15A1.500 1.500 0 0 0 5 16.500h9.500A1.500 1.500 0 0 0 16 15v-5M8 12l.6-2.600L15 3l2 2-6.400 6.400Z"
        fill="none" stroke="currentColor" stroke-width="1.500" stroke-linejoin="round" stroke-linecap="round" /></svg>${t("chat_switch.plus_clear")}</button>
    <${Help} topic=${topic} compact=${true} />`;
}
