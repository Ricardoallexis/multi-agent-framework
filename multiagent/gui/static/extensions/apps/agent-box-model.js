// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// The box of one app in «Apps» (AGE-T01): one box with every way to use the app, from the table `agents` of the server
// (services/app_ways.py) and the entries of model.js. No DOM and no network.
//
// No rule here names an app: what a way says depends on its kind, so a new entry of the table gets its box without a change.
// The state, the permission and the button of a way stay in its own row; what belongs to the whole app (its quota, its limit and
// its models) is said once, in the head of the box.
import "./i18n.js";
import { currentLanguage, t } from "../../js/i18n.js";
import { groupAgyModels } from "../../js/model-picker-model.js";
import { pauseText } from "../../js/new-session-model.js";

const KINDS = ["tasks", "live", "own_app", "key"];
const kindOf = (kind) => (KINDS.includes(kind) ? kind : "other");
export const wayName = (kind) => t(`ext.apps.way.${kindOf(kind)}`);
const wayWhy = (kind) => t(`ext.apps.way.${kindOf(kind)}.why`);

const isAgent = (agent) => Boolean(agent) && typeof agent === "object" && typeof agent.id === "string" && Boolean(agent.id) && Array.isArray(agent.ways);
const isWay = (way) => Boolean(way) && typeof way === "object" && typeof way.kind === "string";

// The states of a way that have a text of their own; the other ones use the text of the closed card.
const STATE_TEXTS = {
  paused: "ext.apps.box.state.paused",
  recheck: "ext.apps.box.state.recheck",
  timed_out: "ext.apps.status.timed_out",
  conflict: "ext.apps.status.conflict",
};

function stateOf(item) {
  if (item.way.waiting) return { on: false, text: item.simpleState };
  if (item.way.kind === "ready") return { on: true, text: t("ext.apps.box.state.on") };
  return { on: false, text: t(STATE_TEXTS[item.way.kind] || `ext.apps.state.${item.way.kind}`) };
}

// Does this row wait for the person? The recommended way asks until it works. Another way asks only when the person already turned
// it on and it stopped working: one that was never activated is an option, not a pending step.
function asks(item, recommended) {
  if (item.way.waiting || item.way.kind === "ready") return false;
  return recommended || ["paused", "recheck"].includes(item.way.kind) || item.activation?.state === "active";
}

const chip = (status, text, tone, shape, explanation, pulse = false) => ({ status, text, tone, shape, explanation, pulse });
const WAITING_CHIPS = ["checking", "updating", "unsearched", "unknown"];

function chipOf({ items, main, noneInstalled, onlyLive }) {
  const limited = items.find((item) => item.limited);
  if (limited) return chip("limit_reached", limited.limitText, "danger", "square", t("ext.apps.chip.limit_reached"));
  if (!main || main.way.waiting) {
    const status = main && WAITING_CHIPS.includes(main.chip.status) ? main.chip.status : "unknown";
    return chip(status, main ? main.simpleState : t("ext.apps.status.unknown"), "neutral", "ring", t(`ext.apps.chip.${status}`),
      status === "checking" || status === "updating");
  }
  if (noneInstalled) return chip("not_installed", t("ext.apps.box.none_installed"), "neutral", "ring", t("ext.apps.chip.not_installed"));
  if (main.way.kind === "ready") return chip("ready", t("ext.apps.box.ready"), "success", "disc", t("ext.apps.chip.active"));
  if (main.way.kind === "timed_out") return chip("timed_out", t("ext.apps.status.timed_out"), "warning", "diamond", t("ext.apps.chip.timed_out"));
  if (main.way.kind === "conflict") return chip("conflict", t("ext.apps.status.conflict"), "danger", "square", t("ext.apps.chip.conflict"));
  if (onlyLive) return chip("live_only", t("ext.apps.box.live_only"), "warning", "diamond", onlyLive);
  if (main.way.kind === "paused") return chip("paused", t("ext.apps.state.paused"), "warning", "diamond", t("ext.apps.chip.paused"));
  return chip("missing_step", t("ext.apps.status.missing_step"), "warning", "diamond", t("ext.apps.chip.missing_step"));
}

function makeBox(agent, byId, jobsReady) {
  const given = agent.ways.filter(isWay);
  const rowOf = (way) => (way.status === "connected" && way.kind !== "key" && byId.get(way.connection_id)) || null;
  const items = [...new Set(given.map(rowOf).filter(Boolean))];
  const first = given.find((way) => way.recommended === true) || given[0];
  const main = (first && rowOf(first)) || items[0] || null;
  const noneInstalled = items.length > 0 && items.every((item) => !item.way.waiting && item.way.kind === "install");
  const quietBox = noneInstalled && jobsReady;
  const talksLive = given.some((way) => way.kind === "live" && rowOf(way) && rowOf(way) !== main && rowOf(way).activation?.state === "active");
  // Whatever step the recommended way needs, it was never turned on; a pause is not that, and its line says it.
  const neverOn = Boolean(main?.activation) && !["active", "paused"].includes(main.activation.state);
  const onlyLive = talksLive && neverOn && !main.way.waiting
    ? t("ext.apps.box.only_live", { way: wayName(first.kind) }) : "";
  // Without the app itself there is one step: the one of the recommended way. The others wait for it without a button.
  const quiet = (item) => noneInstalled && item !== main;
  const asking = items.filter((item) => !quietBox && !quiet(item) && asks(item, item === main));
  const withQuota = items.find((item) => item.quotaDetail.length > 0);
  return {
    id: agent.id,
    name: typeof agent.name === "string" && agent.name ? agent.name : agent.id,
    key: [agent.id, ...items.map((item) => item.id)].join("/"),   // the rows of a box are fixed while it is on the screen
    items,
    ways: given.map((way, index) => {
      const item = rowOf(way);
      const service = way.kind === "key" ? byId.get(way.connection_id) : null;
      return {
        id: `${index}-${way.kind}`,
        kind: way.kind,
        name: wayName(way.kind),
        why: wayWhy(way.kind) + (way.kind === "tasks" && way.personal_connectors_isolated === true
          ? ` ${t("ext.apps.way.tasks.isolated")}` : ""),
        recommended: way.recommended === true,
        item,
        quiet: Boolean(item) && quiet(item),
        openable: way.kind === "own_app" && way.openable === true,
        mayOpenInstaller: way.kind === "own_app" && way.may_open_installer === true,
        // A key has no state here: its card, in the other services, says it.
        state: way.kind === "key" ? null : item ? stateOf(item)
          : { on: false, text: t(way.status === "by_hand" ? "ext.apps.box.by_hand" : way.status === "connected" ? "ext.apps.unknown" : "ext.apps.box.not_yet") },
        service: service ? { id: service.id, label: service.label } : null,
      };
    }),
    chip: chipOf({ items, main, noneInstalled, onlyLive }),
    notice: onlyLive,
    quota: withQuota ? withQuota.quotaDetail : [],
    quotaShort: withQuota ? withQuota.simpleQuota : "",
    warning: items.map((item) => item.warning).find(Boolean) || null,
    asks: asking.length > 0,
    quiet: quietBox,
    primaryId: asking.length > 0 ? asking[0].id : null,
    settled: items.every((item) => !item.way.waiting),
  };
}

// The name of the app of each row of the table: a row that brings no name of its own is called like its app, never by its id.
export const namesOfRows = (agents) => new Map((Array.isArray(agents) ? agents : []).filter(isAgent)
  .flatMap((agent) => (typeof agent.name === "string" ? agent.ways.filter(isWay).map((way) => [way.connection_id, agent.name]) : [])));

// `agents` is the field of the server; anything that is not an app with ways is left out, and its rows stay as cards of their own.
export function agentBoxes(agents, entries) {
  const byId = new Map(entries.map((item) => [item.id, item]));
  const valid = (Array.isArray(agents) ? agents : []).filter(isAgent);
  const jobsReady = valid.some((agent) => agent.ways.some((way) => way.kind === "tasks"
    && byId.get(way.connection_id)?.way.kind === "ready" && byId.get(way.connection_id)?.activation?.state === "active"));
  return valid.map((agent) => makeBox(agent, byId, jobsReady));
}

// USO-T21: the box with the saved pause of its app, from `pause` ({until}) of the rows of the server. A quota that ran out by itself has
// none. The person lifts it here only when the app is installed and active: otherwise that comes first.
export function withBoxPause(box, connections) {
  const rowOf = (item) => (Array.isArray(connections) ? connections : []).find((row) => row?.id === item.id);
  const item = box.items.find((item) => rowOf(item)?.pause && rowOf(item).available !== true);
  if (!item) return { ...box, pause: null };
  const { pause, installed, enabled, notice_accepted: accepted } = rowOf(item);
  const text = pauseText(pause);
  const canLift = installed === true && enabled !== false && accepted !== false && item.activation?.state === "active";
  return { ...box, asks: box.asks || canLift, pause: { id: item.id, text, canLift },
    chip: chip("quota_paused", text, "warning", "diamond", t("ext.apps.chip.quota_paused")) };
}

// A person-added ACP app or CLI recipe has one way. Its existing controls stay in that way.
export function singleWayBox({ id, name, kind, state, chip, asks = false }) {
  const item = { id, label: name };
  return {
    id, name, key: id, items: [],
    ways: [{ id: `0-${kind}`, kind, name: wayName(kind), why: wayWhy(kind), recommended: true,
      item, quiet: false, state: { on: state === "active", text: state === "active" ? t("ext.apps.box.state.on") : chip.text }, service: null }],
    chip: { status: state, ...chip }, notice: "", quota: [], quotaShort: "", warning: null,
    asks, primaryId: null, settled: true,
  };
}

// One row as its box draws it: without what the head already says, and with the main button only when it is its turn.
// `question` is the last question open in the box ({row, name}), or null: while it is open, the main button is there.
export function boxItem(box, item, question = null) {
  const quiet = box.ways.some((way) => way.item === item && way.quiet);
  const primary = question ? (question.row === item.id ? question.name : "other") : item.id === box.primaryId ? item.linePrimary : "other";
  return {
    ...item,
    quota: box.quota.length > 0 ? [] : item.quota,
    warning: null,
    reasonText: item.limited ? null : item.reasonText,
    action: item.limited || quiet ? null : item.action,
    simpleStep: quiet ? "" : item.way.step,
    primary,
    asking: Boolean(question),
  };
}

// The models of an app, once: the list of the first of its rows that has one.
export function agentModels(box, composerOptions) {
  const options = Array.isArray(composerOptions?.options) ? composerOptions.options : [];
  for (const item of box.items) {
    const models = options.find((option) => option?.id === item.id)?.models;
    const names = (Array.isArray(models) ? models : []).filter((name) => typeof name === "string" && name);
    if (names.length) return names;
  }
  return [];
}

// The folded box in one line: its models, its quota and how many ways it has.
export function boxLine(box, models) {
  const total = box.ways.length;
  const keys = box.ways.filter((way) => way.kind === "key").length;
  const count = (name, value) => t(`ext.apps.box.${name}.${value === 1 ? "one" : "many"}`, { count: value });
  return [models.length > 0 && count("count_models", models.length), box.quotaShort,
    total > 0 && (keys === 1 && total > 1 ? t("ext.apps.box.count_ways.with_key", { count: total }) : count("count_ways", total))].filter(Boolean).join(" · ");
}

// MOD-T12: when a list was read. Today it is the time; any other day, the day too.
const CLOCK = { hour: "2-digit", minute: "2-digit", hourCycle: "h23" };
function readWhen(readAt, now) {
  const date = new Date(readAt || "");
  if (Number.isNaN(date.getTime())) return null;
  const today = date.toDateString() === now.toDateString();
  return { today, text: date.toLocaleString(currentLanguage(), today ? CLOCK : { day: "numeric", month: "short", ...CLOCK }) };
}

// A reading that failed always begins with the same words; after them, only what the person can do about it.
function failureText(reason, when) {
  const kept = !when ? "" : when.today ? t("ext.apps.box.models_keeping_today", { time: when.text }) : t("ext.apps.box.models_keeping_date", { when: when.text });
  const next = reason === "consent_required" ? t("ext.apps.box.models_allow", { name: t("ext.apps.discovery.title") })
    : reason === "mock_mode" ? t("ext.apps.box.models_test_mode")
    : reason === "no_session" ? t("ext.apps.box.models_sign_in") : "";
  return [t("ext.apps.box.models_failed"), kept, next].filter(Boolean).join(" ");
}

// One row per model. When the app puts the level in the name (`grouped`), its names count as one model: it is new when none of them is
// older, and it left when none of them stays.
function modelRows(entry, grouped) {
  const names = (list) => (Array.isArray(list) ? list : []).filter((name) => typeof name === "string" && name);
  const modelOf = (name) => (grouped ? groupAgyModels([name])[0].base : name);
  const models = names(entry.models), fresh = names(entry.new);
  const shown = [...new Set(models.map(modelOf))];
  const older = models.filter((name) => !fresh.includes(name)).map(modelOf);
  return { items: shown.map((name) => ({ name, isNew: !older.includes(name) })),
    retired: [...new Set(names(entry.retired).map(modelOf))].filter((name) => !shown.includes(name)) };
}

// What the box says of the models of its app. `reader` is there when the server can read them: `entry` (services/app_models.py: when,
// which, what is new, what left and why there is no newer list), `grouped`, and what came of the last «Refresh»: it `waits`, it `failed`
// or the list was `updated`. Without it there are only the names of the menus.
export function modelsView({ name, models, reader = null, now = new Date() }) {
  if (!reader) {
    return { title: models.length > 0 ? t("ext.apps.box.models", { count: models.length }) : "", read: "", retired: [], waits: false, error: "", updated: false,
      items: models.map((model) => ({ name: model, isNew: false })) };
  }
  const { entry } = reader;
  const rows = modelRows(entry, reader.grouped);
  const when = readWhen(entry.read_at, now);
  const waits = Boolean(reader.waits || entry.reading);
  const failed = !waits && Boolean(reader.failed || entry.reason);
  return {
    ...rows,
    title: when || rows.items.length > 0 ? t("ext.apps.box.models", { count: rows.items.length }) : t("ext.apps.box.models_none"),
    read: !when ? "" : when.today ? t("ext.apps.box.models_read_today", { app: name, time: when.text }) : t("ext.apps.box.models_read_date", { app: name, when: when.text }),
    waits,
    error: failed ? failureText(reader.failed ? "" : entry.reason, when) : "",   // without an answer, the cause of an older one says nothing
    updated: Boolean(reader.updated) && !waits && !failed,
  };
}

// The page asked again while the server read the models of some apps: only those apps change. After the `last` try none of them waits,
// whatever the server says, so their button comes back.
export function afterReading(entries, answer, last) {
  return Object.fromEntries(Object.entries(entries).map(([id, entry]) => {
    if (!entry?.reading) return [id, entry];
    const newer = answer?.[id] || entry;
    return [id, last ? { ...newer, reading: false } : newer];
  }));
}
