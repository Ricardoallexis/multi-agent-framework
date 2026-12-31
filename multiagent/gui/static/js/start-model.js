// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// «Inicio» (INI-T03), pure part: the rows of the steps that are still pending, with their actions, the hours as text to copy and
// the fixed texts. No DOM and no network, so Node tests it. The server decides which steps are done (GET /gui/api/start, INI-T02):
// a step that is done never comes back, so nothing here remembers anything. Every title and hour is plain text.
// UX-T38: the texts that name «Mock» have a twin for simple mode (`<key>_simple`), which says «test mode».
import { modeKey, onModeChange } from "./gui-mode.js";
import { officeHref } from "./route.js";
import { t, currentLanguage, onLanguageChange } from "./i18n.js";

export const POLL_MS = 4000;   // the same pace as the threads
export let REAL_MODELS_NOTE = t(modeKey("start.real_models_note"));
export let TRY_MOCK_NOTE = t(modeKey("start.try_mock_note"));
export let CHECKING_TEXT = t("start.checking");
onModeChange(() => {
  REAL_MODELS_NOTE = t(modeKey("start.real_models_note"));
  TRY_MOCK_NOTE = t(modeKey("start.try_mock_note"));
});
onLanguageChange(() => {
  REAL_MODELS_NOTE = t(modeKey("start.real_models_note"));
  TRY_MOCK_NOTE = t(modeKey("start.try_mock_note"));
  CHECKING_TEXT = t("start.checking");
});
export const START_PATH = "/gui/api/start";
export const MODELS_PATH = "/gui/api/settings/models";
export const OFFICES_PATH = "/gui/api/offices";
export const EXAMPLE_OFFICE_ID = "cafe";
export const EXAMPLE_PATH = "/gui/api/offices/example";

const link = (label, href) => ({ kind: "link", label, href });
const post = (label, path, body = {}) => ({ kind: "post", label, path, body });

// What each pending step offers. «Conectar» and «Activar» only point at «Apps y agentes»: the activation flow lives there.
function actionsFor(id, status) {
  switch (id) {
    case "install":
      return [...(status.example_available ? [post(t("start.install_example"), EXAMPLE_PATH)] : []),
              link(t("start.import_office"), "#offices")];
    case "try_mock":
      return [link(t(modeKey("start.try_mock")), status.example_installed
        ? officeHref(EXAMPLE_OFFICE_ID, "menu")
        : "#new")];
    case "connect":
      return [link(t("start.connect_agent"), "#apps")];
    case "activate":
      return status.steps?.find((step) => step.id === "activate")?.applicable === false
        ? [] : [link(t("start.activate_agent"), "#apps")];
    case "real_run":
      return [...(status.offer_real ? [{ ...post(t("start.real_models"), MODELS_PATH, { models: "real" }), note: REAL_MODELS_NOTE, confirm: true }] : []),
              link(t("start.run_your_data"), "#new")];
    default:
      return [];
  }
}

// EXA-T05: «Inicio» measures nothing. While the person has not allowed «Search for apps», the steps that need the apps say so.
const unsearched = (status) => status.discovery === null || status.discovery === "declined";

// The pending steps in the order of the server: [{ id, title, note?, actions: [{ kind: "post" | "link", label, href?, path?, body?, note?, confirm? }] }].
// `status` is the GET /gui/api/start answer, with the example-office fields added by the view.
export function startRows(status) {
  if (!status || !Array.isArray(status.steps)) return [];
  const pending = Array.isArray(status.pending) ? new Set(status.pending) : null;
  return status.steps
    .filter((step) => step && !step.done && (step.applicable === false || !pending || pending.has(step.id)))
    .map((step) => {
      const key = "start.step." + step.id;
      const title = t(step.id === "try_mock" ? modeKey("start.step.try_mock") : key);
      const row = { id: step.id, title: title === key ? String(step.title || "") : title, actions: actionsFor(step.id, status) };
      if (step.id === "try_mock") row.note = TRY_MOCK_NOTE;
      if (step.id === "connect" && unsearched(status)) row.note = t("start.discovery_note");
      if (step.id === "activate" && step.applicable === false) row.note = unsearched(status) ? t("start.discovery_note") : t("start.not_applicable");
      return row;
    });
}

// UX-T06: the «First steps» card of the welcome screen shows at most this many steps, each with its first action. It reuses
// startRows, so the steps, their order and their confirmations are the ones of «Inicio». The card never executes anything itself.
// UX-T38: while nobody can work with the person, that is the one thing it offers; the other steps stay in «Inicio».
export const FIRST_STEPS_LIMIT = 3;
export function firstSteps(status) {
  const who = whoStep(status);
  if (who) return [who];
  if (!inStartSidebar(status)) return [];
  return startRows(status).slice(0, FIRST_STEPS_LIMIT)
    .map((row) => ({ id: row.id, title: row.title, action: row.actions[0] || null }));
}

// UX-T38: the one step of the card when no app is active and no model is available (`none`), or when every app is paused, also with
// no step missing. `ready`, `unknown` and an answer without the state add nothing. The link goes to «Apps y modelos», where the
// person searches, connects or activates: nothing is done from here.
function whoStep(status) {
  const state = status ? status.who_can_work : "";
  if (state === "paused") return { id: "who", heading: t("start.who.paused"), title: t("start.who.paused_step"),
    note: t("start.who.paused_note"), action: link(t("start.who.review"), "#apps") };
  if (state !== "none") return null;
  const found = Array.isArray(status.steps) && status.steps.some((step) => step && step.id === "activate" && step.applicable !== false);
  const label = unsearched(status) ? "start.who.search" : found ? "start.activate_agent" : "start.connect_agent";
  return { id: "who", title: t("start.who.choose"), note: t("start.who.choose_note"), action: link(t(label), "#apps") };
}

// While a step is missing, the welcome screen draws the «First steps» card; before a response arrives it draws nothing.
export function inStartSidebar(status) {
  return Boolean(status) && status.all_done !== true && Array.isArray(status.pending) && status.pending.length > 0;
}

// The server's original log is kept for copying; the screen words its states in the chosen language.
export function timesText(status) {
  return status && typeof status.times_text === "string" ? status.times_text : "";
}

export function displayTimesText(status) {
  if (!status || !Array.isArray(status.steps) || !Array.isArray(status.times) || !status.install_started_at)
    return timesText(status);
  const done = new Map(status.times.map((item) => [item.id, item]));
  const lines = [t("start.times.begin", { at: status.install_started_at })];
  for (const step of status.steps) {
    const key = "start.step." + step.id;
    const title = t(key) === key ? String(step.title || step.id) : t(key);
    const finished = done.get(step.id);
    const state = finished
      ? t("start.times.done", { at: finished.done_at, minutes: new Intl.NumberFormat(currentLanguage() === "es" ? "es-MX" : "en", { maximumFractionDigits: 1 }).format(finished.minutes) })
      : t(step.applicable === false ? "start.times.not_applicable" : "start.times.pending");
    lines.push(title + ": " + state);
  }
  return lines.join("\n");
}

// «Copiar»: writes timesText(status) and nothing else. `writeText` is navigator.clipboard.writeText.
export async function copyTimes(status, writeText) {
  const text = timesText(status);
  if (!text || typeof writeText !== "function") return false;
  await writeText(text);
  return true;
}

// Return to Mock is shown when the saved setting is real, as REAL_MODELS_NOTE promises.
export function backToMockAction(status) {
  return status && status.models === "real" ? post(t(modeKey("start.back_to_mock")), MODELS_PATH, { models: "mock" }) : null;
}
