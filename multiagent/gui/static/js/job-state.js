// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// UX-T39: how a job is doing and what it is called, for every list of the page. The server gives each run its `job_state`
// (services/job_state.py has the table); this module gives it its words, so every screen says the same with the same tone. Pure
// module (no Preact). Its entry points: jobInfo(run) for the words, jobChip(run) for a StatusChip and jobTitle(run) for the name.
//
//   job_state   what a person reads                                    asks for the person
//   working     Working                                                no
//   review      Waiting for your review    (there is a result)         yes
//   decision    Waiting for your decision  (there is nothing to read)  yes
//   the others  the word of the run's own status: Queued, Paused, Complete, Failed, Cancelled…
//
// A job of an office sends nothing through the event stream, so the page follows it in two ways: office-step.js announces here when
// an app starts and when it ends (onJobNews hears it), and while some job works its list is read again every few seconds
// (whileWorking), which is how it also sees a job that was started in another window. Both read only the list of runs.
import { debounce, publishLocal, subscribe } from "./bus.js";
import { t } from "./i18n.js";
import { readableName } from "./readable-name.js";
import { labelEntry, labelSet } from "./ui/labels.js";

export const JOB_EVENT = "gui.app_step";   // the body on the bus: { type, run_id }
export const JOBS_POLL_MS = 5000;
const NEWS_WAIT_MS = 300;                  // a change of the text announces twice in a row: one read is enough

const words = (state, look) => ({ ...look, get text() { return t("common.status.job." + state + ".label"); },
  get explanation() { return t("common.status.job." + state + ".help"); } });
export const JOB_LABELS = Object.freeze({
  working: words("working", { tone: "active", pulse: true }),
  review: words("review", { tone: "warning" }),
  decision: words("decision", { tone: "warning" }),
});

// The state when an answer comes without it: only the server can tell a review from another wait, so it is never called one here.
const OF_STATUS = { queued: "queued", running: "working", waiting_human: "decision", paused: "paused", completed: "done",
  failed: "failed", interrupted: "failed", cancelled: "cancelled", rejected: "cancelled" };

// The jobs whose app this page is starting right now: the server knows nothing of them until the app is really open.
const going = new Set();

export function jobState(run) {
  const state = typeof run?.job_state === "string" ? run.job_state : OF_STATUS[run?.status] || "";
  if (!going.has(run?.id)) return state;
  const reason = run.waiting_reason ?? run.waiting?.reason;
  return state === "queued" || (state === "decision" && (!reason || reason === "execute_step")) ? "working" : state;
}

export function jobInfo(run) {
  const state = jobState(run);
  const entry = JOB_LABELS[state] ? labelEntry(JOB_LABELS, state) : labelEntry(labelSet("run"), run?.status);
  return { state, label: entry.text, tone: entry.tone, help: entry.explanation, asks: state === "review" || state === "decision" };
}

// What <StatusChip> needs: <${StatusChip} ...${jobChip(run)} />.
export function jobChip(run) {
  const state = jobState(run);
  return JOB_LABELS[state] ? { status: state, labels: JOB_LABELS } : { status: run?.status, labels: "run" };
}

export const someWorking = (runs) => (runs || []).some((run) => jobState(run) === "working");

// «Office · Area» comes from the server while the office exists; after that its package still says it. Never a bare "ask_once".
export function jobTitle(run) {
  if (run?.display_name) return run.display_name;
  if (String(run?.bundle || "").includes("__")) return readableName(run.bundle);
  if (run?.workflow_id === "ask_once") return t("new_session.single_session");
  return readableName(run?.workflow_id) || String(run?.id || "");
}

// The names the program gives to the job, for advanced mode: they stay in the background, beside the date.
export const jobIds = (run) => [run?.bundle, run?.workflow_id].filter(Boolean).join(" · ");

// `starts`: true when an app is asked to work, false when it ended; without it, only that something changed.
export function announceJob(runId, starts) {
  if (starts === true) going.add(runId);
  else if (starts === false) going.delete(runId);
  publishLocal({ type: JOB_EVENT, run_id: runId });
}

// A read that fails leaves the list as it was: the next one tries again.
const quiet = async (read) => { try { await read(); } catch (_) { /* nothing to say */ } };

// The two followers. Each returns what stops it, so a view gives it back from its effect.
export function onJobNews(read) {
  const soon = debounce(() => quiet(read), NEWS_WAIT_MS);
  const off = subscribe((event) => { if (event.type === JOB_EVENT) soon(); });
  return () => { off(); soon.cancel(); };
}

export function whileWorking(read, working) {
  if (!working) return undefined;
  let open = false;
  const timer = setInterval(async () => {
    if (open || globalThis.document?.hidden) return;   // one read at a time, and none for a page nobody sees
    open = true;
    await quiet(read);
    open = false;
  }, JOBS_POLL_MS);
  return () => clearInterval(timer);
}
