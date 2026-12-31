// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// GUI5-T32: «Tasks» (#tasks), through FLU-T04. The task groups of a folder («#tasks/<folder id>», linked from the chosen
// folder of «New session»), of a project («#tasks/project:<id>») or all of them, groups without a project included; the tasks
// of each group in plain words; a task's result, short report and reviews; and the person's «Approve» (asked once more before
// anything is sent) and «Ask for changes» (with the observations). Reading changes nothing; the routes are ORQ-T68's.
import "./i18n.js";
import { html, useEffect, useRef, useState } from "../../vendor/htm-preact-standalone.module.js";
import { apiGet } from "../../js/api.js";
import { registerHelp, registerView } from "../../js/extensions.js";
import { currentMode, onModeChange } from "../../js/gui-mode.js";
import { Help, helpFor } from "../../js/help.js";
import { WorkProgress } from "../../js/work-progress.js";
import { t } from "../../js/i18n.js";
import { fmtDate, reportArtifactUrl } from "../../js/text.js";
import { StatusChip } from "../../js/ui/status-chip.js";
import { HELP } from "./help.js";
import {
  MAX_CAUSE, canReview, causeProblem, chipOf, countText, emptyText, failureText, filterHref, historyLines, list, projectHref,
  readGroups, readScopeName, readTask, readTasks, resultParts, reviewChatHref, routeFilter, scopeText, sendReview,
  visibleGroups,
} from "./model.js";

registerHelp(HELP, "tasks");

const NO_REVIEW = { mode: "", text: "", busy: false };     // mode: "" | "confirm" (approve) | "changes" (the observations box)

function useMode() {
  const [mode, setMode] = useState(currentMode());
  useEffect(() => onModeChange(setMode), []);
  return mode;
}

function Lines({ items, label }) {
  if (!items.length) return null;
  return html`<div class="tasks-part"><p class="tasks-label">${label}</p>
    <ul class="tasks-bullets">${items.map((item, index) => html`<li key=${index}>${item}</li>`)}</ul></div>`;
}

// The short report of a delivery, as text only: the verdict, the risks and the report's files, each read on request.
function ReportCard({ report, token }) {
  const [viewer, setViewer] = useState(null);
  if (!report) return null;
  const read = async (path) => {
    const url = reportArtifactUrl(path, report.taskId);
    if (!url) { setViewer({ path, error: true }); return; }
    setViewer({ path, loading: true });
    try {
      const artifact = await apiGet(url, token);
      setViewer({ path, content: String(artifact?.content ?? ""), nonText: artifact?.encoding !== "utf-8", truncated: artifact?.eof === false });
    } catch (_) {
      setViewer({ path, error: true });
    }
  };
  const verdicts = ["ready", "needs_changes", "blocked", "failed"];
  return html`<div class="tasks-report">
    <p class="tasks-label">${t("ext.tasks.report.title")}</p>
    ${report.verdict ? html`<p class="tasks-note">${t("ext.tasks.report.verdict")}: ${verdicts.includes(report.verdict)
      ? t("ext.tasks.report.verdict." + report.verdict) : report.verdict}</p>` : null}
    <${Lines} items=${report.risks} label=${t("ext.tasks.report.risks")} />
    ${report.paths.length ? html`<div class="tasks-part"><p class="tasks-label">${t("ext.tasks.report.paths")}</p>
      <ul class="tasks-bullets">${report.paths.map((path) => html`<li key=${path}><span class="tasks-path">
        <span class="tasks-path-name">${path}</span>
        <button type="button" class="btn secondary small" disabled=${!reportArtifactUrl(path, report.taskId)} onClick=${() => read(path)}
          ...${helpFor("tasks.result")}>${t("ext.tasks.report.open")}</button></span></li>`)}</ul></div>` : null}
    ${viewer ? html`<div class="tasks-viewer" role="status"><p class="tasks-label">${viewer.path}</p>
      ${viewer.loading ? html`<p class="tasks-note">${t("ext.tasks.report.loading")}</p>`
        : viewer.error ? html`<p class="tasks-note">${t("ext.tasks.report.unavailable")}</p>`
        : viewer.nonText ? html`<p class="tasks-note">${t("ext.tasks.report.non_text")}</p>`
        : html`<pre>${viewer.content}</pre>`}
      ${viewer.truncated ? html`<p class="tasks-meta">${t("ext.tasks.report.truncated")}</p>` : null}
    </div>` : null}
  </div>`;
}

function Result({ task, token, simple }) {
  const parts = resultParts(task.result);
  if (!parts) return html`<p class="tasks-empty">${t("ext.tasks.result.none")}</p>`;
  return html`<div class="tasks-result">
    <p class="tasks-summary">${parts.summary || t("ext.tasks.result.no_summary")}</p>
    <${Lines} items=${parts.files} label=${t("ext.tasks.result.files")} />
    <${Lines} items=${parts.decisions} label=${t("ext.tasks.result.decisions")} />
    <${Lines} items=${parts.testsNotRun} label=${t("ext.tasks.result.not_tested")} />
    <${Lines} items=${parts.requests.map((item) => (simple ? item.what : item.to + ": " + item.what))} label=${t("ext.tasks.result.requests")} />
    <${ReportCard} key=${(parts.report?.taskId || "") + ":" + (task.result?.attempt ?? "")} report=${parts.report} token=${token} />
  </div>`;
}

function History({ reviews, simple }) {
  const lines = historyLines(reviews, simple);
  if (!lines.length) return html`<p class="tasks-empty tasks-history-empty">${t("ext.tasks.history.empty")}</p>`;
  return html`<ul class="tasks-history">${lines.map((line) => html`<li key=${line.key} class="tasks-history-item">
    <p class="tasks-history-line">${line.text}</p>
    ${line.when ? html`<p class="tasks-meta">${line.when}</p>` : null}
    ${line.note ? html`<p class="tasks-history-note">${line.note}</p>` : null}
  </li>`)}</ul>`;
}

// «Approve» asks first («Yes, approve» / «Cancel»); «Ask for changes» opens the box of observations (1 to 500 characters).
// When the task can no longer take a decision (it changed meanwhile), what was written stays on screen and is not sent.
function ReviewBox({ task, review, refs, onReview, onChange }) {
  const reviewable = canReview(task);
  const kept = !reviewable && Boolean(review.text.trim());
  if (!reviewable && !kept) return html`<p class="tasks-meta">${t("ext.tasks.review.waiting")}</p>`;
  const problem = causeProblem(review.text);
  const confirming = reviewable && review.mode === "confirm";
  const writing = review.mode === "changes" || kept;
  return html`<div class="tasks-review-area">
    ${reviewable ? html`<div class="tasks-review">
      <button type="button" class="btn tasks-approve" ref=${refs.approve} disabled=${review.busy}
        aria-expanded=${confirming ? "true" : "false"} onClick=${() => onChange({ mode: confirming ? "" : "confirm" })}
        ...${helpFor("tasks.approve")}>${t("ext.tasks.review.approve")}</button>
      <${Help} topic="tasks.approve" compact=${true} />
      <button type="button" class="btn secondary tasks-ask-changes" disabled=${review.busy}
        aria-expanded=${review.mode === "changes" ? "true" : "false"} onClick=${() => onChange({ mode: review.mode === "changes" ? "" : "changes" })}
        ...${helpFor("tasks.request_changes")}>${t("ext.tasks.review.request_changes")}</button>
      <${Help} topic="tasks.request_changes" compact=${true} />
    </div>` : null}
    ${confirming ? html`<div class="tasks-confirm" role="group" aria-labelledby="tasks-confirm-text">
      <p id="tasks-confirm-text">${t("ext.tasks.confirm.text", { title: task.title || t("ext.tasks.task.untitled") })}</p>
      <div class="tasks-review">
        <button type="button" class="btn tasks-confirm-yes" ref=${refs.confirm} data-help-exempt="confirm" disabled=${review.busy}
          onClick=${() => onReview("accept")}>${t("ext.tasks.confirm.yes")}</button>
        <button type="button" class="btn secondary tasks-confirm-no" data-help-exempt="confirm" disabled=${review.busy}
          onClick=${() => onChange({ mode: "" })}>${t("ext.tasks.confirm.no")}</button>
      </div>
    </div>` : null}
    ${writing ? html`<div class="tasks-feedback">
      ${kept ? html`<p class="tasks-note" role="status">${t("ext.tasks.feedback.kept")}</p>` : null}
      <label for="tasks-feedback-text">${t("ext.tasks.feedback.label")}</label>
      <textarea id="tasks-feedback-text" ref=${refs.box} value=${review.text} maxlength=${MAX_CAUSE} rows="4"
        onInput=${(event) => onChange({ text: event.target.value })}
        ...${helpFor("tasks.feedback", { also: "tasks-feedback-count" })}></textarea>
      <${Help} topic="tasks.feedback" />
      <p id="tasks-feedback-count" class="tasks-meta">${problem === "long" ? t("ext.tasks.feedback.long", { max: MAX_CAUSE })
        : t("ext.tasks.feedback.count", { count: review.text.trim().length, max: MAX_CAUSE })}</p>
      <div class="tasks-review">
        <button type="button" class="btn tasks-feedback-send" disabled=${review.busy || !reviewable || Boolean(problem)}
          onClick=${() => onReview("request_changes")} ...${helpFor("tasks.feedback")}>${t("ext.tasks.feedback.send")}</button>
        <button type="button" class="btn secondary tasks-feedback-cancel" disabled=${review.busy}
          onClick=${() => onChange({ mode: "", text: "" })} ...${helpFor("tasks.feedback")}>${t("ext.tasks.feedback.cancel")}</button>
      </div>
    </div>` : null}
  </div>`;
}

function TaskDetail({ task, token, simple, loading, error, notice, review, refs, onReview, onChange, onClose }) {
  const parts = task ? resultParts(task.result) : null;
  return html`<section class="tasks-detail" aria-labelledby="tasks-detail-title" aria-busy=${loading ? "true" : "false"}>
    <h3 id="tasks-detail-title" tabindex="-1" ref=${refs.heading}>${t("ext.tasks.detail.title")}</h3><${Help} topic="tasks.detail" />
    <div class="tasks-actions">
      <button type="button" class="btn text tasks-close" onClick=${onClose} ...${helpFor("tasks.detail")}>${t("ext.tasks.detail.close")}</button>
    </div>
    ${error ? html`<p class="tasks-error" role="alert">${error}</p>` : null}
    <p class="tasks-status" role="status">${notice}</p>
    ${loading && !task ? html`<p class="tasks-empty">${t("ext.tasks.detail.loading")}</p>` : null}
    ${!task && !loading && review.text.trim() ? html`<div class="tasks-feedback">
      <p class="tasks-note">${t("ext.tasks.feedback.kept")}</p>
      <p class="tasks-kept-text">${review.text}</p>
    </div>` : null}
    ${task ? html`
      <div class="tasks-detail-head">
        <p class="tasks-detail-name">${task.title || t("ext.tasks.task.untitled")}</p>
        <${StatusChip} ...${chipOf(task.label, task.state)} />
      </div>
      ${task.objective ? html`<p class="tasks-note">${task.objective}</p>` : null}
      <dl class="tasks-facts">
        <dt>${t("ext.tasks.detail.attempt")}</dt><dd>${task.attempt ?? "—"}</dd>
        <dt>${t("ext.tasks.detail.updated")}</dt><dd>${fmtDate(task.updated_at)}</dd>
      </dl>
      ${simple ? null : html`<dl class="tasks-tech">
        <dt>${t("ext.tasks.tech.task")}</dt><dd>${task.id}</dd>
        <dt>${t("ext.tasks.tech.group")}</dt><dd>${task.group_id}</dd>
        <dt>${t("ext.tasks.tech.state")}</dt><dd>${task.state}</dd>
        <dt>${t("ext.tasks.tech.status")}</dt><dd>${task.status}</dd>
        <dt>${t("ext.tasks.tech.revision")}</dt><dd>${task.revision}</dd>
        ${parts?.agent ? html`<dt>${t("ext.tasks.tech.agent")}</dt><dd>${parts.agent}</dd>` : null}
        ${parts?.ref ? html`<dt>${t("ext.tasks.tech.ref")}</dt><dd>${parts.ref}</dd>` : null}
      </dl>`}
      <h4 id="tasks-result-title">${t("ext.tasks.result.title")}</h4><${Help} topic="tasks.result" />
      <${Result} task=${task} token=${token} simple=${simple} />
      <h4 id="tasks-history-title">${t("ext.tasks.history.title")}</h4><${Help} topic="tasks.history" />
      <${History} reviews=${task.reviews} simple=${simple} />
      <${ReviewBox} task=${task} review=${review} refs=${refs} onReview=${onReview} onChange=${onChange} />
    ` : null}
  </section>`;
}

function GroupCard({ group, index, open, entry, filter, simple, selectedId, token, onToggle, onOpen }) {
  const listId = "tasks-group-list-" + index;
  const meta = [countText(group.counts), group.project_id ? t("ext.tasks.group.in_project") : "",
    group.last_activity_at ? t("ext.tasks.group.last_change", { date: fmtDate(group.last_activity_at) }) : ""].filter(Boolean);
  return html`<li class="tasks-group">
    <div class="tasks-group-head">
      <button type="button" class="tasks-group-toggle" aria-expanded=${open ? "true" : "false"} aria-controls=${open ? listId : null}
        onClick=${() => onToggle(group.id)} ...${helpFor("tasks.groups")}>
        <span class="tasks-chevron" aria-hidden="true"></span>
        <span class="tasks-group-title">${group.title || t("ext.tasks.group.untitled")}</span>
      </button>
      <${StatusChip} ...${chipOf(group.label)} />
    </div>
    <p class="tasks-meta">${meta.join(" · ")}</p>
    ${group.project_id && filter.kind !== "project" ? html`<a class="btn text tasks-project-link" href=${projectHref(group.project_id)}
      ...${helpFor("tasks.filter")}>${t("ext.tasks.only_project")}</a>` : null}
    ${simple ? null : html`<dl class="tasks-tech">
      <dt>${t("ext.tasks.tech.group")}</dt><dd>${group.id}</dd>
      ${group.project_id ? html`<dt>${t("ext.tasks.tech.project")}</dt><dd>${group.project_id}</dd>` : null}
      <dt>${t("ext.tasks.tech.kind")}</dt><dd>${group.kind}</dd>
      <dt>${t("ext.tasks.tech.lifecycle")}</dt><dd>${group.lifecycle_state}</dd>
      <dt>${t("ext.tasks.tech.counts")}</dt><dd>${Object.entries(group.counts || {}).map(([key, value]) => key + " " + value).join(" · ")}</dd>
    </dl>`}
    ${open ? html`<div id=${listId} class="tasks-group-body">
      ${!group.project_id && entry?.tasks?.length >= 2 ? html`<${WorkProgress} group=${group.id} token=${token} onOpenTask=${onOpen} />` : null}
      ${entry?.error ? html`<p class="tasks-error" role="alert">${entry.error}</p>` : null}
      ${!entry || entry.tasks === null ? html`<p class="tasks-empty" role="status">${t("ext.tasks.group.tasks_loading")}</p>`
        : entry.tasks.length === 0 ? html`<p class="tasks-empty">${t("ext.tasks.group.tasks_empty")}</p>`
        : html`<ul class="tasks-task-list">${entry.tasks.map((task) => html`<li key=${task.id}>
          <button type="button" class="tasks-task" aria-current=${selectedId === task.id ? "true" : null} onClick=${() => onOpen(task.id)}
            ...${helpFor("tasks.groups")}>
            <span class="tasks-task-title">${task.title || t("ext.tasks.task.untitled")}</span>
            <${StatusChip} variant="inline" ...${chipOf(task.label, task.state)} />
            ${simple ? null : html`<span class="tasks-meta">${task.id}</span>`}
          </button></li>`)}</ul>`}
    </div>` : null}
  </li>`;
}

// UX-T12: `embedded` is a folder id, fixed: the project page of that folder draws the view as its «Tasks» tab, without the
// header of its own (scope, «All tasks», «Refresh»). The groups, the tasks and «Approve» / «Ask for changes» are the same.
export function TasksView({ token, route, embedded = "" }) {
  const simple = useMode() === "simple";
  const filter = routeFilter(embedded || route?.id);
  const filterKey = filter.kind + ":" + filter.id;
  const [groups, setGroups] = useState(null);           // null while the groups are read
  const [groupsError, setGroupsError] = useState("");
  const [scopeName, setScopeName] = useState("");
  const [open, setOpen] = useState(() => new Set());
  const [lists, setLists] = useState({});               // group id -> { tasks: null while read | [...], error }
  const [taskId, setTaskId] = useState("");
  const [task, setTask] = useState(null);
  const [taskLoading, setTaskLoading] = useState(false);
  const [taskError, setTaskError] = useState("");
  const [notice, setNotice] = useState("");
  const [review, setReview] = useState(NO_REVIEW);
  const calls = useRef({ groups: 0, task: 0, lists: {} });   // an answer that arrives after a newer request is dropped
  const decision = useRef(0);   // moves on when the task closes, another opens or the address changes; a late decision stops
  const openRef = useRef(open);
  openRef.current = open;
  const focusTask = useRef(false);
  const lastMode = useRef("");
  const refs = { heading: useRef(null), approve: useRef(null), confirm: useRef(null), box: useRef(null) };

  const loadGroups = async () => {
    const call = ++calls.current.groups;
    try {
      const found = await readGroups(token, filter);
      if (call !== calls.current.groups) return null;
      const visible = visibleGroups(found, simple);
      setGroups(visible); setGroupsError("");
      return visible;
    } catch (_) {
      if (call === calls.current.groups) { setGroups((previous) => previous || []); setGroupsError(t("ext.tasks.error.load_groups")); }
      return null;
    }
  };

  const loadTasks = async (groupId) => {
    const call = (calls.current.lists[groupId] || 0) + 1;
    calls.current.lists[groupId] = call;
    setLists((previous) => ({ ...previous, [groupId]: { tasks: previous[groupId]?.tasks ?? null, error: "" } }));
    try {
      const found = await readTasks(token, groupId);
      if (calls.current.lists[groupId] === call) setLists((previous) => ({ ...previous, [groupId]: { tasks: found, error: "" } }));
    } catch (_) {
      if (calls.current.lists[groupId] === call) {
        setLists((previous) => ({ ...previous, [groupId]: { tasks: previous[groupId]?.tasks ?? [], error: t("ext.tasks.error.load_tasks") } }));
      }
    }
  };

  const loadTask = async (id, { focus = false } = {}) => {
    const call = ++calls.current.task;
    focusTask.current = focus;
    setTaskId(id); setTaskLoading(true); setTaskError("");
    try {
      const data = await readTask(token, id);
      if (call === calls.current.task) setTask(data);
    } catch (error) {
      if (call === calls.current.task) {
        setTask(null);
        setTaskError(t(error?.status === 404 ? "ext.tasks.error.missing" : "ext.tasks.error.load_task"));
      }
    } finally {
      if (call === calls.current.task) setTaskLoading(false);
    }
  };

  const closeTask = () => {
    calls.current.task += 1;
    decision.current += 1;
    setTaskId(""); setTask(null); setTaskLoading(false); setTaskError(""); setNotice(""); setReview(NO_REVIEW);
  };

  // Reads again what is on screen: the groups, the tasks of the open groups and the open task. Nothing is written.
  const refresh = (id) => Promise.all([loadGroups(), ...[...openRef.current].map(loadTasks), id ? loadTask(id) : null]);

  // «#tasks/<id>»: a new filter starts over; the first group opens (every group of a folder or a project).
  useEffect(() => {
    let alive = true;
    setGroups(null); setGroupsError(""); setLists({}); setOpen(new Set()); setScopeName(""); closeTask();
    loadGroups().then((found) => {
      if (!alive || !found) return;
      const first = (filter.kind === "all" ? found.slice(0, 1) : found).map((group) => group.id);
      setOpen(new Set(first));
      first.forEach(loadTasks);
    });
    if (filter.kind === "folder" || filter.kind === "project") {
      readScopeName(token, filter).then((name) => { if (alive) setScopeName(name); });
    }
    return () => { alive = false; };
  }, [filterKey, token, simple]);

  // After a task opens from a row, its detail takes the focus (on a phone it is below the list).
  useEffect(() => {
    if (!task || !focusTask.current) return;
    focusTask.current = false;
    const heading = refs.heading.current;
    if (heading) {
      heading.focus();
      if (heading.scrollIntoView) heading.scrollIntoView({ block: "nearest" });
    }
  }, [task]);

  // The focus follows the decision: into the question, into the box, back to «Approve» when either closes.
  useEffect(() => {
    const previous = lastMode.current;
    lastMode.current = review.mode;
    if (previous === review.mode) return;
    const target = review.mode === "confirm" ? refs.confirm.current : review.mode === "changes" ? refs.box.current
      : refs.approve.current;
    if (target && target.focus) target.focus();
  }, [review.mode]);

  const toggle = (groupId) => {
    const next = new Set(openRef.current);
    if (next.has(groupId)) next.delete(groupId);
    else { next.add(groupId); loadTasks(groupId); }
    setOpen(next);
  };

  const openTask = (id) => {
    if (id !== taskId) { decision.current += 1; setTask(null); setNotice(""); setReview(NO_REVIEW); }
    loadTask(id, { focus: true });
  };

  const changeReview = (changes) => setReview((previous) => ({ ...previous, ...changes }));

  // Only the person's «Yes, approve» or «Send» calls this. A 409 or 404 reads the task again and keeps what was written.
  // An answer that comes after the person closed the task, opened another or changed the address reads nothing again.
  const decide = async (action) => {
    if (!task || review.busy || !canReview(task)) return;
    if (action === "request_changes" && causeProblem(review.text)) return;
    const current = task;
    const text = review.text;
    const mine = decision.current;
    changeReview({ busy: true }); setTaskError(""); setNotice("");
    try {
      await sendReview(token, current, action, text);
      if (mine !== decision.current) return;
      setReview(NO_REVIEW);
      await refresh(current.id);
      setNotice(t(action === "accept" ? "ext.tasks.notice.approved" : "ext.tasks.notice.changes_requested"));
    } catch (error) {
      if (mine !== decision.current) return;
      setReview((previous) => ({ ...previous, busy: false, mode: action === "accept" ? "" : previous.mode }));
      if (error && (error.status === 409 || error.status === 404)) await refresh(current.id);
      const text = failureText(error, "ext.tasks.error.save");
      const chat = reviewChatHref(error, current.id);      // GUI5-T74: where the review can be seen and stopped
      setTaskError(chat ? html`${text} <a class="btn secondary small" href=${chat} ...${helpFor("tasks.detail")}>${t("ext.tasks.error.open_chat")}</a>` : text);
    }
  };

  return html`<section class="tasks-view" aria-label=${t("ext.tasks.title")}>
    ${embedded ? null : html`<div class="tasks-scope">
      <p class="tasks-scope-text">${scopeText(filter, scopeName, simple)}</p>
      <span class="tasks-actions">
        ${filter.kind !== "all" ? html`<a class="btn secondary small tasks-all" href=${filterHref({ kind: "all" })}
          ...${helpFor("tasks.filter")}>${t("ext.tasks.all")}</a>` : null}
        <${Help} topic="tasks.filter" compact=${true} />
        <button type="button" class="btn secondary small tasks-refresh" onClick=${() => refresh(taskId)}
          ...${helpFor("tasks.refresh")}>${t("ext.tasks.refresh")}</button>
        <${Help} topic="tasks.refresh" compact=${true} />
      </span>
    </div>`}
    ${groupsError ? html`<p class="tasks-error" role="alert">${groupsError}</p>` : null}
    <div class=${"tasks-split" + (taskId ? " tasks-has-detail" : "")}>
      <div class="tasks-groups">
        <h3 id="tasks-groups-title">${t("ext.tasks.groups.title")}</h3><${Help} topic="tasks.groups" />
        ${groups === null ? html`<p class="tasks-empty" role="status" aria-busy="true">${t("ext.tasks.groups.loading")}</p>`
          : groups.length === 0 ? html`<p class="tasks-empty">${emptyText(filter)}</p>`
          : html`<ul class="tasks-group-list" aria-labelledby="tasks-groups-title">${list(groups).map((group, index) => html`
            <${GroupCard} key=${group.id} group=${group} index=${index} open=${open.has(group.id)} entry=${lists[group.id]}
              filter=${filter} simple=${simple} selectedId=${taskId} token=${token} onToggle=${toggle} onOpen=${openTask} />`)}</ul>`}
      </div>
      ${taskId ? html`<${TaskDetail} task=${task} token=${token} simple=${simple} loading=${taskLoading} error=${taskError}
        notice=${notice} review=${review} refs=${refs} onReview=${decide} onChange=${changeReview} onClose=${closeTask} />` : null}
    </div>
  </section>`;
}

registerView({ id: "tasks", owner: "tasks", group: "more", icon: "check", label: () => t("ext.tasks.title"), topic: "tasks.view", component: TasksView, order: 44, mode: "simple" });
