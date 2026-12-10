// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// What the left sidebar lists (GUI2-T02), as plain functions with no DOM: sessions, framework runs and open activities
// become items; items become project groups with a status dot and a count per kind. Only API fields are read.
import { sessionTitle, statusInfo as sessionStatus } from "./session-text.js";
import { statusInfo as runStatus } from "./text.js";
import { DEFAULT_LABELS, labelEntry, labelSet, statusText } from "./ui/labels.js";
import { currentMode, visibleIn } from "./gui-mode.js";
import { t } from "./i18n.js";
import { APP_NAMES, appKey, knownAppName } from "./app-names.js";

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

// Runs: waiting for a person or paused still count as work in progress; failed and interrupted runs are errors.
const RUN_DOT = {
  queued: "working", running: "working", waiting_human: "working", paused: "working",
  failed: "error", interrupted: "error",
};
export const runDot = (status) => RUN_DOT[status] || "finished";

export const NO_PROJECT = "shell.no_project";

// GUI5-T27: with no CLI session to show, simple mode invites the person to choose a project folder in «New session»; only
// advanced mode names the gui_session_roots setting.
export const sessionRootsHint = (mode) => (mode === "simple" ? "shell.session_roots_hint_simple" : "shell.session_roots_hint");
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
    .map((folder) => ({ id: folder.id, path: String(folder.path || ""), name: String(folder.name || "").trim() || folderName(folder.path) }));
}

// The registered folder (a folderRows row) that holds `cwd`, the innermost one; null when none does.
export function folderOf(cwd, folders) {
  let found = null;
  for (const folder of folders || []) {
    if (inFolder(cwd, folder.path) && (!found || pathKey(folder.path).length > pathKey(found.path).length)) found = folder;
  }
  return found;
}

// A launch with no folder works in «<local_dir>/executor_runs/task-gui-executor-<hex>» (services/executors.py).
const LAUNCH_WORKDIR = /(?:^|[\\/])task-gui-executor-[0-9a-f]+[\\/]*$/i;

// The app's own session of a launch the history lists already: its `task_ids` names a listed launch, or its `cwd` is the
// work folder of a launch with no folder (before the app's session is linked to the task).
export const isLaunchSession = (session, launchIds) => LAUNCH_WORKDIR.test(String(session.cwd || ""))
  || (Array.isArray(session.task_ids) && session.task_ids.some((id) => launchIds.has(id)));

// sessions: the "sessions" array of GET /gui/api/sessions. Framework runs that appear there are left out (the runs
// list has them with their real status), and so are subagents (they belong to their parent session).
// GUI5-T39c: `launches` (GET /gui/api/executors/launches) leaves out the sessions their rows stand for (isLaunchSession),
// and `folders` (GET /gui/api/project-folders) gives a session in a registered folder that folder's name (folderOf).
export function sessionItems(sessions, { launches = [], folders = [] } = {}) {
  const launchIds = new Set((Array.isArray(launches) ? launches : []).map((launch) => launch?.task_id).filter(Boolean));
  const registered = folderRows(folders);
  return (sessions || [])
    .filter((session) => session.source !== "framework" && !session.parent_id && !isLaunchSession(session, launchIds))
    .map((session) => {
      const dot = sessionDot(session.status);
      const home = folderOf(session.cwd, registered);
      return {
        key: session.id, kind: "session", app: session.source, title: sessionTitle(session),
        project: home?.name || folderName(session.cwd) || noProjectLabel(), folder: session.cwd || "",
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

// launches: the "launches" of GET /gui/api/executors/launches; folders: the registered folders. Each launch is a row with
// its title, the app it ran in (the app-names.js key), its registered folder's name (folderOf's rule) and the address of
// its chat, «#new/exec/<task id>».
export function launchItems(launches, folders = []) {
  const byId = new Map(folderRows(folders).map((folder) => [folder.id, folder]));
  return (Array.isArray(launches) ? launches : []).filter((launch) => launch && typeof launch.task_id === "string" && launch.task_id)
    .map((launch) => {
      const folder = (launch.folder_id && byId.get(launch.folder_id)) || null;
      const status = launchRunStatus(launch);
      const executor = launch.executor_id;
      return {
        key: "launch:" + launch.task_id, kind: "launch", app: appKey(executor) || (executor ? String(executor) : "executor"),
        title: String(launch.title || "").trim() || t("new_session.single_executor_session"),
        project: folder?.name || noProjectLabel(), folder: folder ? folder.path : "",
        dot: runDot(status), detail: runStatus(status).label, updatedAt: launch.updated_at || launch.created_at || null,
        route: ["new/exec", launch.task_id],
      };
    });
}

// runs: the array of GET /gui/api/runs. In simple mode a run opens its thread (#new/run/<id>), not the advanced list.
export function runItems(runs, mode = "advanced") {
  const section = mode === "simple" ? "new/run" : "runs";
  return (runs || []).map((run) => {
    const dot = runDot(run.status);
    return {
      key: "run:" + run.id, kind: "run", app: "workflow", title: run.workflow_id || run.id,
      project: String(run.project_name || "").trim() || noProjectLabel(), folder: "",
      dot, detail: runStatus(run.status).label, updatedAt: run.updated_at || run.created_at || null,
      route: [section, run.id], attention: run.status === "waiting_human",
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

// Lower case without accents, so "ejecucion" finds "Ejecución".
const plain = (text) => String(text || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();

// Every word of the query must appear in the title, project, app, state or detail of the item.
export function matches(item, query) {
  const words = plain(query).split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const haystack = plain([item.title, item.project, appLabel(item.app), DOTS[item.dot], item.detail, item.who].join(" "));
  return words.every((word) => haystack.includes(word));
}

// items -> groups by project (the folder name of a session, the project name of a run; same name = same group),
// newest first, with the count of each app among the items that match the query.
export function buildGroups(items, query = "") {
  const byProject = new Map();
  for (const item of items) {
    if (!matches(item, query)) continue;
    const id = plain(item.project);
    if (!byProject.has(id)) {
      byProject.set(id, { key: id, name: item.project, folders: [], items: [], counts: {}, latest: 0, unfiled: id === plain(noProjectLabel()) });
    }
    const group = byProject.get(id);
    group.items.push(item);
    if (item.folder && !group.folders.includes(item.folder)) group.folders.push(item.folder);
    group.counts[item.app] = (group.counts[item.app] || 0) + 1;
    group.latest = Math.max(group.latest, stamp(item.updatedAt));
  }
  const groups = [...byProject.values()];
  for (const group of groups) group.items.sort((a, b) => stamp(b.updatedAt) - stamp(a.updatedAt));
  groups.sort((a, b) => b.latest - a.latest || a.name.localeCompare(b.name));
  return groups;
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
  .sort((a, b) => stamp(b.item.updatedAt) - stamp(a.item.updatedAt) || a.index - b.index).map((entry) => entry.item);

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
