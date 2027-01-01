// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
import "./i18n.js";
import { t } from "../../js/i18n.js";
import { appName, knownAppName } from "../../js/app-names.js";   // GUI5-T31c
import { acpStartHref, acpThreadHref } from "../../js/route.js";
// Pure view-model and one-use challenge/decision protocol for the «Aprobaciones» extension (SEC-T04).
// No DOM, no Preact, and no network calls: callers inject `post` so Node tests can run without fetch.

export const sessionUnavailableNotice = () => t("ext.approvals.session_unavailable");
export const expiredCodeNotice = () => t("ext.approvals.expired_code");

const KIND_INFO = {
  secret_send: {
    label: "ext.approvals.kind.secret_send",
    reason: "ext.approvals.reason.secret_send",
    approveLabel: "ext.approvals.approve_send",
    rejectLabel: "ext.approvals.reject",
  },
  osv_query: {
    label: "ext.approvals.kind.osv_query",
    reason: "ext.approvals.reason.osv_query",
    approveLabel: "ext.approvals.approve_send",
    rejectLabel: "ext.approvals.reject",
  },
  bundle_load: {
    label: "ext.approvals.kind.bundle_load",
    reason: "ext.approvals.reason.bundle_load",
    approveLabel: "ext.approvals.approve_send",
    rejectLabel: "ext.approvals.reject",
  },
  memory_trust: {
    label: "ext.approvals.kind.memory_trust",
    reason: "ext.approvals.reason.memory_trust",
    approveLabel: "ext.approvals.approve",
    rejectLabel: "ext.approvals.reject",
  },
  memory_delete: {
    label: "ext.approvals.kind.memory_delete",
    reason: "ext.approvals.reason.memory_delete",
    approveLabel: "ext.approvals.approve",
    rejectLabel: "ext.approvals.reject",
  },
  result_recover: {
    label: "ext.approvals.kind.result_recover",
    reason: "ext.approvals.reason.result_recover",
    approveLabel: "ext.approvals.approve",
    rejectLabel: "ext.approvals.reject",
  },
  group_authorize: {
    label: "ext.approvals.kind.group_authorize",
    reason: "ext.approvals.reason.group_authorize",
    approveLabel: "ext.approvals.approve",
    rejectLabel: "ext.approvals.reject",
  },
};

export const MEMORY_KINDS = Object.freeze(["memory_trust", "memory_delete"]);

// The title of a memory entry is data written by someone else: it is only ever used as text.
export function memoryEntryTitle(location) {
  const title = location && typeof location === "object" && !Array.isArray(location) ? location.title : "";
  const clean = typeof title === "string" ? title.trim() : "";
  return clean || t("ext.approvals.untitled_note");
}

// MEM-T02: a memory_trust that clashes with an entry the person confirmed carries both texts, already cut by the server.
// They are data written by someone else: only ever shown as text, and cut again here so a large answer cannot flood the card.
const clashReason = () => t("ext.approvals.clash_reason");
const CLASH_TITLE_MAX = 80;
const CLASH_BODY_MAX = 240;
const cutText = (value, max) => {
  const text = typeof value === "string" ? value.trim() : "";
  return text.length > max ? text.slice(0, max - 1).trimEnd() + "…" : text;
};
export function memoryClash(row) {
  const pair = row && typeof row === "object" ? row.conflict : null;
  if (!pair || typeof pair !== "object" || Array.isArray(pair)) return null;
  const side = (entry) => entry && typeof entry === "object" && !Array.isArray(entry)
    ? { title: cutText(entry.title, CLASH_TITLE_MAX) || t("ext.approvals.untitled_note"), body: cutText(entry.body, CLASH_BODY_MAX) }
    : null;
  const fresh = side(pair.new);
  const existing = side(pair.existing);
  return fresh && existing ? { new: fresh, existing } : null;
}

const SECRET_TYPE_LABELS = {
  private_key: "ext.approvals.secret.private_key",
  secret_key: "ext.approvals.secret.secret_key",
  bearer: "ext.approvals.secret.bearer",
  long_token: "ext.approvals.secret.long_token",
};

const LOCATION_LABELS = {
  new_session: "ext.approvals.location.new_session",
  planner: "ext.approvals.location.planner",
  planning: "ext.approvals.location.planner",
  executor: "ext.approvals.location.executor",
};

const MASK_MARKERS = /[*…•]/;

export const challengePath = (id) => "/gui/api/approvals/" + encodeURIComponent(id) + "/challenge";
export const decisionPath = (id) => "/gui/api/approvals/" + encodeURIComponent(id) + "/decision";

export function formatSecretTypes(secretTypes, kind) {
  const list = Array.isArray(secretTypes)
    ? secretTypes.map((item) => SECRET_TYPE_LABELS[item] ? t(SECRET_TYPE_LABELS[item]) : String(item || "").trim()).filter(Boolean)
    : [];
  if (list.length > 0) return list;
  if (kind === "result_recover") return [t("ext.approvals.recover.no_secrets")];
  if (kind === "osv_query") return [t("ext.approvals.kind.osv_query")];
  if (kind === "bundle_load") return [t("ext.approvals.kind.bundle_load")];
  return [t("ext.approvals.no_types")];
}

// GUI5-T51: «Copilot (gemini-3.8-flash)»: the app and its model, never `executor:copilot_cli`. «default» is no model.
const executorOf = (destination) => {
  const row = destination && typeof destination === "object" && !Array.isArray(destination) ? destination : {};
  const fromId = typeof row.model_id === "string" && row.model_id.startsWith("executor:") ? row.model_id.slice(9) : "";
  return String(row.executor || row.executor_id || fromId || "").trim();
};
// Only the form `{ model_id: "executor:<id>", model }` (what a held send names) reads «App (model)»; `{ executor_id, model }` keeps
// the «App · model» of the shared map (GUI5-T31c).
const modelIdOnly = (destination) => executorOf(destination) !== "" && !(destination.executor || destination.executor_id);
export function appDestination(destination) {
  const who = executorOf(destination);
  if (!who) return formatDestination(destination, "simple");
  const model = String(destination.model || "").trim();
  return appName(who) + (model && model !== "default" ? " (" + model + ")" : "");
}

// GUI5-T31c: in simple mode the destination names the app («Copilot · model»), never the executor id; advanced shows what it showed.
export function formatDestination(destination, mode = "advanced") {
  if (mode === "simple" && modelIdOnly(destination)) return appDestination(destination);
  if (typeof destination === "string") return (mode === "simple" && knownAppName(destination)) || destination.trim() || t("ext.approvals.no_destination");
  if (!destination || typeof destination !== "object" || Array.isArray(destination)) return t("ext.approvals.no_destination");
  if (destination.executor || destination.executor_id) {
    const who = destination.executor || destination.executor_id;
    const parts = [mode === "simple" ? appName(who) : who, destination.model].filter(Boolean);
    if (parts.length > 0) return parts.join(" · ");
  }
  if (destination.provider || destination.model) {
    const provider = destination.provider && mode === "simple" ? appName(destination.provider) : destination.provider;
    const parts = [provider, destination.model, destination.tier].filter(Boolean);
    if (parts.length > 0) return parts.join(" · ");
  }
  if (destination.host || destination.url) return String(destination.host || destination.url);
  const pairs = Object.entries(destination)
    .filter(([, value]) => value !== null && value !== undefined && String(value).trim() !== "")
    .map(([key, value]) => key + ": " + String(value));
  return pairs.length > 0 ? pairs.join(" · ") : t("ext.approvals.no_destination");
}

export function formatLocation(location) {
  if (typeof location === "string") {
    const clean = location.trim();
    return LOCATION_LABELS[clean] ? t(LOCATION_LABELS[clean]) : clean || t("ext.approvals.no_origin");
  }
  if (!location || typeof location !== "object" || Array.isArray(location)) return t("ext.approvals.no_origin");
  const parts = [];
  const runId = location.run || location.run_id;
  const stepId = location.step || location.step_id;
  if (runId) parts.push(t("ext.approvals.location.run", { id: runId }) + (stepId ? t("ext.approvals.location.step_suffix", { id: stepId }) : ""));
  else if (stepId) parts.push(t("ext.approvals.location.step", { id: stepId }));
  if (location.task || location.task_id) parts.push(t("ext.approvals.location.task", { id: location.task || location.task_id }));
  if (location.plan || location.plan_id) parts.push(t("ext.approvals.location.plan", { id: location.plan || location.plan_id }));
  if (location.bundle) parts.push(t("ext.approvals.location.bundle", { name: location.bundle }));
  const surface = location.surface || location.source;
  if (surface) parts.push(LOCATION_LABELS[surface] ? t(LOCATION_LABELS[surface]) : String(surface));
  if (parts.length > 0) return parts.join(" · ");
  const pairs = Object.entries(location)
    .filter(([, value]) => value !== null && value !== undefined && String(value).trim() !== "")
    .map(([key, value]) => key + ": " + String(value));
  return pairs.length > 0 ? pairs.join(" · ") : t("ext.approvals.no_origin");
}

// ORQ-T69: a recovered task result shows its task and attempt, where it came from, its executor and its summary.
// They are data: only ever shown as text, and the summary is cut again so a large answer cannot flood the card.
const RECOVER_SUMMARY_MAX = 160;
const plainObject = (value) => value && typeof value === "object" && !Array.isArray(value) ? value : {};
const cleanText = (value) => (typeof value === "string" || typeof value === "number" ? String(value).trim() : "");

export function recoveryDestination(destination) {
  const row = plainObject(destination);
  const id = cleanText(row.task_id);
  const attempt = cleanText(row.attempt);
  return id && attempt ? t("ext.approvals.recover.task_attempt", { id, attempt }) : formatDestination(destination);
}

export function recoveryOrigin(location) {
  const row = plainObject(location);
  const source = cleanText(row.source);
  const executor = cleanText(row.executor).replace(/^executor:/, "");
  const parts = [
    source ? t("ext.approvals.recover.source", { source }) : "",
    executor ? t("ext.approvals.recover.executor", { executor: appName(executor) }) : "",
    cutText(row.summary, RECOVER_SUMMARY_MAX),
  ].filter(Boolean);
  return parts.length > 0 ? parts.join(" · ") : t("ext.approvals.no_origin");
}

// ORQ-T70: authorizing a task group shows the group's title, its number of tasks, its revision and who asked.
// They are data written by someone else: only ever shown as text, and the title is cut again here.
const GROUP_TITLE_MAX = 120;
const groupCount = (location) => {
  const count = plainObject(location).tasks;
  return Number.isInteger(count) && count >= 0 ? count : null;
};

// GUI5-T31c: in simple mode the group id is never shown; a group without a title is «a task group».
export function groupTitle(location, destination, mode = "advanced") {
  return cutText(plainObject(location).title, GROUP_TITLE_MAX)
    || (mode === "simple" ? "" : cleanText(plainObject(destination).group_id))
    || t("ext.approvals.group.untitled");
}

export function groupReason(location) {
  const count = groupCount(location);
  if (count === 1) return t("ext.approvals.reason.group_authorize.one");
  if (count === 0) return t("ext.approvals.reason.group_authorize.none");
  if (count === null) return t("ext.approvals.reason.group_authorize.unknown");
  return t("ext.approvals.reason.group_authorize", { count });
}

export function groupDestination(destination, mode = "advanced", location = null) {
  const id = cleanText(plainObject(destination).group_id);
  if (id && mode === "simple") return cutText(plainObject(location).title, GROUP_TITLE_MAX) || t("ext.approvals.group.destination_simple");
  return id ? t("ext.approvals.group.destination", { id }) : formatDestination(destination);
}

export function groupOrigin(location) {
  const row = plainObject(location);
  const count = groupCount(location);
  const revision = cleanText(row.revision);
  const actor = cleanText(row.requested_by);
  const parts = [
    count === null ? "" : count === 1 ? t("ext.approvals.group.tasks_one") : t("ext.approvals.group.tasks", { count }),
    revision ? t("ext.approvals.group.revision", { revision }) : "",
    actor ? t("ext.approvals.group.requested_by", { actor }) : "",
  ].filter(Boolean);
  return parts.length > 0 ? parts.join(" · ") : t("ext.approvals.no_origin");
}

// GUI5-T51: «← Back» returns to the chat the person came from (the previous address of this GUI) or to «Pending». An address
// that is empty, or is an approvals view itself, is no place to go back to.
export function backAction(previousHash) {
  const hash = typeof previousHash === "string" ? previousHash.trim() : "";
  return hash && hash !== "#" && !/^#\/?approvals(?:\/|$)/.test(hash) ? "history" : "pending";
}

// SEC-T22: a message held in a live conversation, or in the first message of a new one (`location.source` is "acp"). Without `agent` it
// is Codex ACP; the name of an own agent comes from the server (`agent_name`) and is data: only ever text, and cut here. An agent that
// was removed has no name. `null` for any other approval.
const LIVE_NAME_MAX = 60;
function liveMessage(item, mode) {
  const location = plainObject(item && item.location);
  if (location.source !== "acp") return null;
  const [agent, conversation, bundle] = [location.agent, location.conversation, location.bundle].map(cleanText);
  const name = agent ? cutText(item.agent_name, LIVE_NAME_MAX) : "";
  return {
    app: agent ? name || t("app.name.unknown") : appName("codex_acp"),
    destination: mode === "simple" || !agent ? "" : [name, agent].filter(Boolean).join(" · "),
    origin: conversation ? t("ext.approvals.location.conversation", { id: conversation }) : formatLocation({ bundle }),
    chat: conversation ? { title: t("ext.approvals.live.title"), href: acpThreadHref(conversation, agent) }
      : bundle ? { title: t("ext.approvals.live.title_new"), href: acpStartHref(bundle, agent) } : null,
  };
}

// GUI5-T51: the chat of an approval, by the task it names: found in the list of launches, or by the chat a review belongs to
// (`<chat>-review-N`). Its title is data: only ever text. `null` when the list has no such chat.
export function chatFor(item, launches) {
  const location = plainObject(item && item.location);
  const taskId = cleanText(location.task_id || location.task);
  if (!taskId || !Array.isArray(launches)) return null;
  const byId = new Map(launches.filter((row) => row && typeof row.task_id === "string").map((row) => [row.task_id, row]));
  const parentId = taskId.replace(/-review-\d+(?:-\d+)?$/, "");
  const found = byId.get(taskId) || (parentId !== taskId ? byId.get(parentId) : null);
  const title = found ? cutText(found.title, 120) : "";
  return found && title ? { taskId: found.task_id, title, href: "#new/exec/" + encodeURIComponent(found.task_id) } : null;
}

const isReview = (item) => /-review-\d+(?:-\d+)?$/.test(cleanText(plainObject(item && item.location).task_id));
const SAMPLE_KINDS = ["long_token", "private_key", "secret_key", "bearer"];

// «long_token: SIT…dex; long_token: abc…xyz» → { long_token: 2 }. Only the kinds and how many samples there are.
function foundKinds(row) {
  const counts = {};
  const samples = typeof row.masked_sample === "string" ? row.masked_sample.split("; ") : [];
  let entries = 0;
  for (const entry of samples) {
    const at = entry.indexOf(": ");
    if (at <= 0) continue;
    const kind = entry.slice(0, at).trim();
    counts[kind] = (counts[kind] || 0) + 1;
    entries += 1;
  }
  if (entries === 0 && Array.isArray(row.secret_types)) {
    for (const kind of row.secret_types) counts[String(kind)] = (counts[String(kind)] || 0) + 1;
    entries = row.secret_types.length;
  }
  return { counts, entries };
}

// GUI5-T51: what is going to whom, why it stopped, the risk and how to decide, in plain words. The sample holds three findings
// at most, so three or more are said as «at least».
function plainRisk(row, chat, live) {
  const appFull = appDestination(row.destination);
  const appOnly = live ? live.app : executorOf(row.destination) ? appName(executorOf(row.destination)) : appFull;
  const what = live ? t("ext.approvals.plain.what_live", { app: live.app }) : chat
    ? t(isReview(row) ? "ext.approvals.plain.what_review" : "ext.approvals.plain.what_work", { app: appFull, title: chat.title })
    : t("ext.approvals.plain.what_generic", { app: appFull });
  const { counts, entries } = foundKinds(row);
  const parts = Object.keys(counts).map((kind) => {
    const known = SAMPLE_KINDS.includes(kind) ? kind : "other";
    return t("ext.approvals.plain.found." + known + (counts[kind] === 1 ? ".one" : ".many"), { count: counts[kind] });
  });
  const found = parts.length === 0 ? t("ext.approvals.plain.found.other.many", { count: "" }).trim() : parts.join(", ");
  return {
    what,
    why: t(entries === 1 ? "ext.approvals.plain.why_one" : "ext.approvals.plain.why", { found: entries >= 3 ? t("ext.approvals.plain.at_least", { found }) : found }),
    risk: t("ext.approvals.plain.risk", { app: appOnly }),
    decide: t("ext.approvals.plain.decide"),
    hint: row.looks_like_project_file === true ? t("ext.approvals.plain.hint") : "",
  };
}

// Never display an unmasked string, even if malformed data arrives.
export function safeMaskedSample(sample) {
  if (typeof sample !== "string" || !sample.trim()) return t("ext.approvals.no_sample");
  const text = sample.trim();
  if (!MASK_MARKERS.test(text)) return t("ext.approvals.unmasked_sample");
  return text.length > 160 ? text.slice(0, 159) + "…" : text;
}

export function describeApproval(item, mode = "advanced", context = {}) {
  const row = item && typeof item === "object" ? item : {};
  const kind = String(row.kind || "secret_send");
  const live = kind === "secret_send" ? liveMessage(row, mode) : null;   // SEC-T22
  const chat = live ? live.chat : chatFor(row, context && context.launches);
  const info = KIND_INFO[kind] || {
    label: kind,
    reason: "ext.approvals.reason.unknown",
    approveLabel: "ext.approvals.approve_send",
    rejectLabel: "ext.approvals.reject",
  };
  const group = kind === "group_authorize";
  const types = group ? [t("ext.approvals.group.nothing_sent")] : formatSecretTypes(row.secret_types, kind);
  const memory = MEMORY_KINDS.includes(kind);
  const recovery = kind === "result_recover";
  const conflict = kind === "memory_trust" ? memoryClash(row) : null;
  const title = group ? t(info.label, { title: groupTitle(row.location, row.destination, mode) })
    : info.label.startsWith("ext.approvals.") ? t(info.label) : info.label;
  // GUI5-T51: in simple mode a task is the title of its chat, never its id.
  const taskBound = mode === "simple" && cleanText(plainObject(row.location).task_id || plainObject(row.location).task) !== "";
  const origin = recovery ? recoveryOrigin(row.location) : group ? groupOrigin(row.location)
    : live ? (mode === "simple" && live.chat ? live.chat.title : live.origin) : formatLocation(row.location);
  return {
    chat,
    plain: kind === "secret_send" ? plainRisk(row, chat, live) : null,
    live: live ? live.app : "",
    memory,
    conflict,
    entryTitle: memory ? memoryEntryTitle(row.location) : "",
    id: String(row.id || ""),
    kind,
    title,
    reason: conflict ? clashReason() : group ? groupReason(row.location) : t(info.reason),
    destination: recovery ? recoveryDestination(row.destination)
      : group ? groupDestination(row.destination, mode, row.location)
      : live && mode === "simple" ? live.app : (live && live.destination) || formatDestination(row.destination, mode),
    location: taskBound && !recovery && !group ? (chat ? chat.title : t("ext.approvals.location.chat_unknown")) : origin,
    types,
    typesText: types.join(", "),
    // ORQ-T69: a recovered task result sends no secret, so its card has no masked-sample row; nor does a group (ORQ-T70).
    showSample: !recovery && !group,
    maskedSample: safeMaskedSample(row.masked_sample),
    createdAt: typeof row.created_at === "string" ? row.created_at : "",
    sha256: typeof row.sha256 === "string" ? row.sha256 : "",
    state: String(row.state || "pending"),
    approveLabel: t(info.approveLabel),
    rejectLabel: t(info.rejectLabel),
  };
}

// GUI5-T51: one row of «Decided recently»: what and to whom, the decision, whether it was used, the masked sample, the chat.
export function describeRecent(row, mode = "simple", context = {}) {
  const item = row && typeof row === "object" ? row : {};
  const view = describeApproval(item, mode, context);
  const approved = item.state === "approved";
  return {
    id: view.id,
    what: view.live ? t("ext.approvals.recent.what_live", { app: view.live }) : view.kind === "secret_send" && view.chat
      ? t("ext.approvals.recent.what_chat", { title: view.chat.title, app: formatDestination(item.destination, "simple") })
      : view.title + " · " + view.destination,
    decision: t(approved ? "ext.approvals.recent.approved" : "ext.approvals.recent.rejected"),
    approved,
    decidedAt: typeof item.decided_at === "string" ? item.decided_at : "",
    used: approved ? t(item.consumed ? "ext.approvals.recent.used" : "ext.approvals.recent.not_used") : "",
    sample: view.showSample ? view.maskedSample : "",
    chat: view.chat,
  };
}

export function orderApprovals(items, selectedId = null) {
  const list = (Array.isArray(items) ? items : []).filter((item) => item && item.id);
  if (!selectedId) return list;
  const hit = list.find((item) => item.id === selectedId);
  if (!hit) return list;
  return [hit, ...list.filter((item) => item.id !== selectedId)];
}

export function hasSelectedApproval(items, selectedId) {
  if (!selectedId) return true;
  return (Array.isArray(items) ? items : []).some((item) => item && item.id === selectedId);
}

export function isSessionUnavailableError(error) {
  if (!error || typeof error !== "object") return false;
  if (error.code === "approval_session_unavailable") return true;
  const details = error.details && typeof error.details === "object" ? error.details : {};
  return details.reason === "approval_session_unavailable" || details.cause === "missing_or_invalid_session";
}

export function isExpiredChallengeError(error) {
  if (!error || typeof error !== "object") return false;
  if (error.code === "invalid_or_expired_code") return true;
  const details = error.details && typeof error.details === "object" ? error.details : {};
  return details.cause === "invalid_or_expired_code";
}

export function approvalErrorInfo(error) {
  if (isSessionUnavailableError(error)) {
    return { sessionUnavailable: true, retryable: false, stale: false, message: sessionUnavailableNotice() };
  }
  if (isExpiredChallengeError(error)) {
    return { sessionUnavailable: false, retryable: true, stale: false, message: expiredCodeNotice() };
  }
  const details = error && error.details && typeof error.details === "object" ? error.details : {};
  if (details.reason === "group_changed") {
    // ORQ-T70: the group changed after the request, so the click did not authorize it.
    return { sessionUnavailable: false, retryable: false, stale: true, message: t("ext.approvals.group.changed") };
  }
  if (details.reason === "already_decided" || (error && error.status === 404)) {
    return {
      sessionUnavailable: false,
      retryable: false,
      stale: true,
      message: t("ext.approvals.already_decided"),
    };
  }
  if (error && error.status === 409 && error.code === "invalid_state") {
    return {
      sessionUnavailable: false,
      retryable: false,
      stale: true,
      message: error.message || t("ext.approvals.not_pending"),
    };
  }
  return {
    sessionUnavailable: false,
    retryable: false,
    stale: false,
    message: (error && error.message) || t("ext.approvals.action_failed"),
  };
}

export async function submitApprovalDecision({ item, decision, post, riskAck = false }) {
  if (decision !== "approve" && decision !== "reject") {
    throw new Error("Decision must be approve or reject");
  }
  if (!item || !item.id) throw new Error("Missing approval id");
  if (typeof post !== "function") throw new Error("Missing post function");
  try {
    const challenge = await post(challengePath(item.id), {});
    if (!challenge || typeof challenge.code !== "string" || !challenge.code) {
      return {
        ok: false,
        sessionUnavailable: false,
        retryable: true,
        stale: false,
        message: t("ext.approvals.code_missing"),
      };
    }
    if (item.sha256 && challenge.sha256 && challenge.sha256 !== item.sha256) {
      return {
        ok: false,
        sessionUnavailable: false,
        retryable: false,
        stale: true,
        message: t("ext.approvals.content_changed"),
      };
    }
    const body = { code: challenge.code, decision };
    if (item.kind === "bundle_load" && decision === "approve") body.risk_ack = riskAck === true;
    const result = await post(decisionPath(item.id), body);
    return { ok: true, result };
  } catch (failure) {
    return { ok: false, ...approvalErrorInfo(failure) };
  }
}
