// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Usage view: presents local measurements from the usage API as untrusted text.
import { html, useEffect, useRef, useState } from "../vendor/htm-preact-standalone.module.js";
import { ApiError, apiGet, apiPut } from "./api.js";
import { Help, helpFor } from "./help.js";
import { t, currentLanguage } from "./i18n.js";
import { registeredUsageSections, registeredViews } from "./extensions.js";
import { appLimitRows, chipRow } from "./limits-chip-model.js";
import { percentText } from "./quota-text.js";
import { currentMode, onModeChange } from "./gui-mode.js";
import { navigate } from "./route.js";
import { BUDGET_MODES, budgetChanged, openTab, budgetPayload, budgetRows, budgetValid, paceEstimate, paceText, parseAmount, sourceText, usagePace, usageTabFromHash } from "./usage-model.js";
import { Progress, Tabs, LevelBadge, StatusChip, levelInfo } from "./ui/index.js";

const APPS = { claude: "Claude", codex: "Codex", copilot: "Copilot", antigravity: "Antigravity" };
const SOURCE_STATUS = {
  ok: { get text() { return t("usage.available"); }, tone: "success" },
  partial: { get text() { return t("usage.partial"); }, tone: "warning" },
  not_available: { get text() { return t("usage.no_data"); }, tone: "neutral" },
  disabled: { get text() { return t("usage.disabled"); }, tone: "muted" },
};
const WINDOW_LABEL = { five_hour: "usage.five_hours", weekly: "usage.week", model_weekly: "usage.model_week", monthly: "usage.month", spend: "usage.spend" };
const STATE_LABEL = {
  current: "usage.current",
  window_reset: "usage.window_reset",
  limit_reached: "usage.limit_reached",
  unknown: "usage.no_value",
};
const PLAN_SOURCE_LABEL = {
  codex_app_server: "usage.source_codex_live",
  codex_rollout: "usage.source_codex_rollout",
  copilot_account_quota: "usage.source_copilot_live",
  copilot_cache: "usage.source_copilot_cache",
  copilot_usage_events: "usage.source_copilot_events",
  agy_usage_command: "usage.source_agy_live",
  claude_usage_command: "usage.source_claude_live",
  claude_statusline: "usage.source_claude_statusline",
};
const noteLabel = (note) => note === "statusline_not_configured" ? "usage.note_statusline_not_configured"
  : note === "window_reset_since_observation" ? "usage.note_window_reset_since_observation"
  : note.startsWith("usage_reset_unreadable:") ? "usage.note_reset_unreadable"
  : note.startsWith("source_unavailable:") ? "usage.note_source_unavailable" : null;
const locale = () => currentLanguage() === "es" ? "es-MX" : "en";
const number = (value) => new Intl.NumberFormat(locale(), { maximumFractionDigits: 1 }).format(value);
const money = (value) => typeof value === "number" && Number.isFinite(value)
  ? new Intl.NumberFormat(locale(), { style: "currency", currency: "USD", maximumFractionDigits: 4 }).format(value)
  : t("usage.no_amount");
const timestamp = (value) => {
  if (!value) return t("usage.no_date");
  const date = new Date(value);
  return Number.isNaN(date.valueOf()) ? t("usage.date_unavailable") : new Intl.DateTimeFormat(locale(), { dateStyle: "medium", timeStyle: "short" }).format(date);
};
const pct = (value) => typeof value === "number" && Number.isFinite(value) ? number(value) + " %" : t("usage.unavailable");
const pctUsed = (value) => typeof value === "number" && Number.isFinite(value)
  ? t("usage.percent_used", { percent: number(value) }) : t("usage.unavailable");
const amount = (value) => typeof value === "number" && Number.isFinite(value) ? number(value) : t("usage.unavailable");

export function PlanCard({ app, mode = "advanced" }) {
  const name = APPS[app.app] || app.app || t("usage.app");
  if (app.status === "disabled") return html`<article class="usage-card"><h4>${name}</h4><p>${t("usage.disabled_session")}</p></article>`;
  const windows = Array.isArray(app.windows) ? app.windows : [];
  const credits = app.credits;
  const claudeWithoutSnapshot = app.app === "claude" && !app.source;
  const status = SOURCE_STATUS[app.status] ? app.status : "not_available";
  const sourceKey = PLAN_SOURCE_LABEL[app.source?.kind];
  const sourceDescription = claudeWithoutSnapshot ? t("usage.claude_no_measurement")
    : sourceKey ? t(sourceKey) : t("usage.no_source");
  const notes = Array.isArray(app.notes) ? app.notes.filter((note) => typeof note === "string") : [];
  const unknownNotes = notes.filter((note) => !noteLabel(note));
  return html`<article class="usage-card">
    <div class="usage-card-head"><h4>${name}</h4><${StatusChip} status=${status} labels=${SOURCE_STATUS} /></div>
    <p class="muted small">${app.plan ? t("usage.plan_prefix") + app.plan : t("usage.no_plan")} · ${sourceDescription}${app.source?.observed_at ? t("usage.observed") + timestamp(app.source.observed_at) : ""}</p>
    ${windows.length ? windows.map((window, index) => {
      const label = WINDOW_LABEL[window.window] ? t(WINDOW_LABEL[window.window]) : window.window || t("usage.window");
      const stateAllowsPercent = window.state === "current" || window.state === "limit_reached";
      const copilotWithoutCap = app.app === "copilot" && credits?.cap == null;
      const value = window.state === "window_reset" || !stateAllowsPercent || claudeWithoutSnapshot || copilotWithoutCap
        ? null : window.used_percent;
      const state = STATE_LABEL[window.state] ? t(STATE_LABEL[window.state]) : t("usage.unknown_state");
      const reset = window.state === "window_reset";
      const noCap = copilotWithoutCap;
      const description = reset ? state : noCap ? t("usage.no_cap") : claudeWithoutSnapshot && window.state === "current"
        ? t("usage.claude_no_pct")
        : state + (window.resets_at ? t("usage.reset_at") + timestamp(window.resets_at) : "");
      const estimate = paceEstimate(value, window.elapsed_percent, window.state);
      const pace = estimate.kind === "estimate" ? t("usage.pace_estimate") + pct(estimate.percent) + "."
        : estimate.kind === "early" ? t("usage.pace_early")
        : estimate.kind === "over" ? t("usage.pace_over")
        : estimate.kind === "reached" ? null : t("usage.pace_unavailable");
      return html`<div key=${window.window + "-" + index} class="usage-window">
        ${window.group && !windows.slice(0, index).some((earlier) => earlier.group === window.group) && html`<h5>${window.group}</h5>`}
        ${typeof value === "number" ? html`<${Progress} label=${label} value=${value} tone=${window.state === "limit_reached" ? "danger" : "active"}
          valueText=${pctUsed(value)} />` : html`<div class="usage-no-bar"><strong>${label}:</strong> ${t("usage.percent_unavailable")}</div>`}
        <p class="muted small">${description}</p>
        ${pace && html`<p class="muted small">${pace}</p>`}
      </div>`;
    }) : html`<p>${t("usage.no_usage")}</p>`}
    ${app.app === "copilot" && credits && html`<p class="usage-credit"><strong>${t("usage.copilot_credits")}</strong> ${credits.used == null ? t("usage.credit_use_unavailable") : amount(credits.used) + t("usage.credits")}
      ${credits.cap == null ? t("usage.no_credit_cap") : credits.used == null ? t("usage.of") + amount(credits.cap) + t("usage.credits") : t("usage.of") + amount(credits.cap) + " (" + pct(credits.cap > 0 ? credits.used / credits.cap * 100 : null) + ")"}</p>`}
    ${notes.filter(noteLabel).map((note, i) => html`<p key=${i} class="muted small">${t(noteLabel(note))}</p>`)}
    ${mode === "advanced" && unknownNotes.length > 0 && html`<div class="usage-disclosure"><details>
      <summary ...${helpFor("usage.plan_notes", { scope: app.app || "app" })}>${t("usage.source_notes")}${unknownNotes.length})</summary>
      <ul>${unknownNotes.map((note, i) => html`<li key=${i}>${note}</li>`)}</ul>
    </details><${Help} topic="usage.plan_notes" scope=${app.app || "app"} /></div>`}
  </article>`;
}

// A measured window becomes one chip-model row. The same maximum rule selects the headline.
function simpleLimitRows(plans) {
  const apps = Array.isArray(plans?.apps) ? plans.apps : [];
  return apps.flatMap((app) => {
    if (!Object.hasOwn(APPS, app?.app) || app.status === "disabled" || app.app === "claude" && !app.source
        || app.app === "copilot" && app.credits?.cap == null) return [];
    return (Array.isArray(app.windows) ? app.windows : []).flatMap((window) => {
      if (window.state !== "current" && window.state !== "limit_reached") return [];
      const rows = appLimitRows({ connections: [{ id: app.app + "_cli", quota: { windows: [window] } }] });
      return rows.map((row) => ({ ...row, app: app.app, name: APPS[app.app], window: window.window }));
    });
  });
}

const dateOf = (value) => {
  if (!value) return null;
  const date = new Date(value);
  return Number.isNaN(date.valueOf()) ? null : date;
};
const timeOf = (date) => new Intl.DateTimeFormat(locale(), { hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(date);
const dayOf = (date) => new Intl.DateTimeFormat(locale(), { day: "numeric", month: "short" }).format(date);
const isToday = (date) => {
  const now = new Date();
  return date.getFullYear() === now.getFullYear() && date.getMonth() === now.getMonth() && date.getDate() === now.getDate();
};
const windowName = (window) => WINDOW_LABEL[window] ? t(WINDOW_LABEL[window]) : window || t("usage.window");
// «Renews today at 18:00» for a reset of today, «Renews Dec 31 at 18:00» for any other day (GUI5-T50).
export function renewalLine(value) {
  const date = dateOf(value);
  if (!date) return "";
  return isToday(date) ? t("usage.renews_today", { time: timeOf(date) }) : t("usage.renews_dated", { date: dayOf(date), time: timeOf(date) });
}
// Only the window closest to its limit, and only when it is past half: the bars below say the rest.
export const NEAREST_FROM_PERCENT = 50;
export function nearestLine(top) {
  if (!top || !(top.used > NEAREST_FROM_PERCENT)) return "";
  const params = { name: top.name, window: windowName(top.window), used: percentText(top.used) };
  const date = dateOf(top.resetsAt);
  if (!date) return t("usage.nearest_no_reset", params);
  return isToday(date) ? t("usage.nearest_today", { ...params, time: timeOf(date) }) : t("usage.nearest", { ...params, date: dayOf(date) });
}

// A measured window groups under its app: one card per app, the windows inside it.
function groupByApp(rows) {
  const groups = new Map();
  for (const row of rows) {
    if (!groups.has(row.app)) groups.set(row.app, { app: row.app, name: row.name, rows: [] });
    groups.get(row.app).rows.push(row);
  }
  return [...groups.values()];
}

export function SimpleUsage({ plans, refresh, detail = null, moreOpen = false, onMore = () => {} }) {
  const rows = simpleLimitRows(plans);
  const top = chipRow(rows);
  const checked = Date.parse(plans?.generated_at || "");
  const minutes = Number.isFinite(checked) ? Math.max(0, Math.floor((Date.now() - checked) / 60000)) : null;
  const summary = (row) => t("limits.detail_summary", {
    used: percentText(row.used), left: percentText(row.remaining),
  });
  const nearest = nearestLine(top);
  return html`<div class="usage-simple">
    <div class="usage-updated muted small">${minutes === null ? null : t("usage.updated_ago", { n: minutes })}
      <button type="button" class="btn secondary usage-reload" aria-label=${t("usage.reload_aria")} ...${helpFor("usage.refresh")} onClick=${refresh}>↻</button><${Help} topic="usage.refresh" compact=${true} /></div>
    ${nearest && html`<p class="usage-nearest">${nearest}</p>`}
    <div class="usage-simple-bars">${groupByApp(rows).map((group) => html`<article class="usage-card usage-app-card" key=${group.app}
        aria-labelledby=${"usage-app-" + group.app}>
      <h4 id=${"usage-app-" + group.app}>${group.name}</h4>
      ${group.rows.map((row, index) => {
        const renews = renewalLine(row.resetsAt);
        return html`<div class="usage-simple-row" key=${row.id + "-" + index}>
          <${Progress} label=${windowName(row.window)} value=${row.used} valueText=${summary(row)} tone=${row.limitReached ? "danger" : "active"} />
          ${renews && html`<p class="muted small usage-renews">${renews}</p>`}
        </div>`;
      })}
    </article>`)}</div>
    <div class="usage-more-detail">
      <button type="button" class="btn secondary usage-more-toggle" aria-expanded=${moreOpen ? "true" : "false"} aria-controls="usage-more-body"
        ...${helpFor("usage.view")} onClick=${onMore}>${moreOpen ? "▾" : "▸"} ${t("usage.more_detail")}</button><${Help} topic="usage.view" compact=${true} />
      <div id="usage-more-body" class="usage-more-body" hidden=${!moreOpen}>${moreOpen ? detail : null}</div>
    </div>
  </div>`;
}

function Plans({ data, mode }) {
  const apps = Array.isArray(data?.apps) ? data.apps : [];
  return html`<section aria-labelledby="usage-plans-title">
    <h3 id="usage-plans-title">${t("usage.plan_heading")}</h3><${Help} topic="usage.plans" />
    <p class="muted small">${data?.generated_at ? t("usage.measured") + timestamp(data.generated_at) : t("usage.awaiting_measurement")}</p>
    <div class="usage-grid">${apps.length ? apps.map((app) => html`<${PlanCard} key=${app.app} app=${app} mode=${mode} />`) : html`<p class="muted">${t("usage.plans_error")}</p>`}</div>
  </section>`;
}

export function TokenRows({ result, label }) {
  const rows = Array.isArray(result?.rows) ? result.rows : [];
  const totals = result?.totals || {};
  const apps = result?.apps || {};
  const totalTokens = amount(totals.total);
  return html`<section aria-labelledby=${"usage-token-" + label + "-title"}>
    <h3 id=${"usage-token-" + label + "-title"}>${label === "today" ? t("usage.today") : t("usage.this_week")}</h3>
    <p class="muted small">${result?.window ? timestamp(result.window.since) + " – " + timestamp(result.window.until) : t("usage.no_interval")}</p>
    <p><strong>${t("usage.total_tokens")}</strong> ${totalTokens === t("usage.unavailable") ? t("usage.not_available_lower") : totalTokens + " tokens"} · ${amount(totals.events)} ${t("usage.events")}</p>
    <div class="usage-table-wrap"><table class="usage-table">
      <caption>${t("usage.table_caption")}</caption>
      <thead><tr><th scope="col">${t("usage.app")}</th><th scope="col">${t("usage.model_level")}</th><th scope="col">${t("usage.type")}</th><th scope="col">${t("usage.tokens")}</th><th scope="col">${t("usage.events_heading")}</th></tr></thead>
      <tbody>${rows.length ? rows.map((row, index) => html`<tr key=${index}>
        <td>${APPS[row.app] || row.app || t("usage.no_app")}</td><td>${row.model || t("usage.unknown_model")} ${levelInfo(row.level) ? html`<${LevelBadge} level=${row.level} />` : html`<span class="muted small">${t("usage.unclassified_level")}</span>`}</td>
        <td>${row.role === "delegated" ? t("usage.delegated") : row.role === "primary" ? t("usage.primary") : row.role || t("usage.unclassified")}</td>
        <td>${amount(row.total)}</td><td>${amount(row.events)}</td>
      </tr>`) : html`<tr><td colspan="5">${t("usage.no_token_events")}</td></tr>`}</tbody>
    </table></div>
    <ul class="usage-source-list">${Object.entries(apps).map(([app, info]) => html`<li key=${app}><strong>${APPS[app] || app}:</strong> ${info.status === "ok" ? amount(info.events) + " " + t("usage.events") : info.status === "disabled" ? t("usage.source_disabled") : t("usage.source_unavailable")}${Array.isArray(info.warnings) && info.warnings.length ? " · " + info.warnings.join("; ") : ""}</li>`)}</ul>
  </section>`;
}

function Global({ today, week, period, setPeriod }) {
  const tabs = [{ id: "today", label: t("usage.today") }, { id: "week", label: t("usage.week") }];
  return html`<section aria-labelledby="usage-global-title">
    <h3 id="usage-global-title">${t("usage.global_heading")}</h3><${Help} topic="usage.global" />
    <${Tabs} id="usageperiod" label=${t("usage.period")} tabs=${tabs} selected=${period} onSelect=${setPeriod}
      ...${helpFor("usage.period")} after=${html`<${Help} topic="usage.period" compact=${true} />`}>
      <${TokenRows} result=${period === "today" ? today : week} label=${period} />
    <//>
  </section>`;
}

export function CostGroup({ item, title, scope = "total" }) {
  const known = item?.cost_known_records || 0;
  const unknown = item?.cost_unknown_records || 0;
  const evidence = Array.isArray(item?.evidence) ? item.evidence : [];
  const hasEstimate = typeof item?.estimated_cost_usd === "number" && Number.isFinite(item.estimated_cost_usd);
  return html`<article class="usage-card"><h4>${title}</h4>
    <p class="usage-cost">${hasEstimate ? html`${money(item.estimated_cost_usd)} <span class="muted">${t("usage.estimated")}</span>` : t("usage.no_amount")}</p>
    <p>${known} ${t("usage.priced_records")} · ${unknown} ${t("usage.unknown_records")}</p>
    ${unknown > 0 && html`<div class="usage-disclosure"><details>
      <summary ...${helpFor("usage.cost_reasons", { scope })}>${t("usage.missing_amount_reason")}</summary>
      <ul>${Object.entries(item.cost_unknown_reasons || {}).map(([reason, count]) => html`<li key=${reason}>${reason}: ${count}</li>`)}</ul>
    </details><${Help} topic="usage.cost_reasons" scope=${scope} /></div>`}
    ${evidence.length ? html`<div class="usage-disclosure"><details>
      <summary ...${helpFor("usage.cost_evidence", { scope })}>${t("usage.view_evidence")}${evidence.length})</summary>
      <ul>${evidence.map((entry, i) => html`<li key=${i}>${entry.model || t("usage.model")} · ${entry.currency || t("usage.unknown_currency")} · ${entry.source || t("usage.unknown_source")} · ${entry.provenance || t("usage.no_provenance")}</li>`)}</ul>
    </details><${Help} topic="usage.cost_evidence" scope=${scope} /></div>` : html`<p class="muted small">${t("usage.price_evidence")}</p>`}
  </article>`;
}

// «Tu ritmo» (USO-T07): one sentence per app that has a plan, worked out from used_percent and elapsed_percent. No model.
export function PaceSentences({ plans }) {
  const items = usagePace(plans);
  return html`<section class="usage-pace" aria-label=${t("usage.pace.title")}>
    <h3>${t("usage.pace.title")}</h3>
    ${items.length ? html`<ul class="usage-pace-list">${items.map((item) => html`<li key=${item.app} class=${"usage-pace-item usage-pace-" + item.kind}>
      <strong>${APPS[item.app] || item.app || t("usage.app")}</strong> <span>${paceText(item)}</span></li>`)}</ul>`
      : html`<p class="muted">${t("usage.pace.no_data")}</p>`}
  </section>`;
}

// The budget of each API provider, changed here (USO-T07). An empty amount is «sin presupuesto», 0 is «no gastar». The form
// sends nothing while it matches what the server holds. Saving replaces the budgets that came from the environment.
// GUI5-T31b: one budget that came from the environment. The simple mode says what it limits, how much and what happens, no id.
export function budgetLine(budget, mode = "advanced") {
  const how = t("usage.budget.mode." + budget.mode);
  if (mode !== "simple") return `${budget.id} · ${budget.scope} · ${money(budget.amount)} · ${how}`;
  const scope = ["month", "project", "run"].includes(budget.scope) ? t("usage.budget.scope." + budget.scope) : t("usage.budget.scope.other");
  return `${scope} · ${money(budget.amount)} · ${how}`;
}

export function BudgetSettings({ token }) {
  const [mode, setMode] = useState(currentMode);
  useEffect(() => onModeChange(setMode), []);
  const [state, setState] = useState({ loading: true, data: null, error: "" });
  const [rows, setRows] = useState([]);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  async function load() {
    try {
      const data = await apiGet("/gui/api/settings/budget", token);
      setState({ loading: false, data, error: "" });
      setRows(budgetRows(data));
    } catch (failure) {
      setState((previous) => ({ ...previous, loading: false, error: failure instanceof ApiError ? failure.message : String(failure) }));
    }
  }
  useEffect(() => { load(); }, [token]);
  const original = state.data ? budgetRows(state.data) : [];
  const valid = budgetValid(rows);
  const changed = budgetChanged(rows, original);
  const edit = (provider, change) => { setSaved(false); setRows(rows.map((row) => row.provider === provider ? { ...row, ...change } : row)); };
  async function save(event) {
    event.preventDefault();
    if (!changed || !valid || saving) return;
    setSaving(true);
    try {
      const data = await apiPut("/gui/api/settings/budget", token, budgetPayload(rows));
      setState({ loading: false, data, error: "" });
      setRows(budgetRows(data));
      setSaved(true);
    } catch (failure) {
      setSaved(false);
      setState((previous) => ({ ...previous, error: failure instanceof ApiError ? failure.message : String(failure) }));
    }
    setSaving(false);
  }
  const data = state.data;
  const environmentBudgets = data && data.source === "environment" && Array.isArray(data.budgets) ? data.budgets : [];
  return html`<section class="usage-budget" aria-label=${t("usage.budget.title")}>
    <h3>${t("usage.budget.title")}</h3><${Help} topic="usage.costs" scope="budget" />
    ${state.error && html`<p class="message error" role="alert">${t("usage.budget.error", { message: state.error })}</p>`}
    ${state.loading ? html`<p role="status">${t("usage.budget.loading")}</p>` : data && html`<form class="usage-budget-form" onSubmit=${save}>
      <p class="muted small usage-budget-source">${t("usage.budget.source", { source: sourceText(data.source) })}</p>
      ${environmentBudgets.length > 0 && html`<div class="usage-budget-environment"><p class="muted small">${t("usage.budget.environment_note")}</p>
        <ul>${environmentBudgets.map((budget) => html`<li key=${budget.id}>${budgetLine(budget, mode)}</li>`)}</ul></div>`}
      <div class="usage-budget-rows">${rows.map((row) => {
        const parsed = parseAmount(row.amount);
        const id = "usage-budget-" + row.provider;
        return html`<div class="usage-budget-row" key=${row.provider}>
          <label for=${id + "-amount"}>${row.provider} · ${t("usage.budget.amount")}</label>
          <input id=${id + "-amount"} type="text" inputmode="decimal" autocomplete="off" value=${row.amount} placeholder=${t("usage.budget.no_budget")}
            aria-invalid=${parsed.valid ? "false" : "true"} ...${helpFor("usage.costs", { scope: "budget" })} onInput=${(event) => edit(row.provider, { amount: event.currentTarget.value })} />
          <label for=${id + "-mode"}>${t("usage.budget.when_reached")}</label>
          <select id=${id + "-mode"} value=${row.mode} ...${helpFor("usage.costs", { scope: "budget" })} onChange=${(event) => edit(row.provider, { mode: event.currentTarget.value })}>
            ${BUDGET_MODES.map((mode) => html`<option key=${mode} value=${mode} selected=${row.mode === mode}>${t("usage.budget.mode." + mode)}</option>`)}
          </select>
          ${!parsed.valid && html`<p class="message error small" role="alert">${t("usage.budget.invalid_amount", { provider: row.provider })}</p>`}
        </div>`;
      })}</div>
      <p class="muted small">${t("usage.budget.amount_note")}</p>
      <p class="muted small">${t("usage.budget.mode_note")}</p>
      <div class="usage-budget-actions"><button type="submit" class="btn" disabled=${!changed || !valid || saving} ...${helpFor("usage.costs", { scope: "budget" })}>${saving ? t("usage.budget.saving") : t("usage.budget.save")}</button>
        ${!changed && valid && html`<span class="muted small">${t("usage.budget.no_changes")}</span>`}
        ${saved && html`<span class="muted small" role="status">${t("usage.budget.saved")}</span>`}</div>
    </form>`}
  </section>`;
}

function Costs({ data, token }) {
  const totals = data?.totals || {};
  const byMonth = Array.isArray(data?.by_month) ? data.by_month : [];
  const byModel = Array.isArray(data?.by_model) ? data.by_model : [];
  return html`<section aria-labelledby="usage-costs-title">
    <h3 id="usage-costs-title">${t("usage.costs_heading")}</h3><${Help} topic="usage.costs" />
    <p class="muted small">${data?.window ? timestamp(data.window.since) + " – " + timestamp(data.window.until) : t("usage.no_interval")} · ${t("usage.costs_estimated")}</p>
    <${CostGroup} item=${totals} title=${t("usage.total_period")} scope="total" />
    <h4>${t("usage.by_month")}</h4><div class="usage-grid">${byMonth.length ? byMonth.map((item, index) => html`<${CostGroup} key=${item.month || index} item=${item} title=${item.month || t("usage.month")} scope=${"month-" + (item.month || index)} />`) : html`<p>${t("usage.no_period_costs")}</p>`}</div>
    <h4>${t("usage.by_model")}</h4><div class="usage-grid">${byModel.length ? byModel.map((item, index) => html`<${CostGroup} key=${item.model || index} item=${item} title=${item.model || t("usage.unknown_model")} scope=${"model-" + (item.model || index)} />`) : html`<p>${t("usage.no_cost_calls")}</p>`}</div>
    <p class="notice">${t("usage.budget_notice")}</p>
    <${BudgetSettings} token=${token} />
  </section>`;
}

// The tab comes from the address: #usage/plans, #usage/global, #usage/costs, #usage/continuity. #usage alone opens the first tab
// in the advanced mode and leaves every detail folded in the simple mode.
export const AT_ONCE = "at-once";
// «#usage/at-once» is the second page (Jobs at once); every other «#usage…» address is the first.
export const usagePageFromHash = (hash) => /^#\/?usage\/at-once$/.test(String(hash || "")) ? AT_ONCE : "usage";

function useUsageTab() {
  const read = () => typeof location === "undefined" ? { tab: "", page: "usage" }
    : { tab: usageTabFromHash(location.hash), page: usagePageFromHash(location.hash) };
  const [state, setState] = useState(read);
  useEffect(() => {
    const update = () => setState(read());
    window.addEventListener("hashchange", update);
    update();
    return () => window.removeEventListener("hashchange", update);
  }, []);
  return state;
}

// The second page is the card of the «concurrency» extension; the extension keeps its own address (#concurrency) too.
function AtOnce({ token }) {
  const entry = registeredViews().find((item) => item.id === "concurrency");
  return html`<section class="usage-at-once" aria-label=${t("usage.tab_at_once")}>
    ${entry ? html`${entry.topic && html`<${Help} topic=${entry.topic} />`}<${entry.component} token=${token} />`
      : html`<p class="muted" role="status">${t("usage.at_once_missing")}</p>`}
  </section>`;
}

export function Usage({ token }) {
  const [data, setData] = useState({ loading: true, plans: null, today: null, week: null, costs: null, errors: [] });
  const [period, setPeriod] = useState("today");
  const { tab: addressed, page } = useUsageTab();
  const [moreOpen, setMoreOpen] = useState(false);
  const [mode, setMode] = useState(currentMode);
  useEffect(() => onModeChange(setMode), []);
  const [refreshing, setRefreshing] = useState(false);
  const latestRefresh = useRef(0);
  async function refresh() {
    const requestId = latestRefresh.current + 1;
    latestRefresh.current = requestId;
    setRefreshing(true);
    const now = new Date();
    const start = new Date(now.getFullYear(), now.getMonth(), now.getDate()).toISOString();
    const until = now.toISOString();
    const weekStart = new Date(now.valueOf() - 7 * 24 * 60 * 60 * 1000).toISOString();
    const requests = await Promise.allSettled([
      apiGet("/gui/api/usage/plans", token),
      apiGet("/gui/api/usage/tokens?since=" + encodeURIComponent(start) + "&until=" + encodeURIComponent(until), token),
      apiGet("/gui/api/usage/tokens?since=" + encodeURIComponent(weekStart) + "&until=" + encodeURIComponent(until), token),
      apiGet("/gui/api/usage/costs", token),
    ]);
    if (requestId !== latestRefresh.current) return;
    const value = (previous, index, key) => requests[index].status === "fulfilled" ? requests[index].value : previous[key];
    setData((previous) => ({
      loading: false,
      plans: value(previous, 0, "plans"),
      today: value(previous, 1, "today"),
      week: value(previous, 2, "week"),
      costs: value(previous, 3, "costs"),
      errors: requests.map((result, index) => result.status === "rejected"
        ? [t("usage.plans_error_name"), t("usage.today_tokens"), t("usage.week_tokens"), t("usage.costs_error_name")][index]
        : null).filter(Boolean),
    }));
    setRefreshing(false);
  }
  useEffect(() => {
    refresh();
    return () => { latestRefresh.current += 1; };
  }, [token]);
  const extra = registeredUsageSections();   // tabs that extensions add (CNT-T06); none unless one registered
  const tabs = [
    { id: "plans", label: t("usage.plans_tab") }, { id: "global", label: t("usage.global_tab") }, { id: "costs", label: t("usage.costs_heading") },
    ...extra.map((section) => ({ id: section.id, label: section.label })),
  ];
  const advanced = mode === "advanced";
  const view = openTab(mode, addressed, tabs.map((tab) => tab.id));
  const moreShown = moreOpen || view !== "";   // an address that names a section opens «More detail» too
  const toggleMore = () => {
    if (moreShown) { setMoreOpen(false); if (view) navigate("usage", ""); } else setMoreOpen(true);
  };
  const body = (id) => {
    const extraSection = extra.find((section) => section.id === id);
    return id === "plans" ? html`<${Plans} data=${data.plans} mode=${mode} />` : id === "global" ? html`<${Global} today=${data.today} week=${data.week} period=${period} setPeriod=${setPeriod} />`
      : extraSection ? html`<${extraSection.component} token=${token} />` : html`<${Costs} data=${data.costs} token=${token} />`;
  };
  const usageBody = html`<div class="usage-title-row"><p class="muted">${t("usage.intro")}</p>
      ${advanced && html`<div class="usage-refresh-control" role="group" aria-label=${t("usage.refresh_aria")}>
        <button type="button" class="btn" disabled=${refreshing} ...${helpFor("usage.refresh")} onClick=${refresh}>${refreshing ? t("usage.refreshing") : t("usage.refresh")}</button>
        <${Help} topic="usage.refresh" compact=${true} />
      </div>`}
    </div>
    ${data.errors.length > 0 && html`<p class="message error" role="alert">${t("usage.update_error", { sources: data.errors.join(", ") })}</p>`}
    ${data.loading && !data.plans && !data.today && !data.costs ? html`<p role="status" aria-live="polite">${t("usage.loading")}</p>`
      : html`${advanced && html`<${PaceSentences} plans=${data.plans} />`}
      ${advanced ? html`<${Tabs} id="usageview" label=${t("usage.sections")} tabs=${tabs} selected=${view} onSelect=${(id) => navigate("usage", id)}
        ...${helpFor("usage.view")} after=${html`<${Help} topic="usage.view" compact=${true} />`}>
        ${body(view)}
       <//>` : html`<${SimpleUsage} plans=${data.plans} refresh=${refresh} moreOpen=${moreShown} onMore=${toggleMore} detail=${html`<div class="usage-folds" role="group" aria-label=${t("usage.sections")}>
        ${tabs.map((tab) => {
          const open = view === tab.id;
          return html`<section class="usage-fold" key=${tab.id}>
            <h4 class="usage-fold-title"><button type="button" class="btn secondary usage-fold-toggle" aria-expanded=${open ? "true" : "false"}
              aria-controls=${"usage-fold-" + tab.id} ...${helpFor("usage.view")} onClick=${() => navigate("usage", open ? "" : tab.id)}>
              ${tab.label} · ${open ? t("usage.hide_detail") : t("usage.see_detail")}</button></h4>
            <div id=${"usage-fold-" + tab.id} class="usage-fold-body" hidden=${!open}>${open ? body(tab.id) : null}</div>
          </section>`;
        })}
      </div>`} />`}`}`;
  const pageTabs = [{ id: "usage", label: t("usage.tab_usage") }, { id: AT_ONCE, label: t("usage.tab_at_once") }];
  return html`<div class="usage-view">
    <h3 id="usage-title">${t("usage.title")}</h3><${Help} topic="usage.section" always=${true} />
    <${Tabs} id="usagepage" label=${t("usage.pages")} tabs=${pageTabs} selected=${page} ...${helpFor("usage.section")}
      onSelect=${(id) => navigate("usage", id === AT_ONCE ? AT_ONCE : "")}>
      ${page === AT_ONCE ? html`<${AtOnce} token=${token} />` : usageBody}
    <//>
  </div>`;
}
