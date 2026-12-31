// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// The shell inbox polls the local, token-protected pending endpoint.
import { html, useEffect, useRef, useState } from "../vendor/htm-preact-standalone.module.js";
import { apiGet, apiPost } from "./api.js";
import { loadToken } from "./auth.js";
import { isRegisteredView } from "./extensions.js";
import { currentMode, onModeChange } from "./gui-mode.js";   // UX-T03: simple mode has one list, advanced keeps the tabs
import { Help, helpFor } from "./help.js";
import { t, currentLanguage, onLanguageChange } from "./i18n.js";
import { NotificationsSwitch, notificationPermission, notificationsEnabled } from "./notifications-switch.js";   // UX-T03
import { ALL_TAB, PENDING_SECTION, countPending, createPendingStore, filterTypes, itemTitle, newlyPending, openAlertItems,
  pendingTabs, reasonCodeTitle, reasonText, routeTab, tabRoute, urgencyOrder } from "./pending-model.js";
import { messageId, messagePath } from "./inbox-model.js";
import { navigate } from "./route.js";
import { relativeTime } from "./session-text.js";
import { readNotifyInviteSeen, writeNotifyInviteSeen } from "./shell-state.js";   // UX-T02
import { Icon } from "./ui/icon.js";
import { instanceLabel, onInstanceLabelChange, pageTitle } from "./instance.js";   // PRV-T01
import { Tabs } from "./ui/tabs.js";

const PENDING_PATH = "/gui/api/pending";
const ALERTS_VIEW = "document_alerts";                          // UX-T03: the open content alerts close the simple list
const ALERTS_PATH = "/gui/api/document-alerts?limit=50";
const TYPE_LABELS = {
  approval: t("pending.approval"), run: t("pending.run"), team: t("pending.team"),
  plan: t("pending.plan"), continuity: t("pending.continuity"), task: t("pending.task"), alert: t("pending.alert"),
};
onLanguageChange(() => {
  Object.assign(TYPE_LABELS, { approval: t("pending.approval"), run: t("pending.run"), team: t("pending.team"),
    plan: t("pending.plan"), continuity: t("pending.continuity"), task: t("pending.task"), alert: t("pending.alert") });
});

function notifyNewItems(items) {
  if (notificationPermission() !== "granted" || !notificationsEnabled()) return;
  for (const item of items) {
    try { new window.Notification(t("pending.new"), { body: item.title }); } catch (_) { /* notifications can be blocked */ }
  }
}

function itemHref(href) {
  if (typeof href !== "string") return "#";
  if (/^#(?:new\/(?:run|team|plan)|document_alerts|teams|plans|approvals)\/[^#]*$/.test(href)) return href;
  return ["#continuity", "#task_waiting", "#map", "#" + ALERTS_VIEW].includes(href) ? href : "#";
}

// GUI5-T51: the whole card of an approval is its link (a stretched anchor, see approvals/style.css), because «Review» is its only
// action. Enter follows an anchor by itself; Space does the same here, and the name says what it opens.
const isApproval = (item) => item.type === "approval";
const cardClass = (item) => (isApproval(item) ? " approvals-pending-card" : "");
const openName = (title) => { const name = t("ext.approvals.pending_open", { title }); return name === "ext.approvals.pending_open" ? title : name; };
const cardLink = (item, title) => (isApproval(item) ? {
  "aria-label": openName(title),
  onKeyDown: (event) => { if (event.key === " ") { event.preventDefault(); window.location.hash = itemHref(item.href); } },
} : {});

function formatSince(value) {
  if (!value) return t("pending.no_date");
  const date = new Date(value);
  return Number.isNaN(date.valueOf()) ? String(value) : new Intl.DateTimeFormat(currentLanguage() === "es" ? "es-MX" : "en", {
    dateStyle: "medium", timeStyle: "short",
  }).format(date);
}

// One poll for the page, shared by the sidebar row and the «Todo» tab (createPendingStore): 5 s visible, 30 s hidden.
const store = createPendingStore({
  load: async () => {
    const token = loadToken();
    const answer = await apiGet(PENDING_PATH, token);
    const [background, policy] = await Promise.all([
      apiGet("/gui/api/pending/background", token), apiGet("/gui/api/inbox/policy", token),
    ]);
    return { answer, background, policy };
  },
  setTimer: (run, ms) => setInterval(run, ms),
  clearTimer: (timer) => clearInterval(timer),
  isHidden: () => document.visibilityState === "hidden",
  watchVisibility: (onChange) => {
    document.addEventListener("visibilitychange", onChange);
    return () => document.removeEventListener("visibilitychange", onChange);
  },
  onNew: (items, seen) => notifyNewItems(newlyPending(items, seen, notificationsEnabled(), notificationPermission())),
});

export function usePendingInbox() {
  const [data, setData] = useState(store.get);
  useEffect(() => {
    const off = store.subscribe(setData);
    setData(store.get());
    return off;
  }, []);
  return { ...data, count: countPending(data.items), reload: () => store.refresh() };
}

// The fixed «Pendientes» row of the sidebar: a link to #pending with the count. It also keeps the number in the page title.
export function PendingLink({ current = false }) {
  const { count } = usePendingInbox();
  const [label, setLabel] = useState(instanceLabel);
  useEffect(() => onInstanceLabelChange(setLabel), []);
  useEffect(() => {
    document.title = pageTitle(count);
  }, [count, label]);
  return html`<a class="side-link" href=${"#" + PENDING_SECTION} aria-current=${current ? "page" : null}>
    <${Icon} name="inbox" />${t("pending.title")}
    <span class="pending-count" aria-label=${count + (count === 1 ? t("pending.single") : t("pending.plural"))}>${count}</span>
  </a>
  <${Help} topic="pending.toggle" compact=${true} />`;
}

// «Pendientes»: «Todo» and one tab for each view registered with group "pending" (approvals, decisions, document alerts, tasks
// that wait). The address says which one is open: #pending, or the view's own hash (#approvals, #approvals/<id>, ...).
// UX-T03: simple mode draws no tabs. #pending is one list by urgency, and a view's own address (where «Review» leads) shows
// that view alone.
export function PendingScreen({ views, route, token, status, mock }) {
  const { items, loading } = usePendingInbox();
  const [mode, setMode] = useState(currentMode);
  useEffect(() => onModeChange(setMode), []);
  const tabs = pendingTabs(views, items, !loading);
  const selected = routeTab(route, tabs) || ALL_TAB;
  const entry = selected === ALL_TAB ? null : views.find((candidate) => candidate.id === selected);
  const view = entry && html`
      ${entry.topic && html`<${Help} key=${entry.id} topic=${entry.topic} always=${true} />`}
      <${entry.component} key=${entry.id} token=${token} status=${status} mock=${mock} route=${route} />`;
  if (mode === "simple") return entry ? html`<div class="pending-view">${view}</div>` : html`<${PendingSimple} />`;
  return html`<${Tabs} id="pending" label=${t("pending.title")} className="pending-tabs" selected=${selected} tabs=${tabs}
    onSelect=${(tabId) => navigate(...tabRoute(tabId))} ...${helpFor("pending.tabs")}
    after=${html`<${Help} topic="pending.tabs" compact=${true} />`}>
    ${!entry ? html`<${PendingAll} />` : view}
  <//>`;
}

const countText = (loading, count) => (loading ? t("pending.reading") : count === 1 ? t("pending.one_count") : t("pending.count", { count }));

// UX-T02: in simple mode the notifications switch lives in «Personalizar › Avisos», not here. When something waits and the
// notifications are off, one line invites the person there, once: «Entendido» or the link closes it (shell-state.js keeps the
// mark). It is not drawn when the browser cannot notify or its permission was refused: the switch would be disabled there.
function NotifyInvite({ count }) {
  const [seen, setSeen] = useState(readNotifyInviteSeen);
  const permission = notificationPermission();
  const on = permission === "granted" && notificationsEnabled();
  if (seen || count < 1 || on || permission === "unsupported" || permission === "denied") return null;
  const close = () => { writeNotifyInviteSeen(); setSeen(true); };
  const [before, after = ""] = t("pending.notify_invite").split("{settings}");
  return html`<div class="message small pending-actions pending-invite" role="status">
      <span class="pending-invite-text">${before}<a href="#customize" onClick=${close}>${t("main.customize")}</a>${after}</span>
      <span class="pending-control">
        <button type="button" class="btn secondary small" ...${helpFor("pending.notify_invite")} onClick=${close}>${t("pending.notify_invite_ok")}</button>
        <${Help} topic="pending.notify_invite" compact=${true} />
      </span>
    </div>`;
}

// UX-T03: the content alerts that wait for a person go last in the simple list. They are read each time the list is read
// (`stamp` is its updatedAt), and only when their view is there; a failed read keeps the last answer. The sidebar count
// stays the one of GET /gui/api/pending.
function useOpenAlerts(stamp) {
  const [alerts, setAlerts] = useState([]);
  useEffect(() => {
    if (!isRegisteredView(ALERTS_VIEW)) { setAlerts([]); return undefined; }
    let live = true;
    apiGet(ALERTS_PATH, loadToken()).then((answer) => { if (live) setAlerts(openAlertItems(answer, "#" + ALERTS_VIEW)); },
      () => { /* the list says nothing new; the alerts view says why */ });
    return () => { live = false; };
  }, [stamp]);
  return alerts;
}

// UX-T03, simple mode: one list, most urgent first; chips filter by type when there is more than one; each row says its type,
// title, reason and age and has «Review», which opens it. The list reloads by itself, so «Updated … ↻» replaces «Refresh».
function PendingSimple() {
  const { items, count, loading, error, reload, updatedAt } = usePendingInbox();
  const alerts = useOpenAlerts(updatedAt);
  const rows = [...items, ...alerts];
  const [filter, setFilter] = useState(ALL_TAB);
  const types = filterTypes(rows);
  const chosen = types.includes(filter) ? filter : ALL_TAB;
  const shown = urgencyOrder(rows).filter((item) => chosen === ALL_TAB || item.type === chosen);
  return html`<section class="pending-all pending-simple" aria-label=${t("pending.title")}>
      <p class="pending-status" role="status" aria-live="polite">${countText(loading, count + alerts.length)}</p>
      <${NotifyInvite} count=${count} />
      ${updatedAt && html`<div class="pending-updated">
        <span>${t("pending.updated_ago", { age: relativeTime(updatedAt) })}</span>
        <button type="button" class="btn text pending-reload" aria-label=${t("pending.reload_aria")}
          ...${helpFor("pending.refresh")} onClick=${reload}>↻</button>
        <${Help} topic="pending.refresh" compact=${true} />
      </div>`}
      ${types.length > 0 && html`<div class="pending-filters">
        ${[ALL_TAB, ...types].map((type) => html`<button key=${type} type="button" class="btn secondary small pending-filter"
          data-type=${type} aria-pressed=${chosen === type ? "true" : "false"} ...${helpFor("pending.filters")}
          onClick=${() => setFilter(type)}>${type === ALL_TAB ? t("pending.filter_all") : TYPE_LABELS[type] || t("pending.item")}</button>`)}
        <${Help} topic="pending.filters" compact=${true} />
      </div>`}
      ${error && html`<p class="pending-error" role="alert">${t("pending.error_prefix")}${error.message}</p>`}
      ${shown.length ? html`<ul class="pending-items">
        ${shown.map((item) => html`<li class=${"pending-item" + cardClass(item)} key=${item.id} data-type=${item.type}>
          <div class="pending-item-main">
            <span class="pending-type">${TYPE_LABELS[item.type] || t("pending.item")}</span>
            <span class="pending-title">${itemTitle(item, true)}</span>
            ${reasonText(item, true) && html`<span class="pending-reason">${reasonText(item, true)}</span>`}
            <time class="pending-since" dateTime=${item.since || null} title=${item.since ? formatSince(item.since) : null}>
              ${item.since ? relativeTime(item.since) : t("pending.no_date")}
            </time>
          </div>
          <a class="btn secondary small pending-review" href=${itemHref(item.href)}
            ...${cardLink(item, itemTitle(item, true))} ...${helpFor("pending.open", { scope: item.id })}>${item.type === "run" && item.job_state === "decision" ? t("pending.decision_button") : t("pending.review_button")}</a>
          <${Help} topic="pending.open" compact=${true} scope=${item.id} />
        </li>`)}
      </ul>` : !loading && !error && html`<p class="pending-empty">${t("pending.no_items")}</p>`}
      <${BackgroundRuns} simple=${true} />
    </section>`;
}

// The «Todo» tab of advanced mode: everything that waits for a person, what runs in the background, and the browser
// notifications.
function PendingAll() {
  const { items, count, loading, error, reload } = usePendingInbox();
  const [notice, setNotice] = useState("");
  return html`<section class="pending-all" aria-label=${t("pending.all")}>
      <div class="pending-actions">
        <span class="pending-control">
          <button type="button" class="btn secondary small" ...${helpFor("pending.refresh")} onClick=${reload}>${t("pending.refresh")}</button>
          <${Help} topic="pending.refresh" compact=${true} />
        </span>
        <${NotificationsSwitch} onNotice=${setNotice} />
      </div>
      <p class="pending-status" role="status" aria-live="polite">${countText(loading, count)}</p>
      ${notice && html`<p class="pending-notice" role="status">${notice}</p>`}
      ${error && html`<p class="pending-error" role="alert">${t("pending.error_prefix")}${error.message}</p>`}
      ${items.length ? html`<ul class="pending-items">
        ${items.map((item) => html`<li class=${"pending-item" + cardClass(item)} key=${item.id}>
          <div class="pending-item-main">
            <span class="pending-type">${TYPE_LABELS[item.type] || t("pending.item")}</span>
            <a href=${itemHref(item.href)}
              ...${cardLink(item, itemTitle(item, false))} ...${helpFor("pending.open", { scope: item.id })}>
              ${itemTitle(item, false)}
            </a>
            ${item.reason && html`<span class="pending-reason" title=${reasonCodeTitle(item)}>${reasonText(item, false)}</span>`}
            <time class="pending-since" dateTime=${item.since || null}>${formatSince(item.since)}</time>
          </div>
          <${Help} topic="pending.open" compact=${true} scope=${item.id} />
        </li>`)}
      </ul>` : !loading && !error && html`<p class="pending-empty">${t("pending.no_items")}</p>`}
      <${BackgroundRuns} simple=${false} onNotice=${setNotice} />
    </section>`;
}

// «En segundo plano»: the runs that are running or queued (AVA-T05). A cancellation is an inbox message, never a direct decision.
// UX-T03: in simple mode the section is not drawn while the availability policy is off and nothing runs, and it says in plain
// words what happens instead of the server's reason; advanced mode keeps the server's reason.
function BackgroundRuns({ simple, onNotice = null }) {
  const { background, policy, loading, error, reload } = usePendingInbox();
  const [ownNotice, setOwnNotice] = useState("");
  const setNotice = onNotice || setOwnNotice;
  const [cancelId, setCancelId] = useState(null);
  const [cancelBusy, setCancelBusy] = useState(false);
  const [cancelError, setCancelError] = useState("");
  const cancelMessageId = useRef(null);
  const cancelBackground = async () => {
    if (!cancelId || !policy.enabled || cancelBusy) return;
    setCancelBusy(true); setCancelError("");
    if (!cancelMessageId.current) cancelMessageId.current = messageId();
    try {
      await apiPost(messagePath("runs", cancelId), loadToken(),
        { message_id: cancelMessageId.current, kind: "cancel", text: "" });
      setNotice(t("pending.cancel_saved"));
      setCancelId(null); cancelMessageId.current = null; reload();
    } catch (failure) {
      setCancelError(failure?.details?.reason === "availability_disabled"
        ? (simple ? t("pending.background_plain") : t("pending.policy_disabled")) : failure.message);
    } finally { setCancelBusy(false); }
  };
  if (simple && !policy.enabled && !background.length) return null;
  const intro = policy.enabled ? t("pending.can_cancel") : simple ? t("pending.background_plain") : t("pending.policy_disabled");

  return html`<section class="pending-background" aria-label=${t("pending.background")}>
        <h3>${t("pending.background")}</h3>
        <${Help} topic="pending.background" compact=${true} />
        <p class="muted">${intro}</p>
        ${!onNotice && ownNotice && html`<p class="pending-notice" role="status">${ownNotice}</p>`}
        ${cancelError && html`<p role="alert">${cancelError}</p>`}
        ${background.length ? html`<ul class="pending-items">
          ${background.map((item) => html`<li class="pending-item pending-background-item" key=${item.id}>
            <div class="pending-item-main"><span class="pending-type" title=${simple ? null : reasonCodeTitle(item)}>${reasonText(item, simple)}</span>
              <a href=${itemHref(item.href)} ...${helpFor("pending.open", { scope: item.id })}>${itemTitle(item, simple)}</a>
              <time class="pending-since" dateTime=${item.since || null}>${formatSince(item.since)}</time>
            </div>
            <button type="button" class="btn secondary small" disabled=${!policy.enabled || cancelBusy}
              ...${helpFor("pending.cancel", { scope: item.id })}
              onClick=${() => { setCancelId(item.id.slice(4)); setCancelError(""); cancelMessageId.current = null; }}>${t("pending.cancel")}</button>
            <${Help} topic="pending.cancel" compact=${true} scope=${item.id} />
          </li>`)}
        </ul>` : !loading && !error && html`<p class="pending-empty">${t("pending.no_background")}</p>`}
        ${cancelId && html`<div class="pending-background-confirm" role="group" aria-label=${t("pending.confirm_cancel")}>
          <p>${t("pending.cancel_confirm")}</p>
          <button type="button" class="btn danger" disabled=${cancelBusy} ...${helpFor("pending.cancel_confirm")}
            onClick=${cancelBackground}>${t("pending.yes_cancel")}</button>
          <button type="button" class="btn secondary" disabled=${cancelBusy} ...${helpFor("pending.cancel_back")}
            onClick=${() => { setCancelId(null); cancelMessageId.current = null; }}>${t("pending.back")}</button>
          <${Help} topic="pending.cancel_confirm" compact=${true} />
          <${Help} topic="pending.cancel_back" compact=${true} />
        </div>`}
      </section>`;
}
