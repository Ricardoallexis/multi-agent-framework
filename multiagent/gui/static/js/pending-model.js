// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
import { t } from "./i18n.js";
// Pure helpers for the pending inbox: ordering, counting and notification candidates.
import { PENDING_TYPES } from "./extensions.js";
import { JOB_LABELS } from "./job-state.js";

export function sortPending(items) {
  return [...(Array.isArray(items) ? items : [])].sort((a, b) => {
    const left = Date.parse(a?.since || "");
    const right = Date.parse(b?.since || "");
    const leftTime = Number.isNaN(left) ? Number.POSITIVE_INFINITY : left;
    const rightTime = Number.isNaN(right) ? Number.POSITIVE_INFINITY : right;
    return leftTime - rightTime || String(a?.id || "").localeCompare(String(b?.id || ""));
  });
}

// UX-T03: the order of «Pendientes» in simple mode, most urgent first: approvals; then runs and tasks that wait for the
// person; usage limits; team and plan proposals; content alerts last (type "alert", see openAlertItems). Within a type
// the oldest comes first (sortPending). A type this list does not know goes last.
export const URGENCY = ["approval", "run", "task", "continuity", "team", "plan", "alert"];
const urgencyRank = (item) => {
  const rank = URGENCY.indexOf(item && item.type);
  return rank < 0 ? URGENCY.length : rank;
};

export function urgencyOrder(items) {
  return sortPending(items).sort((a, b) => urgencyRank(a) - urgencyRank(b));   // a stable sort keeps the age order
}

// The types to filter by (as chips), in the urgency order; none when the list has a single type.
export function filterTypes(items) {
  const types = [...new Set(urgencyOrder(items).map((item) => item && item.type).filter((type) => typeof type === "string" && type))];
  return types.length > 1 ? types : [];
}

// The API keeps its codes; both modes use local words for approval and run waits.
const REASON_KEYS = {
  review: "pending.review", credits_exhausted: "pending.credits_exhausted",
  human_review: "pending.reason.human_review", team_proposed: "pending.reason.team_proposed",
  plan_proposed: "pending.reason.plan_proposed", usage_limit: "pending.reason.usage_limit",
  user_decision: "task_waiting.awaiting_you", alert_open: "pending.reason.alert_open",
  running: "pending.reason.running", queued: "pending.reason.queued",
};
const APPROVAL_REASON_KEYS = Object.fromEntries(["secret_send", "osv_query", "bundle_load", "memory_trust", "memory_conflict",
  "memory_delete", "result_recover", "group_authorize"].map((kind) => [kind, "pending.reason.approval." + kind]));
const RUN_REASON_KEYS = Object.fromEntries(["secret_review", "tool_approval", "execute_step", "research", "review",
  "approval_pending", "recovery", "reconcile", "budget_exhausted", "escalation_approval", "limit_reached",
  "content_review", "user_message", "budget_cut_approval", "egress_review", "function_review", "function_failure"
].map((code) => [code, "pending.reason.run." + code]));
const SIMPLE_FALLBACK_KEYS = { approval: "pending.reason.approval_unknown", run: "pending.reason.run_waiting" };

export function reasonText(item, simple = false) {
  const reason = item && typeof item.reason === "string" ? item.reason : "";
  const code = item && typeof item.reason_code === "string" && item.reason_code ? item.reason_code : reason;
  const type = item && item.type;
  const known = type === "approval" ? APPROVAL_REASON_KEYS : type === "run" ? RUN_REASON_KEYS : null;
  // UX-T39: a run that waits starts with the words that every list has for its state (job-state.js), and then says what it waits
  // for; «review» would only say the same again.
  if (type === "run" && Object.hasOwn(JOB_LABELS, item.job_state)) {
    const state = JOB_LABELS[item.job_state].text;
    return Object.hasOwn(known, code) && code !== "review" ? `${state} · ${t(known[code])}` : state;
  }
  if (known && Object.hasOwn(known, code)) return t(known[code]);
  if (Object.hasOwn(REASON_KEYS, code)) return t(REASON_KEYS[code]);
  if (!Object.hasOwn(SIMPLE_FALLBACK_KEYS, type)) return reason;
  return t(SIMPLE_FALLBACK_KEYS[type]);
}

// The tooltip of a reason in advanced mode: a code the GUI has no words for, or the server's sentence of the two approvals
// that say more than the GUI does (which app, how many tasks).
export function reasonCodeTitle(item) {
  const code = item?.reason_code || item?.reason || "";
  if (item?.type === "approval" && ["result_recover", "group_authorize"].includes(code)) return item.reason || null;
  const known = item?.type === "approval" ? APPROVAL_REASON_KEYS : item?.type === "run" ? RUN_REASON_KEYS : null;
  return known && code && !Object.hasOwn(known, code) && !Object.hasOwn(REASON_KEYS, code) ? code : null;
}

// UX-T03: the title of a row. In simple mode a proposed team version reads «Team cafe purchasing, version 1»: services.teams
// gives no visible name for a bundle, so the name is its id with "__" and "_" as spaces. Advanced mode keeps the server's
// title, except for approvals, whose title is worded here with the same facts.
// Any other row shows its `subject` (its own readable name); without one it says what it is («Untitled run»), never an id.
// An item from a server without `subject` keeps its title unless that title is its id.
const UNTITLED_KEYS = { approval: "pending.untitled.approval", run: "pending.untitled.run", task: "pending.untitled.task",
  continuity: "pending.untitled.task", team: "pending.untitled.team", plan: "pending.untitled.plan",
  alert: "pending.untitled.alert" };
const untitled = (type) => t(Object.hasOwn(UNTITLED_KEYS, type) ? UNTITLED_KEYS[type] : "pending.item");

export function itemTitle(item, simple = false) {
  const title = item && typeof item.title === "string" ? item.title : "";
  if (!simple && item?.type === "approval") {
    const code = item.reason_code || item.reason;
    const subject = typeof item.subject === "string" ? item.subject.trim() : "";
    if (["memory_trust", "memory_conflict", "memory_delete"].includes(code))
      return subject ? t("pending.title.project_note", { subject }) : t("pending.title.project_note_plain");
    if (code === "group_authorize") return subject ? t("pending.title.group", { subject }) : t("pending.title.group_plain");
    if (code === "result_recover") {
      const [, task, attempt] = /: (.+), attempt (\d+)$/.exec(title) || [];
      return task ? t("pending.title.result_recover_of", { task, attempt }) : t("pending.title.result_recover");
    }
    return t("pending.untitled.approval");
  }
  if (!simple || !item) return title;
  const version = item.version === null || item.version === undefined || item.version === "" ? null : item.version;
  const bundle = item.type === "team" && typeof item.bundle === "string" ? item.bundle : "";
  const name = bundle.replace(/_+/g, " ").replace(/\s+/g, " ").trim();
  if (name && version !== null) return t("pending.team_title", { name, version });
  const subject = typeof item.subject === "string" ? item.subject.trim() : "";
  if (subject) return subject;
  if (Object.hasOwn(item, "subject")) return untitled(item.type);
  const ownId = String(item.id || "").replace(/^[^:]*:/, "");
  return title.trim() && title !== ownId ? title : untitled(item.type);
}

// UX-T03: the content alerts that wait for a person (state "open"), as rows of the simple list, from the answer of the
// alerts API that pending.js reads (the system's latest alerts); `base` is the hash of their view. A quarantine let the
// work go on, so it waits for nobody. The source's label is data and only ever shown as text.
export function openAlertItems(answer, base) {
  const alerts = answer && Array.isArray(answer.alerts) ? answer.alerts : [];
  return alerts.filter((alert) => alert && alert.state === "open").map((alert) => {
    const label = alert.source && typeof alert.source.label === "string" ? alert.source.label.trim() : "";
    const runId = typeof alert.run_id === "string" ? alert.run_id : "";
    return { id: "alert:" + String(alert.id), type: "alert", title: label, subject: label || null,
      reason: "", reason_code: "alert_open", since: typeof alert.ts === "string" && alert.ts ? alert.ts : null,
      href: base + (runId ? "/" + encodeURIComponent(runId) : "") };
  });
}

export function countPending(items) {
  return Array.isArray(items) ? items.length : 0;
}

export function pendingIds(items) {
  return (Array.isArray(items) ? items : [])
    .filter((item) => item && typeof item.id === "string")
    .map((item) => item.type === "run" && item.attempt != null
      ? `${item.id}:${item.reason_code || item.reason || ""}:${item.attempt}` : item.id);
}

export function newlyPending(items, seenIds, enabled, permission) {
  if (!enabled || permission !== "granted" || !Array.isArray(seenIds)) return [];
  const seen = new Set(seenIds);
  return (Array.isArray(items) ? items : [])
    .filter((item) => item && typeof item.id === "string" && !seen.has(pendingIds([item])[0]));
}

// GUI3-T05: «Pendientes» is one screen (#pending) with a tab for the whole list and one per view registered with group "pending".
export const PENDING_SECTION = "pending";
export const ALL_TAB = "all";
const VISIBLE_MS = 5000;
const HIDDEN_MS = 30000;

// How many items of each type the API gave: { approval: 2, task: 1 }.
export function countsByType(items) {
  const counts = {};
  for (const item of Array.isArray(items) ? items : []) {
    if (item && typeof item.type === "string") counts[item.type] = (counts[item.type] || 0) + 1;
  }
  return counts;
}

// The tabs, from what is registered: «Todo» first, then each pending view in its order. A view without a pendingType has no
// count (the API does not count it). `counts` is null until the first answer, so no tab claims a number before it is known.
export function pendingTabs(views, items, loaded = true) {
  const counts = loaded ? countsByType(items) : null;
  const tabs = [{ id: ALL_TAB, label: t("pending.all"), ...(counts ? { count: countPending(items) } : {}) }];
  for (const view of Array.isArray(views) ? views : []) {
    if (!view || view.group !== "pending") continue;
    const tab = { id: view.id, label: view.label };
    if (counts && PENDING_TYPES.includes(view.pendingType)) tab.count = counts[view.pendingType] || 0;
    tabs.push(tab);
  }
  return tabs;
}

// The route behind a tab: «Todo» is #pending; a view is its own hash, so the old addresses keep working.
export const tabRoute = (tabId) => (tabId === ALL_TAB ? [PENDING_SECTION, null] : [tabId, null]);
export function tabHash(tabId, id) {
  if (tabId === ALL_TAB) return "#" + PENDING_SECTION;
  return "#" + tabId + (id ? "/" + encodeURIComponent(id) : "");
}

// Which tab a route selects; null when the route is not part of «Pendientes».
export function routeTab(route, tabs) {
  const section = route && route.section;
  if (section === PENDING_SECTION) return ALL_TAB;
  return (Array.isArray(tabs) ? tabs : []).some((tab) => tab.id === section && tab.id !== ALL_TAB) ? section : null;
}

// One poller for the whole page (the sidebar row and the «Todo» tab read it). `load()` answers { answer, background, policy };
// `onNew(items, seenIds)` is told of every later answer; the timer, the clock of visibility and the visibility listener are
// parameters, so this runs without a page. It polls while someone is subscribed: 5 s visible, 30 s hidden.
// UX-T03: `updatedAt` is when the list was last read (`now()`, ms); a failed read keeps the time of the last good one.
export function createPendingStore({ load, setTimer, clearTimer, isHidden, watchVisibility, onNew, now = () => Date.now() }) {
  const listeners = new Set();
  let state = { items: [], background: [], policy: { enabled: false, reason: "" }, loading: true, error: null, updatedAt: null };
  let timer = null;
  let busy = false;
  let seen = null;
  let stopWatching = null;
  let polls = 0;

  const publish = (next) => {
    state = next;
    for (const listener of [...listeners]) listener(state);
  };
  const refresh = async () => {
    if (busy || !listeners.size) return;
    busy = true;
    polls += 1;
    try {
      const { answer, background, policy } = await load();
      const items = sortPending(answer && answer.items);
      if (seen !== null && onNew) onNew(items, seen);
      seen = pendingIds(items);
      publish({ items, background: sortPending(background && background.items), policy, loading: false, error: null,
        updatedAt: now() });
    } catch (error) {
      publish({ ...state, loading: false, error });
    } finally {
      busy = false;
    }
  };
  const schedule = () => {
    if (timer !== null) clearTimer(timer);
    timer = setTimer(refresh, isHidden() ? HIDDEN_MS : VISIBLE_MS);
  };
  const start = () => {
    stopWatching = watchVisibility ? watchVisibility(() => { schedule(); if (!isHidden()) refresh(); }) : null;
    refresh();
    schedule();
  };
  const stop = () => {
    if (timer !== null) clearTimer(timer);
    timer = null;
    if (stopWatching) stopWatching();
    stopWatching = null;
    seen = null;
  };
  return {
    get: () => state,
    refresh,
    polls: () => polls,
    subscribe(listener) {
      listeners.add(listener);
      if (listeners.size === 1) start();
      return () => {
        listeners.delete(listener);
        if (!listeners.size) stop();
      };
    },
  };
}
