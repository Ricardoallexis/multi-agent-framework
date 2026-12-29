// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Connection facts -> the ordered, selectable choices of Nueva sesión. No DOM or network.
import { formatQuotaLines } from "./quota-text.js";
import { limitReachedText, quotaWarningText } from "./new-session-model.js";
import { t } from "./i18n.js";

export const MODEL_IDS = ["gemini", "openai", "ollama"];
export const EXECUTOR_IDS = ["claude_cli", "codex_cli", "copilot_cli", "antigravity_cli"];

const LABELS = {
  gemini: "Gemini", openai: "OpenAI", ollama: "Ollama",
  claude_cli: "Claude", codex_cli: "Codex", copilot_cli: "Copilot", antigravity_cli: "Antigravity (agy)",
};
const STEPS = {
  install: "model_picker.step_install", session: "model_picker.step_session", key: "model_picker.step_key",
  enable: "model_picker.step_enable",
};
const REASONS = {
  disabled: "model_picker.disabled", notice_not_accepted: "model_picker.notice_not_accepted",
  quota_paused: "model_picker.quota_paused", quota_below_pause_floor: "model_picker.quota_below_pause_floor",
  quota_below_launch_floor: "model_picker.quota_below_launch_floor", usage_unavailable: "model_picker.usage_unavailable",
  session_unverifiable: "model_picker.session_unverifiable",
  status_unknown: "model_picker.status_unknown", reachability_unknown: "model_picker.reachability_unknown",
  unreachable: "model_picker.unreachable", tls_certificate: "model_picker.tls_certificate",
  not_installed: "model_picker.not_installed", session_missing: "model_picker.session_missing", key_missing: "model_picker.key_missing",
  key_invalid: "model_picker.key_invalid", no_access: "model_picker.no_access", limit_reached: "model_picker.quota_paused",
  local_only: "model_picker.local_only",
};

// UX-T08: «X % used (Y % left)» (the user's format); a row without quota windows shows no quota at all.
export function quotaLines(quota) {
  return Array.isArray(quota?.windows) && quota.windows.length
    ? formatQuotaLines(quota, { remaining: true, emptyWhenMissing: true }) : [];
}

function choice(row) {
  const id = row.id;
  const contextWindow = row.context_window;
  const selectable = row.enabled === true && row.available === true;
  const limited = !selectable && (Boolean(row.limit) || row.reason === "limit_reached" || row.reason === "quota_paused");
  const reason = selectable
    ? null
    : limited
      ? limitReachedText(row.limit || row.resets_at || row.paused_until)
      : (STEPS[row.missing_step] || REASONS[row.reason] ? t(STEPS[row.missing_step] || REASONS[row.reason]) : t("model_picker.not_connected"));
  const verificationLabel = id === "gemini" && selectable
    ? (row.verification === "verified" ? t("model_picker.connected") : t("model_picker.not_checked"))
    : null;
  const quota = id === "gemini"
    ? [t("model_picker.gemini_quota_unavailable")]
    : quotaLines(row.quota);
  return {
    id, kind: MODEL_IDS.includes(id) ? "model" : "executor", label: LABELS[id] || id,
    selectable, checkedAt: row.checked_at || null, quota,
    verificationLabel,
    warning: quotaWarningText(row.warning),
    reason,
    contextWindow: typeof contextWindow === "number" ? contextWindow : contextWindow?.tokens ?? null,
    limited,
    agyNotice: id === "antigravity_cli"
      ? t("model_picker.agy_notice")
      : null,
  };
}

export function buildModelPicker(payload, selectedId = null) {
  const rows = Array.isArray(payload?.connections) ? payload.connections : [];
  const byId = new Map(rows.map((row) => [row.id, row]));
  const ordered = [...MODEL_IDS, ...EXECUTOR_IDS].map((id) => byId.get(id)).filter(Boolean).map(choice);
  const connected = ordered.filter((item) => item.selectable);
  const disconnected = ordered.filter((item) => !item.selectable);
  return {
    models: connected.filter((item) => item.kind === "model"),
    executors: connected.filter((item) => item.kind === "executor"),
    disconnected, selectedId: connected.some((item) => item.id === selectedId) ? selectedId : null,
    empty: connected.length ? null : t("model_picker.empty"),
  };
}

// GUI4-T05: one set of facts for the popover and the Apps & agents view.
export function pickerGroups(payload, composerOptions = null, query = "") {
  const rows = Array.isArray(payload?.connections) ? [...payload.connections] : [];
  const byId = new Map(rows.map((row) => [row.id, row]));
  const currentOptions = Array.isArray(composerOptions?.options) ? composerOptions.options : [];
  for (const option of currentOptions) {
    if (!option?.id || byId.has(option.id)) continue;
    rows.push({
      ...option,
      enabled: option.enabled ?? option.selectable,
      available: option.available ?? option.selectable,
      kind: option.kind === "app" ? "executor" : "model",
    });
  }
  const picker = buildModelPicker({ connections: rows });
  const options = new Map(currentOptions.map((row) => [row.id, row]));
  const legacyOptions = new Map((composerOptions?.executors || []).map((row) => [row.executor_id, row]));
  const connected = [...picker.models, ...picker.executors, ...picker.disconnected];
  const groups = { apps: [], local: [], cloud: [] };
  for (const item of connected) {
    const group = item.kind === "executor" ? "apps" : item.id === "ollama" ? "local" : "cloud";
    const option = options.get(item.id) || legacyOptions.get(item.id);
    const models = option?.models || [];
    const selectable = typeof option?.selectable === "boolean"
      ? option.selectable
      : option?.status === "available" ? true
        : typeof option?.available === "boolean" && item.kind === "executor"
          ? item.selectable && option.available
          : item.selectable;
    const reasonKey = option?.reason;
    const reason = reasonKey && (reasonKey === "local_only" || !item.reason)
      ? t(REASONS[reasonKey] || "model_picker.not_connected")
      : item.reason || (selectable ? null : t("model_picker.not_connected"));
    const contextWindow = option?.context_window ?? item.contextWindow;
    groups[group].push({ ...item, selectable, reason, models, modelVariants: item.id === "antigravity_cli" ? groupAgyModels(models) : [],
      efforts: option?.efforts || [],
      contextWindow: typeof contextWindow === "number" ? contextWindow : contextWindow?.tokens ?? null });
  }
  const needle = String(query || "").trim().toLocaleLowerCase();
  for (const key of Object.keys(groups)) {
    groups[key] = groups[key].filter((item) => !needle || [item.label, item.id, ...item.models]
      .some((part) => String(part).toLocaleLowerCase().includes(needle)));
  }
  return groups;
}

// UX-T08: the arrows, Home and End move between the buttons of a picker list (the same keys as the app list); Enter and Escape
// keep their meaning. A key typed in the search box or the select stays theirs, except ↓ from the search box.
const LIST_BUTTONS = ["ns-auto-option", "ns-auto-connect"];
function listButtons(root, found = []) {
  for (const node of root?.childNodes || []) {
    if (node.nodeType !== 1) continue;
    const classes = (node.getAttribute?.("class") || "").split(/\s+/);
    if (node.localName === "button" && !node.disabled && LIST_BUTTONS.some((name) => classes.includes(name))) found.push(node);
    listButtons(node, found);
  }
  return found;
}
export function pickerListKeys(event) {
  const move = { ArrowDown: 1, ArrowUp: -1, Home: "first", End: "last" }[event.key];
  if (move === undefined) return;
  const items = listButtons(event.currentTarget);
  if (!items.length) return;
  const index = items.indexOf(event.target);
  if (index < 0 && !(event.target?.type === "search" && move === 1)) return;
  event.preventDefault();
  const next = move === "first" ? 0 : move === "last" ? items.length - 1 : index < 0 ? 0 : (index + move + items.length) % items.length;
  items[next].focus?.();
}

// UX-T08: the one order of the three pickers (Coordinator, single session with a model, app screen): the ready apps with their
// quota, then the models on the PC, then the cloud services and, last, the apps that are not connected.
export function orderedPickerGroups(groups) {
  const apps = groups.apps || [];
  return [
    { key: "apps", title: "model_picker.apps_pc", items: apps.filter((item) => item.selectable || item.limited) },
    { key: "local", title: "model_picker.local_pc", items: groups.local || [] },
    { key: "cloud", title: "model_picker.cloud_services", items: groups.cloud || [] },
    { key: "off", title: "model_picker.disconnected", items: apps.filter((item) => !item.selectable && !item.limited) },
  ].filter((section) => section.items.length > 0);
}

// UX-T08: the effort list of an app panel is read here and only here. An app that admits one effort shows that one button
// (it is also the app's default) and `single` names it so the panel can say why there is only one.
// items/efforts: [{ value, label, checked }] as executorPanel builds them («App default» has the value "").
// EXA-T20b: the levels the app refused with the chosen model (`refused`) are not offered, and each `unverified` level carries
// « · not checked». `refusedLevels` names the removed ones so the panel can say why; it is only present when there are any.
export function panelEfforts(efforts, refused = []) {
  const gone = new Set(Array.isArray(refused) ? refused : []);
  const all = Array.isArray(efforts) ? efforts : [];
  const list = all.filter((item) => item.value === "" || !gone.has(item.value))
    .map((item) => (item.unverified ? { ...item, label: `${item.label} · ${t("new_session.effort_unverified")}` } : item));
  const refusedLevels = all.filter((item) => item.value !== "" && gone.has(item.value)).map((item) => item.value);
  const extra = refusedLevels.length ? { refusedLevels } : {};
  const levels = list.filter((item) => item.value !== "");
  if (levels.length === 1) {
    return { items: [{ ...levels[0], checked: list.some((item) => item.checked) }], single: levels[0], ...extra };
  }
  return { items: list, single: null, ...extra };
}

// EXA-T26: the short names of Claude's families are ids in lower case; every other id is shown as it is.
export const modelLabel = (id) => (/^(?:opus|sonnet|haiku|fable)$/.test(id) ? id[0].toUpperCase() + id.slice(1) : String(id));

// EXA-T20d: the models of an app panel split in the ones the app confirmed and the ones it has not («not checked yet»).
// The one place that rule lives; `unverified` is set by executorPanel (new-session-model.js).
export function panelModels(models) {
  const all = Array.isArray(models) ? models : [];
  return { checked: all.filter((item) => !item.unverified), unverified: all.filter((item) => item.unverified) };
}

export function groupAgyModels(models) {
  const grouped = new Map();
  for (const model of models || []) {
    const match = /^(.*)-(low|medium|high|xhigh|max)$/.exec(model);
    const base = match ? match[1] : model;
    if (!grouped.has(base)) grouped.set(base, []);
    if (match) grouped.get(base).push(match[2]);
  }
  return [...grouped].map(([base, efforts]) => ({ base, efforts }));
}

export const AUTO_EFFORTS = ["medium", "high", "max"];
