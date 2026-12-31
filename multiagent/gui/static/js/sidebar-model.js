// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// What the left sidebar lists (GUI2-T02), as plain functions with no DOM: sessions, framework runs and open activities
// become items; items become project groups with a status dot and a count per kind. Only API fields are read.
import { isInternalPrompt, sessionTitle, statusInfo as sessionStatus } from "./session-text.js";
import { statusInfo as runStatus } from "./text.js";
import { DEFAULT_LABELS, labelEntry, labelSet, statusText } from "./ui/labels.js";
import { currentMode, visibleIn } from "./gui-mode.js";
import { t } from "./i18n.js";
import { APP_NAMES, appKey, knownAppName } from "./app-names.js";
import { JOB_LABELS, jobInfo, jobTitle } from "./job-state.js";
import { conversationLinks } from "./chat-switch-model.js";

// GUI3-T03: one route per navigation section. Extensions with no group remain reachable in Más.
// SIM-T02: in simple mode only the sections that say `mode: "simple"` are listed (a pinned advanced one stays pinned, it just is
// not shown), «Más» ends with the «Ayuda» row (it turns help mode on, it is not a view), and every row carries its mode.
// UX-T01a: simple mode no longer draws «Más»; `more` (with the «Ayuda» row) still feeds the Ctrl+K dialog.
export const HELP_ROW = {
  id: "help", get label() { return t("shell.help"); }, icon: "help", mode: "simple", action: "help",
};

// INI-T03: while a step of «Inicio» is missing (startPending), `start` leads the primary list in advanced mode; otherwise it is in
// «Más» (advanced mode) or only in Ctrl+K and its address #start (simple mode, UX-T01a). UX-T06: in simple mode `start` never leads
// the list: the «First steps» card of the welcome screen and the «?» menu reach it.
export function navigationSections(builtins, extensions, pinned = [], mode = "advanced", startPending = false) {
  const pinnedIds = new Set(Array.isArray(pinned) ? pinned : []);
  const startLeads = startPending && mode !== "simple";   // UX-T06
  const primary = [];
  const more = [];
  const pending = [];   // GUI3-T05: the views of «Pendientes» are tabs of #pending, not rows of the sidebar
  const seen = new Set();
  for (const section of [...builtins, ...extensions]) {
    if (!section || typeof section.id !== "string" || seen.has(section.id)) continue;
    seen.add(section.id);
    if (!visibleIn(section, mode)) continue;
    const item = { id: section.id, label: section.label, icon: section.icon || "dots", mode: section.mode || "advanced" };
    if (section.group === "pending" && !pinnedIds.has(section.id)) pending.push(item);
    else (section.group === "primary" || pinnedIds.has(section.id) || (startLeads && section.id === "start") ? primary : more).push(item);
  }
  if (startLeads) {
    const at = primary.findIndex((item) => item.id === "start");
    if (at > 0) primary.unshift(...primary.splice(at, 1));
  }
  if (mode === "simple") more.push({ ...HELP_ROW });
  return { primary, more, pending };
}

// UX-T01a: the rows the bar draws. Advanced mode draws `primary` as it is. Simple mode draws only the views of group "primary"
// except «Proyectos» (its section of the body has the «+»); UX-T06: «Inicio» is not a row any more; pins are a choice of
// advanced mode. `navigationSections` does not change, so Ctrl+K offers the same sections as before.
export function barRows(navigation, { mode = "advanced", sections = [], startPending = false } = {}) {
  const primary = Array.isArray(navigation?.primary) ? navigation.primary : [];
  if (mode !== "simple") return primary;
  const groups = new Map((Array.isArray(sections) ? sections : []).filter((section) => section && typeof section.id === "string")
    .map((section) => [section.id, section.group]));
  return primary.filter((row) => groups.get(row.id) === "primary" && row.id !== "project");
}

// UX-T01a: the magnifier of the top bar (shell.js) asks the one Ctrl+K dialog of the sidebar to open, as requestQuickGuide does.
export const PALETTE_EVENT = "multiagent:palette";

export function requestPalette(target = globalThis.window) {
  if (!target || typeof target.dispatchEvent !== "function" || typeof globalThis.CustomEvent !== "function") return false;
  target.dispatchEvent(new globalThis.CustomEvent(PALETTE_EVENT));
  return true;
}

// UX-T01c: on a phone and with the narrow sidebar the top bar has no room for the magnifier, so simple mode shows «Buscar» as a row of
// the sidebar (or the drawer) instead. The shell decides (searchInSideFor) and tells the sidebar through this small store.
export const SIDE_SEARCH_EVENT = "multiagent:side-search";
let searchInSide = false;

// A sidebar narrower than the default (264 px) has no room for the magnifier block in its brand corner.
// With the normal sidebar the magnifier stays on top unless the corner is crowded (a long instance label, the MOCK badge): `crowded`.
export const SEARCH_BLOCK_PX = 78;   // the 44 px magnifier, its 10 px gap and the 24 px «?»
export const TARGET_REACH_PX = 20;   // a «?» target reaches 10 px past its circle; two of them must not touch their neighbours

export function searchInSideFor({ simple, narrow, sideGone, sideWidth, crowded = false, narrowWidth = 264 }) {
  if (!simple) return false;
  if (narrow) return true;
  return !sideGone && (Number(sideWidth) < narrowWidth || Boolean(crowded));
}

export function getSearchInSide() { return searchInSide; }

// The shell stores the value while it renders (so a sidebar that mounts reads the right one) and announces it from an effect.
export function setSearchInSide(value) {
  const next = Boolean(value);
  const changed = next !== searchInSide;
  searchInSide = next;
  return changed;
}

export function announceSearchInSide(target = globalThis.window) {
  if (!target || typeof target.dispatchEvent !== "function" || typeof globalThis.CustomEvent !== "function") return false;
  target.dispatchEvent(new globalThis.CustomEvent(SIDE_SEARCH_EVENT));
  return true;
}

export function onSearchInSideChange(listener, target = globalThis.window) {
  if (!target || typeof target.addEventListener !== "function") return () => {};
  target.addEventListener(SIDE_SEARCH_EVENT, listener);
  return () => target.removeEventListener(SIDE_SEARCH_EVENT, listener);
}

// Listen for the request; returns the function that stops listening.
export function onPaletteRequest(listener, target = globalThis.window) {
  if (!target || typeof target.addEventListener !== "function") return () => {};
  target.addEventListener(PALETTE_EVENT, listener);
  return () => target.removeEventListener(PALETTE_EVENT, listener);
}

// The kinds counted next to each project. "workflow" is a framework run; the three app ids are their own sessions.
export const APPS = [
  { id: "claude", label: APP_NAMES.claude },
  { id: "codex", label: APP_NAMES.codex },
  { id: "copilot", label: APP_NAMES.copilot },
  { id: "workflow", get label() { return t("shell.workflows"); } },
  { id: "activity", get label() { return t("shell.activities"); } },
];
const APP_LABEL = Object.fromEntries(APPS.map((app) => [app.id, app.label]));
export const appLabel = (id, mode = currentMode()) => (id === "workflow" ? t("shell.workflows") : id === "activity" ? t("shell.activities") : APP_LABEL[id] || knownAppName(id)
  || (mode !== "simple" ? String(id) : id === "framework" ? "Framework" : t("app.name.unknown")));   // GUI5-T31c: only simple mode hides a raw id

// The three generic dot states used by sessions and runs; activity dots use their API-provided task labels.
export const DOTS = Object.fromEntries(Object.keys(DEFAULT_LABELS.dot).map((dot) => [dot, DEFAULT_LABELS.dot[dot].text]));

// A session of an app is "active" when it had activity lately; anything else is finished (the apps do not report errors).
export const sessionDot = (status) => (status === "active" ? "working" : "finished");

// Runs: waiting for a person still counts as work in progress; paused runs stay quiet; failed and interrupted runs are errors.
const RUN_DOT = {
  queued: "working", running: "working", waiting_human: "working", paused: "paused",
  failed: "error", interrupted: "error",
};
export const runDot = (status) => RUN_DOT[status] || "finished";

export const NO_PROJECT = "shell.no_project";

// SES-T06: what the sessions screen says when a folder is chosen there, so the bar reads its lists again at once.
export const FOLDER_ADDED_EVENT = "gui.folder_added";
const noProjectLabel = () => t(NO_PROJECT);

// Last part of a folder path, for both kinds of separator; "" when there is none.
export function folderName(path) {
  const parts = String(path || "").split(/[\\/]+/).filter(Boolean);
  return parts.length ? parts[parts.length - 1] : "";
}

// Text a screen reader (and the tooltip) gets for a dot: "Trabajando (en ejecución)".
export const dotText = (dot, detail) => statusText(labelEntry(labelSet("dot"), dot), detail);

/* GUI5-T39c */
// ONE rule says which registered folder a session or a launch belongs to, so both land in the same group (Copilot's review
// of the draft: sessions were grouped by the last part of their `cwd`, launches by the folder's registered name):
//   - a launch belongs to the registered folder of its `folder_id`;
//   - a session belongs to the registered folder whose `path` equals its `cwd` or contains it; when registered folders
//     nest, the innermost one (the longest path) wins;
//   - either one then takes that folder's registered `name` as its group;
//   - paths are compared as pathKey gives them: "\" and "/" are one separator, a repeated separator counts once and one at
//     the end does not count; when either path is a Windows path (a drive letter, or any "\"), case does not count either,
//     as on Windows;
//   - a session in no registered folder keeps today's group, the last part of its `cwd` (folderName); a launch with no
//     folder, or whose folder is no longer registered, goes to «Sin proyecto».
const windowsPath = (path) => /^[a-z]:(?:[\\/]|$)/i.test(path) || path.includes("\\");

export function pathKey(path, fold = windowsPath(String(path ?? ""))) {
  const text = String(path ?? "").replace(/\\/g, "/");
  const share = text.startsWith("//") ? "/" : "";   // a network share keeps its "//"
  const key = share + text.replace(/\/{2,}/g, "/").replace(/\/+$/, "");
  return fold ? key.toLowerCase() : key;
}

// Is `path` the folder `root` or inside it?
export function inFolder(path, root) {
  const fold = windowsPath(String(path ?? "")) || windowsPath(String(root ?? ""));
  const inner = pathKey(path, fold);
  const outer = pathKey(root, fold);
  return Boolean(inner && outer) && (inner === outer || inner.startsWith(outer + "/"));
}

// GET /gui/api/project-folders -> {id, path, name} of each registered folder. Names and paths are untrusted text.
export function folderRows(folders) {
  return (Array.isArray(folders) ? folders : []).filter((folder) => folder && typeof folder.id === "string" && folder.id)
    .map((folder) => ({ id: folder.id, path: String(folder.path || ""), name: String(folder.name || "").trim() || folderName(folder.path),
      openedAt: String(folder.last_opened_at || folder.openedAt || "") }));
}

// The registered folder (a folderRows row) that holds `cwd`, the innermost one; null when none does.
export function folderOf(cwd, folders) {
  let found = null;
  for (const folder of folders || []) {
    if (inFolder(cwd, folder.path) && (!found || pathKey(folder.path).length > pathKey(found.path).length)) found = folder;
  }
  return found;
}

// A launch with no folder works in «<local_dir>/executor_runs/task-<task id>» (services/executors.py), the id being gui-executor-<hex>.

// The app's own session of a launch the history lists already: its `task_ids` names a listed launch, or its `cwd` is the
// work folder of a launch with no folder (before the app's session is linked to the task).
// GUI5-T48: the work folder counts only when the task it names (`task-<task id>`) is a listed launch; otherwise the chat stays.
const LAUNCH_WORKDIR_TASK = /(?:^|[\\/])task-(gui-executor-[0-9a-f]+)[\\/]*$/i;
export const isLaunchSession = (session, launchIds) => {
  const folder = LAUNCH_WORKDIR_TASK.exec(String(session.cwd || ""));
  return Boolean(folder && launchIds.has(folder[1]))
    || (Array.isArray(session.task_ids) && session.task_ids.some((id) => launchIds.has(id)));
};

// UX-T31/OFA-T27: an internal draft uses `app-draft-<hex>` or `office-app-<hex>`: the id says so, in
// `task_ids` or in the work folder named after it before the link. The title and a person's folder with a similar name never do.
const DRAFT_TASK = /^(?:app-draft|office-app)-/;
const DRAFT_WORKDIR = /(?:^|[\\/])task-(?:app-draft|office-app)-[0-9a-f]{32}[\\/]*$/;
export const isInternalDraft = (session) => DRAFT_WORKDIR.test(String(session?.cwd || ""))
  || (Array.isArray(session?.task_ids) && session.task_ids.some((id) => DRAFT_TASK.test(String(id))));

// GUI5-T48: one send leaves ONE row. The app's own session of a launch is left out when it is the launch's: the same app, in the
// launch's registered folder, born from the launch until NATIVE_WINDOW_MS after it (NATIVE_SLACK_MS of clock slack before), AND
// still titled with the framework's own prompt (title_internal: its first message is not the person's). A title that merely equals
// the task's is NOT an identity: a separate chat of the person with the same title keeps its row. The only other link is a listed
// launch in `task_ids` (isLaunchSession). In doubt both rows stay. An older session, another app or another folder stays listed.
export const NATIVE_WINDOW_MS = 2 * 60 * 1000;
export const NATIVE_SLACK_MS = 5000;

export function standsForLaunch(session, launch, registered) {
  const app = appKey(launch?.executor_id);
  if (!app || app !== appKey(session?.source)) return false;
  const folder = launch.folder_id ? (registered || []).find((row) => row.id === launch.folder_id) : null;
  if (!folder || !inFolder(session.cwd, folder.path)) return false;
  const gap = Date.parse(session.created_at) - Date.parse(launch.created_at);
  if (Number.isNaN(gap) || gap < -NATIVE_SLACK_MS || gap > NATIVE_WINDOW_MS) return false;
  return Boolean(session.title_internal) || isInternalPrompt(session.title);
}

// sessions: the "sessions" array of GET /gui/api/sessions. Framework runs that appear there are left out (the runs
// list has them with their real status), and so are subagents (they belong to their parent session).
// GUI5-T39c: `launches` (GET /gui/api/executors/launches) leaves out the sessions their rows stand for (isLaunchSession,
// standsForLaunch), and `folders` (GET /gui/api/project-folders) gives a session in a registered folder that folder's name (folderOf).
// UX-T31: simple mode leaves out the internal drafts; advanced mode lists them with a readable name and in no project.
export function sessionItems(sessions, { launches = [], folders = [], mode = currentMode() } = {}) {
  const launchList = (Array.isArray(launches) ? launches : []).filter((launch) => launch && typeof launch.task_id === "string" && launch.task_id);
  const launchIds = new Set(launchList.map((launch) => launch.task_id));
  const registered = folderRows(folders);
  return (sessions || [])
    .filter((session) => session.source !== "framework" && !session.parent_id && !isLaunchSession(session, launchIds)
      && !(mode === "simple" && isInternalDraft(session))
      && !launchList.some((launch) => standsForLaunch(session, launch, registered)))
    .map((session) => {
      const dot = sessionDot(session.status);
      const home = folderOf(session.cwd, registered);
      const draft = isInternalDraft(session);
      return {
        key: session.id, kind: "session", app: session.source, title: draft ? t("shell.internal_draft") : sessionTitle(session), folderId: home?.id || "",
        project: home?.name || (draft ? "" : folderName(session.cwd)) || noProjectLabel(), folder: session.cwd || "",
        dot, detail: sessionStatus(session.status).label, updatedAt: session.updated_at || session.created_at || null,
        route: ["sessions", session.id],
      };
    });
}

// GUI5-T39c: the run status whose words a launch shows, from the task's `status` (or `state`): its dot and detail are a run's.
const LAUNCH_RUN_STATUS = {
  blocked: "queued", ready: "queued", open: "queued", claimed: "running", running: "running", validating: "running",
  paused: "paused", needs_changes: "paused", submitted: "completed", accepted: "completed", failed: "failed", cancelled: "cancelled",
};
export const launchRunStatus = (launch) => LAUNCH_RUN_STATUS[launch?.status] || LAUNCH_RUN_STATUS[launch?.state]
  || String(launch?.status || launch?.state || "");

// GUI5-T48: a review or an analysis a chat asked for is a subagent of that chat, not a conversation of its own. The task is
// `<parent>-review-N` or `<parent>-analysis-N` (a cancelled one is replaced by `-N-2`, `-N-3`); when the launch list brings
// `parent_task_id` and `role` they win. The short id the server makes for a very long parent has no parent in it: that row stays alone.
const SUBAGENT_ID = /^(.+)-(review|analysis)-\d+(?:-\d+)?$/;
export function launchParent(launch) {
  const id = String(launch?.task_id || "");
  const found = SUBAGENT_ID.exec(id);
  const role = launch?.role === "analysis" || launch?.role === "review" ? launch.role : found ? found[2] : "";
  const parent = typeof launch?.parent_task_id === "string" && launch.parent_task_id ? launch.parent_task_id : found ? found[1] : "";
  return parent && parent !== id ? { parent, role: role || "review" } : null;
}

// GUI5-T75: the links of an answer of GET /gui/api/executors/launch-links, for the three lists that join linked chats (the sidebar, the
// page of a folder and the rows of a phone), or null when the answer is not a list of links. Fields it does not know are kept.
export const LINKS_PATH = "/gui/api/executors/launch-links";
export function chatLinks(answer) {
  const links = answer?.links;
  return Array.isArray(links) && links.every((link) => link && typeof link.old_task_id === "string"
    && typeof link.new_task_id === "string" && Number.isFinite(Date.parse(link.created_at))) ? links : null;
}

// launches: the "launches" of GET /gui/api/executors/launches; folders: the registered folders. Each launch is a row with
// its title, the app it ran in (the app-names.js key), its registered folder's name (folderOf's rule) and the address of
// its chat, «#new/exec/<task id>». UX-T36: a chat that goes on from another one also has the title of the first chat of its
// `conversation` (`conversationLinks`): a way on that is not listed still ends it. A first chat too old for the list has its title in the
// link; when a chat in the middle is not listed, the ones before it are a row of their own and keep that title. UX-T43: the earlier chat of a
// link is `inUse` while its app works, is in line or waits for its quota, and when it was used after the other one went on: only then
// it has a row below it. One that stopped waiting for its quota cannot be used again: the change of its date was that.
export function launchItems(launches, folders = [], links = []) {
  const byId = new Map(folderRows(folders).map((folder) => [folder.id, folder]));
  const listed = (Array.isArray(launches) ? launches : []).filter((launch) => launch && typeof launch.task_id === "string" && launch.task_id);
  const ids = new Set(listed.map((launch) => launch.task_id));
  const titles = new Map(listed.map((launch) => [launch.task_id, String(launch.title || "").trim()]));
  const reviews = new Set(listed.filter(launchParent).map((launch) => launch.task_id));
  const newest = new Map();
  const known = [];
  for (const link of Array.isArray(links) ? links : []) {
    if (!link || link.old_task_id === link.new_task_id) continue;
    const when = Date.parse(link.created_at);
    if (!Number.isFinite(when)) continue;
    if (!reviews.has(link.old_task_id)) known.push(link);
    if (!ids.has(link.old_task_id) || !ids.has(link.new_task_id)) continue;
    if (!newest.has(link.old_task_id) || when > newest.get(link.old_task_id).when) {
      newest.set(link.old_task_id, { newTaskId: link.new_task_id, when, wait: link.old_wait });
    }
  }
  known.sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at));
  const conversationOf = (id) => {
    const chats = conversationLinks(known, id);
    const listedOnes = chats.map((link) => ids.has(link.old_task_id));
    const from = listedOnes.lastIndexOf(false) + 1;
    const first = listedOnes.indexOf(true) === -1 || listedOnes.indexOf(true) === from ? chats[0] : chats[from];
    return String(first?.old_title || "").trim() || titles.get(first?.old_task_id) || "";      // the same one as the heading of the page
  };
  return listed
    .map((launch) => {
      const folder = (launch.folder_id && byId.get(launch.folder_id)) || null;
      const status = launchRunStatus(launch);
      const executor = launch.executor_id;
      const sub = launchParent(launch);
      const continued = !sub && newest.get(launch.task_id);
      const conversation = conversationOf(launch.task_id);
      const inUse = Boolean(continued) && (["queued", "running"].includes(status) || continued.wait === "waiting"
        || (continued.wait !== "stopped" && Date.parse(launch.updated_at) > continued.when));
      return {
        key: "launch:" + launch.task_id, kind: "launch", app: appKey(executor) || (executor ? String(executor) : "executor"),
        title: titles.get(launch.task_id) || t("new_session.single_executor_session"), folderId: folder?.id || "",
        project: folder?.name || noProjectLabel(), folder: folder ? folder.path : "",
        dot: runDot(status), detail: runStatus(status).label, updatedAt: launch.updated_at || launch.created_at || null,
        route: ["new/exec", launch.task_id],
        ...(sub ? { parentKey: "launch:" + sub.parent, role: sub.role }
          : continued ? { parentKey: "launch:" + continued.newTaskId, role: "continued", inUse } : {}),
        ...(conversation ? { conversation } : {}),
      };
    });
}

// runs: the array of GET /gui/api/runs. In simple mode a run opens its thread (#new/run/<id>), not the advanced list.
// UX-T39: its name and its state are the ones of every list (job-state.js). `word` is the state in words, for the line below the
// name, while the job works or asks for something; the id of the workflow goes in `who`, only in advanced mode.
export function runItems(runs, mode = "advanced") {
  const section = mode === "simple" ? "new/run" : "runs";
  return (runs || []).map((run) => {
    const dot = runDot(run.status);
    const { state, label, asks } = jobInfo(run);
    return {
      key: "run:" + run.id, kind: "run", app: "workflow", title: jobTitle(run),
      project: String(run.project_name || "").trim() || noProjectLabel(), folder: "",
      dot, ...(asks ? { dotLabels: { [dot]: JOB_LABELS[state] } } : {}),
      detail: asks ? label : runStatus(state === "working" ? "running" : run.status).label, word: JOB_LABELS[state] ? label : "",
      ...(mode !== "simple" && run.workflow_id ? { who: run.workflow_id } : {}), updatedAt: run.updated_at || run.created_at || null, route: [section, run.id], attention: asks,
    };
  });
}

// Open activities from GET /gui/api/activities, grouped under the project's real name and linked to its board.
export function activityItems(projects) {
  const closed = new Set(["done", "failed", "cancelled"]);
  return (projects || []).flatMap((project) => (project.activities || [])
    .filter((activity) => !closed.has(activity.label?.key))
    .map((activity) => {
      const key = activity.label.key;
      return {
        key: "activity:" + activity.id, kind: "activity", app: "activity", title: activity.title,
        project: project.title || project.name, projectId: project.project_id, folder: "",
        dot: key, dotLabels: { [key]: activity.label }, detail: activity.label.text,
        who: activity.assignee_info?.name || activity.assignee_info?.app || activity.assignee || activity.preferred || t("shell.unassigned"),
        updatedAt: activity.updated_at || activity.created_at || null,
        route: ["project", project.project_id],
      };
    }));
}

const stamp = (value) => {
  const ms = value ? Date.parse(value) : NaN;
  return Number.isNaN(ms) ? 0 : ms;
};

// GUI5-T63: the last time a chat was used, counting the earlier chats that stand below it: the row of an old chat still in use
// must not fold away with its new chat. The reviews do not count, as before.
const lastUse = (item) => Math.max(stamp(item.updatedAt),
  ...(item.children || []).filter((child) => child.role === "continued").map((child) => stamp(child.updatedAt)));

// Lower case without accents, so "ejecucion" finds "Ejecución".
const plain = (text) => String(text || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();

// Every word of the query must appear in the title, project, app, state or detail of the item. UX-T43: the row of a conversation is the
// only one of its earlier chats, so their titles and their apps are words of it too.
export function matches(item, query) {
  const words = plain(query).split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const earlier = (item.children || []).filter((child) => child.role === "continued").flatMap((child) => [child.title, appLabel(child.app)]);
  const haystack = plain([item.title, item.asked, item.project, appLabel(item.app), DOTS[item.dot], item.detail, item.who, ...earlier].join(" "));
  return words.every((word) => haystack.includes(word));
}

// UX-T36: a chat that goes on from another one is the same conversation: its row has the title of the first chat, and what was asked in
// it stays in `asked` for the search. The earlier chats below it keep their own titles.
const conversationRow = (item) => (item.conversation ? { ...item, title: item.conversation, asked: item.title } : item);

// GUI5-T48: the items that carry a `parentKey` whose parent is in the list leave the top level and become the parent's `children`
// (oldest first), however deep: a subagent never counts as a conversation and goes where its chat goes, shown or folded. A child
// whose parent is not in the list at all (older than what was read) has nowhere to nest and stays a row of its own.
export function nestChildren(items) {
  const list = Array.isArray(items) ? items : [];
  const byKey = new Map(list.map((item) => [item.key, item]));
  const rootOf = (item) => {
    let current = item;
    const seen = new Set([item.key]);
    while (current.parentKey && byKey.has(current.parentKey)) {
      if (seen.has(current.parentKey)) return byKey.get(current.parentKey);   // A cycle has no root: its rows stay on top, and a review stays under its chat.
      seen.add(current.parentKey);
      current = byKey.get(current.parentKey);
    }
    return current;
  };
  const children = new Map();
  const top = [];
  for (const item of list) {
    const root = item.parentKey ? rootOf(item) : item;
    if (root === item) top.push(item);
    else children.set(root.key, [...(children.get(root.key) || []), item]);
  }
  return top.map(conversationRow).map((item) => (children.has(item.key)
    ? { ...item, children: children.get(item.key).sort((a, b) => stamp(a.updatedAt) - stamp(b.updatedAt)) } : item));
}

// GUI5-T75: the rows of a list with no room for nested ones (a phone): a chat that continued in another one is only the row of the newest,
// which keeps its `children` so that latestFirst counts their last use. Every other row stays, in its place: a chat that never
// continued, its reviews, an old chat whose new one was not read, and chats linked in a circle.
export function oneRowPerChat(items) {
  const newest = new Map(nestChildren(items).filter((item) => (item.children || []).some((child) => child.role === "continued"))
    .map((item) => [item.key, item]));
  const under = new Set([...newest.values()].flatMap((item) => item.children.map((child) => child.key)));
  return (Array.isArray(items) ? items : []).filter((item) => !under.has(item.key)).map((item) => newest.get(item.key) || conversationRow(item));
}

// UX-T43: the rows of the search of Ctrl+K, which has none below another: a conversation is the row of its newest chat, found also by the
// words of the earlier ones (`matches`). An earlier chat still in use has its own, that says so; the reviews keep theirs.
export function paletteRows(items) {
  const top = new Map(nestChildren(items).map((item) => [item.key, item]));
  return (Array.isArray(items) ? items : []).map((item) => top.get(item.key)
    || (item.role !== "continued" ? item : item.inUse && { ...item, title: t("chat_switch.sidebar_before", { title: item.title }) })).filter(Boolean);
}

// GUI5-T75: the earlier chat a review or an analysis belongs to, among the rows nested with it; null when it is of the current chat.
export function earlierChatOf(child, siblings) {
  const byKey = new Map(siblings.map((item) => [item.key, item]));
  let parent = byKey.get(child.parentKey);
  while (parent && parent.role !== "continued") parent = byKey.get(parent.parentKey);
  return parent || null;
}

// «1 review», «2 analyses», «1 review, 1 analysis»: what the folded subagents of a chat say, and whether one still works.
export function subagentSummary(children) {
  const list = (Array.isArray(children) ? children : []).filter((child) => child.role !== "continued");
  const reviews = list.filter((child) => child.role !== "analysis").length;
  const analyses = list.length - reviews;
  const parts = [];
  if (reviews) parts.push(reviews === 1 ? t("shell.subagent_count_review_one") : t("shell.subagent_count_review_other", { count: reviews }));
  if (analyses) parts.push(analyses === 1 ? t("shell.subagent_count_analysis_one") : t("shell.subagent_count_analysis_other", { count: analyses }));
  return { text: parts.join(", "), working: list.some((child) => child.dot === "working") };
}

// items -> groups by project (the folder name of a session, the project name of a run; same name = same group),
// newest first, with the count of each app among the items that match the query (a subagent counts for its chat only).
export function buildGroups(items, query = "") {
  const byProject = new Map();
  for (const item of nestChildren(items)) {
    if (!matches(item, query) && !(item.children || []).some((child) => matches(child, query))) continue;
    // GUI5-T48: a registered folder is its own group by id (two folders may share a name); the others group by name.
    const id = item.folderId ? FOLDER_KEY + item.folderId : plain(item.project);
    if (!byProject.has(id)) {
      byProject.set(id, { key: id, name: item.project, folderId: item.folderId || "", folders: [], items: [], counts: {}, latest: 0,
        unfiled: !item.folderId && id === plain(noProjectLabel()) });
    }
    const group = byProject.get(id);
    group.items.push(item);
    if (item.folder && !group.folders.includes(item.folder)) group.folders.push(item.folder);
    group.counts[item.app] = (group.counts[item.app] || 0) + 1;
    group.latest = Math.max(group.latest, stamp(item.updatedAt), ...(item.children || []).map((child) => stamp(child.updatedAt)));
  }
  const groups = [...byProject.values()];
  for (const group of groups) group.items.sort((a, b) => lastUse(b) - lastUse(a));
  return sortGroups(groups);
}

// The key buildGroups gives the group of a project name: the same name in another case or with accents is one group.
export const groupKey = (name) => plain(name);
const FOLDER_KEY = "fld:";
export const folderGroupKey = (folderId) => FOLDER_KEY + folderId;

// The name of the folder that holds `path`: tells two registered folders of the same name apart («work» and «old» for work/site, old/site).
const parentName = (path) => folderName(String(path || "").replace(/[\\/]+[^\\/]*[\\/]*$/, ""));

const sortGroups = (groups) => groups.sort((a, b) => b.latest - a.latest || a.name.localeCompare(b.name));

// GUI5-T48: a registered folder is a project even before it has a chat, so «Proyectos» shows it: every registered folder whose
// name no group has gets an empty group (the same key buildGroups gives, so a chat that comes later lands in it).
// Groups that share a name (two registered folders called alike) get a `hint`, the name of the folder that holds each one.
export function withRegisteredFolders(groups, folders) {
  const list = Array.isArray(groups) ? groups : [];
  const have = new Set(list.map((group) => group.key));
  const extra = [];
  for (const folder of folderRows(folders)) {
    const key = FOLDER_KEY + folder.id;
    if (!folder.name || have.has(key)) continue;
    have.add(key);
    extra.push({ key, name: folder.name, folderId: folder.id, folders: [folder.path], items: [], counts: {}, latest: stamp(folder.openedAt), unfiled: false });
  }
  const all = extra.length ? sortGroups([...list, ...extra]) : list;
  const seen = new Map();
  for (const group of all) if (!group.unfiled) seen.set(plain(group.name), (seen.get(plain(group.name)) || 0) + 1);
  return all.map((group) => (!group.unfiled && seen.get(plain(group.name)) > 1 ? { ...group, hint: parentName(group.folders[0]) } : group));
}

/* UX-T11 */
// Simple mode reads the history by project: «Proyectos» is each folder's group (3 chats, then «Ver N más») and «Recientes» is
// the chats that sit in no folder (the group buildGroups marks `unfiled`), newest first.
export const GROUP_LIMIT = 3;

export function splitHistory(groups) {
  const list = Array.isArray(groups) ? groups : [];
  return {
    folders: list.filter((group) => !group.unfiled),
    recent: latestFirst(list.filter((group) => group.unfiled).flatMap((group) => group.items)),
  };
}

// Every row of simple mode opens a chat: a launch #new/exec/<id>, a run #new/run/<id>, an app session #sessions/<id> (the simple
// view). A kind with no chat route of its own falls back to #sessions/<id>, never to the advanced run list.
const CHAT_SECTIONS = new Set(["new/exec", "new/run", "sessions"]);
export function chatRoute(item) {
  const route = item?.route;
  if (Array.isArray(route) && CHAT_SECTIONS.has(route[0])) return route;
  if (Array.isArray(route) && route[0] === "runs" && route[1]) return ["new/run", route[1]];
  return ["sessions", String(item?.key || "").replace(/^[a-z]+:/, "")];
}

// The «+» of «Proyectos»: opens «New chat» and puts the focus on the folder button once the chat has drawn it.
export const FOLDER_CHIP = ".ns-folder-btn";
export function focusFolderChip(doc = typeof document === "undefined" ? null : document, schedule = setTimeout, tries = 20) {
  if (!doc || typeof doc.querySelector !== "function") return false;
  const chip = doc.querySelector(FOLDER_CHIP);
  if (chip && typeof chip.focus === "function") { chip.focus(); return true; }
  if (tries > 0) schedule(() => focusFolderChip(doc, schedule, tries - 1), 50);
  return false;
}

// Is this item the one the address points at?
// A thread of simple mode ("new/run") is the route {section: "new", id} that is not a team or a plan.
// GUI5-T39c: the chat of a launch ("new/exec") is the route {section: "new", kind: "exec", id}.
export const isCurrent = (item, route) => (item.route[0] === "new/run"
  ? route.section === "new" && !route.kind && route.id === item.route[1]
  : item.route[0] === "new/exec"
    ? route.section === "new" && route.kind === "exec" && route.id === item.route[1]
    : route.section === item.route[0] && route.id === item.route[1]);

// Counts of one group in display order, only the apps that have items: [{ app, label, count }].
export function countsOf(group) {
  const known = APPS.filter((app) => group.counts[app.id]).map((app) => ({ app: app.id, label: appLabel(app.id), count: group.counts[app.id] }));
  const others = Object.keys(group.counts).filter((id) => !APP_LABEL[id]).map((id) => ({ app: id, label: appLabel(id), count: group.counts[id] }));
  return known.concat(others);
}

/* GUI4-T03 */
// The three folding sections of the bar (Oficinas, Proyectos, Recientes) show five rows and «Ver N más»; a row that waits for
// the person is always shown, so a long list never hides it. `expanded` is the person's «Ver más» for that section.
export const LIST_LIMIT = 5;

export function limitRows(rows, expanded = false, limit = LIST_LIMIT) {
  const list = Array.isArray(rows) ? rows : [];
  if (expanded) return { shown: list, hidden: 0 };
  const shown = list.filter((row, index) => index < limit || Boolean(row && row.attention));
  return { shown, hidden: list.length - shown.length };
}

// Newest first, for the «Recientes» section; the sort is stable for items without a date.
export const latestFirst = (items) => (items || []).map((item, index) => ({ item, index }))
  .sort((a, b) => lastUse(b.item) - lastUse(a.item) || a.index - b.index).map((entry) => entry.item);

// GET /gui/api/offices -> rows of the «Oficinas» section; a degraded office asks for attention. Names are untrusted text.
export function officeRows(offices) {
  return (Array.isArray(offices) ? offices : []).filter((office) => office && typeof office.id === "string")
    .map((office) => ({ id: office.id, name: String(office.name || office.id), attention: office.state === "degraded" }));
}

// GET /gui/api/projects -> rows of the «Proyectos» section.
export function projectRows(projects) {
  return (Array.isArray(projects) ? projects : []).filter((project) => project && project.id !== undefined && project.id !== null)
    .map((project) => ({ id: String(project.id), name: String(project.title || project.name || project.id), attention: false }));
}
