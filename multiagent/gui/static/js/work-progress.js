// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Read-only progress for a project or an independent group.
import "../extensions/project/i18n.js";
import { html, useEffect, useRef, useState } from "../vendor/htm-preact-standalone.module.js";
import { apiGet } from "./api.js";
import { Help, helpFor } from "./help.js";
import { currentMode, onModeChange } from "./gui-mode.js";
import { t } from "./i18n.js";
import { routeHref } from "./route.js";
import { SegmentBar } from "./segment-bar.js";
import { pieces, nowLines, forYouLines, sameAs } from "./work-progress-model.js";

export const PROJECT_POLL_MS = 10000;
const keyText = (key) => t("ext.project.progress.state." + key);
const taskHref = () => routeHref("tasks");

function ago(since) {
  const elapsed = Date.now() - Date.parse(since || "");
  if (!Number.isFinite(elapsed) || elapsed < 0) return "";
  const minutes = Math.max(1, Math.floor(elapsed / 60000));
  return t("ext.project.progress.ago", { count: minutes });
}

function Note({ item, notes, opened, onToggle, helpScope }) {
  const note = notes?.[item.id];
  return html`<span class="work-progress-item">
    <button type="button" class="work-progress-row" aria-expanded=${opened === item.id}
      onClick=${() => onToggle(opened === item.id ? "" : item.id)} ...${helpFor("project.progress", { scope: helpScope })}>
      <span>${item.title}</span><span class="work-progress-meta">${keyText(item.state)}</span>
    </button>
    ${opened === item.id && note ? html`<span class="work-progress-note">${note}</span>` : null}
  </span>`;
}

export function WorkProgress({ project = "", group = "", token = "", onAvailable = null, onOpenTask = null }) {
  const [data, setData] = useState(null);
  const [opened, setOpened] = useState("");
  const [mode, setMode] = useState(currentMode());
  const latest = useRef(0);
  const scope = project ? "project=" + encodeURIComponent(project) : "group=" + encodeURIComponent(group);
  useEffect(() => onModeChange(setMode), []);
  useEffect(() => {
    let alive = true;
    let timer = null;
    const load = async () => {
      if (document.hidden) return;
      const call = ++latest.current;
      try {
        const next = await apiGet("/gui/api/work-progress?" + scope, token);
        if (alive && call === latest.current) setData((prev) => sameAs(prev, next) ? prev : next);
      } catch (_) {
        if (alive && call === latest.current) setData(null);
      }
    };
    const visible = () => {
      if (document.hidden) {
        if (timer !== null) { clearInterval(timer); timer = null; }
      } else {
        load();
        if (group && timer === null) timer = setInterval(load, PROJECT_POLL_MS);
      }
    };
    setData(null);
    if (!document.hidden) load();
    document.addEventListener?.("visibilitychange", visible);
    if (project) window.addEventListener("project:changed", load);
    else if (!document.hidden) timer = setInterval(load, PROJECT_POLL_MS);
    return () => {
      alive = false;
      latest.current++;
      document.removeEventListener?.("visibilitychange", visible);
      if (project) window.removeEventListener("project:changed", load);
      if (timer !== null) clearInterval(timer);
    };
  }, [scope, token]);
  useEffect(() => { if (onAvailable) onAvailable(Boolean(data?.segmented)); }, [data?.segmented]);
  if (!data?.segmented) return null;
  const items = pieces(data);
  const now = nowLines(data, mode === "simple");
  const yours = forYouLines(data);
  const actionable = Object.values(yours).some((rows) => rows.length);
  const title = t("ext.project.progress.title");
  const helpScope = "work-progress-" + (project || group);
  return html`<section class="project-work-progress work-progress" aria-label=${title}>
    <div class="work-progress-head"><h4>${t("ext.project.progress.goal")}: ${data.goal || data.scope?.title}</h4>
      <strong>${data.percent == null ? "—" : data.percent + "%"}</strong>
      <${Help} topic="project.progress" scope=${helpScope} compact=${true}
        entry=${{ title: t("ext.project.progress.help_title"), hint: t("ext.project.progress.help_hint"),
          more: [t("ext.project.progress.help_more")] }} /></div>
    <div class="work-progress-bar-wrap">
      <${SegmentBar} segments=${items.map((item) => ({ ...item, text: keyText(item.state) }))}
        className="work-progress-bar" />
      <div class="work-progress-piece-buttons">${items.map((item) => html`<button key=${item.id} type="button"
        aria-label=${item.title + ": " + keyText(item.state)} aria-expanded=${opened === item.id}
        onClick=${() => setOpened(opened === item.id ? "" : item.id)}
        ...${helpFor("project.progress", { scope: helpScope })}></button>`)}</div>
      <div class="work-progress-pieces">${items.map((item) => html`<${Note} key=${item.id} item=${item}
        notes=${data.notes} opened=${opened} onToggle=${setOpened} helpScope=${helpScope} />`)}</div>
    </div>
    <div class="work-progress-grid">
      <section><h5>${t("ext.project.progress.now")}</h5>
        ${now.length ? html`<ul>${now.map((item) => html`<li key=${item.taskId}>
          <span>${item.title}</span> · ${item.app || t("ext.project.progress.person")}
          ${item.model ? html` · <span>${item.model}</span>` : null}
          ${item.since ? html` · <span>${ago(item.since)}</span>` : null}
        </li>`)}</ul>` : html`<p>${t("ext.project.progress.now_none")}</p>`}</section>
      <section><h5>${t("ext.project.progress.for_you")}</h5>
        ${actionable ? html`<ul>${["reviews", "approvals", "waiting", "blocked"].flatMap((kind) =>
          yours[kind].map((item) => html`<li key=${kind + (item.task_id || item.group_id)}>
            <a class="work-progress-link" href=${kind === "approvals" ? routeHref("approvals") : taskHref()}
              onClick=${kind === "approvals" || !onOpenTask ? null : (event) => { event.preventDefault(); onOpenTask(item.task_id); }}
              ...${helpFor("project.progress", { scope: helpScope })}>${t("ext.project.progress." + kind)}: ${item.title}</a>
          </li>`))}</ul>` : html`<p>${t("ext.project.progress.for_you_none")}</p>`}</section>
      <section><h5>${t("ext.project.progress.next")}</h5>
        <ul>${(Array.isArray(data.next) ? data.next.slice(0, 5) : []).map((item) => html`<li key=${item.task_id}>
          ${item.title}</li>`)}</ul></section>
    </div>
  </section>`;
}
