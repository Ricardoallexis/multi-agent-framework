// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// What the shell remembers between visits (GUI2-T02): whether the right panel was left open. It is a convenience of
// this browser only, so every access to localStorage sits in try/catch (private windows, blocked site data and the
// like throw or return nothing) and the page works the same without it.
const PANEL_KEY = "multiagent.gui.right-panel";

// Below this width the right panel is laid over the content and the sidebar becomes a drawer (app.css agrees).
export const WIDE_QUERY = "(min-width: 900px)";
export const NARROW_QUERY = "(max-width: 899.98px)";

// GUI3-T04: «Contexto» starts closed at every width, so the content comes first; the person opens it and the choice is
// remembered (readPanelOpen).
export function defaultPanelOpen() {
  return false;
}

// The only two places that touch localStorage; every stored choice goes through them.
function readStored(key) {
  try { return window.localStorage.getItem(key); } catch (_) { /* storage blocked: no stored choice */ }
  return null;
}

function writeStored(key, value) {
  try { window.localStorage.setItem(key, value); } catch (_) { /* storage blocked: not remembered */ }
}

// A function, not a const: i18n.js reads the preference while this module is still being linked (import cycle).
function languageKey() { return "multiagent.gui.language"; }

export function readLanguagePreference() {
  const value = readStored(languageKey());
  return value === "en" || value === "es" ? value : "auto";
}

export function writeLanguagePreference(choice) {
  writeStored(languageKey(), choice);
}

export function readPanelOpen(fallback) {
  const value = readStored(PANEL_KEY);
  if (value === "open") return true;
  if (value === "closed") return false;
  return fallback;
}

export function writePanelOpen(open) {
  writeStored(PANEL_KEY, open ? "open" : "closed");
}

// RWD-T03: whether the pending inbox may raise browser notifications. null means "never chosen" (the caller keeps its default).
const NOTIFICATIONS_KEY = "multiagent.gui.pending-notifications";

export function readNotificationsEnabled() {
  const value = readStored(NOTIFICATIONS_KEY);
  if (value === "true") return true;
  if (value === "false") return false;
  return null;
}

export function writeNotificationsEnabled(enabled) {
  writeStored(NOTIFICATIONS_KEY, enabled ? "true" : "false");
}

// GUI3-T02: help mode. Off by default: the "?" blocks stay hidden until the user asks for them (button or F1). Without
// storage the mode comes back off.
const HELP_MODE_KEY = "multiagent.gui.help-mode";

export function readHelpMode() {
  return readStored(HELP_MODE_KEY) === "on";
}

export function writeHelpMode(on) {
  writeStored(HELP_MODE_KEY, on ? "on" : "off");
  announceChoice({ help: Boolean(on) });
}

// F1 toggles help mode and nothing else is captured; the modified combinations keep their browser meaning.
export function isHelpKey(event) {
  return Boolean(event) && event.key === "F1" && !event.ctrlKey && !event.altKey && !event.shiftKey && !event.metaKey && !event.isComposing;
}

// GUI3-T03: navigation choices and the one-time introduction to Más.
const PINNED_KEY = "multiagent.gui.pinned-sections";
const MORE_NOTICE_KEY = "multiagent.gui.more-notice";

export function readPinnedSections() {
  try {
    const value = JSON.parse(readStored(PINNED_KEY) || "[]");
    return Array.isArray(value) ? value.filter((id) => typeof id === "string") : [];
  } catch (_) { return []; }
}

export function readMoreNoticeSeen() {
  return readStored(MORE_NOTICE_KEY) === "seen";
}

export function writeMoreNoticeSeen() {
  writeStored(MORE_NOTICE_KEY, "seen");
}

// UX-T02: the one-time invitation of «Pendientes» (simple mode) to turn on notifications in «Personalizar › Avisos». It is
// "seen" once the person closes it or follows its link. Without storage the mark lasts while the page stays open, so the
// invitation comes back on the next load and can be closed again. «Restablecer» clears it (writeNotifyInviteSeen(false)).
const NOTIFY_INVITE_KEY = "multiagent.gui.notify-invite";
let notifyInviteClosed = false;

export function readNotifyInviteSeen() {
  return notifyInviteClosed || readStored(NOTIFY_INVITE_KEY) === "seen";
}

export function writeNotifyInviteSeen(seen = true) {
  notifyInviteClosed = Boolean(seen);
  writeStored(NOTIFY_INVITE_KEY, seen ? "seen" : "");
}

// GUI3-T04: the mode of each card of the «Contexto» panel ({ card name: "auto" | "always" | "never" }). Without storage, or
// with a stored value that is not valid, the cards keep the mode they registered (context-model.js). The screen that changes
// them is GUI3-T07's.
import { normalizeModes } from "./context-model.js";

const CONTEXT_CARDS_KEY = "multiagent.gui.context-cards";

export function readCardModes() {
  try { return normalizeModes(JSON.parse(readStored(CONTEXT_CARDS_KEY) || "{}")); } catch (_) { return {}; }
}

export function writeCardModes(modes) {
  writeStored(CONTEXT_CARDS_KEY, JSON.stringify(normalizeModes(modes)));
  announceChoice({ modes: normalizeModes(modes) });
}

// GUI3-T06: the entry box starts in the last chosen mode, even when storage is blocked.
const NEW_SESSION_MODE_KEY = "multiagent.gui.new-session-mode";

export function readNewSessionMode() {
  return readStored(NEW_SESSION_MODE_KEY) === "single" ? "single" : "orchestrator";
}

export function writeNewSessionMode(mode) {
  writeStored(NEW_SESSION_MODE_KEY, mode === "single" ? "single" : "orchestrator");
}

// OFA-T19A: which app does each job of an office and how its last request went, as [run id, record] pairs of ids and reasons, never
// a text. office-step.js decides what is worth keeping; here only something that is a list comes back.
const OFFICE_STEPS_KEY = "multiagent.gui.office_step";

export function readOfficeSteps() {
  try {
    const value = JSON.parse(readStored(OFFICE_STEPS_KEY) || "[]");
    return Array.isArray(value) ? value : [];
  } catch (_) { return []; }
}

export function writeOfficeSteps(records) {
  writeStored(OFFICE_STEPS_KEY, JSON.stringify(records));
}

// GUI5-T27: «New session» opens again on the project folder chosen last. Only the folder's id is kept, never its path; the
// start screen looks the id up in the server's list, so a folder taken off the list is forgotten. "" forgets the choice.
const NEW_SESSION_FOLDER_KEY = "multiagent.gui.new-session-folder";
const FOLDER_ID = /^[A-Za-z0-9_-]{1,64}$/;

export function readNewSessionFolder() {
  const value = readStored(NEW_SESSION_FOLDER_KEY);
  return typeof value === "string" && FOLDER_ID.test(value) ? value : "";
}

export function writeNewSessionFolder(id) {
  writeStored(NEW_SESSION_FOLDER_KEY, typeof id === "string" && FOLDER_ID.test(id) ? id : "");
}

// UX-T07: «New session» opens on the app used last in this browser. Only the app's id is kept (never a model or an effort);
// the screen takes the model and effort the app starts with. "" forgets the choice (the app is no longer active).
const NEW_SESSION_EXECUTOR_KEY = "multiagent.gui.new-session-executor";
const EXECUTOR_ID = /^[A-Za-z0-9_-]{1,64}$/;

export function readNewSessionExecutor() {
  const value = readStored(NEW_SESSION_EXECUTOR_KEY);
  return typeof value === "string" && EXECUTOR_ID.test(value) ? value : "";
}

export function writeNewSessionExecutor(id) {
  writeStored(NEW_SESSION_EXECUTOR_KEY, typeof id === "string" && EXECUTOR_ID.test(id) ? id : "");
}

/* GUI3-T07 */
// «Personalizar» changes three stored choices (the pinned sections, the modes of the cards, help mode). Whoever draws one of
// them hears the change through onChoiceChange as { pinned } | { modes } | { help }: the value travels with the message, so the
// choice applies to the open page even when storage is blocked (it is then just not remembered).
const choiceListeners = new Set();

function announceChoice(change) {
  for (const listener of [...choiceListeners]) {
    try { listener(change); } catch (_) { /* one listener must not stop the others */ }
  }
}

export function onChoiceChange(listener) {
  choiceListeners.add(listener);
  return () => choiceListeners.delete(listener);
}

export function writePinnedSections(ids) {
  const list = [...new Set(Array.isArray(ids) ? ids.filter((id) => typeof id === "string") : [])];
  writeStored(PINNED_KEY, JSON.stringify(list));
  announceChoice({ pinned: list });
}

// «Restablecer»: the sidebar, the cards, help mode, (GUI3-T09) the accent and (UX-T02) the notifications invitation of
// «Pendientes» go back to their defaults.
export function resetChoices() {
  writePinnedSections([]);
  writeCardModes({});
  writeHelpMode(false);
  writeAccent(DEFAULT_ACCENT);
  writeNotifyInviteSeen(false);
}

// Does this browser remember a choice? It writes and reads back a probe through the same two functions as everything else.
const PROBE_KEY = "multiagent.gui.storage-probe";

export function storageRemembers() {
  writeStored(PROBE_KEY, "1");
  return readStored(PROBE_KEY) === "1";
}

/* GUI3-T09 */
// The accent palette ("neutral", "azul", "verde" or "violeta"; customize-model.js lists them, app.css holds the colours).
// Without storage, or with a stored id that does not exist, it is "neutral". The change is announced as { accent }.
import { DEFAULT_ACCENT, normalizeAccent } from "./customize-model.js";

const ACCENT_KEY = "multiagent.gui.accent";

export function readAccent() {
  return normalizeAccent(readStored(ACCENT_KEY));
}

export function writeAccent(id) {
  const accent = normalizeAccent(id);
  writeStored(ACCENT_KEY, accent);
  announceChoice({ accent });
}

/* GUI4-T03 */
// B1: the width of the sidebar and of the «Contexto» panel is the person's. Both are stored as whole pixels (the panel's
// «hidden» choice is the one it always had, readPanelOpen; the sidebar's is readSideHidden). Without storage the widths
// come back as the defaults. A width dragged below HIDE_BELOW px hides the pane; shell.js applies the numbers through
// element.style.setProperty (CSSOM, which `style-src 'self'` does not block), never through a style attribute.
export const HIDE_BELOW = 18;
export const PANES = Object.freeze({
  side: Object.freeze({ min: 220, max: 340, def: 264, steps: Object.freeze([220, 264, 340]), key: "multiagent.gui.side-width" }),
  panel: Object.freeze({ min: 240, max: 400, def: 300, steps: Object.freeze([240, 300, 400]), key: "multiagent.gui.panel-width" }),
});
const SIDE_HIDDEN_KEY = "multiagent.gui.side-hidden";
export const KEY_STEP = 16;

// px (a drag) -> { hidden } when it is dragged to the edge, otherwise { width } kept inside the pane's range.
export function resolvePaneWidth(kind, px) {
  const pane = PANES[kind];
  const value = Number(px);
  if (!pane || !Number.isFinite(value)) return { hidden: false, width: pane ? pane.def : 0 };
  if (value < HIDE_BELOW) return { hidden: true, width: pane.def };
  return { hidden: false, width: Math.min(pane.max, Math.max(pane.min, Math.round(value))) };
}

// The arrow keys of the separator: ArrowLeft/ArrowRight move the edge, Home and End go to the ends, nothing else is used.
// `edge` is "right" for the sidebar (its edge moves with the arrow) and "left" for the panel (opposite direction).
export function keyWidth(kind, current, key, edge) {
  const pane = PANES[kind];
  if (!pane) return current;
  const grow = (edge === "left" ? key === "ArrowLeft" : key === "ArrowRight");
  const shrink = (edge === "left" ? key === "ArrowRight" : key === "ArrowLeft");
  if (key === "Home") return pane.min;
  if (key === "End") return pane.max;
  if (grow) return Math.min(pane.max, current + KEY_STEP);
  if (shrink) return Math.max(pane.min, current - KEY_STEP);
  return current;
}

export function readPaneWidth(kind) {
  const pane = PANES[kind];
  if (!pane) return null;
  const value = Number(readStored(pane.key));
  return Number.isFinite(value) && value >= pane.min && value <= pane.max ? Math.round(value) : null;
}

export function writePaneWidth(kind, width) {
  const pane = PANES[kind];
  if (!pane) return;
  if (width === null) writeStored(pane.key, "");   // «restablecer»: the default again
  else writeStored(pane.key, String(resolvePaneWidth(kind, width).width));
}

export function readSideHidden() {
  return readStored(SIDE_HIDDEN_KEY) === "hidden";
}

export function writeSideHidden(hidden) {
  writeStored(SIDE_HIDDEN_KEY, hidden ? "hidden" : "shown");
}

// The sections of the sidebar that the person folded ({ id: false }); an id that was never folded is open.
const SIDE_SECTIONS_KEY = "multiagent.gui.side-sections";

export function readSectionOpen(id, fallback = true) {   // UX-T11: «Tableros» starts folded until the person opens it
  try {
    const value = JSON.parse(readStored(SIDE_SECTIONS_KEY) || "{}");
    if (value && typeof value === "object" && typeof value[id] === "boolean") return value[id];
    return fallback;
  } catch (_) { return fallback; }
}

export function writeSectionOpen(id, open) {
  let value = {};
  try { value = JSON.parse(readStored(SIDE_SECTIONS_KEY) || "{}") || {}; } catch (_) { value = {}; }
  if (typeof value !== "object" || Array.isArray(value)) value = {};
  value[String(id)] = Boolean(open);
  writeStored(SIDE_SECTIONS_KEY, JSON.stringify(value));
}

// Ctrl+B (⌘B on a Mac) hides and shows the sidebar. A browser may keep that key for itself; the buttons do the same.
export function isSidebarKey(event) {
  return Boolean(event) && String(event.key).toLowerCase() === "b" && Boolean(event.ctrlKey || event.metaKey)
    && !event.altKey && !event.shiftKey && !event.isComposing;
}

/* MAP-T01 */
// The layout of the work map ("list" | "tree") that the person chose last; the map opens as a list without it.
const MAP_LAYOUT_KEY = "multiagent.gui.work-map-layout";

export function readMapLayout() {
  const value = readStored(MAP_LAYOUT_KEY);
  return value === "tree" || value === "list" ? value : null;
}

export function writeMapLayout(layout) {
  writeStored(MAP_LAYOUT_KEY, layout === "tree" ? "tree" : "list");
}

/* AVZ-T03 */
// The stages of a project that the person hid in this browser (nothing about it is kept on the server). The choice is a list of
// stage ids per project; an id the project no longer has is ignored by the view. Storage that fails means no hidden stages.
const HIDDEN_STAGES_KEY = "multiagent.gui.project-hidden-stages";

function readHiddenTable() {
  let value;
  try { value = JSON.parse(readStored(HIDDEN_STAGES_KEY) || "{}"); } catch (_) { value = {}; }
  return value && typeof value === "object" && !Array.isArray(value) ? value : {};
}

export function readHiddenStages(projectId) {
  const ids = readHiddenTable()[String(projectId)];
  return Array.isArray(ids) ? ids.filter((id) => typeof id === "string") : [];
}

export function writeHiddenStages(projectId, ids) {
  const table = readHiddenTable();
  const list = [...new Set((Array.isArray(ids) ? ids : []).filter((id) => typeof id === "string"))];
  if (list.length) table[String(projectId)] = list; else delete table[String(projectId)];
  writeStored(HIDDEN_STAGES_KEY, JSON.stringify(table));
}

/* UX-T33 */
// The effort level the person chose last. It is one for every app and model, in the chat and in the offices; without a choice it is
// «Normal». Where the browser keeps nothing, it lasts until the page is loaded again.
const EFFORT_KEY = "multiagent.gui.effort";
const EFFORTS = ["none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"];
let effortNow = "medium";

export function readEffort() {
  const value = readStored(EFFORT_KEY);
  return EFFORTS.includes(value) ? value : effortNow;
}

export function writeEffort(level) {
  if (!EFFORTS.includes(level)) return;
  effortNow = level;
  writeStored(EFFORT_KEY, level);
}
