// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// OFA-T17: the chat of an office, without a page: which areas it offers, who takes a request and what the coordinator says.
// The names come from the office itself, so an office installed long ago reads as well as a new one; the ids stay inside.
import { appName } from "./app-names.js";
import { modeKey } from "./gui-mode.js";
import { t } from "./i18n.js";
import { groupAgyModels, modelLabel, orderedPickerGroups, pickerGroups, quotaLines, spentChoiceText } from "./model-picker-model.js";
import { DEFAULT_EFFORT, SOURCE_MODEL, countedWindows, effortLabel, entryKey, executorPanel, matchWorkflows, modelQuota, normalize, officeAreaAllowsCloud, officeAreaPrivacy, requestOf, rowForModel, settleChoice, workflowTitle } from "./new-session-model.js";
import { leftPercent, percentText } from "./quota-text.js";
import { readableName } from "./readable-name.js";

const PROJECT_LENGTH = 120;                      // the longest project the server takes
const CLEAR_SCORE = 2;                           // more than one loose word of what an area does: «for» or «our» may be in any
const CLEAR_LEAD = 1.5;                          // and more than that many times the next area: a tie is not clear
const OWN_FLOW = new Set(["draft", "write_draft"]);   // what every drafted area calls its only flow: it says nothing to a person

// One choice per thing an area can do: { key, area, name, flow, label, description, entry }. `flow` is empty when the area
// does one thing, so its button says the area alone. `only` is the area of the page, if it is the page of one.
export function officeChoices({ officeId, areas, entries, simple = true, only = null }) {
  const list = [];
  for (const area of Array.isArray(areas) ? areas : []) {
    if (!area?.id || (only && area.id !== only)) continue;
    const mine = (Array.isArray(entries) ? entries : []).filter((entry) => entry?.id && entry.bundle === officeId + "__" + area.id);
    const name = area.name || (simple ? t("new_session.unnamed_area") : area.id);
    for (const entry of mine) {
      const flow = mine.length < 2 || (simple && OWN_FLOW.has(entry.id)) ? "" : String(entry.label || entry.title || readableName(entry.id));
      list.push({ key: entryKey(entry), area: area.id, name, flow, label: flow ? name + " · " + flow : name,
        description: String(entry.description || "").trim(), entry });
    }
  }
  return list;
}

export const choiceOf = (choices, key) => (key ? choices.find((choice) => choice.key === key) || null : null);

// Two texts of the person as one request: neither is lost.
export const joined = (...parts) => parts.map((part) => String(part || "").trim()).filter(Boolean).join("\n");

const setOf = (words) => new Set(words.split(" "));
const YES = setOf("ok okay okey si dale adelante vale listo lista perfecto claro bien acuerdo hazlo lanza lanzar lanzalo empieza empezar comienza "
  + "yes yeah yep sure go ahead do launch start begin perfect great right");
const YES_FILLER = setOf("por favor porfa gracias ya pues asi esta muy todo de me parece please thanks thank you it now that looks good all");
// Without «con», «para» or «with»: «para clientes» is a correction, not the area «Clientes».
const NAME_FILLER = setOf("a al que lo la el haga sea prepare le toca area mejor no sino usa quiero prefiero pasalo pasaselo mandalo cambialo "
  + "to the let use instead rather not send give switch i want prefer by");
const INSTEAD = setOf("mejor sino usa prefiero pasalo pasaselo mandalo cambialo instead rather use prefer give send switch");
const NO = new Set(["no", "no gracias", "mejor no", "cancela", "cancelar", "cancelalo", "olvidalo", "dejalo", "empezar de nuevo", "chat limpio",
  "no thanks", "no thank you", "cancel", "cancel it", "never mind", "nevermind", "forget it", "start over", "fresh chat"]);
// Words that only link: two of them are not what an area does. Only here: STOPWORDS also searches out of an office.
const LINKS = setOf("cuando donde desde hasta sin nuestro nuestra nuestros nuestras este esta estos estas ese esa eso "
  + "when where they them their from our your us me you if");
const plainWords = (text) => normalize(text).match(/[\p{L}\p{N}]+/gu) || [];
const plain = (text) => plainWords(text).join(" ");

// Only a yes («ok», «yes, go ahead»): it answers the chat, it asks for nothing.
function onlyYes(text) {
  const words = plainWords(text);
  return words.some((word) => YES.has(word)) && words.every((word) => YES.has(word) || YES_FILLER.has(word));
}

// «Orders, no» and «not Orders»: the area named is the one the person does not want. After a «no» the words of INSTEAD name the one
// to use: «no, better Orders».
function refuses(text) {
  const words = plainWords(text), no = words.lastIndexOf("no");
  return words.includes("not") || (no >= 0 && !words.slice(no).some((word) => INSTEAD.has(word)));
}

// Takes `name` out of `words` when it is there as whole words, one after the other.
function takeName(words, name) {
  const wanted = plainWords(name);
  const at = wanted.length ? words.findIndex((_, start) => wanted.every((word, step) => words[start + step] === word)) : -1;
  return at < 0 ? null : [...words.slice(0, at), ...words.slice(at + wanted.length)];
}

// The one area a text names, or null when it names none or several: { area, choice, exact, bare }. `choice` is null when the
// area does several things and the text does not say which. `exact`: the text is only the name; `bare`: the name and words that
// ask for nothing («let Orders do it»). Longer names go first, so «Web review» is not also «Review». What a button of an area
// with several jobs says names that job, also when it has the name of the area inside («Weekly menu»).
export function choiceNamed(choices, text) {
  const areas = [...new Map(choices.map((choice) => [choice.area, choice])).values()]
    .sort((a, b) => plainWords(b.name).length - plainWords(a.name).length);
  let rest = plainWords(text);
  const jobs = areas.some((area) => plain(area.name) === plain(text)) ? []
    : choices.filter((choice) => choice.flow && plain(choice.flow) === plain(text));
  if (jobs.length === 1) return { area: jobs[0].area, choice: jobs[0], exact: true, bare: true };
  const found = [];
  for (const area of areas) {
    const left = takeName(rest, area.name);
    if (left) { rest = left; found.push(area); }
    else if (found.some((other) => normalize(other.name) === normalize(area.name))) found.push(area);
  }
  if (found.length !== 1) return null;
  const mine = choices.filter((choice) => choice.area === found[0].area);
  const flows = mine.map((choice) => ({ choice, left: choice.flow ? takeName(rest, choice.flow) : null })).filter((item) => item.left)
    .sort((a, b) => a.left.length - b.left.length);
  if (flows.length) rest = flows[0].left;
  return { area: found[0].area, choice: flows[0]?.choice || (mine.length === 1 ? mine[0] : null), exact: rest.length === 0,
    bare: rest.every((word) => NAME_FILLER.has(word) || YES.has(word) || YES_FILLER.has(word)) };
}

function handoffLine(choice) {
  return choice.description
    ? t("new_session.office_chat_handoff", { area: choice.label, description: choice.description.replace(/[.\s]+$/, "") })
    : t("new_session.office_chat_handoff_closest", { area: choice.label });
}

export const chosenLine = (choice) => t("new_session.office_chat_handoff_chosen", { area: choice.label });

// Who takes the request: { choice, line, inputs }, or null when it is not clear and the person decides. The local model goes
// first when it answered; then a clear match with what one area does. `single` says that the office has one area: only then it
// takes everything, because the areas that could not be read are not in `choices`. `line` says who and why, never how it was compared, and
// the model's own explanation is not shown: it may name the pieces inside.
export function routeRequest(text, choices, interpretation = null, single = true) {
  if (!String(text || "").trim() || !choices.length) return null;
  const to = (choice, inputs = {}) => ({ choice, line: handoffLine(choice), inputs });
  const proposal = interpretation?.source === SOURCE_MODEL ? interpretation.proposal : null;
  const proposed = proposal && choices.find((choice) => choice.entry.id === proposal.workflow_id && choice.entry.bundle === proposal.bundle);
  if (proposed) return to(proposed, proposal.inputs || {});
  if (single && choices.length === 1) return to(choices[0]);
  const found = matchWorkflows(plainWords(text).filter((word) => !LINKS.has(word)).join(" "),
    choices.map((choice) => ({ id: choice.label, bundle: choice.key, description: choice.description, choice })));
  const [first, second] = found;
  if (!first || first.score < CLEAR_SCORE || (second && first.score <= second.score * CLEAR_LEAD)) return null;
  return to(first.entry.choice);
}

// What a text does in the chat of an office: { choice, request, line, inputs?, area? } goes to an area, { only } chooses an area as
// touching it does, { ask, request } asks who prepares it, { notice } only answers. Nothing the person wrote is lost: with the
// summary open a text is a correction of its request, unless it is a yes, a no or only the name of another area (which takes the
// same request); another job starts with «Fresh chat». While a text waits for an area, another text is added to it, a yes or a no
// asks again and a name alone is the answer. An area that the person does not want is never chosen: the chat asks.
// `interpretation` is what the local model said, null when it said nothing; undefined: not asked yet, and then null comes back
// when the words of the person do not decide by themselves.
export function officeTurn(text, { conversation, choices, chosen = null, single = false }, interpretation) {
  const named = choiceNamed(choices, text);
  const current = conversation.phase === "confirm" ? choiceOf(choices, entryKey(conversation.workflow)) : null;
  const waiting = conversation.pendingText;
  if (named?.bare && refuses(text)) return { ask: true, request: current ? requestOf(conversation) : joined(waiting, text) };
  if (current) {
    const request = requestOf(conversation);
    const same = named?.bare && named.area === current.area && (!named.choice || named.choice === current);
    if (same || onlyYes(text)) return { notice: t("new_session.office_chat_press_launch") };
    if (NO.has(plain(text))) return { notice: t("new_session.office_chat_unchanged") };
    if (named?.bare) return named.choice ? { choice: named.choice, request, line: chosenLine(named.choice), area: named.choice.key } : { ask: true, request };
    return { choice: current, request: joined(request, text), line: conversation.requestKey ? t("new_session.office_chat_added") : "", inputs: conversation.answers };
  }
  if (waiting && (onlyYes(text) || NO.has(plain(text)))) return { ask: true, request: waiting };
  if (!waiting && named?.exact && (named.choice ? named.choice !== chosen : named.area !== chosen?.area)) {
    return named.choice ? { only: named.choice } : { ask: true, request: "" };
  }
  const request = waiting && named?.exact ? waiting : joined(waiting, text);
  const byName = waiting && named?.choice;
  const picked = byName || chosen;
  if (picked) return { choice: picked, request, line: byName && !named.bare ? handoffLine(picked) : chosenLine(picked) };
  if (waiting && named) return { ask: true, request };
  if (interpretation === undefined) return null;
  const found = routeRequest(text, choices, interpretation, single) || (waiting ? routeRequest(request, choices, null, single) : null);
  return found ? { ...found, request } : { ask: true, request };
}

// All that the person wrote for a job that is not started, for when they leave the page: the request and their other answers, each
// with its name. What only the model proposed is not theirs.
export function writtenSoFar(state) {
  if (!["ask", "confirm"].includes(state.phase)) return state.pendingText;
  const others = state.questions.filter((question) => question.source === "input" && question.key !== state.requestKey
    && !state.pendingPrefill.includes(question.key) && String(state.answers[question.key] || "").trim());
  return others.reduce((text, question) => joined(text, `${question.label}: ${state.answers[question.key]}`), requestOf(state));
}

// What the coordinator said last about the text of the person, without the line that only says that the summary is ready.
export function lastAnswer(conversation) {
  const { messages, workflow } = conversation;
  const ready = t("launch.ready", { workflow: workflowTitle(workflow) });
  return messages.slice(messages.map((message) => message.role).lastIndexOf("user") + 1).filter((message) => message.text !== ready).at(-1)?.text || "";
}

// The project of a request: the one the person chose, or the office itself, always long enough for the server.
export function officeProject(project, office) {
  const chosen = String(project || "").trim() || String(office || "").trim();
  return (chosen.length < 2 ? `${t("new_session.office")} ${chosen}`.trim() : chosen).slice(0, PROJECT_LENGTH).trim();
}

// --- Who does the work (OFA-T19) -----------------------------------------------------------------------------------------
// A choice is { id, model }: the model of the area (MODEL_ROW), an installed app (its id) or the person (HAND_ROW).
export const MODEL_ROW = "model";
export const HAND_ROW = "hand";
export const isApp = (id) => Boolean(id) && id !== MODEL_ROW && id !== HAND_ROW;
const NEEDS_MODEL = new Set(["copilot_cli"]);   // the server starts it only with a model
const APP_WHY = { consent_required: "not_searched", executor_unavailable: "not_ready", detection_timed_out: "no_answer", version_check_failed: "no_answer" };

// Why an app cannot work for an area, from its level alone: "" when it can. Without an area yet, only if every area says no. That the
// permission is missing does not count: the summary asks for it.
export function appRefusal(privacy, areaId) {
  const why = (area) => (area?.data_class === "non_sensitive" ? "" : area?.data_class ? "area_protected" : "level_required");
  const areas = Array.isArray(privacy?.areas) ? privacy.areas : [];
  if (areaId) return areas.some((area) => area?.id === areaId) ? why(officeAreaPrivacy(privacy, areaId)) : "";
  return areas.length && areas.every(why) ? why(areas[0]) : "";
}

// The steps that somebody has to do: not a function of the program, nor one that this request skips.
export const promptSteps = (routing) => (Array.isArray(routing?.steps) ? routing.steps : [])
  .filter((step) => step && !step.function && step.status !== "function" && !step.skipped);

// Where the model of the area would work: "example" (test mode), "local", "internet", "fixed" (no step needs one) or "" (it is not
// ready). `routing` is the last preview that was read for the model; without it, what is connected decides. A step that may take a
// model of the internet counts as one that does: the person is told before, never after.
export function modelPlace({ mock = false, options = null, privacy = null, areaId = null, routing = null, localOnly = false }) {
  if (mock) return "example";
  const areas = areaId ? [areaId] : (privacy?.areas || []).map((area) => area.id);
  const cloud = !localOnly && areas.some((id) => officeAreaAllowsCloud(privacy, id));
  const ready = new Set((options?.options || []).filter((row) => row?.selectable === true && row.kind !== "app" && (cloud || row.id === "ollama"))
    .map((row) => row.id));
  const steps = promptSteps(routing);
  if (routing?.steps?.length && !steps.length) return "fixed";
  const provider = new Map((routing?.catalog_models || []).map((model) => [model.id, model.provider]));
  // `fallback_model` is who takes over when the first one fails: the request goes there too.
  const needs = steps.map((step) => [...(step.model ? [step.model] : step.model_options || []), step.fallback_model].map((id) => provider.get(id)).filter(Boolean));
  const can = needs.map((list) => list.filter((id) => ready.has(id)));
  if (!ready.size || needs.some((list, index) => list.length && !can[index].length)) return "";
  if (can.flat().some((id) => id !== "ollama")) return "internet";
  return (needs.length && needs.every((list) => list.length)) || ready.has("ollama") ? "local" : "internet";
}

// The rows of the menu: { id, label, usable, why, link, models, needsModel, place }. A row that cannot work says why, and `link` is
// the page that solves it. `ownDevice`: the person ticked «Only on this computer», and an app is never on this computer.
export function whoRows({ options = null, privacy = null, areaId = null, areaName = "", mock = false, routing = null, localOnly = false, ownDevice = false }) {
  const area = { area: areaName };
  const place = modelPlace({ mock, options, privacy, areaId, routing, localOnly });
  const shown = { example: "example", internet: "internet" }[place] || "local";
  const refusal = appRefusal(privacy, areaId);
  const facts = new Map((options?.options || []).map((row) => [row.id, row]));
  const apps = orderedPickerGroups(pickerGroups(null, options)).flatMap((section) => section.items).filter((item) => item.kind === "executor").map((item) => {
    const needsModel = NEEDS_MODEL.has(item.id);
    const own = item.selectable && !(needsModel && !item.models.length) ? "" : t("new_session.office_who_" + (APP_WHY[facts.get(item.id)?.reason] || "not_ready"));
    const why = refusal ? t("new_session.office_who_" + (refusal === "level_required" ? "level" : "protected"), area)
      : ownDevice ? t("new_session.office_start_own_device", { option: t("privacy.local_only") })
      : own && !APP_WHY[facts.get(item.id)?.reason] && item.reason && !item.selectable ? item.reason : own;
    return { id: item.id, label: item.label, option: facts.get(item.id), usable: !why, why, link: refusal ? "privacy" : ownDevice || !why ? "" : "apps", models: item.models, needsModel,
      quota: item.quota, low: facts.get(item.id)?.warning ? facts.get(item.id) : null, ownDevice: !refusal && ownDevice, ready: !own };
  });
  const local = Boolean(areaId) && officeAreaPrivacy(privacy, areaId)?.data_class === "restricted";   // the text would leave the computer by hand
  return [
    { id: MODEL_ROW, label: t("new_session.office_who_" + shown), usable: Boolean(place), why: place ? "" : t("new_session.office_start_no_model"),
      link: place ? "" : "apps", models: [], needsModel: false, place },
    ...apps,
    { id: HAND_ROW, label: t("new_session.office_who_hand"), usable: !local, why: local ? t("new_session.office_who_hand_local", area) : "", note: t("new_session.office_who_hand_note"),
      link: local ? "privacy" : "", models: [], needsModel: false },
  ];
}

export const whoOf = (row) => ({ id: row.id, model: row.needsModel ? row.models[0] || "" : "" });

// UX-T33: what an app would work with, as in the chat of an app: the model chosen in its row (without one, the one it starts with) and the
// level the person chose for everything, or the nearest one that model has. `row`: { id, models, needsModel, option }, with `option` its row of
// GET /composer/options. { model, effort } is what is sent, { base, level } what is shown and `panel` the models and the levels to choose from.
// USO-T20: `spent` says that the chosen model has no quota and which ones do; "" when it can work. The choice stays as the person left it.
// MOD-T11: or that it is no longer in the app (`panel.gone`), by the one rule of new-session-model.js. As in the chat, a chosen name that
// is in no list stays too, when the app takes the names a person types.
export function appChoice(row, model = "", wanted = DEFAULT_EFFORT) {
  const option = row.option || {};
  const ctx = { executorId: row.id, models: row.models, variants: row.id === "antigravity_cli" ? groupAgyModels(row.models) : [], wanted,
    efforts: option.efforts || [], modelEfforts: option.model_efforts, effortStates: option.effort_states, effortRefused: option.effort_refused,
    modelStates: option.model_states, modelQuota: option.model_quota, modelRetired: option.model_retired, modelRefused: option.model_refused, available: true, ownDefault: !row.needsModel, selected: { executorId: row.id, model, effort: "" } };
  const panel = executorPanel(ctx);
  return { ...settleChoice(ctx), panel, spent: panel.gone || spentChoiceText(panel) };
}

// USO-T20: the quota shown beside an app of the menu: the first window that counts for the model it would work with.
export function whoQuota(row, model = "") {
  if (!isApp(row.id)) return row.quota?.[0] || "";
  return quotaLines({ windows: countedWindows(rowForModel(row.option, appChoice(row, model).model)) })[0] || row.quota?.[0] || "";
}

// Who is chosen before the person says anything: the model of this computer when it answers, else the only app that is ready, else
// the model. With several apps nobody is: the person decides.
export function firstWho(rows, ready) {
  if (!ready) return null;
  const model = rows.find((row) => row.id === MODEL_ROW);
  if (model.place === "local") return whoOf(model);
  const apps = rows.filter((row) => isApp(row.id) && row.usable);
  if (apps.length) return apps.length === 1 ? whoOf(apps[0]) : null;
  return model.usable ? whoOf(model) : null;
}

export function whoLabel(rows, who, wanted) {
  const row = who && rows.find((item) => item.id === who.id);
  if (!row) return t("new_session.office_who_choose");
  const { base = "", level = "" } = isApp(row.id) ? appChoice(row, who.model, wanted) : {};
  return [row.label, base && modelLabel(base), level && effortLabel(level)].filter(Boolean).join(" · ");
}

// What the summary says that will happen, before anything does.
export function startLine({ row, area }) {
  if (!row) return "";
  if (isApp(row.id)) return t("new_session.office_start_app", { area, app: row.label });
  if (row.id === HAND_ROW) return t("new_session.office_start_hand", { area });
  return row.place === "example" ? t("new_session.office_start_example")
    : ["local", "internet"].includes(row.place) ? t("new_session.office_start_" + row.place, { area }) : "";
}

const SUPPORT_WHY = { area_protected: ["protected", "privacy"], level_required: ["level", "privacy"], step_not_supported: ["unsupported", ""], area_too_long: ["too_long", ""],
  app_needs_git: ["needs_git", ""], app_folder_configured: ["own_folder", ""] };

// The floors of the server for the quota that is left: under the first it asks before starting, under the second it does not start.
const ASK_FLOOR = 15, LEAST_FLOOR = 10;

// How little quota the app has for this work: { least, used, left }, or null when it has enough. USO-T20: the server says it of each
// model (`model_quota`), with the windows that count for it and its own week; an app with one quota for all of them only has its warning.
export function lowQuota(row, model = "") {
  const entry = modelQuota(row?.option, model);
  if (entry && !["low", "least"].includes(entry.state)) return null;
  const left = entry ? entry.remaining_percent : row?.low?.warning?.remaining_percent;
  return Number.isFinite(left) && left < ASK_FLOOR ? { least: left < LEAST_FLOOR, used: percentText(100 - left), left: percentText(leftPercent(100 - left)) } : null;
}

export const lowQuotaText = (low, id) => t("new_session.office_start_low_quota" + (low.least ? "_least" : ""), { app: appName(id), used: low.used, left: low.left });

// Whether the work can start, and if not why, in one place: the words, the button and launch() read it, so they never disagree.
// { ready, checking, reason, link, retry, ask, who, untick, low }: `low` says how little quota is left, and then starting needs its own
// button; `link` is a page that solves it, `retry` offers to check again, `ask` that
// the permission is missing, `who` to choose another and `untick` to take back the tick. The first reason that holds is the one shown.
// `held` is the row of a ready app that this area or the tick keeps out: then that is the reason, not that nothing is ready.
export function startState({ row = null, model = "", area = "", reading = false, failed = false, nobody = false, held = null, unsent = false, previewing = false, previewError = null, routing = null, support = null,
  mock = false, confirmReal = false, fileToolsMissing = false, texts = null }) {
  const no = (reason, more = {}) => ({ ready: false, checking: false, reason, link: "", retry: false, ask: false, who: false, untick: false, dropTexts: false, low: "", ...more });
  const app = isApp(row?.id) ? row.label : "";
  if (!row && reading) return no(t("new_session.office_who_reading"), { checking: true });
  if (!row && failed) return no(t("new_session.office_who_failed"), { retry: true });
  if (!row && nobody && held) return no(held.why, { link: held.link, who: true, untick: Boolean(held.ownDevice) });
  if (!row) return no(nobody ? t("new_session.office_who_none") : t("new_session.office_who_choose") + ".", { who: true, link: nobody ? "apps" : "" });
  if (unsent) return no(t("new_session.blocker_unsent_text"));
  if (texts?.reading) return no(t("new_session.office_texts_reading"), { checking: true });
  if (texts?.count && !app) return no(t("new_session.office_texts_" + (texts.off ? "area_off" : "only_app"), { area }), { who: !texts.off, dropTexts: true });   // OFA-T26
  if (!row.usable) return no(row.why, { link: row.link, who: true, untick: Boolean(row.ownDevice), dropTexts: Boolean(texts?.count && texts.off), retry: failed });
  const spent = app ? appChoice(row, model).spent : "";
  if (spent) return no(spent, { who: true, retry: true });
  const low = lowQuota(row, model);
  const lowText = low ? lowQuotaText(low, row.id) : "";
  if (low?.least) return no(lowText, { who: true, retry: true });
  const checking = no(app ? t("new_session.office_start_checking", { app }) : t("new_session.blocker_wait_preferences"), { checking: true });
  if (previewing) return checking;
  if (previewError) return no("");      // its own sentence is next to it
  if (!routing) return checking;
  if (app) {
    if (support?.error) {
      return String(support.error.code || "").startsWith("bundle_scan_") ? no(t("new_session.office_start_scan"), { link: "pending", retry: true })
        : no(t("new_session.office_start_unknown", { app }), { retry: true });
    }
    if (!support?.data || support.loading) return checking;
    const steps = promptSteps(routing);
    const reason = support.data.supported || support.data.reason === "permission_required"
      ? steps.length === 1 && steps[0].step_id === support.data.step_id ? support.data.reason : "step_not_supported"
      : SUPPORT_WHY[support.data.reason] ? support.data.reason : "step_not_supported";
    if (reason === "permission_required") return no("", { ask: true });
    if (reason) return no(t("new_session.office_who_" + SUPPORT_WHY[reason][0], { area, app }), { link: SUPPORT_WHY[reason][1], who: true });
  }
  if (row.id === MODEL_ROW && !mock && !confirmReal) return no(t("new_session.office_start_confirm_first"));
  if (fileToolsMissing) return no(t("new_session.blocker_file_tools"));
  return { ...no(""), ready: true, low: lowText };
}

// An area that said no by itself wins over its office, so the permission is asked for that area alone.
export function ownRefusal(privacy, areaId) {
  const cloud = officeAreaPrivacy(privacy, areaId)?.cloud;
  return Boolean(cloud) && cloud.source !== "default" && cloud.allowed === false;
}

// Saves the permission with the click of the person on «Allow»: { payload } is the new privacy of the office, { error } why not. It
// starts nothing. `whole`: for the office, else only for the area. After a failure the privacy is read once: the answer may have been
// lost, or another window said yes before.
export async function allowApps({ officeId, areaId, whole = true, token, post, get }) {
  const base = "/gui/api/offices/" + encodeURIComponent(officeId) + "/privacy";
  const area = whole ? null : areaId;
  try {
    const asked = await post(base + "/cloud-request", token, { area, allowed: true });
    const approval = "/gui/api/approvals/" + encodeURIComponent(asked.approval_id);
    const challenge = await post(approval + "/challenge", token, {});
    if (!challenge?.code || challenge.sha256 !== asked.sha256) throw new Error("the request changed");
    await post(approval + "/decision", token, { code: challenge.code, decision: "approve" });
    return { payload: await post(base + "/cloud", token, { area, approval_id: asked.approval_id }) };
  } catch (error) {
    try {
      const payload = await get(base, token);
      return officeAreaPrivacy(payload, areaId)?.cloud_effective === true ? { payload } : { payload, error };
    } catch (_) { return { error }; }
  }
}

// The first answer after each message of the person carries who speaks, as in the chat of an app.
export function officeMessages(messages) {
  return messages.map((message, index) => (message.role === "assistant" && (index === 0 || messages[index - 1].role === "user")
    ? { ...message, showName: true, appName: t(modeKey("new_session.office_chat_coordinator")) } : message));
}
