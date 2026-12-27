// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Wait (UX-T23): says what the page is waiting for, how far it is and when it takes longer than usual.
//
//   <${Wait} label="Checking your apps" detail="Now: Codex" done=${3} total=${5} hint="You can keep using the app." />
//   <${Wait} label="Reading" />                       no total: one line of text, with no bar and no number
//
//   label        what is being waited for
//   detail       one more line, for example what runs now
//   done/total   a real count («3 of 5»), drawn with Progress; without a total nothing is counted and no percentage is made up
//   hint         what the person can do meanwhile
//   slowText     the line shown when it takes too long (default: «This is taking longer than usual.»; "" shows none)
//   slowAfterMs  how long that is (default 10 s), counted from since (a time in ms) or from the first paint
//   since        when the thing that is waited for began; another value starts the count again
// It is a role="status" region, so the changes are read aloud. The caller removes it when the wait ends, and its timer goes with it.
import { html, useEffect, useState } from "../../vendor/htm-preact-standalone.module.js";
import { t } from "../i18n.js";
import { Progress } from "./progress.js";

export const WAIT_SLOW_MS = 10000;

export function Wait({ label, detail = "", done = null, total = null, hint = "", slowText = null, slowAfterMs = WAIT_SLOW_MS, since = null, className = "", ...rest }) {
  const [slowSince, setSlowSince] = useState(undefined);   // the wait that became slow; a newer one starts as not slow
  useEffect(() => {
    const began = Number.isFinite(since) ? since : Date.now();
    const timer = setTimeout(() => setSlowSince(since), Math.max(0, began + slowAfterMs - Date.now()));
    return () => clearTimeout(timer);
  }, [since, slowAfterMs]);
  const slow = slowSince === since ? slowText ?? t("common.wait.slow") : "";
  const counted = Number.isInteger(total) && total > 0;
  const count = counted ? t("common.progress.count", { current: Math.min(Math.max(done || 0, 0), total), total }) : "";
  return html`<div class=${"wait" + (className ? " " + className : "")} role="status" ...${rest}>
    ${counted
      ? html`<span class="sr-only">${label} · ${count}</span><${Progress} label=${label} value=${done || 0} max=${total} valueText=${count} />`
      : html`<p class="wait-label">${label}</p>`}
    ${detail && html`<p class="wait-detail">${detail}</p>`}
    ${slow && html`<p class="wait-slow">${slow}</p>`}
    ${hint && html`<p class="wait-hint muted">${hint}</p>`}
  </div>`;
}
