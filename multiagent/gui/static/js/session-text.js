// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Texts and formatters of the sessions screen. The server sends codes and facts; the wording lives here.
import { legacyInfo } from "./ui/labels.js";
import { t, currentLanguage } from "./i18n.js";
import { APP_NAMES } from "./app-names.js";

export const SOURCES = [
  { id: "claude", label: APP_NAMES.claude },
  { id: "codex", label: APP_NAMES.codex },
  { id: "copilot", label: APP_NAMES.copilot },
  { id: "antigravity", label: APP_NAMES.antigravity },
  { id: "framework", label: "Framework" },
];

export const SURFACES = [
  { id: "desktop", get label() { return t("sessions.desktop"); } },
  { id: "cli", get label() { return t("sessions.cli"); } },
  { id: "framework", label: "Framework" },
  { id: "unknown", get label() { return t("sessions.unknown_surface"); } },
];

const label = (list, id, fallback) => (list.find((entry) => entry.id === id) || { label: fallback || String(id) }).label;

export const sourceLabel = (id) => label(SOURCES, id);
export const surfaceLabel = (id) => label(SURFACES, id);
// The words of the statuses live in ui/labels.js (the single label map); this is its {label, tone, help} view.
export const statusInfo = (id) => legacyInfo("session", id);

// The prompts the framework writes for an app (executors/*.py). The app keeps the first one as the title of the chat, but a
// person never wrote it. Same rules as services/session_titles.py; both run against tests/fixtures/internal_prompts.json.
// GUI5-T48: Codex also opens a chat with `<environment_context>`, a block of its own; simple mode hides it (simpleItems).
export const ENVIRONMENT_CONTEXT = "<environment_context>";
export const INTERNAL_PROMPT_STARTS = [
  "Read maf-prompt-",
  "You are executing one task for the multi-agent framework",
  "You are running one task of a multi-agent framework",
  ENVIRONMENT_CONTEXT,
];
const LINE_BREAK = /\r\n|[\n\r\v\f\u001c-\u001e\u0085\u2028\u2029]/;

export function isInternalPrompt(text) {
  return typeof text === "string" && INTERNAL_PROMPT_STARTS.some((start) => text.trimStart().startsWith(start));
}

// First non-empty line, spaces joined, cut on a word boundary at `limit` characters plus an ellipsis.
export function shortTitle(text, limit = 60) {
  if (typeof text !== "string") return "";
  const line = text.split(LINE_BREAK).map((part) => part.trim().split(/\s+/).join(" ")).find((part) => part) || "";
  if (line.length <= limit) return line;
  let head = line.slice(0, limit);
  if (!/\s/.test(line[limit]) && head.includes(" ")) head = head.slice(0, head.lastIndexOf(" "));
  return head.replace(/[ ,;:.-]+$/, "") + "…";
}

// The name of the last folder of a path (either kind of slash); the full path stays in a tooltip.
export function folderName(path) {
  const parts = String(path || "").split(/[\\/]+/).filter(Boolean);
  return parts.length ? parts[parts.length - 1] : "";
}

// A subagent has no title of its own: it is named after its id ("agent-xxxx"); the others show the start of theirs.
// A chat that holds a prompt of the framework as its title is named for what it is (GUI5-T31a).
export function sessionTitle(session) {
  if (session.title_internal || isInternalPrompt(session.title)) return t("sessions.framework_task");
  if (session.title) return session.title;
  const native = String(session.native_id || session.id);
  if (session.parent_id) return t("sessions.subagent") + " " + native.slice(native.lastIndexOf(":") + 1);
  return t("sessions.no_title") + native.slice(0, 8) + ")";
}

const number = (value) => value.toLocaleString(currentLanguage());
const known = (value) => typeof value === "number" && Number.isFinite(value);
const percent = (value) => (value * 100).toLocaleString(currentLanguage(), { maximumFractionDigits: 2 }) + "%";

export function contextEventText(type, payload = {}) {
  if (!payload || typeof payload !== "object") payload = {};
  const step = typeof payload.step_id === "string" && payload.step_id ? t("sessions.step") + payload.step_id + t("sessions.step_end") : "";
  if (type === "context_warning") {
    const facts = [t("sessions.context_warning"), step];
    if (known(payload.ratio)) facts.push(t("sessions.measured_fraction") + percent(payload.ratio));
    if (known(payload.warning_at)) facts.push(t("sessions.warning_at") + percent(payload.warning_at));
    if (known(payload.threshold)) facts.push(t("sessions.compaction_threshold") + percent(payload.threshold));
    return facts.filter(Boolean).join(" · ");
  }
  if (type === "context_compacted") {
    const facts = [t("sessions.context_compacted"), step];
    if (known(payload.tokens_before)) facts.push(t("sessions.before") + number(payload.tokens_before) + " tokens");
    if (known(payload.tokens_after)) facts.push(t("sessions.after") + number(payload.tokens_after) + " tokens");
    if (typeof payload.summary_ref === "string" && payload.summary_ref) facts.push(t("sessions.snapshot") + payload.summary_ref);
    return facts.filter(Boolean).join(" · ");
  }
  return null;
}

// {input, output, cache_read, cache_write, total?} or null (unknown: never shown as 0).
export function tokensText(tokens, { brief = false } = {}) {
  if (!tokens) return t("sessions.unknown");
  const parts = [];
  if (known(tokens.input)) parts.push(t("sessions.input") + number(tokens.input));
  if (known(tokens.output)) parts.push(t("sessions.output") + number(tokens.output));
  if (!brief) {
    if (known(tokens.cache_read)) parts.push(t("sessions.cache_read") + number(tokens.cache_read));
    if (known(tokens.cache_write)) parts.push(t("sessions.cache_write") + number(tokens.cache_write));
  }
  if (known(tokens.total) && !parts.length) parts.push(t("sessions.total") + number(tokens.total));
  return parts.length ? parts.join(" · ") : t("sessions.unknown");
}

export const modelsText = (models) => (models && models.length ? models.join(", ") : t("sessions.not_reported"));

export function relativeTime(value, now = Date.now()) {
  if (!value) return "—";
  const then = new Date(value).getTime();
  if (Number.isNaN(then)) return String(value);
  const seconds = (then - now) / 1000;
  const abs = Math.abs(seconds);
  if (abs < 45) return t("sessions.just_now");
  const units = [["minute", 60, 60], ["hour", 3600, 24], ["day", 86400, 30], ["month", 2592000, 12], ["year", 31536000, Infinity]];
  let size = 60;
  let unit = "minute";
  for (const [name, perUnit, limit] of units) {
    unit = name;
    size = perUnit;
    if (abs / perUnit < limit) break;
  }
  const amount = Math.round(seconds / size);
  const relative = typeof Intl !== "undefined" && Intl.RelativeTimeFormat
    ? new Intl.RelativeTimeFormat(currentLanguage(), { numeric: "auto" }) : null;
  return relative ? relative.format(amount, unit) : t("sessions.ago", { amount: Math.abs(amount), unit });
}

// Simple mode (GUI5-T31a): the facts of the header a person needs, with no id, model, tokens or surface.
export function simpleHeader(summary, now = Date.now()) {
  return {
    title: sessionTitle(summary),
    status: summary.status,
    app: sourceLabel(summary.source),
    folder: folderName(summary.cwd),
    folder_path: summary.cwd || "",
    updated: relativeTime(summary.updated_at, now),
  };
}

// Simple mode: the conversation only. System notes, token usage, subagent and compaction records, and unknown records
// are hidden and counted (`hidden`); a message without text is dropped; the framework prompt is marked to show folded.
// GUI5-T48: a user message that opens with `<environment_context>` is the app's own block, never the person's: it is hidden and counted.
const HIDDEN_IN_SIMPLE = new Set(["system", "usage", "subagent", "compaction"]);
const KNOWN_KINDS = new Set(["user_message", "assistant_message", "reasoning_omitted", "tool_call", "tool_result",
  "system", "subagent", "compaction", "usage"]);

export function simpleItems(items) {
  const shown = [];
  let hidden = 0;
  for (const item of items || []) {
    if (HIDDEN_IN_SIMPLE.has(item.kind) || !KNOWN_KINDS.has(item.kind)) { hidden += 1; continue; }
    if ((item.kind === "user_message" || item.kind === "assistant_message") && !item.text) continue;
    if (item.kind === "user_message" && typeof item.text === "string" && item.text.trimStart().startsWith(ENVIRONMENT_CONTEXT)) { hidden += 1; continue; }
    shown.push(item.kind === "user_message" && isInternalPrompt(item.text) ? { ...item, internal_prompt: true } : item);
  }
  return { items: shown, hidden };
}

// Advanced mode shows every record as it always did.
export const advancedItems = (items) => items;

const KIND = {
  user_message: "sessions.user",
  assistant_message: "sessions.assistant",
  reasoning_omitted: "sessions.reasoning_omitted",
  tool_call: "sessions.tool",
  tool_result: "sessions.tool_result",
  system: "sessions.system",
  subagent: "sessions.subagent",
  compaction: "sessions.compaction",
  usage: "sessions.token_usage",
  unknown: "sessions.unknown_record",
};
export const kindLabel = (kind) => t(KIND[kind] || KIND.unknown);

const WARNINGS = {
  no_allowed_roots: () => t("sessions.no_roots"),
  source_unavailable: (rest) => t("sessions.source_unavailable") + (rest ? " (" + rest + ")" : "") + t("sessions.other_sources"),
  cursor_reset: () => t("sessions.cursor_reset"),
  broken_json_lines: (rest) => t("sessions.broken_lines") + rest + ".",
  oversized_lines_skipped: (rest) => t("sessions.oversized_lines") + rest + ".",
  unknown_record_types: (rest) => t("sessions.unknown_types") + rest + ".",
  session_file_unavailable: () => t("sessions.file_unavailable"),
  no_local_history: () => t("sessions.no_history"),
};

// The reader sends "<code>: <detail>" or just "<code>".
export function warningText(warning) {
  const text = String(warning);
  const split = text.indexOf(":");
  const code = split < 0 ? text : text.slice(0, split);
  const rest = split < 0 ? "" : text.slice(split + 1).trim();
  const describe = WARNINGS[code];
  return describe ? describe(rest) : text;
}

export const ROOTS_HELP = {
  get title() { return t("sessions.roots_title"); },
  get privacy() { return t("sessions.roots_privacy"); },
  get project() { return t("sessions.roots_project"); },
  // SES-T06: folded under «Details for administrators»; a { title, hint, more } entry for <Help>, then the steps and the example.
  get admin() { return { title: t("sessions.roots_admin"), hint: t("sessions.roots_admin_hint"), more: [t("sessions.roots_admin_more")] }; },
  get steps() { return [t("sessions.roots_step_1"), t("sessions.roots_step_2")]; },
  get example() { return t("sessions.roots_example"); },
};
