// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Pure model of the limits chip of the sidebar footer (GUI4-T10): rows from GET /gui/api/connections,
// the app closest to its limit, and accessible bar names. No DOM or network; it never switches an app or a model.
import { currentLanguage, t } from "./i18n.js";
import { groupLabel, leftPercent, percentText, windowLabel } from "./quota-text.js";

// connection id -> the words that name that app in a seat of an office scene.
const APPS = {
  claude_cli: { name: "limits.app_claude", words: ["claude"] },
  codex_cli: { name: "limits.app_codex", words: ["codex"] },
  copilot_cli: { name: "limits.app_copilot", words: ["copilot"] },
  antigravity_cli: { name: "limits.app_agy", words: ["agy", "antigravity"] },
};
const LIMIT_REASONS = new Set(["limit_reached", "quota_paused", "quota_below_pause_floor"]);
const WINDOW_ORDER = { five_hour: 0, weekly: 1, model_weekly: 2, monthly: 3, spend: 4 };

export const appName = (id) => (Object.hasOwn(APPS, id) ? t(APPS[id].name) : String(id));

const finite = (value) => typeof value === "number" && Number.isFinite(value);

function sortedBars(item) {
  const windows = Array.isArray(item.quota?.windows) ? item.quota.windows : [];
  const groups = new Map();
  for (const window of windows) {
    if (!finite(window?.used_percent)) continue;
    const group = item.id === "antigravity_cli" && typeof window.group === "string" ? window.group : "";
    if (!groups.has(group)) groups.set(group, []);
    const used = Math.min(Math.max(window.used_percent, 0), 100);
    groups.get(group).push({ window: window.window || null, group, used,
      resetsAt: window.resets_at || null,
      warning: used >= 80,
      limitReached: used >= 100 || Boolean(item.limit) || LIMIT_REASONS.has(item.reason) });
  }
  return [...groups.values()].flatMap((bars) => bars.sort((a, b) =>
    (WINDOW_ORDER[a.window] ?? 99) - (WINDOW_ORDER[b.window] ?? 99)));
}

// One row per executor app that reports a percentage. All numeric windows are retained in bars;
// the most-used window also supplies the unchanged footer chip summary.
// The name is resolved when painting (appName), so a language change repaints it.
// Apps without a measurement (no quota, no percentage) are left out: the chip does not invent a bar for them.
export function appLimitRows(payload) {
  const connections = Array.isArray(payload?.connections) ? payload.connections : [];
  const rows = [];
  for (const item of connections) {
    if (!item || !Object.hasOwn(APPS, item.id)) continue;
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

// The row the chip shows: the app closest to its limit (the first one on a tie); null when no app reports a percentage.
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

// The words a screen reader gets for a bar: «Copilot CLI: 72 % used».
export const rowAria = (row) => t("limits.used_aria", { app: appName(row.id), percent: percentText(row.used) });

// UX-T24: the text of the chip, «62 % used (38 % left)», in the parts that must not break inside: what is used and what is left. The
// chip puts them on one line, or one under the other when the bar is narrow.
export function chipParts(row) {
  const text = t("limits.detail_summary", { used: percentText(row.used), left: percentText(row.remaining) });
  const at = text.indexOf(" (");
  return at < 0 ? [text] : [text.slice(0, at), text.slice(at + 1)];
}
