// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Pure model of the limits chip of the sidebar footer (GUI4-T10): rows from GET /gui/api/connections,
// the ring of each app, and accessible bar names. No DOM or network; it never switches an app or a model.
import { knownAppName } from "./app-names.js";
import { currentLanguage, t } from "./i18n.js";
import { groupLabel, leftPercent, percentText, windowLabel } from "./quota-text.js";

// The connections that are an app with a limit of its own.
const APPS = new Set(["claude_cli", "codex_cli", "copilot_cli", "antigravity_cli"]);
const LIMIT_REASONS = new Set(["limit_reached", "quota_paused", "quota_below_pause_floor"]);
const WINDOW_ORDER = { five_hour: 0, weekly: 1, model_weekly: 2, monthly: 3, spend: 4 };

// USO-T19: the name of the rest of the screens (app-names.js), in both modes: a limit is of the account, not of one way to use the app.
export const appName = (id) => knownAppName(id) || String(id);

const finite = (value) => typeof value === "number" && Number.isFinite(value);

function sortedBars(item) {
  const windows = Array.isArray(item.quota?.windows) ? item.quota.windows : [];
  const groups = new Map();
  for (const window of windows) {
    if (!finite(window?.used_percent)) continue;
    const group = typeof window.group === "string" ? window.group : "";
    if (!groups.has(group)) groups.set(group, []);
    const used = Math.min(Math.max(window.used_percent, 0), 100);
    groups.get(group).push({ window: window.window || null, group, used,
      resetsAt: window.resets_at || null, limitReached: used >= 100 });
  }
  // UX-T35: only the window that is used up is «full»: with the five hours gone, the week still shows what it is. An app that
  // stopped before 100 % (its limit notice, or a pause under the floor) marks its most-used window.
  const all = [...groups.values()].flat();
  if (all.length && !all.some((bar) => bar.limitReached) && (item.limit || LIMIT_REASONS.has(item.reason))) {
    all.reduce((most, bar) => (bar.used > most.used ? bar : most)).limitReached = true;
  }
  return [...groups.values()].flatMap((bars) => bars.sort((a, b) =>
    (WINDOW_ORDER[a.window] ?? 99) - (WINDOW_ORDER[b.window] ?? 99)));
}

// One row per executor app that reports a percentage. All numeric windows are retained in bars;
// the most-used window also supplies the summary of the row.
// The name is resolved when painting (appName), so a language change repaints it.
// Apps without a measurement (no quota, no percentage) are left out: the chip does not invent a bar for them.
export function appLimitRows(payload) {
  const connections = Array.isArray(payload?.connections) ? payload.connections : [];
  const rows = [];
  for (const item of connections) {
    if (!item || !APPS.has(item.id)) continue;
    const bars = sortedBars(item);
    if (!bars.length) continue;
    const worst = bars.reduce((best, bar) => bar.used > best.used ? bar : best);
    const used = worst.used;
    rows.push({
      id: item.id,
      bars,
      used,
      remaining: leftPercent(used),
      window: worst.window,
      resetsAt: worst.resetsAt,
      limitReached: bars.some((bar) => bar.limitReached),
    });
  }
  return rows;
}

// UX-T35: the ring of an app is its most-used window. An app may have groups of models with a limit each, and one that is used up leaves
// the others free, so its ring is the group with the most room. USO-T20: in any app that tells groups apart. A window without a group is
// of every model, so it counts in all of them; the week of one model is not a group, and the ring only reads it when there is nothing else.
export function ringOf(row) {
  const own = row.bars.filter((bar) => bar.group && bar.window === "model_weekly");
  const shared = row.bars.filter((bar) => !own.includes(bar));
  const bars = shared.length ? shared : own;
  const names = [...new Set(bars.map((bar) => bar.group).filter(Boolean))];
  const groups = (names.length ? names : [""]).map((name) => bars.filter((bar) => !bar.group || bar.group === name))
    .map((mine) => ({ used: Math.max(...mine.map((bar) => bar.used)), limitReached: mine.some((bar) => bar.limitReached) }));
  return groups.reduce((best, group) => (Number(group.limitReached) < Number(best.limitReached)
    || (group.limitReached === best.limitReached && group.used < best.used) ? group : best));
}

// Milliseconds until the first used-up window comes back, or null when none says when. A page left open reads again then, so a
// ring does not stay red after its limit came back.
const LONGEST_WAIT = 2 ** 31 - 1;     // what a timer of the browser can hold
export function backInMs(rows, now = Date.now()) {
  const waits = rows.flatMap((row) => row.bars).filter((bar) => bar.limitReached && bar.resetsAt)
    .map((bar) => new Date(bar.resetsAt).getTime() - now).filter((wait) => wait > 0);
  return waits.length ? Math.min(...waits, LONGEST_WAIT) : null;
}

// The app closest to its limit (the first one on a tie); null when no app reports a percentage.
export function chipRow(rows) {
  let best = null;
  for (const row of Array.isArray(rows) ? rows : []) if (best === null || row.used > best.used) best = row;
  return best;
}

// The whole window description is available to assistive technology and on hover. GUI5-T70: with the names of the windows and
// of agy's groups that the rest of the page uses (quota-text.js).
export function barAria(row, bar) {
  const app = appName(row.id);
  const group = bar.group ? t("limits.bar_group", { app, group: groupLabel(bar.group) }) : app;
  const detail = t("limits.bar_aria", { app: group, window: windowLabel(bar.window), percent: percentText(bar.used) });
  const date = bar.resetsAt ? new Date(bar.resetsAt) : null;
  if (!date || Number.isNaN(date.getTime())) return detail;
  const time = date.toLocaleTimeString(currentLanguage(), { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  return t("limits.bar_aria_reset", { detail, time });
}

// The words a screen reader gets for a ring, and its tooltip: «Copilot: 72 % used (28 % left)».
export function rowAria(row) {
  const { used, limitReached } = ringOf(row);
  const text = t("limits.used_aria", { app: appName(row.id),
    percent: t("limits.detail_summary", { used: percentText(used), left: percentText(leftPercent(used)) }) });
  return limitReached ? text + ". " + t("limits.limit_reached") : text;
}

const SPANS = { five_hour: "limits.bar_span.five_hour", weekly: "limits.bar_span.week", monthly: "limits.bar_span.month", spend: "limits.bar_span.spend" };
// The short name beside a bar: «5 hours», «Week», «Month»; a window this list does not know keeps the name the rest of the page uses.
export const barName = (bar) => (Object.hasOwn(SPANS, bar.window || "") ? t(SPANS[bar.window]) : windowLabel(bar.window));

// The figure seen beside a bar that still has room: «73 % used». A used-up one says when it comes back instead (backText).
export const usedText = (bar) => t("limits.bar_used", { percent: percentText(bar.used) });

// When a used-up window comes back: only the time if it is today, else the day too; «Limit reached» while the app does not say it.
export function backText(bar, now = new Date()) {
  const date = bar.resetsAt ? new Date(bar.resetsAt) : null;
  if (!date || Number.isNaN(date.getTime()) || date <= now) return t("limits.limit_reached");
  const time = date.toLocaleTimeString(currentLanguage(), { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  if (date.toDateString() === now.toDateString()) return t("limits.back_at", { time });
  return t("limits.back_on", { day: date.toLocaleDateString(currentLanguage(), { weekday: "short", day: "numeric", month: "short" }), time });
}
