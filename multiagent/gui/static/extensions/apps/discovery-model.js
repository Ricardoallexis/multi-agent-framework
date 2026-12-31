// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Pure view-model of «Search for apps on this computer» in «Apps y agentes» (EXA-T05). No DOM and no network. Until the person
// answers «Search once», the server measures nothing and its rows say `consent_required`; this module only turns that answer and
// the fixed presets into texts and buttons. Everything from the server is plain text; no command here is ever run by the page.
import "./i18n.js";
import { knownAppName } from "../../js/app-names.js";
import { t } from "../../js/i18n.js";
import { fmtDate } from "../../js/text.js";

export const DISCOVERY_PATH = "/gui/api/connections/discovery";
export const CONSENT_REQUIRED = "consent_required";

const PRESET_LABELS = {
  claude: "Claude Code",
  codex: "Codex CLI",
  copilot: "GitHub Copilot CLI",
  agy: "Antigravity (agy)",
};
// USO-T19: advanced names the program that is installed; simple, the app.
const presetName = (app, advanced) => (advanced ? PRESET_LABELS[app] : knownAppName(app)) || app;
// EXA-T20a: the apps whose help may be read (their adapter passes the effort), in the order of their lines.
const HELP_APPS = ["codex", "copilot"];

// A row nobody measured: its reason says so, or it is an activated executor that stays available without a measurement.
export const isUnsearched = (row) => Boolean(row) && row.reason === CONSENT_REQUIRED;
export const wasNotMeasured = (row) => Boolean(row) && (row.reason === CONSENT_REQUIRED || row.discovery === CONSENT_REQUIRED);

// UX-T23: a yes comes back at once (measure: false) and the page checks the apps one by one, so the search shows its progress.
export const answerBody = (answer) => (answer === "accepted" ? { answer: "accepted", measure: false } : { answer: "declined" });
// EXA-T20a: the separate answer to reading the help. It goes to the same route and carries nothing else.
export const helpReadBody = (answer) => ({ help_read: answer === "accepted" ? "accepted" : "declined" });

const text = (value) => (typeof value === "string" ? value.trim() : "");

// MOD-T10: every command the server names, in its order. The page has no list of its own, so none is left out.
function readLines(reads) {
  const source = reads && typeof reads === "object" ? reads : {};
  return Object.keys(source).filter((app) => Array.isArray(source[app]))
    .flatMap((app) => source[app].filter(Array.isArray).map((args) => `${app} ${args.map(String).join(" ")}`));
}

// The official install commands of the presets (the same list as the install console). agy has none: it is information only.
export function presetLines(presets, advanced) {
  return (Array.isArray(presets) ? presets : []).filter((item) => item && typeof item.app === "string").map((item) => {
    const name = presetName(item.app, advanced);
    const command = Array.isArray(item.install?.command) ? item.install.command.map(String).join(" ") : "";
    if (!command) return { app: item.app, name, installable: false, command: null, source: null, sourceDate: null, text: t("ext.apps.discovery.preset_none", { name }) };
    return {
      app: item.app,
      name,
      installable: true,
      text: advanced
        ? t("ext.apps.discovery.preset_command", { name, command })
        : name,
      command: advanced ? command : null,
      source: advanced ? text(item.install.source) : null,
      sourceDate: advanced ? text(item.install.source_date) : null,
    };
  });
}

// EXA-T20a: one short line per app whose help was read: the level names (never the help text) and the version.
function recordLines(records, advanced) {
  const source = records && typeof records === "object" ? records : {};
  return HELP_APPS.filter((app) => source[app] && typeof source[app] === "object").map((app) => {
    const record = source[app];
    const levels = Array.isArray(record.levels) ? record.levels.filter((level) => typeof level === "string") : [];
    const key = record.outcome === "listed_in_help" && levels.length > 0 ? "ext.apps.help_read.levels"
      : record.outcome === "none_found" ? "ext.apps.help_read.none_found" : "ext.apps.help_read.unreadable";
    return { app, text: t(key, { name: presetName(app, advanced), version: text(record.version) || "?", levels: levels.join(", ") }) };
  });
}

// EXA-T20a: the question «Read the effort levels in the help», apart from the search question. It shows once the search
// was allowed, or once it has an answer of its own (so it can be withdrawn). An old search yes leaves it unanswered.
export function helpReadView(discovery, searchAnswer, advanced) {
  const source = discovery && discovery.help_read && typeof discovery.help_read === "object" ? discovery.help_read : {};
  const answer = source.answer === "accepted" || source.answer === "declined" ? source.answer : null;
  const when = text(source.at) ? fmtDate(source.at) : "";
  return {
    state: answer || "unanswered",
    answer,
    visible: searchAnswer === "accepted" || answer !== null,
    title: t("ext.apps.help_read.title"),
    summary: t(answer === "accepted" ? "ext.apps.help_read.summary_accepted"
      : answer === "declined" ? "ext.apps.help_read.summary_declined" : "ext.apps.help_read.summary"),
    readsTitle: advanced ? t("ext.apps.help_read.reads_intro") : null,
    commands: advanced ? readLines(source.reads) : [],
    waiting: answer === "accepted" && searchAnswer !== "accepted" ? t("ext.apps.help_read.needs_search") : null,
    note: t("ext.apps.help_read.note"),                    // fixed: the help text is never kept, shown or sent
    answered: answer && when ? t(answer === "accepted" ? "ext.apps.help_read.accepted_at" : "ext.apps.help_read.declined_at", { when }) : null,
    buttons: answer === "accepted"
      ? [{ id: "help_withdraw", answer: "declined", label: t("ext.apps.help_read.withdraw"), primary: false }]
      : [{ id: "help_accept", answer: "accepted", label: t("ext.apps.help_read.accept"), primary: true },
        ...(answer === null ? [{ id: "help_decline", answer: "declined", label: t("ext.apps.help_read.decline"), primary: false }] : [])],
    levels: recordLines(source.records, advanced),
  };
}

// UX-T23: the question nobody answered yet is the first step of the page; an answered one goes after the apps.
export const isUnanswered = (discovery) => Boolean(discovery) && typeof discovery === "object"
  && discovery.answer !== "accepted" && discovery.answer !== "declined";

// What the card draws. `discovery` is GET /gui/api/connections/discovery (or the `discovery` of the PUT answer).
export function discoveryView(discovery, mode = "advanced") {
  if (!discovery || typeof discovery !== "object") return null;
  const advanced = mode !== "simple";
  const answer = discovery.answer === "accepted" || discovery.answer === "declined" ? discovery.answer : null;
  const summary = answer === "accepted" ? t("ext.apps.discovery.summary_accepted")
    : answer === "declined" ? t("ext.apps.discovery.summary_declined")
      : t("ext.apps.discovery.summary");
  const when = text(discovery.at) ? fmtDate(discovery.at) : "";
  const buttons = answer === "accepted"
    ? [{ id: "withdraw", answer: "declined", label: t("ext.apps.discovery.withdraw"), primary: false }]
    : [{ id: "accept", answer: "accepted", label: t("ext.apps.discovery.accept"), primary: true },
      ...(answer === null ? [{ id: "decline", answer: "declined", label: t("ext.apps.discovery.decline"), primary: false }] : [])];
  const lines = [];
  if (advanced) {
    const reads = readLines(discovery.reads);
    if (reads.length) lines.push({ kind: "reads", title: t("ext.apps.discovery.reads_intro"), commands: reads });
    lines.push({ kind: "stored", text: t("ext.apps.discovery.stored", { file: text(discovery.stored_in) || "gui-settings.json" }) });
  }
  return {
    state: answer || "unanswered",
    answer,
    title: t("ext.apps.discovery.title"),
    summary,
    // EXA-T17: the five CLIs it looks for, in fixed places only (never the whole disk), and the way out: «Choose file…».
    scope: t(advanced ? "ext.apps.discovery.scope_places" : "ext.apps.discovery.scope"),
    lines,
    note: t("ext.apps.discovery.note"),                       // fixed: what the consent never releases
    answered: answer && when ? t(answer === "accepted" ? "ext.apps.discovery.accepted_at" : "ext.apps.discovery.declined_at", { when }) : null,
    buttons,
    presetsTitle: advanced ? t("ext.apps.discovery.presets_title") : null,
    presetsNote: t("ext.apps.discovery.presets_note"),
    presets: presetLines(discovery.presets, advanced),
    helpRead: helpReadView(discovery, answer, advanced),   // EXA-T20a
  };
}
