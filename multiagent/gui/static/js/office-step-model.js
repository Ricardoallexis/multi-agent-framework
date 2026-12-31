// Copyright 2026 contributors
// SPDX-License-Identifier: Apache-2.0
// OFA-T19A: a job of an office that an app writes, read as a chat (simple mode). Pure: who signs a text, which part of the
// screen comes now and the sentence of each reason. The requests and the drawing live in office-step.js.
import { appName } from "./app-names.js";
import { t } from "./i18n.js";
import { resetText } from "./quota-text.js";
import { officeHref, routeHref } from "./route.js";
import { REVIEW_REASONS } from "./thread-model.js";

export const OFFICE_POLL_MS = 3000;     // while the app works, and only with the page in view
export const OFFICE_IDLE_MS = 10000;     // while the run waits for a text nobody asked for here: another window may ask for it
export const PREPARING_MS = 30000;     // how long a reloaded page waits for news of a click that was already spent
export const CHANGE_LIMIT = 4000;       // what POST /runs/{id}/changes takes

const APP_PROVIDER = "app:";
const TEST_PROVIDERS = ["fake", "mock"];
const TEXT_REVIEWS = ["review", "content_review"];
const ENDED = ["completed", "failed", "cancelled", "rejected"];

// The app that did a step: the server records it as a person's submission whose provider is "app:<executor id>".
export const appIdOf = (executor) => executor?.kind === "human" && String(executor.provider || "").startsWith(APP_PROVIDER)
  ? executor.provider.slice(APP_PROVIDER.length) : "";
export const signature = (areaTitle, appId) => areaTitle
  ? t("thread.office.signature", { area: areaTitle, app: appName(appId) }) : appName(appId);
export const isExample = (executor) => TEST_PROVIDERS.includes(String(executor?.provider || "").toLowerCase());

// The run names its area as "<office>__<area>"; an office id has no "_", so the first "__" is the border.
export function officeOf(bundle) {
  const text = typeof bundle === "string" ? bundle : "";
  const cut = text.indexOf("__");
  return cut > 0 ? { officeId: text.slice(0, cut), areaId: text.slice(cut + 2) } : { officeId: "", areaId: "" };
}

const stepEntries = (entries) => entries.filter((entry) => entry.kind === "step");
export const lastExecutor = (entries) => stepEntries(entries).at(-1)?.executor || null;
// A person wrote a text of this run: what is asked next is theirs too, so nobody has to choose again who does it.
export const byPerson = (entries) => stepEntries(entries).some(({ executor }) => executor?.kind === "human" && !appIdOf(executor));

// What the server says of the app of a run. UX-T33: with the level it works with, so the next try and a change go with the same one.
export const appOf = ({ executor_id: executorId, model, effort }) => ({ executorId, model: model || null, ...(effort ? { effort } : {}) });

// The app this run works with: what the server says now, else what this tab started, else who wrote the last text. The text does not
// say its level, so that one goes with `wanted`, the level the person has for every app.
export function knownApp({ server, record, entries, wanted = "" }) {
  if (server && server.state !== "idle" && server.executor_id) return appOf(server);
  if (record?.executorId) return appOf({ ...record, executor_id: record.executorId });
  const executor = stepEntries(entries).map((entry) => entry.executor).filter(appIdOf).at(-1);
  return executor ? appOf({ executor_id: appIdOf(executor), model: executor.model, effort: wanted }) : null;
}

const keyOf = (item) => (item.step_id || "") + "|" + (item.attempt ?? "");
// OFA-T29: some apps write the title again as the first line of the text. The saved text keeps it and it is copied with it; only the drawing
// leaves it out, so it is not read twice. Only that line goes, and only if it says just the title and more text follows: a list, a table or
// an underlined heading would break without its first line.
const HEADING = /^#{1,6} (.*?)(?: #+)?$/;
const plainTitle = (line) => {     // as it reads: no heading or bold marks, whatever its case, its spaces and a final colon or full stop
  const compact = line.trim().replace(/\s+/g, " ");
  return (compact.match(HEADING)?.[1] ?? compact).replace(/(^|\W)(\*\*|__)(\S(?:.*?\S)?)\2(?!\w)/g, "$1$3").replace(/ ?[:.]$/, "").toLowerCase();
};
export function shownContent(content, title) {
  const cut = title ? content.indexOf("\n") : -1;
  if (cut < 0) return content;
  const first = content.slice(0, cut), after = content.slice(cut + 1);
  const underlined = !HEADING.test(first.trim()) && /^(?=.*[=-])[\s|:=-]+$/.test(after.split("\n", 1)[0]);
  if (plainTitle(first) !== plainTitle(title) || !after.trim() || underlined || first.startsWith("|") || /^\s*(?:[-*•]|\d{1,3}[.)])\s/.test(first)) return content;
  return after.replace(/^(?:[^\S\n]*\n)+/, "");
}

// A result that is a text, with a title or without one. Which field is which is said by the server (`text_fields`, from the contract) and
// never guessed here; exactly `title` and `content` needs nobody to say it. Any other shape is reviewed in the usual card, which shows every field.
const isPlain = (data) => Object.keys(data).length === 2 && typeof data.title === "string" && typeof data.content === "string";
function textOf({ data, text_fields: said }) {
  const fields = !data ? null : said || (isPlain(data) ? { title: "title", content: "content" } : null);
  const read = (name) => name && typeof data[name] === "string" && data[name].trim() ? data[name] : "";
  const content = fields && read(fields.content);
  return content ? { title: read(fields.title), content, data } : null;
}
const textsOf = (view) => new Map((view?.artifacts || []).map((item) => [keyOf(item), { stepId: item.step_id, ...textOf(item) }]).filter(([, text]) => text.content));

// A moment of a run is a step and an attempt: the attempts start at 1 again in every step. What a tab kept without the step still counts.
export const momentOf = (item) => ({ stepId: item?.step_id || "", attempt: item?.attempt ?? null });
export const isAt = (kept, at) => kept.attempt === at.attempt && (kept.stepId == null || kept.stepId === at.stepId);

// Of two failures of the same attempt, the newer one. A click that was spent and has no answer nor news is one too. That the app was
// already working is no news once the server says how that work ended.
function newestFailure({ at, server, record }) {
  const mine = record && (record.attempt == null || isAt(record, at));
  const local = mine && record.phase === "failed" ? record : mine && record.phase === "asked" ? { ...record, reason: "connection_lost" } : null;
  const remote = server?.state === "failed" ? server : null;
  return local && !(remote && (local.reason === "app_running" || Date.parse(remote.started_at) > local.at)) ? local : remote;
}

// An error of the program itself (it starts, it is busy or it broke) says nothing about the app: it is read again, as when the
// connection is lost.
export const isPassing = (failure) => !failure?.status || failure.status >= 500 || [408, 429].includes(failure.status);

// The click of this attempt was spent, but this page lost its request (it was loaded again, or the connection was cut), and the server
// still says nothing: it checks the installed apps first. The page waits a while for that news.
export const awaitsNews = (record, waiting, server) => record?.phase === "asked" && waiting?.reason === "execute_step"
  && isAt(record, momentOf(waiting)) && Date.now() - record.at < PREPARING_MS && !(Date.parse(server?.started_at) > record.at);

// What the screen shows now. `preparing`: the app was asked for, and the server does not say yet that it works. `waiting` is what the run waits for; `sending`: this tab has the request in flight;
// `hand`: the moment the person chose to write it.
export function phaseOf({ status, waiting, view, server, record, sending = false, hand = null }) {
  if (ENDED.includes(status)) return { name: "ended" };
  const at = momentOf(waiting);
  const before = sending && waiting && at.attempt < (record?.minAttempt || 1);   // the text that is being changed is still there
  if (waiting && waiting.reason !== "execute_step" && !before) {
    return { name: TEXT_REVIEWS.includes(waiting.reason) && textsOf(view).has(keyOf(waiting)) ? "review" : "decide", ...at };
  }
  const works = Boolean(waiting) && server?.state === "working";
  if (sending || works) return { name: "working", ...at, preparing: !works };
  if (!waiting || server?.state === "delivered") return { name: "queued", ...at };
  if (hand && isAt(hand, at)) return { name: "manual", ...at };
  if (!server) return { name: "checking", ...at };
  if (awaitsNews(record, waiting, server)) return { name: "working", ...at, preparing: true };
  const failure = newestFailure({ at, server, record });
  return failure ? { name: "failed", ...at, failure } : { name: "ready", ...at };
}

// The app said that something is missing and the area has no review: the run ended and nobody was told. After a review, the person read it.
export const endsUntold = ({ record, entry, entries }) => record?.phase === "done" && Boolean(record.needsInfo) && isAt(record, momentOf(entry))
  && !entries.some((item) => item.kind === "waiting" && TEXT_REVIEWS.includes(item.reason) && keyOf(item) === keyOf(entry));

// The conversation: the request, who gets it, every text with its version and every change that was asked for, in order. A text
// comes only from its saved result, so it is there once and whole. `view` null: the results have not been read yet.
export function chatItems(entries, view) {
  const texts = textsOf(view);
  const many = new Map();
  for (const { stepId } of texts.values()) many.set(stepId, (many.get(stepId) || 0) + 1);
  const seen = new Map();
  const last = stepEntries(entries).at(-1);
  const endsInText = Boolean(last) && texts.has(keyOf(last));   // else the result of the run is another one, and its closing shows it
  const changes = (view?.history || []).filter((item) => item.kind === "changes_requested" && item.feedback)
    .sort((a, b) => a.seq - b.seq);
  const items = [];
  const flush = (seq) => { while (changes.length && changes[0].seq < seq) { const item = changes.shift(); items.push({ type: "change", key: "change|" + item.seq, text: item.feedback }); } };
  for (const entry of entries) {
    flush(entry.seq);
    const text = texts.get(keyOf(entry));
    const key = [entry.seq, entry.kind, entry.message_id || ""].join("|");
    if (entry.kind === "launched") {
      if (!entry.has_request) items.push({ type: "entry", key, entry });
      if (view?.office_texts?.length) items.push({ type: "added", key: "added", names: view.office_texts.map((text) => text.name).join(", ") });   // OFA-T26
      if (entry.area_title) items.push({ type: "handover", key: "handover", area: entry.area_title });
    } else if (entry.kind === "step" && text) {
      const version = (seen.get(entry.step_id) || 0) + 1;
      seen.set(entry.step_id, version);
      items.push({ type: "text", key, entry, title: text.title, content: text.content, shown: shownContent(text.content, text.title),
        appNotes: entry.app_notes || null, appQuestions: entry.app_questions || [],
        questionsOnly: Boolean(entry.app_questions?.length) && text.content === entry.app_questions.join("\n\n"), data: text.data,
        version: many.get(entry.step_id) > 1 ? version : 0 });
    } else if (entry.kind === "waiting" && (entry.reason === "execute_step" || (TEXT_REVIEWS.includes(entry.reason) && text)
      || (REVIEW_REASONS.includes(entry.reason) && !entry.decision))) continue;   // a review that was decided asks for nothing
    else if (entry.kind === "final" && entry.status === "completed" && (endsInText || !view)) continue;
    else if (!view && ["step", "waiting"].includes(entry.kind)) continue;
    else items.push({ type: "entry", key, entry });
  }
  flush(Infinity);
  return items;
}

// What the person copies: the text as the app wrote it. The title is the name of the card, and the notes of the app are not part of it.
export const copyOf = ({ content }) => content;

// The text of before, handed in again by the person as it was, with the fields it had: it stays signed by who wrote it, and the note
// says who chose it, under the notes that the app gave with it. A text that was pasted has no author this route may name.
export function earlierBody({ entry, data, version }) {
  const { provider = "", model = "" } = entry.executor || {}, appId = appIdOf(entry.executor), count = version || 1;
  return { raw_response: JSON.stringify(data), provider: provider && provider !== "external_output" ? provider : "human", model: model || "",
    notes: (entry.app_notes_raw ? entry.app_notes_raw + "\n" : "")
      + (appId ? t("thread.office.earlier_note", { count, app: appName(appId) }) : t("thread.office.earlier_note_hand", { count })) };
}

export function elapsedText(ms) {
  const seconds = Math.max(0, Math.floor(ms / 1000));
  return seconds < 60 ? t("thread.office.elapsed_s", { count: seconds }) : t("thread.office.elapsed_m", { count: Math.floor(seconds / 60) });
}

// One sentence with a way out for each reason, and at most one link. A code nobody knows gets the general sentence, never the code.
const LINKS = { area_protected: "privacy", level_required: "privacy", permission_required: "privacy", app_unavailable: "apps", app_outdated: "apps", bundle_scan_pending: "pending", bundle_scan_blocked: "pending",
  request_too_long: "office", texts_lost: "office", secret_in_text: "office", answer_too_long: "office", limit_reached: "office", low_quota: "office",
  app_folder_configured: "office", app_needs_git: "office" };
const PLAIN = ["step_not_supported", "area_too_long", "app_running", "waiting_turn", "timeout", "invalid_output", "run_changed",
  "user_click_required", "not_ready", "connection_lost", "bundle_scan_running", "outside_folder"];
const NO_SESSION = ["missing_or_invalid_session", "approval_session_unavailable"];

// OFA-T26: `texts` says that the person added some to this request: there is something to take out, and another request goes without them.
export function reasonView(reason, { app, area, officeId = "", limit = null, cause = "", texts = false }) {
  const known = Object.hasOwn(LINKS, reason) || PLAIN.includes(reason);
  const data = { app, area: area || t("thread.office.this_area") };
  const reset = reason === "limit_reached" ? resetText(limit?.resets_at) : "";
  const least = reason === "low_quota" && limit?.reason === "quota_below_pause_floor";
  const group = reason === "limit_reached" && limit?.reason === "quota_group_spent";      // the other models of the app still have quota
  const text = reason === "user_click_required" && NO_SESSION.includes(cause) ? t("thread.office.reason.no_session", data)
    : least ? t("thread.office.reason.low_quota_least", data)
    : group ? t("thread.office.reason.limit_reached_group", data)
    : texts && reason === "request_too_long" ? t("thread.office.reason.request_too_long_texts", data)
    : reset ? t("thread.office.reason.limit_reached_at", { ...data, reset }) : t("thread.office.reason." + (known ? reason : "other"), data);
  const place = known ? LINKS[reason] : "";
  const href = ["apps", "pending"].includes(place) ? routeHref(place) : !officeId ? "" : place === "privacy" ? routeHref("offices", officeId)
    : place === "office" ? officeHref(officeId) : "";
  const again = texts && href && place === "office" && reason !== "texts_lost" ? " " + t("thread.office.texts_again") : "";
  return { text: text + again, link: href ? { href, label: t("thread.office.link." + place) } : null };
}
