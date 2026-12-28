// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Sessions: the unified list of Claude, Codex, Copilot sessions and framework runs, plus one session's detail.
// The list stays mounted (hidden) while a detail is open, so filters, loaded pages and scroll survive the trip.
import { html, useState, useEffect, useRef } from "../vendor/htm-preact-standalone.module.js";
import { ApiError, apiGet, apiPost } from "./api.js";
import { publishLocal } from "./bus.js";
import { Help, helpFor } from "./help.js";
import { currentLanguage, t } from "./i18n.js";
import { navigate, routeHref, threadHref } from "./route.js";
import { groupRecentEntries } from "./command-palette-model.js";
import { folderErrorText, folderWarningLines } from "./new-session-model.js";
import { SessionDetail } from "./session-detail.js";
import {
  ROOTS_HELP, SOURCES, SURFACES, folderName, modelsText, relativeTime, sessionTitle, sourceLabel, surfaceLabel,
  tokensText, warningText,
} from "./session-text.js";
import { FOLDER_ADDED_EVENT, isInternalDraft } from "./sidebar-model.js";
import { errorText, fmtDate } from "./text.js";
import { StatusChip } from "./ui/status-chip.js";

const PAGE_SIZE = 50;
const TEXT_APPLY_MS = 350;
const CLOCK_TICK_MS = 30000;
const FOLDERS_PATH = "/gui/api/project-folders";
const MAX_AUTO_PAGES = 6; // pages fetched in a row while every row of them is a hidden subagent
const EMPTY_FILTERS = { source: "", surface: "", cwd: "", since: "", until: "", text: "" };

// "2026-10-05" (a local day from the date input) -> UTC instant at the start or end of that day.
function dayBound(value, end) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value || "");
  if (!match) return "";
  const date = end
    ? new Date(+match[1], +match[2] - 1, +match[3], 23, 59, 59, 999)
    : new Date(+match[1], +match[2] - 1, +match[3], 0, 0, 0, 0);
  return Number.isNaN(date.getTime()) ? "" : date.toISOString();
}

function listQuery(filters, after) {
  const query = new URLSearchParams({ limit: String(PAGE_SIZE) });
  if (filters.source) query.set("source", filters.source);
  if (filters.surface) query.set("surface", filters.surface);
  if (filters.cwd.trim()) query.set("cwd", filters.cwd.trim());
  if (filters.text.trim()) query.set("text", filters.text.trim());
  const since = dayBound(filters.since, false);
  const until = dayBound(filters.until, true);
  if (since) query.set("since", since);
  if (until) query.set("until", until);
  if (after) query.set("after", after);
  return query.toString();
}

const hasFilters = (filters) => Object.values(filters).some((value) => value !== "");

function Filters({ draft, showSubagents, onChange, onClear, onToggleSubagents }) {
  const field = (key, immediate) => (event) => onChange(key, event.target.value, immediate);
  return html`<div class="filters">
    <div class="filter-grid">
      <div><label for="sf-source">${t("sessions.source")}</label>
        <${Help} topic="sessions.source" />
        <select id="sf-source" ...${helpFor("sessions.source")} value=${draft.source} onChange=${field("source", true)}>
          <option value="">${t("sessions.all_sources")}</option>
          ${SOURCES.map((s) => html`<option key=${s.id} value=${s.id}>${s.label}</option>`)}
        </select></div>
      <div><label for="sf-surface">${t("sessions.surface")}</label>
        <${Help} topic="sessions.surface" />
        <select id="sf-surface" ...${helpFor("sessions.surface")} value=${draft.surface} onChange=${field("surface", true)}>
          <option value="">${t("sessions.all_surfaces")}</option>
          ${SURFACES.map((s) => html`<option key=${s.id} value=${s.id}>${s.label}</option>`)}
        </select></div>
      <div><label for="sf-cwd">${t("sessions.folder_within")}</label>
        <${Help} topic="sessions.cwd" />
        <input id="sf-cwd" type="text" maxlength="1000" ...${helpFor("sessions.cwd")} value=${draft.cwd} onInput=${field("cwd", false)} /></div>
      <div><label for="sf-since">${t("sessions.updated_since")}</label>
        <${Help} topic="sessions.since" />
        <input id="sf-since" type="date" ...${helpFor("sessions.since")} value=${draft.since} onChange=${field("since", true)} /></div>
      <div><label for="sf-until">${t("sessions.updated_until")}</label>
        <${Help} topic="sessions.until" />
        <input id="sf-until" type="date" ...${helpFor("sessions.until")} value=${draft.until} onChange=${field("until", true)} /></div>
    </div>
    <div class="check-block">
      <label class="check-inline"><input type="checkbox" checked=${showSubagents} ...${helpFor("sessions.subagents")}
        onChange=${(event) => onToggleSubagents(event.target.checked)} /> ${t("sessions.include_subagents")}</label>
      <${Help} topic="sessions.subagents" />
    </div>
    <div class="actions">
      <button type="button" class="btn secondary small" ...${helpFor("sessions.clear")} onClick=${onClear}>${t("sessions.clear")}</button>
      <${Help} topic="sessions.clear" compact=${true} />
    </div>
  </div>`;
}

// SES-T06: the setting gui_session_roots, its example and the server's hint, folded: only who administers the framework needs them.
function RootsDetails({ hint, open, onToggle }) {
  return html`<details class="session-filter-details" open=${open} onToggle=${(event) => onToggle(Boolean(event.currentTarget.open))}>
    <summary ...${helpFor("sessions.roots", { scope: "admin" })}>${ROOTS_HELP.admin.title}</summary>
    <div class="filters">
      <${Help} topic="sessions.roots" entry=${ROOTS_HELP.admin} scope="admin" />
      <ol>${ROOTS_HELP.steps.map((step) => html`<li key=${step}>${step}</li>`)}</ol>
      <p>${t("sessions.example")}<code class="command">${ROOTS_HELP.example}</code></p>
      ${hint && html`<p class="muted small">${t("sessions.server_warning")}<code class="command">${hint}</code></p>`}
    </div>
  </details>`;
}

// SES-T06: the person picks a folder in this PC's own folder window (the desktop app's, else the server's) and its chats join the
// list. The folder is a project folder like any other: this only registers it and never asks for permission to edit. With no folder
// yet (`first`) it is the panel that explains it; later it is a secondary button beside the filters. It is one component in one place,
// so the button is the same element before and after and keeps the focus. The details open by themselves when no window can open.
function FolderPick({ token, first, hint, onAdded }) {
  const [state, setState] = useState({ busy: false, error: "", added: null });
  const [details, setDetails] = useState(false);
  const busy = useRef(false);
  const button = useRef(null);
  const refocus = useRef(false);
  useEffect(() => {
    if (state.busy || !refocus.current) return;
    refocus.current = false;
    const at = document.activeElement;   // a disabled button loses the focus; what the person went to meanwhile keeps it
    if (button.current && (!at || at === document.body)) button.current.focus();
  }, [state.busy]);
  async function pick() {
    if (busy.current) return;
    busy.current = true;
    setState({ busy: true, error: "", added: null });
    const next = { busy: false, error: "", added: null };
    try {
      const language = currentLanguage();
      const desktop = globalThis.multiagentDesktop;
      const result = desktop && typeof desktop.pickFolder === "function"
        ? await desktop.pickFolder({ language }) : await apiPost(FOLDERS_PATH + "/pick", token, { language });
      if (result && !result.cancelled && result.folder) next.added = result.folder;
    } catch (failure) {
      const error = failure instanceof ApiError ? failure : new ApiError({ message: String(failure) });
      next.error = folderErrorText(error) || errorText(error);
      if (error.details.reason === "desktop_dialog_unavailable") setDetails(true);
    }
    busy.current = false;
    refocus.current = true;
    setState(next);
    if (next.added) {
      onAdded();
      publishLocal({ type: FOLDER_ADDED_EVENT });
    }
  }
  const warnings = folderWarningLines(state.added);
  return html`<section class=${"roots-help" + (first ? " panel" : "")} aria-labelledby=${first ? "roots-title" : null}>
    ${first && html`<h4 id="roots-title">${ROOTS_HELP.title}</h4>`}
    ${first && html`<p>${ROOTS_HELP.privacy}</p>`}
    <div key="pick" class="actions">
      <button type="button" ref=${button} class=${"btn" + (first ? "" : " secondary small")} disabled=${state.busy}
        ...${helpFor("sessions.roots")} onClick=${pick}>${state.busy ? t("sessions.roots_waiting")
          : first ? t("sessions.roots_choose") : t("sessions.roots_add")}</button>
      <${Help} topic="sessions.roots" compact=${true} />
    </div>
    <p key="project" class="muted small">${ROOTS_HELP.project}</p>
    <div key="result" role="status">
      ${state.added && html`<p>${t("sessions.roots_added", { name: state.added.name || state.added.path })}</p>`}
      ${warnings.length > 0 && html`<ul class="warnings" aria-label=${t("sessions.roots_warnings")}>
        ${warnings.map((line) => html`<li key=${line} class="note small">${line}</li>`)}</ul>`}
    </div>
    ${state.error && html`<p key="error" class="message error" role="alert">${state.error}</p>`}
    ${(first || details) && html`<${RootsDetails} key="details" hint=${hint} open=${details} onToggle=${setDetails} />`}
  </section>`;
}

function Row({ session, now, mode }) {
  const where = (mode === "simple" ? folderName(session.cwd) : session.cwd)   // GUI5-T31a: the name of the folder in simple mode
    || (session.source === "framework" ? t("sessions.no_folder_run") : t("sessions.no_folder"));
  const content = mode === "simple" ? html`
    <span class="row-top">
      <span class="session-title">${sessionTitle(session)}</span>
      <${StatusChip} status=${session.status} labels="session" />
    </span>
    <span class="row-line small session-simple-meta">
      <span title=${session.cwd || ""}>${where}</span><span aria-hidden="true"> · </span><span>${sourceLabel(session.source)}</span>
      <span aria-hidden="true"> · </span><span>${relativeTime(session.updated_at, now)} · ${fmtDate(session.updated_at)}</span>
    </span>`
    : html`
    <span class="row-top">
      <span class=${"badge src src-" + session.source}>${sourceLabel(session.source)}</span>
      <span class="badge">${surfaceLabel(session.surface)}</span>
      ${session.parent_id && html`<span class="badge">${t("sessions.subagent")}</span>`}
      <span class="session-title">${isInternalDraft(session) ? t("shell.internal_draft") : sessionTitle(session)}</span>
      <${StatusChip} status=${session.status} labels="session" />
    </span>
    <span class="row-line muted small">${t("sessions.folder")}${session.cwd || (session.source === "framework" ? t("sessions.no_folder_run") : t("sessions.no_folder"))}</span>
    <span class="row-line small">${t("sessions.updated")}${relativeTime(session.updated_at, now)} · ${fmtDate(session.updated_at)}</span>
    <span class="row-line small">${t("sessions.models")}${modelsText(session.models)} · ${t("sessions.tokens")}${tokensText(session.tokens, { brief: true })} · ${t("sessions.subagents")}${session.child_count}</span>`;
  const link = mode === "simple" && session.source === "framework"
    ? html`<a class="session-row session-row-simple" href=${threadHref(session.native_id)} data-sid=${session.id}>${content}</a>`
    : mode === "simple"
      ? html`<a class="session-row session-row-simple" href=${routeHref("sessions", session.id)} data-sid=${session.id}>${content}</a>`
      : html`<a class="session-row" href=${routeHref("sessions", session.id)} data-sid=${session.id}>${content}</a>`;
  return html`<li>${link}</li>`;
}

const DATE_GROUP_TITLES = {
  today: "sessions.today",
  yesterday: "sessions.yesterday",
  week: "sessions.this_week",
  older: "sessions.earlier",
};

function SessionList({ token, mode }) {
  const [draft, setDraft] = useState(EMPTY_FILTERS);
  const [applied, setApplied] = useState(EMPTY_FILTERS);
  const [showSubagents, setShowSubagents] = useState(false);
  const [data, setData] = useState({ sessions: [], next: null, hint: null, warnings: [], loaded: false });
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState(null);
  const [reload, setReload] = useState(0);
  const [now, setNow] = useState(Date.now());
  const ticket = useRef(0);
  const subagentsRef = useRef(showSubagents);
  subagentsRef.current = showSubagents;
  // UX-T31: the drafts an app prepared are internal: simple mode leaves them out, like the sidebar.
  const visible = (rows) => rows.filter((s) => (subagentsRef.current || !s.parent_id) && !(mode === "simple" && isInternalDraft(s)));

  // Fetches from `after`, continuing while a whole page was hidden subagents so the list never looks empty by accident.
  async function fetchRows(filters, after, mine) {
    let cursor = after;
    let rows = [];
    let hint = null;
    let warnings = [];
    let next = null;
    for (let pages = 0; pages < MAX_AUTO_PAGES; pages += 1) {
      const page = await apiGet("/gui/api/sessions?" + listQuery(filters, cursor), token);
      if (mine !== ticket.current) return null;
      hint = page.hint || hint;
      warnings = warnings.concat((page.warnings || []).filter((w) => !warnings.includes(w)));
      rows = rows.concat(page.sessions);
      next = page.next_cursor;
      if (!next || visible(rows).length > 0) break;
      cursor = next;
    }
    return { rows, hint, warnings, next };
  }

  async function loadFirst() {
    const mine = ++ticket.current;
    setLoading(true);
    setLoadingMore(false);
    try {
      const result = await fetchRows(applied, null, mine);
      if (!result) return;
      setData({ sessions: result.rows, next: result.next, hint: result.hint, warnings: result.warnings, loaded: true });
      setError(null);
    } catch (failure) {
      if (mine === ticket.current) setError(failure instanceof ApiError ? failure : new ApiError({ message: String(failure) }));
    } finally {
      if (mine === ticket.current) setLoading(false);
    }
  }

  async function loadMore() {
    if (loadingMore || loading || !data.next) return;
    const mine = ticket.current;
    setLoadingMore(true);
    try {
      const result = await fetchRows(applied, data.next, mine);
      if (!result) return;
      setData((previous) => {
        const seen = new Set(previous.sessions.map((s) => s.id));
        return {
          ...previous,
          sessions: previous.sessions.concat(result.rows.filter((s) => !seen.has(s.id))),
          next: result.next,
          warnings: previous.warnings.concat(result.warnings.filter((w) => !previous.warnings.includes(w))),
        };
      });
      setError(null);
    } catch (failure) {
      if (mine === ticket.current) setError(failure instanceof ApiError ? failure : new ApiError({ message: String(failure) }));
    } finally {
      if (mine === ticket.current) setLoadingMore(false);
    }
  }

  useEffect(() => { loadFirst(); }, [applied, reload, token]);

  // Text filters apply shortly after the last keystroke; selects and dates apply at once.
  useEffect(() => {
    if (draft === applied) return undefined;
    const timer = setTimeout(() => setApplied(draft), TEXT_APPLY_MS);
    return () => clearTimeout(timer);
  }, [draft]);

  // Keeps "hace N min" honest while the page stays open.
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), CLOCK_TICK_MS);
    return () => clearInterval(timer);
  }, []);

  const change = (key, value, immediate) => {
    const next = { ...draft, [key]: value };
    setDraft(next);
    if (immediate) setApplied(next);
  };
  const clear = () => { setDraft(EMPTY_FILTERS); setApplied(EMPTY_FILTERS); };
  const clearText = () => {
    const next = { ...draft, text: "" };
    setDraft(next);
    setApplied(next);
  };
  const submit = (event) => { event.preventDefault(); setApplied(draft); setReload((value) => value + 1); };

  const rows = visible(data.sessions);
  const grouped = mode === "simple"
    ? groupRecentEntries(rows.map((session) => ({ ...session, updatedAt: session.updated_at, attention: false })), now)
    : [];
  const groups = [];
  for (const session of grouped) {
    let group = groups[groups.length - 1];
    if (!group || group.key !== session.subgroup) {
      group = { key: session.subgroup, rows: [] };
      groups.push(group);
    }
    group.rows.push(session);
  }
  const searchHelp = {
    title: t("sessions.search_conversations"),
    hint: t("sessions.search_help_hint"),
    more: [t("sessions.search_help_scope"), t("sessions.search_help_filters")],
  };
  const applyHelp = {
    title: t("sessions.search_apply_title"),
    hint: t("sessions.search_apply_hint"),
    more: [t("sessions.search_apply_more")],
  };
  const filterHelp = {
    title: t("sessions.filters"),
    hint: t("sessions.filters_help_hint"),
    more: [t("sessions.filters_help_combine"), t("sessions.filters_help_subagents")],
  };
  const noRoots = data.loaded && Boolean(data.hint) && data.sessions.length === 0;
  let summary = "";
  if (loading && !data.loaded) summary = t("sessions.loading");
  else if (loading) summary = t("sessions.updating");
  else if (data.loaded && !noRoots) summary = rows.length === 0 ? t("sessions.no_results") : t("sessions.showing") + rows.length + (rows.length === 1 ? t("sessions.one_session") : t("sessions.many_sessions")) + (data.next ? t("sessions.more_suffix") : ".");

  return html`<section class="session-list" aria-labelledby="sessions-title">
    <div class="row">
      <h3 id="sessions-title" tabindex="-1">${mode === "simple" ? t("sessions.all_conversations") : t("sessions.all_sessions")}</h3>
      <div class="header-tools">
        <button type="button" class="btn secondary small" ...${helpFor("sessions.refresh")} onClick=${() => setReload((value) => value + 1)} disabled=${loading}>${t("sessions.refresh")}</button>
        <${Help} topic="sessions.refresh" compact=${true} />
      </div>
    </div>
    <${Help} topic="sessions.list" always=${true} />
    <form class="session-search" role="search" aria-label=${t("sessions.filter")} onSubmit=${submit}>
      <label for="sf-text">${t("sessions.search_conversations")}</label>
      <${Help} topic="sessions.text" entry=${searchHelp} />
      <${Help} topic="sessions.search" entry=${applyHelp} compact=${true} />
      <div class="session-search-controls">
        <input id="sf-text" type="search" maxlength="200" ...${helpFor("sessions.text")}
          value=${draft.text} onInput=${(event) => change("text", event.target.value, false)} />
        <button type="button" class="session-search-clear" aria-label=${t("sessions.clear_search")} ...${helpFor("sessions.text")}
          onClick=${clearText} disabled=${!draft.text}>×</button>
      </div>
      <details class="session-filter-details">
        <summary ...${helpFor("sessions.list", { scope: "filter-disclosure" })}>${t("sessions.filters")}</summary>
        <${Help} topic="sessions.list" entry=${filterHelp} scope="filter-disclosure" />
        <${Filters} draft=${draft} showSubagents=${showSubagents} onChange=${change} onClear=${clear}
          onToggleSubagents=${setShowSubagents} />
      </details>
    </form>
    ${data.loaded && html`<${FolderPick} token=${token} first=${noRoots} hint=${data.hint} onAdded=${() => setReload((value) => value + 1)} />`}
    <p class="muted" role="status" aria-live="polite" aria-busy=${loading ? "true" : "false"}>${summary}</p>
    ${error && html`<div class="message error" role="alert">${errorText(error)}
      <button type="button" class="btn secondary small" ...${helpFor("sessions.retry")} onClick=${() => setReload((value) => value + 1)}>${t("sessions.retry")}</button>
      <${Help} topic="sessions.retry" compact=${true} /></div>`}
    ${data.loaded && !noRoots && rows.length === 0 && !loading && html`<div class="panel"><p>${hasFilters(applied)
      ? t("sessions.empty_filtered")
      : t("sessions.empty_allowed")}</p>
      <${Help} topic="sessions.empty" /></div>`}
    ${data.warnings.length > 0 && !noRoots && html`<details class="panel">
      <summary>${t("sessions.source_warnings")}${data.warnings.length})</summary>
      <${Help} topic="sessions.warnings" />
      <ul class="warnings">${data.warnings.map((warning) => html`<li key=${warning} class="note small">${warningText(warning)}</li>`)}</ul>
    </details>`}
    ${mode === "simple" && groups.length > 0 && html`${groups.map((group) => html`<section key=${group.key} class="session-date-group">
      <h4>${t(DATE_GROUP_TITLES[group.key])}</h4>
      <ul class="session-rows" aria-label=${t("sessions.sessions")}>
        ${group.rows.map((session) => html`<${Row} key=${session.id} session=${session} now=${now} mode=${mode} />`)}
      </ul>
    </section>`)}`}
    ${mode !== "simple" && rows.length > 0 && html`<ul class="session-rows" aria-label=${t("sessions.sessions")}>
      ${rows.map((session) => html`<${Row} key=${session.id} session=${session} now=${now} mode=${mode} />`)}
    </ul>`}
    ${data.next && html`<div><button type="button" class="btn secondary" disabled=${loadingMore || loading} ...${helpFor("sessions.more")} onClick=${loadMore}>
      ${loadingMore ? t("sessions.loading_more") : t("sessions.load_more")}</button>
      <${Help} topic="sessions.more" /></div>`}
  </section>`;
}

export function Sessions({ token, route, active, mode = "advanced" }) {
  const selectedId = active ? route.id : null;
  const wrapper = useRef(null);
  const previous = useRef(null);

  // Going back to the list puts the focus on the row that was open (or on the list heading).
  useEffect(() => {
    if (active && !selectedId && previous.current && wrapper.current) {
      const rows = wrapper.current.querySelectorAll("a.session-row");
      const row = [...rows].find((link) => link.dataset.sid === previous.current);
      const target = row || wrapper.current.querySelector("#sessions-title");
      if (target) target.focus();
    }
    previous.current = selectedId;
  }, [selectedId, active]);

  return html`<div class="sessions" hidden=${!active} ref=${wrapper}>
    <div hidden=${Boolean(selectedId)}><${SessionList} token=${token} mode=${mode} /></div>
    ${selectedId && html`<${SessionDetail} key=${selectedId} token=${token} mode=${mode} sessionId=${selectedId}
      onBack=${() => navigate("sessions")} />`}
  </div>`;
}
