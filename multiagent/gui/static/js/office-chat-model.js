// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// OFA-T17: the chat of an office, without a page: which areas it offers, who takes a request and what the coordinator says.
// The names come from the office itself, so an office installed long ago reads as well as a new one; the ids stay inside.
import { t } from "./i18n.js";
import { SOURCE_MODEL, entryKey, matchWorkflows, normalize, requestOf, workflowTitle } from "./new-session-model.js";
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
const NO = new Set(["no", "no gracias", "mejor no", "cancela", "cancelar", "cancelalo", "olvidalo", "dejalo", "empezar de nuevo",
  "no thanks", "no thank you", "cancel", "cancel it", "never mind", "nevermind", "forget it", "start over"]);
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
// same request); another job starts with «Start over». While a text waits for an area, another text is added to it, a yes or a no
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

// The first answer after each message of the person carries who speaks, as in the chat of an app.
export function officeMessages(messages) {
  return messages.map((message, index) => (message.role === "assistant" && (index === 0 || messages[index - 1].role === "user")
    ? { ...message, showName: true, appName: t("new_session.office_chat_coordinator") } : message));
}
