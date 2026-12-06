// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// ARR3-T06: the "Documento" card of a completed run. The Markdown is shown as plain text in a <pre> (it is never drawn),
// and "Guardar como Markdown" builds the file in the browser, so the server writes nothing.
import { html, useEffect, useState } from "../vendor/htm-preact-standalone.module.js";
import { apiGet, runPath } from "./api.js";
import { Help, helpFor } from "./help.js";
import { errorText } from "./text.js";
import { documentState, downloadMarkdown } from "./document-model.js";
import { t } from "./i18n.js";
import { currentMode } from "./gui-mode.js";

// No hooks: the card body for a payload the server gave.
export function DocumentView({ payload, onSave, mode = "advanced" }) {
  return html`<section class="document-card" aria-label=${t("thread.document.aria")}>
    <div class="document-actions">
      <button type="button" class="btn secondary small" ...${helpFor("thread.document_save")} onClick=${onSave}>${t("thread.document.save")}</button>
      <${Help} topic="thread.document_save" compact=${true} />
    </div>
    <div class="document-disclosure">
      <details class="document-source" open=${mode === "advanced"}>
        <summary ...${helpFor("thread.document")}>${t("thread.document.source")}</summary>
        <pre class="document-text">${payload.markdown}</pre>
      </details>
      <${Help} topic="thread.document" compact=${true} />
    </div>
  </section>`;
}

export function DocumentCard({ token, runId }) {
  const [payload, setPayload] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    let active = true;
    setPayload(null); setError(null);
    apiGet(runPath(runId, "document"), token).then(
      (value) => { if (active) setPayload(value); },
      (failure) => { if (active) setError(failure); });
    return () => { active = false; };
  }, [runId, token]);
  const state = documentState(payload, error);
  if (state === "none") return null;
  if (state === "error") return html`<p class="message error" role="alert">${t("thread.document.error", { message: errorText(error) })}</p>`;
  return html`<${DocumentView} payload=${payload} mode=${currentMode()} onSave=${() => downloadMarkdown(payload, document, URL)} />`;
}
