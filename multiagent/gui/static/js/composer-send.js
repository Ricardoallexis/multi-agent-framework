// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// The writing boxes share a button; each box owns its action and adjacent Help.
import { html } from "../vendor/htm-preact-standalone.module.js";
import { helpFor } from "./help.js";

export function ComposerSendButton({ type = "button", disabled = false, label, topic, onClick }) {
  return html`<button type=${type} class="btn ns-send" aria-label=${label} disabled=${disabled}
    ...${helpFor(topic)} onClick=${onClick}><span aria-hidden="true">↑</span></button>`;
}
