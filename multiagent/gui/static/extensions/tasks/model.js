// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// The tasks view's rules (GUI5-T32) and its calls to the routes of ORQ-T68 (multiagent/gui/tasks_api.py):
//   GET  /gui/api/task-groups?folder_id=|project_id=   groups with counts and label, most recent activity first
//   GET  /gui/api/tasks?group_id=                      the tasks of a group
//   GET  /gui/api/tasks/{id}                            one task with its latest result and its reviews (oldest first)
//   POST /gui/api/tasks/{id}/review                     { action, expected_revision, cause } — the person's decision
// The rules are pure functions (no DOM, no Preact), so Node tests run them. Nothing here sends a review by itself: the
// view calls sendReview only from the person's «Yes, approve» or «Send».
import { apiGet, apiPost } from "../../js/api.js";
import { t } from "../../js/i18n.js";
import { execThreadHref, routeHref } from "../../js/route.js";
import { fmtDate } from "../../js/text.js";

export const list = (value) => (Array.isArray(value) ? value : []);

// The groups the framework opens for its own app work (services/app_draft.py); advanced mode still lists them, except the last ones.
const INTERNAL_GROUPS = ["OfficeStep-", "OfficeDraft-", "OfficeReview-"];
const HIDDEN_GROUPS = ["ProjectDraft-"];     // PRY-T17: an app's one try at a project or a stage; its answer is in that box, in no list
export const visibleGroups = (groups, simple) => list(groups).filter((group) =>
  ![...HIDDEN_GROUPS, ...(simple ? INTERNAL_GROUPS : [])].some((prefix) => String(group?.id || "").startsWith(prefix)));

export const MAX_CAUSE = 500;          // ReviewBody.cause in tasks_api.py
const MAX_FILTER = 128;                // the filters of the routes (services.tasks.MAX_FILTER_CHARS)
const PROJECT_PREFIX = "project:";     // «#tasks/project:<id>»; a folder id never has a colon

// What «#tasks/<id>» shows: every group, the groups of a folder («#tasks/<folder id>», the link of «New session») or of a
// project («#tasks/project:<project id>»). An id the routes would refuse is «invalid» and the view offers every group instead.
export function routeFilter(id) {
  const text = typeof id === "string" ? id : "";
  if (!text) return { kind: "all", id: "" };
  if (text.startsWith(PROJECT_PREFIX)) {
    const project = text.slice(PROJECT_PREFIX.length);
    return project && project.length <= MAX_FILTER ? { kind: "project", id: project } : { kind: "invalid", id: text };
  }
  return text.length <= MAX_FILTER ? { kind: "folder", id: text } : { kind: "invalid", id: text };
}

export function filterHref(filter) {
  if (filter?.kind === "folder") return routeHref("tasks", filter.id);
  if (filter?.kind === "project") return routeHref("tasks", PROJECT_PREFIX + filter.id);
  return routeHref("tasks");
}

export const projectHref = (projectId) => filterHref({ kind: "project", id: projectId });

export function groupsPath(filter) {
  const query = new URLSearchParams();
  if (filter?.kind === "folder") query.set("folder_id", filter.id);
  if (filter?.kind === "project") query.set("project_id", filter.id);
  const text = query.toString();
  return "/gui/api/task-groups" + (text ? "?" + text : "");
}

export const tasksPath = (groupId) => "/gui/api/tasks?" + new URLSearchParams({ group_id: String(groupId) }).toString();
export const taskPath = (taskId) => "/gui/api/tasks/" + encodeURIComponent(String(taskId));
export const reviewPath = (taskId) => taskPath(taskId) + "/review";

// A delivery that waits for the person: the same rule as the project view (submitted, and the core says «review»).
export const canReview = (task) => Boolean(task) && task.state === "submitted" && task.label?.key === "review";

// "" when the observations can be sent, "empty" or "long" when not (the API trims them and takes 1 to 500 characters).
export function causeProblem(text) {
  const cause = String(text || "").trim();
  if (!cause) return "empty";
  return cause.length > MAX_CAUSE ? "long" : "";
}

// The body of POST /review: the revision the page showed, so a decision never lands on a result the person did not see.
export function reviewBody(task, action, text = "") {
  const body = { action, expected_revision: task.revision };
  if (action === "request_changes") body.cause = String(text || "").trim();
  return body;
}

// GUI5-T74: the chat where an app is reviewing the task, when that is why the decision was refused. Only a launch of the GUI
// («gui-executor-…») has a chat; "" for any other task or refusal.
const inReview = (error) => error?.code === "review_in_progress";
export const reviewChatHref = (error, taskId) => (inReview(error) && String(taskId || "").startsWith("gui-executor-") ? execThreadHref(taskId) : "");

// The words of a failed request. 409: an app is reviewing the task, it changed (a stale revision) or it cannot take this
// decision now; 404: it is gone.
export function failureText(error, fallbackKey) {
  const status = Number(error?.status) || 0;
  if (inReview(error)) return t("ext.tasks.error.in_review");
  if (status === 409) return t(error?.details && "revision" in error.details ? "ext.tasks.error.changed" : "ext.tasks.error.not_now");
  if (status === 404) return t("ext.tasks.error.missing");
  const message = typeof error?.message === "string" ? error.message.trim() : "";
  const useful = message && message !== error?.code && !/^HTTP \d+$/.test(message);
  if (useful && (status === 0 || (status >= 400 && status < 500))) return message;
  return t(fallbackKey);
}

// The core's labels (multiagent/tasks/labels.json) in the page's language; a key this view does not know keeps the core's text.
const LABEL_KEYS = ["done", "cancelled", "failed", "review", "changes", "doing", "todo", "blocked", "ready", "closed", "verify"];
const DETAIL_STATES = ["paused", "validating"];

export function labelWords(label) {
  if (!label || typeof label !== "object" || !label.key) return t("ext.tasks.label.none");
  return LABEL_KEYS.includes(label.key) ? t("ext.tasks.label." + label.key) : String(label.text || label.key);
}

// StatusChip props: the words above with the core's tone; a paused or validating task says so after the label.
export function chipOf(label, state = "") {
  const key = label && typeof label === "object" && label.key ? String(label.key) : "none";
  const detail = label?.detail ? (DETAIL_STATES.includes(state) ? t("ext.tasks.label_detail." + state) : String(label.detail)) : "";
  return { status: key, labels: { [key]: { text: labelWords(label), tone: label?.tone || "neutral" } }, detail };
}

export function countText(counts) {
  const total = Object.values(counts && typeof counts === "object" ? counts : {})
    .reduce((sum, value) => sum + (Number(value) || 0), 0);
  if (!total) return t("ext.tasks.count.none");
  return total === 1 ? t("ext.tasks.count.one") : t("ext.tasks.count.many", { count: total });
}

// Who decided, in plain words in simple mode (the token holder is «you»); advanced mode shows the actor as recorded.
export function whoText(actor, simple) {
  const raw = String(actor || "");
  if (!simple) return raw || t("ext.tasks.who.system");
  if (raw === "user:operator") return t("ext.tasks.who.you");
  if (raw.startsWith("user:")) return t("ext.tasks.who.person");
  if (raw.startsWith("agent:")) return t("ext.tasks.who.agent");
  return t("ext.tasks.who.system");
}

const HISTORY_KEYS = {
  "review.approved": "ext.tasks.history.approved", "review.rejected": "ext.tasks.history.rejected",
  "task.accepted": "ext.tasks.history.accepted", "task.changes_requested": "ext.tasks.history.changes",
};

// The reviews of GET /tasks/{id} (oldest first) as lines: what happened, when, and the observations given.
export function historyLines(reviews, simple) {
  return list(reviews).map((item, index) => {
    const who = whoText(item?.actor, simple);
    const attempt = item?.attempt ?? "?";
    const words = (item?.comment || item?.cause || "").trim();
    return {
      key: String(item?.seq ?? index),
      text: t(HISTORY_KEYS[item?.type] || "ext.tasks.history.other", { who, attempt }),
      note: words ? t("ext.tasks.history.note", { text: words }) : "",
      when: item?.created_at ? fmtDate(item.created_at) : "",
    };
  });
}

// The latest result envelope as plain lists (summary, files, decisions, tests not run, requests) and its short report.
export function resultParts(result) {
  if (!result || typeof result !== "object") return null;
  const texts = (value) => list(value).filter((item) => typeof item === "string" && item.trim());
  const verdict = typeof result.verdict === "string" ? result.verdict : "";
  const risks = texts(result.risks);
  const paths = texts(result.paths);
  return {
    summary: typeof result.summary === "string" ? result.summary : "",
    files: texts(result.patch?.files),
    decisions: texts(result.decisions),
    testsNotRun: texts(result.tests_not_run),
    requests: list(result.requests).filter((item) => item && item.to && item.what)
      .map((item) => ({ to: String(item.to), what: String(item.what) })),
    agent: typeof result.agent === "string" ? result.agent : "",
    ref: typeof result.ref === "string" ? result.ref : "",
    report: verdict || risks.length || paths.length
      ? { taskId: typeof result.task_id === "string" ? result.task_id : "", verdict, risks, paths } : null,
  };
}

// The line above the groups: which groups these are. Simple mode never shows a folder or project id.
export function scopeText(filter, name, simple) {
  if (filter?.kind === "invalid") return t("ext.tasks.scope.invalid");
  if (filter?.kind === "folder" || filter?.kind === "project") {
    const kind = filter.kind;
    if (name) return t("ext.tasks.scope." + kind, { name });
    return simple ? t("ext.tasks.scope." + kind + "_unnamed") : t("ext.tasks.scope." + kind + "_id", { id: filter.id });
  }
  return t("ext.tasks.scope.all");
}

export function emptyText(filter) {
  if (filter?.kind === "invalid") return t("ext.tasks.groups.empty_invalid");
  if (filter?.kind === "folder") return t("ext.tasks.groups.empty_folder");
  if (filter?.kind === "project") return t("ext.tasks.groups.empty_project");
  return t("ext.tasks.groups.empty_all");
}

// --- the calls ---------------------------------------------------------------------------------------------------------

export async function readGroups(token, filter) {
  if (filter?.kind === "invalid") return [];
  return list((await apiGet(groupsPath(filter), token))?.groups);
}

export async function readTasks(token, groupId) {
  return list((await apiGet(tasksPath(groupId), token))?.tasks);
}

export const readTask = (token, taskId) => apiGet(taskPath(taskId), token);

// The name of the filter's folder (the registered folders of «New session») or project; "" when it cannot be told.
export async function readScopeName(token, filter) {
  try {
    if (filter?.kind === "folder") {
      const found = list((await apiGet("/gui/api/project-folders", token))?.folders).find((item) => item?.id === filter.id);
      return found ? String(found.name || found.path || "") : "";
    }
    if (filter?.kind === "project") {
      const found = list((await apiGet("/gui/api/projects", token))?.projects).find((item) => item?.id === filter.id);
      return found ? String(found.title || found.name || "") : "";
    }
  } catch (_) {
    return "";
  }
  return "";
}

export const sendReview = (token, task, action, text = "") => apiPost(reviewPath(task.id), token, reviewBody(task, action, text));
