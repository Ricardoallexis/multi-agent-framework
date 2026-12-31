// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Extension «approvals» (#approvals, #approvals/<id>, SEC-T04): one-click human approval cards.
// SKL-T03 adds its bundle-scan block here later. Follows ARR2-T04: single page heading from main.js, no own h1-h3.
import "./i18n.js";
import { html, useEffect, useRef, useState } from "../../vendor/htm-preact-standalone.module.js";
import { ApiError, apiGet, apiPost } from "../../js/api.js";
import { getApprovalSessionError } from "../../js/auth.js";
import { registerHelp, registerView } from "../../js/extensions.js";
import { Help, helpFor } from "../../js/help.js";
import { errorText, fmtDate } from "../../js/text.js";
import { t } from "../../js/i18n.js";
import { navigate } from "../../js/route.js";
import { currentMode } from "../../js/gui-mode.js";   // GUI5-T31c
import { HELP } from "./help.js";
import {
  backAction,
  describeApproval,
  describeRecent,
  hasSelectedApproval,
  orderApprovals,
  sessionUnavailableNotice,
  submitApprovalDecision,
} from "./model.js";
import { BundleScanCard, BundleScanStatus, isBundleScanApproval } from "./bundle-scan.js";

registerHelp(HELP, "approvals");

const APPROVALS_PATH = "/gui/api/approvals";
const RECENT_PATH = "/gui/api/approvals/recent";               // GUI5-T51: decided in the last 7 days, 20 at most (read only)
const LAUNCHES_PATH = "/gui/api/executors/launches?limit=100";   // GUI5-T51: the chats, to name the one an approval came from
const POLL_MS = 10000;
const scopeOf = (id) => String(id).replace(/[^A-Za-z0-9_-]+/g, "-");
const asError = (failure) => (failure instanceof ApiError ? failure : new ApiError({ message: String(failure) }));

// GUI5-T51: where the person was before this address, so «← Back» can return there. Only an address of this GUI counts.
let cameFrom = "";
if (typeof window !== "undefined") {
  window.addEventListener("hashchange", (event) => {
    try { cameFrom = new URL(event.oldURL).hash; } catch (_) { cameFrom = ""; }
  });
}
function goBack() {
  if (backAction(cameFrom) === "history" && typeof history !== "undefined") history.back();
  else navigate("pending");
}

function ApprovalCard({ item, token, selected, launches, sessionUnavailable, onSessionUnavailable, onDecided, onStale }) {
  const [busy, setBusy] = useState(false);
  const [cardError, setCardError] = useState(null);
  const mode = currentMode();
  const view = describeApproval(item, mode, { launches });
  const scope = scopeOf(view.id || "item");
  const titleId = "approvals-card-" + scope + "-title";

  async function decide(decision) {
    if (busy || sessionUnavailable) return;
    setBusy(true);
    setCardError(null);
    const outcome = await submitApprovalDecision({
      item,
      decision,
      post: (path, body) => apiPost(path, token, body),
    });
    setBusy(false);
    if (outcome.ok) {
      try {
        window.dispatchEvent(new CustomEvent("multiagent:approval-decided", {
          detail: { id: item.id, decision: decision === "approve" ? "approved" : "rejected" },
        }));
      } catch (_) { /* ignore */ }
      onDecided(item.id, decision);
      return;
    }
    if (outcome.sessionUnavailable) {
      onSessionUnavailable();
    }
    setCardError({ message: outcome.message, retryable: Boolean(outcome.retryable), decision });
    if (outcome.stale) onStale();
  }

  return html`<li class=${"approvals-card" + (selected ? " approvals-card-selected" : "")} aria-labelledby=${titleId}>
    <div class="approvals-card-head">
      <p id=${titleId} class="approvals-card-title"><strong>${view.title}</strong></p>
      <time class="approvals-time muted small" dateTime=${view.createdAt || null}>${fmtDate(view.createdAt)}</time>
    </div>
    ${view.plain ? html`<div class="approvals-plain">
      <p class="approvals-plain-what">${view.plain.what}</p>
      <p class="approvals-plain-why">${view.plain.why}</p>
      <p class="approvals-plain-risk">${view.plain.risk}</p>
      <p class="approvals-plain-decide">${view.plain.decide}</p>
      ${view.plain.hint && html`<p class="approvals-plain-hint" role="note">${view.plain.hint}</p>`}
    </div>` : html`<p class="approvals-reason">${view.reason}</p>`}
    ${view.conflict ? html`<dl class="approvals-facts approvals-clash">
      <dt>${t("ext.approvals.new_note")}</dt><dd><strong class="approvals-clash-title">${view.conflict.new.title}</strong>
        <span class="approvals-clash-body">${view.conflict.new.body}</span></dd>
      <dt>${t("ext.approvals.your_note")}</dt><dd><strong class="approvals-clash-title">${view.conflict.existing.title}</strong>
        <span class="approvals-clash-body">${view.conflict.existing.body}</span></dd>
    </dl>` : view.memory ? html`<dl class="approvals-facts">
      <dt>${t("ext.approvals.note")}</dt><dd>${view.entryTitle}</dd>
    </dl>` : html`<dl class="approvals-facts">
      <dt>${t("ext.approvals.destination")}</dt><dd>${view.destination}</dd>
      <dt>${t("ext.approvals.origin")}</dt><dd>${view.chat ? html`<a class="approvals-chat-link" href=${view.chat.href}
        ...${helpFor("approvals.chat_link", { scope })}>${view.chat.title}</a><${Help} topic="approvals.chat_link" compact=${true} scope=${scope} />${mode === "simple" ? "" : " · " + view.location}` : view.location}</dd>
      ${!(view.plain && mode === "simple") && html`<dt>${t("ext.approvals.types")}</dt><dd>${view.typesText}</dd>`}
      ${view.showSample && html`<dt>${t("ext.approvals.masked_sample")}</dt><dd><code class="approvals-sample">${view.maskedSample}</code></dd>`}
    </dl>`}
    ${cardError && html`<div class="approvals-card-error" role="alert">
      <p class="message error">${cardError.message}</p>
      ${cardError.retryable && html`<div class="approvals-retry">
        <button type="button" class="btn secondary approvals-btn" disabled=${busy || sessionUnavailable}
          ...${helpFor("approvals.retry_code", { scope })} onClick=${() => decide(cardError.decision)}>${t("ext.approvals.try_again")}</button>
        <${Help} topic="approvals.retry_code" compact=${true} scope=${scope} />
      </div>`}
    </div>`}
    <div class="approvals-actions" role="group" aria-label=${t("ext.approvals.decision_for", { title: view.title })}>
      ${view.kind === "memory_trust" && view.conflict && html`<span class="approvals-action">
        <button type="button" class="btn secondary approvals-btn" disabled=${busy || sessionUnavailable}
          ...${helpFor("approvals.memory_clash", { scope })} onClick=${() => decide("approve")}>
          ${busy ? t("ext.approvals.sending") : view.approveLabel}
        </button>
        <${Help} topic="approvals.memory_clash" compact=${true} scope=${scope} />
      </span>`}
      ${view.kind === "memory_trust" && !view.conflict && html`<span class="approvals-action">
        <button type="button" class="btn secondary approvals-btn" disabled=${busy || sessionUnavailable}
          ...${helpFor("approvals.memory_trust", { scope })} onClick=${() => decide("approve")}>
          ${busy ? t("ext.approvals.sending") : view.approveLabel}
        </button>
        <${Help} topic="approvals.memory_trust" compact=${true} scope=${scope} />
      </span>`}
      ${view.kind === "memory_delete" && html`<span class="approvals-action">
        <button type="button" class="btn secondary approvals-btn" disabled=${busy || sessionUnavailable}
          ...${helpFor("approvals.memory_delete", { scope })} onClick=${() => decide("approve")}>
          ${busy ? t("ext.approvals.sending") : view.approveLabel}
        </button>
        <${Help} topic="approvals.memory_delete" compact=${true} scope=${scope} />
      </span>`}
      ${!view.memory && html`<span class="approvals-action">
        <button type="button" class="btn secondary approvals-btn" disabled=${busy || sessionUnavailable}
          ...${helpFor("approvals.approve", { scope })} onClick=${() => decide("approve")}>
          ${busy ? t("ext.approvals.sending") : view.approveLabel}
        </button>
        <${Help} topic="approvals.approve" compact=${true} scope=${scope} />
      </span>`}
      <span class="approvals-action">
        <button type="button" class="btn secondary approvals-btn" disabled=${busy || sessionUnavailable}
          ...${helpFor("approvals.reject", { scope })} onClick=${() => decide("reject")}>
          ${view.rejectLabel}
        </button>
        <${Help} topic="approvals.reject" compact=${true} scope=${scope} />
      </span>
    </div>
  </li>`;
}

// GUI5-T51: «Decided recently»: the last 7 days, 20 at most, newest first. The server cuts the list; it shows only a masked
// sample, and the record of events is not touched by leaving the list.
function RecentApprovals({ token, launches, refreshKey }) {
  const [rows, setRows] = useState(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let live = true;
    apiGet(RECENT_PATH, token).then((answer) => {
      if (!live) return;
      setRows(Array.isArray(answer?.items) ? answer.items : []);
      setFailed(false);
    }, () => { if (live) setFailed(true); });
    return () => { live = false; };
  }, [token, refreshKey]);
  const mode = currentMode();
  const views = (rows || []).map((row) => describeRecent(row, mode, { launches }));
  return html`<section class="approvals-recent" aria-labelledby="approvals-recent-title">
    <div class="approvals-recent-head">
      <p id="approvals-recent-title" class="approvals-recent-title"><strong>${t("ext.approvals.recent.title")}</strong></p>
      <${Help} topic="approvals.recent" compact=${true} />
    </div>
    <p class="approvals-recent-note muted small">${t("ext.approvals.recent.note")}</p>
    ${failed && html`<p class="message error" role="alert">${t("ext.approvals.recent.read_failed")}</p>`}
    ${rows && views.length === 0 && !failed && html`<p class="approvals-recent-none muted">${t("ext.approvals.recent.none")}</p>`}
    ${views.length > 0 && html`<ul class="approvals-recent-list">
      ${views.map((row) => html`<li key=${row.id} class="approvals-recent-item">
        <p class="approvals-recent-what">${row.what}</p>
        <p class="approvals-recent-meta muted small">
          <span class=${"approvals-recent-decision" + (row.approved ? " approvals-recent-approved" : " approvals-recent-rejected")}>${row.decision}</span>
          · <time dateTime=${row.decidedAt || null}>${fmtDate(row.decidedAt)}</time>${row.used ? " · " + row.used : ""}
        </p>
        ${row.sample && html`<code class="approvals-sample">${row.sample}</code>`}
        ${row.chat && html`<span class="approvals-action"><a class="approvals-chat-link" href=${row.chat.href}
          ...${helpFor("approvals.chat_link", { scope: scopeOf(row.id) })}>${t("ext.approvals.chat_link")}: ${row.chat.title}</a>
          <${Help} topic="approvals.chat_link" compact=${true} scope=${scopeOf(row.id)} /></span>`}
      </li>`)}
    </ul>`}
  </section>`;
}

export function ApprovalsView({ token, route }) {
  const selectedId = (route && route.id) || null;
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState("");
  const [sessionUnavailable, setSessionUnavailable] = useState(() => Boolean(getApprovalSessionError()));
  const [launches, setLaunches] = useState(null);
  const [recentKey, setRecentKey] = useState(0);
  const ticket = useRef(0);
  const alive = useRef(true);
  const backRef = useRef(null);

  async function load({ silent = false } = {}) {
    const mine = ++ticket.current;
    if (!silent) setRefreshing(true);
    try {
      const answer = await apiGet(APPROVALS_PATH, token);
      if (!alive.current || mine !== ticket.current) return;
      setItems(Array.isArray(answer?.items) ? answer.items : []);
      setError(null);
    } catch (failure) {
      if (!alive.current || mine !== ticket.current) return;
      setError(asError(failure));
    } finally {
      if (alive.current && mine === ticket.current) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }

  useEffect(() => {
    alive.current = true;
    setLoading(true);
    load();
    const timer = setInterval(() => {
      if (typeof document === "undefined" || !document.hidden) load({ silent: true });
    }, POLL_MS);
    return () => { alive.current = false; ticket.current += 1; clearInterval(timer); };
  }, [token]);

  useEffect(() => {
    if (getApprovalSessionError()) setSessionUnavailable(true);
    const onSessionError = () => setSessionUnavailable(true);
    window.addEventListener("approval-session-error", onSessionError);
    return () => window.removeEventListener("approval-session-error", onSessionError);
  }, []);

  // GUI5-T51: an approval opens with the focus on «Back», never on «Approve»: a decision is always a deliberate step.
  useEffect(() => {
    if (selectedId && backRef.current) backRef.current.focus({ preventScroll: true });
  }, [selectedId]);

  const taskKey = items.map((item) => item.id).join(",");
  useEffect(() => {
    let live = true;
    apiGet(LAUNCHES_PATH, token).then((answer) => {
      if (live) setLaunches(Array.isArray(answer?.launches) ? answer.launches : null);
    }, () => { /* without the list the card names the chat by its place, never by an id */ });
    return () => { live = false; };
  }, [token, taskKey, recentKey]);

  const ordered = orderApprovals(items, selectedId);
  const missingSelected = !loading && !error && !hasSelectedApproval(ordered, selectedId);

  function handleDecided(id, decision) {
    setItems((current) => current.filter((item) => item.id !== id));
    setNotice(decision === "approve" ? t("ext.approvals.approved_once") : t("ext.approvals.rejected"));
    setRecentKey((key) => key + 1);
    load({ silent: true });
  }

  return html`<section class="approvals-view" aria-label=${t("ext.approvals.view")} aria-busy=${loading ? "true" : "false"}>
    <div class="approvals-toolbar">
      <span class="approvals-action">
        <button type="button" ref=${backRef} class="btn secondary approvals-btn approvals-back"
          ...${helpFor("approvals.back")} onClick=${goBack}>${t("ext.approvals.back")}</button>
        <${Help} topic="approvals.back" compact=${true} />
      </span>
      <span class="approvals-action">
        <button type="button" class="btn secondary approvals-btn" disabled=${refreshing}
          ...${helpFor("approvals.refresh")} onClick=${() => { setNotice(""); setRecentKey((key) => key + 1); load(); }}>
          ${refreshing ? t("ext.approvals.refreshing") : t("ext.approvals.refresh")}
        </button>
        <${Help} topic="approvals.refresh" compact=${true} />
      </span>
      <p class="approvals-count muted" role="status" aria-live="polite">
        ${loading ? t("ext.approvals.loading")
          : ordered.length === 0 ? t("ext.approvals.pending.none")
          : ordered.length === 1 ? t("ext.approvals.pending.one")
          : t("ext.approvals.pending.many", { count: ordered.length })}
      </p>
    </div>
    ${sessionUnavailable && html`<p class="approvals-notice message error" role="alert">${sessionUnavailableNotice()}</p>`}
    ${notice && html`<p class="message ok approvals-status" role="status">${notice}</p>`}
    ${error && html`<p class="message error approvals-status" role="alert">${t("ext.approvals.read_failed")}: ${errorText(error)}</p>`}
    ${missingSelected && html`<p class="approvals-missing muted" role="status">${t("ext.approvals.selected_not_pending")}</p>`}
    ${ordered.length > 0 && html`<ul class="approvals-list help-always">
      ${ordered.map((item) => html`<${isBundleScanApproval(item) ? BundleScanCard : ApprovalCard} key=${item.id} item=${item} token=${token}
        selected=${Boolean(selectedId && item.id === selectedId)}
        launches=${launches}
        sessionUnavailable=${sessionUnavailable}
        onSessionUnavailable=${() => setSessionUnavailable(true)}
        onDecided=${handleDecided}
        onStale=${() => load({ silent: true })} />`)}
    </ul>`}
    <${BundleScanStatus} token=${token} items=${ordered} onRefresh=${() => load({ silent: true })} />
    <${RecentApprovals} token=${token} launches=${launches} refreshKey=${recentKey} />
  </section>`;
}

registerView({
  id: "approvals",
  label: () => t("ext.approvals.view"),
  topic: "approvals.view",
  component: ApprovalsView,
  order: 45,
  owner: "approvals",
  group: "pending",
  icon: "shield",
  pendingType: "approval",
  mode: "simple",
});
