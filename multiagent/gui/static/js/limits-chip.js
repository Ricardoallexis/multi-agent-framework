// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// The limits chip of the sidebar footer (GUI4-T10): one small ring per app and a popover with one row per app.
// It only reads GET /gui/api/connections (what the server knows, no spend); it never probes, never switches an app
// or a model, and never polls: it reads when it mounts, each time the popover opens and when a used-up limit comes back. The logic is in limits-chip-model.js.
// UX-T35: a ring is the share its app has used, in the colour of that app, with no figure: one percent for all of them read as if
// every app were at its limit. The figures stay in the names for screen readers and in Usage. A ring at its limit is red with «!».
// USO-T19: the name of the app is seen beside its ring, still with no figure; in the popover each bar shows its own percentage.
import { html, useEffect, useRef, useState } from "../vendor/htm-preact-standalone.module.js";
import { readRenewing } from "./renewing-read.js";
import { loadToken } from "./auth.js";
import { Help, helpFor } from "./help.js";
import { t } from "./i18n.js";
import { appLimitRows, appName, backInMs, backText, barAria, barName, ringOf, rowAria, usedText } from "./limits-chip-model.js";
import { groupLabel } from "./quota-text.js";
import { navigate } from "./route.js";
import { Icon } from "./ui/icon.js";

const helpEntry = () => ({ title: t("limits.help_title"), hint: t("limits.help_hint"), more: [t("limits.help_more_1"), t("limits.help_more_2")] });

// `named`: the ring says its app and figure to a screen reader, so the name seen beside it is hidden from it; in the popover the name is
// read and the ring is only a drawing. The fill is an SVG attribute, never a style, and starts at the top.
function Ring({ row, named = false }) {
  const { used, limitReached } = ringOf(row);
  return html`<svg class=${"limit-ring" + (limitReached ? " full" : "")} data-app=${row.id} viewBox="0 0 24 24" focusable="false"
      role=${named ? "img" : null} aria-label=${named ? rowAria(row) : null} aria-hidden=${named ? null : "true"}>
    ${named && html`<title>${rowAria(row)}</title>`}
    <circle class="limit-ring-track" cx="12" cy="12" r="9" fill="none" stroke-width="4" />
    ${used > 0 && html`<circle class="limit-ring-value" cx="12" cy="12" r="9" fill="none" stroke-width="4" pathLength="100"
      stroke-dasharray=${Math.max(used, 2) + " 100"} transform="rotate(-90 12 12)" />`}
    ${limitReached && html`<path class="limit-ring-mark" d="M12 8.500v4.500M12 15.400v.1" fill="none" stroke-width="2" stroke-linecap="round" />`}
  </svg>`;
}

function QuotaRow({ row }) {
  let group = null;
  return html`<div class="quota-row" data-app=${row.id}>
    <div class="quota-title"><${Ring} row=${row} /><span>${appName(row.id)}</span></div>
    ${row.bars.map((bar) => {
      const showGroup = bar.group && bar.group !== group;
      group = bar.group;
      const label = barAria(row, bar);
      return html`${showGroup && html`<div class="quota-group">${groupLabel(bar.group)}</div>`}
        <div class="quota-window"><span class="quota-window-name" aria-hidden="true">${barName(bar)}</span>
          <progress class=${"limit-bar" + (bar.limitReached ? " full" : "")} max="100" value=${bar.used} aria-label=${label} title=${label}></progress>
          ${bar.limitReached ? html`<span class="quota-limit">${backText(bar)}</span>`
            : html`<span class="quota-window-used" aria-hidden="true">${usedText(bar)}</span>`}</div>`;
    })}
  </div>`;
}

export function LimitsChip() {
  // Shell does not receive the token, so it is read as pending.js does (main.js has already stored it).
  const [token] = useState(loadToken);
  const [data, setData] = useState({ rows: [], loaded: false, failed: false });
  const [open, setOpen] = useState(false);
  const box = useRef(null);
  const chip = useRef(null);
  const alive = useRef(true);
  const request = useRef(0);   // only the newest reading may set the rows
  const stop = useRef(null);
  useEffect(() => () => { alive.current = false; stop.current?.(); }, []);

  // Reads known facts only; a failure leaves the last rows in place and says so in the popover.
  const read = () => {
    const mine = ++request.current;
    stop.current?.();
    stop.current = readRenewing("/gui/api/connections", token,
      (payload) => { if (alive.current && mine === request.current) setData({ rows: appLimitRows(payload), loaded: true, failed: false }); },
      () => { if (alive.current && mine === request.current) setData((previous) => ({ ...previous, loaded: true, failed: true })); },
    );
  };
  useEffect(read, [token]);
  useEffect(() => { if (open) read(); }, [open]);
  useEffect(() => {
    const wait = backInMs(data.rows);
    if (wait === null) return undefined;
    const timer = setTimeout(read, wait + 1000);
    return () => clearTimeout(timer);
  }, [data.rows]);

  // Esc and a click outside close the popover; Esc gives the focus back to the chip.
  useEffect(() => {
    if (!open) return undefined;
    const onKey = (event) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;   // an open "?" help already took this Esc
      event.preventDefault();
      setOpen(false);
      if (chip.current) chip.current.focus();
    };
    const onPointer = (event) => { if (box.current && !box.current.contains(event.target)) setOpen(false); };
    document.addEventListener("keydown", onKey);
    document.addEventListener("pointerdown", onPointer);
    return () => { document.removeEventListener("keydown", onKey); document.removeEventListener("pointerdown", onPointer); };
  }, [open]);

  const shown = data.rows;
  const seeAll = () => { setOpen(false); navigate("usage"); };
  const emptyText = !data.loaded ? t("limits.loading") : data.failed && !data.rows.length ? t("limits.error")
    : t("limits.none");

  return html`<div class="limits" ref=${box}>
    <button type="button" class="tool-btn limit-chip" ref=${chip} aria-expanded=${open ? "true" : "false"} aria-controls="limits-popover"
      ...${helpFor("limits.chip")} onClick=${() => setOpen(!open)}>
      ${!shown.length && html`<${Icon} name="chart" />`}<span class="limit-chip-title">${t("limits.title")}</span>
      ${shown.length > 0 && html`<span class="limit-chip-rings">${shown.map((row) => html`<span class="limit-chip-app" key=${row.id}><${Ring} row=${row} named=${true} />
        <span class="limit-chip-name" aria-hidden="true">${appName(row.id)}</span></span>`)}</span>`}
    </button>
    <${Help} topic="limits.chip" entry=${helpEntry()} compact=${true} />
    <section class="limits-popover popover-surface" id="limits-popover" aria-label=${t("limits.title")} hidden=${!open}>
      <div class="popover-head"><strong>${t("limits.title")}</strong>
        <button type="button" class="tool-btn icon-only" data-help-exempt="navigation" aria-label=${t("limits.close")} onClick=${() => { setOpen(false); if (chip.current) chip.current.focus(); }}><${Icon} name="close" /></button></div>
      ${shown.length ? shown.map((row) => html`<${QuotaRow} key=${row.id} row=${row} />`) : html`<p class="quota-detail" role="status">${emptyText}</p>`}
      ${data.failed && data.rows.length > 0 && html`<p class="quota-detail" role="status">${t("limits.error")}</p>`}
      <button type="button" class="btn text" data-help-exempt="navigation" onClick=${seeAll}>${t("limits.view_all")}</button>
    </section>
  </div>`;
}
