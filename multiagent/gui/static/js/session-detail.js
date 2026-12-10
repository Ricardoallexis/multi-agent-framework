// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// One session: summary header, items paged with Load more and live follow over the SSE stream. Its subagents are listed
// by the right panel of the shell (subagents-mount.js), not here.
// Session content is untrusted text: it is only ever rendered as text nodes (see session-items.js).
import { html, useState, useEffect, useRef } from "../vendor/htm-preact-standalone.module.js";
import { ApiError, apiGet } from "./api.js";
import { debounce } from "./bus.js";
import { currentMode } from "./gui-mode.js";   // SIM-T03
import { Help, helpFor } from "./help.js";
import { t } from "./i18n.js";
import { OpenInApp } from "./open-in-app.js";
import { routeHref } from "./route.js";
import { Items } from "./session-items.js";
import {
  contextEventText, modelsText, relativeTime, sessionTitle, simpleHeader, sourceLabel, surfaceLabel, tokensText, warningText,
} from "./session-text.js";
import { startStream } from "./stream.js";
import { Shortcuts } from "./thread.js";
import { projectOf } from "./thread-model.js";
import { errorText, fmtDate } from "./text.js";
import { StatusChip } from "./ui/status-chip.js";

const ITEMS_PAGE = 200;
const SUMMARY_REFRESH_MS = 2000;
const NEAR_BOTTOM_PX = 160;

const sessionPath = (id, tail = "") => "/gui/api/sessions/" + encodeURIComponent(id) + tail;
const asApiError = (failure) => (failure instanceof ApiError ? failure : new ApiError({ message: String(failure) }));
const isCursorReset = (warnings) => (warnings || []).some((w) => String(w).startsWith("cursor_reset"));

// A framework run streams its raw events; the items endpoint turns each into a "system" item with this text.
// SIM-T03: in simple mode an event without a known text shows its type, never its JSON.
export function frameworkItem(event, mode = "advanced") {
  const payload = event && typeof event.payload === "object" && event.payload ? event.payload : {};
  const text = contextEventText(event && event.type, payload)
    || String(event.type || t("sessions.event")) + (mode !== "simple" && Object.keys(payload).length ? " " + JSON.stringify(payload) : "");
  return { cursor: String(event.id), timestamp: event.ts || null, kind: "system", model: payload.model || null,
    text: text.slice(0, 20000), truncated: text.length > 20000, tool: null, files: [], usage: null, child_id: null };
}

const FOLLOW_TEXT = {
  waiting: "sessions.follow_waiting",
  paused: "sessions.follow_paused",
  connecting: "sessions.follow_connecting",
  live: "sessions.follow_live",
  reconnecting: "sessions.follow_reconnecting",
  offline: "sessions.follow_offline",
  ended: "sessions.follow_ended",
  failed: "sessions.follow_failed",
};

// The slot the «open in app» control fills; both headers use it.
function OpenSlot({ token, summary }) {
  return html`<div id="open-in-app-slot" class="open-in-app-slot"><${OpenInApp} token=${token} summary=${summary} /></div>`;
}

// GUI5-T31a, simple mode: title, state, app, folder name and when. No ids, models, tokens, surface or dates of creation.
function SimpleHeader({ token, summary, onRefresh, mode }) {
  const isRun = summary.source === "framework";
  const facts = simpleHeader(summary);
  return html`<header class="session-header session-header-simple">
    <h3 id="session-title">${facts.title}</h3>
    <p class="badges"><${StatusChip} status=${facts.status} labels="session" /></p>
    <p class="muted small session-simple-meta"><span>${facts.app}</span><span aria-hidden="true"> · </span>
      <span title=${facts.folder_path}>${facts.folder || (isRun ? t("sessions.no_folder_run") : t("sessions.no_folder"))}</span><span aria-hidden="true"> · </span>
      <span>${facts.updated}</span></p>
    <div class="header-actions">
      <button type="button" class="btn secondary small" ...${helpFor("session.refresh")} onClick=${onRefresh}>${t("sessions.refresh_details")}</button>
      <${Help} topic="session.refresh" compact=${true} />
      <${Shortcuts} mode=${mode} sessionId=${summary.id} workers=${isRun ? null : summary.child_count}
        project=${projectOf(summary)} scope="session" />
    </div>
    <${OpenSlot} token=${token} summary=${summary} />
  </header>`;
}

function Header({ token, summary, onRefresh, mode }) {
  const isRun = summary.source === "framework";
  return html`<header class="session-header">
    <h3 id="session-title">${sessionTitle(summary)}</h3>
    <p class="badges">
      <span class=${"badge src src-" + summary.source}>${sourceLabel(summary.source)}</span>
      <span class="badge">${surfaceLabel(summary.surface)}</span>
      <${StatusChip} status=${summary.status} labels="session" />
      ${summary.parent_id && html`<span class="badge">${t("sessions.subagent")}</span>`}
    </p>
    ${summary.parent_id && html`<p>${t("sessions.parent_sentence")} <a href=${routeHref("sessions", summary.parent_id)}>${t("sessions.main_session")}</a>.</p>`}
    <dl class="facts">
      <dt>${t("sessions.cwd")}</dt><dd>${summary.cwd || (isRun ? t("sessions.run_no_folder") : t("sessions.not_recorded"))}</dd>
      <dt>${t("sessions.created")}</dt><dd>${fmtDate(summary.created_at)}</dd>
      <dt>${t("sessions.last_updated")}</dt><dd>${relativeTime(summary.updated_at)} (${fmtDate(summary.updated_at)})</dd>
      <dt>${t("sessions.models_heading")}</dt><dd>${modelsText(summary.models)}</dd>
      <dt>${t("sessions.tokens_heading")}</dt><dd>${tokensText(summary.tokens)}</dd>
      <dt>${t("sessions.subagents_heading")}</dt><dd>${summary.child_count}</dd>
      <dt>${t("sessions.id_heading")}</dt><dd><code>${summary.id}</code></dd>
    </dl>
    <${Help} topic="session.facts" />
    <div class="header-actions">
      ${isRun && mode !== "simple" && html`<a class="btn secondary" href=${routeHref("runs", summary.native_id)} ...${helpFor("session.run_link")}>${t("sessions.view_run")}</a>
        <${Help} topic="session.run_link" compact=${true} />`}
      <button type="button" class="btn secondary small" ...${helpFor("session.refresh")} onClick=${onRefresh}>${t("sessions.refresh_details")}</button>
      <${Help} topic="session.refresh" compact=${true} />
      <${Shortcuts} mode=${mode} sessionId=${summary.id} workers=${isRun ? null : summary.child_count}
        project=${projectOf(summary)} scope="session" />
    </div>
    <${OpenSlot} token=${token} summary=${summary} />
  </header>`;
}

// UX-T10, simple mode: pausing and resuming live follow sit in a «⋯» menu of the live bar, and the state stays in view beside
// it. It works like the conversation menu (Shortcuts in thread.js): opening moves the focus to the item, Esc closes only the
// menu and gives the focus back to «⋯», and Tab out of it closes it.
function LiveMenu({ paused, onToggle }) {
  const [open, setOpen] = useState(false);
  const toggle = useRef(null);
  const menu = useRef(null);
  const item = useRef(null);
  const openNow = useRef(false);   // the latest choice: an effect left over from an earlier render must not take the focus back
  const show = (value) => { openNow.current = value; setOpen(value); };
  const close = () => { show(false); toggle.current?.focus(); };
  useEffect(() => {
    if (!open) return undefined;
    if (openNow.current) item.current?.focus();
    const outside = (event) => {
      if (!toggle.current?.contains(event.target) && !menu.current?.contains(event.target)) show(false);
    };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [open]);
  const onKeyDown = (event) => {
    // Esc here must not also take the session back to the list: the document listener skips a handled key.
    if (event.key === "Escape" && open) { close(); event.preventDefault(); }
    if (open && ["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) { item.current?.focus(); event.preventDefault(); }
  };
  const onFocusOut = (event) => {
    if (open && event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) show(false);
  };
  return html`<div class="shortcuts live-menu" onKeyDown=${onKeyDown} onFocusOut=${onFocusOut}>
    <div class="shortcuts-toggle">
      <button ref=${toggle} type="button" class="btn secondary small shortcuts-menu-button" aria-haspopup="menu"
        aria-label=${t("sessions.more_actions")} aria-expanded=${open ? "true" : "false"} aria-controls="live-menu-list"
        ...${helpFor("session.pause")} onClick=${() => show(!open)}>⋯</button>
      <${Help} topic="session.pause" compact=${true} />
    </div>
    <div ref=${menu} id="live-menu-list" role="menu" class=${"shortcuts-list" + (open ? " open" : "")}>
      <button ref=${item} type="button" role="menuitem" class="btn secondary small" ...${helpFor("session.pause")}
        onClick=${() => { close(); onToggle(); }}>${paused ? t("sessions.resume") : t("sessions.pause")}</button>
    </div>
  </div>`;
}

export function SessionDetail({ token, sessionId, onBack, mode = "advanced" }) {
  const isRun = sessionId.startsWith("framework:");
  const [summary, setSummary] = useState(null);
  const [error, setError] = useState(null);
  const [items, setItems] = useState([]);
  const [page, setPage] = useState({ loaded: false, done: false });
  const [loadingMore, setLoadingMore] = useState(false);
  const [itemsError, setItemsError] = useState(null);
  const [warnings, setWarnings] = useState([]);
  const [paused, setPaused] = useState(false);
  const [retry, setRetry] = useState(0);
  const [follow, setFollow] = useState({ state: "connecting", message: "" });
  const cursor = useRef(null);
  const alive = useRef(true);
  const busy = useRef(false);
  const stick = useRef(false);
  const article = useRef(null);

  const addWarnings = (list) => setWarnings((previous) => {
    const fresh = (list || []).filter((w) => !previous.includes(w));
    return fresh.length ? previous.concat(fresh) : previous;
  });

  async function refreshSummary() {
    try {
      const result = await apiGet(sessionPath(sessionId), token);
      if (alive.current) { setSummary(result); setError(null); }
    } catch (failure) {
      if (alive.current && !summary) setError(asApiError(failure));
    }
  }

  async function loadPage(after) {
    if (busy.current) return;
    busy.current = true;
    setLoadingMore(true);
    try {
      const query = "?limit=" + ITEMS_PAGE + (after ? "&after=" + encodeURIComponent(after) : "");
      const result = await apiGet(sessionPath(sessionId, "/items") + query, token);
      if (!alive.current) return;
      cursor.current = result.next_cursor;
      const restarted = Boolean(after) && isCursorReset(result.warnings);
      setItems((previous) => (after && !restarted ? previous.concat(result.items) : result.items));
      addWarnings(result.warnings);
      setPage({ loaded: true, done: Boolean(result.done) });
      setItemsError(null);
    } catch (failure) {
      if (alive.current) setItemsError(asApiError(failure));
    } finally {
      busy.current = false;
      if (alive.current) setLoadingMore(false);
    }
  }

  // Open: summary and first page. The component is keyed by session, so this runs once per session.
  useEffect(() => {
    alive.current = true;
    refreshSummary();
    loadPage(null);
    if (article.current) article.current.focus();
    return () => { alive.current = false; };
  }, [sessionId, token]);

  // Escape goes back to the list.
  useEffect(() => {
    const onKey = (event) => {
      if (event.key === "Escape" && !event.defaultPrevented && !event.isComposing) onBack();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onBack]);

  // Live follow starts once the page reached the end of the session; it resumes from the last cursor held.
  useEffect(() => {
    if (!page.done || paused) return undefined;
    setFollow({ state: "connecting", message: "" });
    const refresh = debounce(refreshSummary, SUMMARY_REFRESH_MS);
    const push = (list, restart) => {
      stick.current = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - NEAR_BOTTOM_PX;
      setItems((previous) => (restart ? list : previous.concat(list)));
      refresh();
    };
    const stop = startStream({
      token,
      session: sessionId,
      after: cursor.current || (isRun ? "0" : "0:0"),
      onStatus: (value, info) => {
        if (value === "connected") setFollow({ state: "live", message: "" });
        else if (value === "reconnecting" || value === "offline") setFollow({ state: value, message: "" });
        else if (value === "unauthorized") setFollow({ state: "failed", message: t("sessions.auth_expired") });
        else if (value === "failed") setFollow({ state: "failed", message: info && info.message ? info.message : "" });
      },
      onEvent: (event) => {
        let data = null;
        try { data = JSON.parse(event.data); } catch (_) { return; }
        if (!data || typeof data !== "object") return;
        if (isRun) {
          if (data.id === undefined || data.id === null) return;
          const item = frameworkItem(data, currentMode());
          cursor.current = item.cursor;
          push([item], false);
        } else if (event.type === "item") {
          if (data.cursor) cursor.current = data.cursor;
          push([data], false);
        } else if (event.type === "notice") {
          addWarnings(data.warnings);
          if (isCursorReset(data.warnings)) setItems([]); // the file was rewritten: the next items start over
        } else if (event.type === "error") {
          setFollow({ state: "ended", message: data.message || data.code || "" });
          stop();
        }
      },
    });
    return () => { stop(); refresh.cancel(); };
  }, [page.done, paused, retry, sessionId, token]);

  // Keep the newest item in view when the reader was already at the bottom.
  useEffect(() => {
    if (stick.current) { stick.current = false; window.scrollTo(0, document.documentElement.scrollHeight); }
  }, [items.length]);

  const allWarnings = [...new Set([...(summary ? summary.warnings || [] : []), ...warnings])];
  const followState = !page.done ? "waiting" : paused ? "paused" : follow.state;
  const retryable = followState === "failed" || followState === "ended";
  const followText = t(FOLLOW_TEXT[followState]) + (follow.message && retryable ? ": " + follow.message : "");

  const simple = mode === "simple";
  // UX-T10: simple mode does not print the Esc shortcut; the button announces it and shows it in its tooltip.
  const escHint = simple ? { "aria-keyshortcuts": "Escape", title: t("sessions.esc_shortcut").trim() } : {};
  const back = html`<div class="header-tools back-bar"><button type="button" class="btn secondary small" ...${helpFor("session.back")} ...${escHint} onClick=${onBack}>${t("sessions.back")}</button>
      <${Help} topic="session.back" compact=${true} />
      ${!simple && html`<span class="muted small">${t("sessions.esc_shortcut")}</span>`}</div>`;
  if (error && !summary) {
    return html`<article class="session-detail" aria-labelledby="session-title" tabindex="-1" ref=${article}>
      ${back}
      <h3 id="session-title">${t("sessions.open_error")}</h3>
      <p class="message error" role="alert">${errorText(error)}</p>
    </article>`;
  }
  return html`<article class="session-detail" aria-labelledby="session-title" tabindex="-1" ref=${article}>
    ${back}
    ${!summary && html`<h3 id="session-title">${t("sessions.session")}</h3><p class="muted" aria-busy="true">${t("sessions.loading_session")}</p>`}
    ${summary && (mode === "simple"
      ? html`<${SimpleHeader} token=${token} summary=${summary} onRefresh=${refreshSummary} mode=${mode} />`
      : html`<${Header} token=${token} summary=${summary} onRefresh=${refreshSummary} mode=${mode} />`)}
    <section class="panel live-bar" aria-label=${t("sessions.live_follow")}>
      <span class=${"badge live live-" + followState} role="status" aria-live="polite">${followText}</span>
      ${page.done && !retryable && simple && html`<${LiveMenu} paused=${paused} onToggle=${() => setPaused((value) => !value)} />`}
      ${page.done && !retryable && !simple && html`<button type="button" class="btn secondary small" ...${helpFor("session.pause")} onClick=${() => setPaused(!paused)}>
        ${paused ? t("sessions.resume") : t("sessions.pause")}</button>
        <${Help} topic="session.pause" compact=${true} />`}
      ${page.done && retryable && html`<button type="button" class="btn secondary small" ...${helpFor("session.retry")} onClick=${() => { setPaused(false); setRetry(retry + 1); }}>
        ${t("sessions.retry")}</button>
        <${Help} topic="session.retry" compact=${true} />`}
      <${Help} topic="session.live" />
    </section>
    ${allWarnings.length > 0 && (mode === "simple"
      ? html`<p class="note small session-simple-warnings">${t("sessions.simple_warnings", { count: allWarnings.length })}</p>`
      : html`<details class="panel" open=${allWarnings.length <= 3}>
      <summary>${t("sessions.read_warnings")}${allWarnings.length})</summary>
      <${Help} topic="session.warnings" />
      <ul class="warnings">${allWarnings.map((warning) => html`<li key=${warning} class="note small">${warningText(warning)}</li>`)}</ul>
    </details>`)}
    <section class="panel" aria-labelledby="items-title">
      <h4 id="items-title">${t("sessions.content")}</h4>
      <${Help} topic="session.items" />
      ${items.some((item) => item.kind === "reasoning_omitted") && html`<${Help} topic="session.reasoning" />`}
      ${itemsError && html`<div class="message error" role="alert">${t("sessions.content_error")}${errorText(itemsError)}
        <button type="button" class="btn secondary small" ...${helpFor("session.items_retry")} onClick=${() => loadPage(cursor.current)}>${t("sessions.retry")}</button>
        <${Help} topic="session.items_retry" compact=${true} /></div>`}
      ${!page.loaded && !itemsError && html`<p class="muted" aria-busy="true">${t("sessions.loading_content")}</p>`}
      ${page.loaded && items.length === 0 && html`<p class="muted">${t("sessions.no_messages")}</p>`}
      ${items.length > 0 && html`<${Items} items=${items} mode=${currentMode()} />`}
      ${page.loaded && !page.done && html`<div><button type="button" class="btn secondary" disabled=${loadingMore} ...${helpFor("session.more")}
        onClick=${() => loadPage(cursor.current)}>${loadingMore ? t("sessions.loading_more") : t("sessions.load_more")}</button>
        <span class="muted small">${t("sessions.showing_items")}${items.length}${t("sessions.items_more")}</span>
        <${Help} topic="session.more" /></div>`}
      ${page.done && items.length > 0 && html`<p class="muted small">${items.length}${t("sessions.items")}${followState === "live" ? t("sessions.new_at_end") : "."}</p>`}
    </section>
  </article>`;
}
