// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Cards of the run conversation. Values from the server are rendered as text by htm/Preact.
import { html, useEffect, useRef, useState } from "../vendor/htm-preact-standalone.module.js";
import { apiGet, runPath } from "./api.js";
import { Help, helpFor } from "./help.js";
import { errorText, fmtJson } from "./text.js";
import { readable, simpleReadable } from "./readable.js";
import { actionsFor, changesBody, decidedWait, detailHref, modelLimitNotice, previousStepIds, quoteInto, reviewArtifact, showRawOutput,
  threadLinksFor, conversationTitle } from "./thread-model.js";
import { DocumentCard } from "./document-card.js";
import { appIdOf, signature } from "./office-step-model.js";   // OFA-T19A
import { fmtMoney } from "./panel-text.js";
import { t } from "./i18n.js";

const LABELS = {
  launched: "thread.card.started",
  step: "thread.card.step",
  user_message: "thread.card.user_message",
  message_consumed: "thread.card.message_read",
  waiting: "thread.card.waiting",
  final: "thread.card.final",
};
const KIND_LABELS = {
  fix: "runs.comment_kind.fix",
  add: "runs.comment_kind.add",
  remove: "runs.comment_kind.remove",
  rewrite: "runs.comment_kind.rewrite",
  other: "runs.comment_kind.other",
};
const REASONS = {
  review: "thread.reason.review",
  tool_approval: "thread.reason.tool_approval",
  execute_step: "thread.reason.execute_step",
  research: "thread.reason.research",
  escalation_approval: "thread.reason.escalation_approval",
  budget_exhausted: "thread.reason.budget_exhausted",
  content_review: "thread.reason.content_review",
  function_review: "thread.reason.function_review",
  function_failure: "thread.reason.function_failure",
};
const WAITING_TEXT_KEYS = {
  review: "thread.event.waiting_review",
  tool_approval: "thread.event.waiting_tool_approval",
  execute_step: "thread.event.waiting_execute_step",
  research: "thread.event.waiting_research",
  escalation_approval: "thread.event.waiting_escalation",
  budget_exhausted: "thread.event.waiting_budget",
  content_review: "thread.event.waiting_content_review",
  function_review: "thread.event.waiting_function_review",
  function_failure: "thread.event.waiting_function_failure",
};
const FINAL_TEXT_KEYS = {
  completed: "thread.event.completed",
  failed: "thread.event.failed",
  cancelled: "thread.event.cancelled",
  rejected: "thread.event.rejected",
  interrupted: "thread.event.interrupted",
};

// USO-T22: what a budget is called: what it limits. Its id is only for the advanced mode.
function budgetName(item, mode) {
  const key = item.scope === "month" ? (item.provider ? "month_provider" : item.project ? "month_project" : "month")
    : item.scope === "project" && item.project ? "project" : item.scope === "run" ? "run" : "other";
  const name = t("thread.budget.name." + key, { provider: item.provider, project: item.project });
  return mode === "advanced" && item.budget_id ? t("thread.budget.name.with_id", { name, id: item.budget_id }) : name;
}

// One reason of a budget wait in words, or "" when it is new here or lacks the data its words need.
function budgetReason(item) {
  if (item.reason === "over_budget" && Number.isFinite(item.projected) && Number.isFinite(item.amount)) {
    return t(item.estimated > 0 ? "thread.budget.why.over_estimated" : "thread.budget.why.over", {
      projected: fmtMoney(item.projected, item.currency), amount: fmtMoney(item.amount, item.currency),
      estimated: fmtMoney(item.estimated || 0, item.currency) });
  }
  if (item.reason === "price_unknown" || item.reason === "currency_not_priced") return t("thread.budget.why." + item.reason);
  if (item.reason === "past_cost_unknown" && Number.isInteger(item.unknown_count) && item.unknown_count > 0) {
    return t("thread.budget.why.past_unknown_" + (item.unknown_count === 1 ? "one" : "many"), { count: item.unknown_count });
  }
  return "";
}

// Why a budget holds a call, every reason of it, and what a yes covers while it can still be given. "" when one of the reasons
// cannot be told: a part of them must not pass for all of them.
function budgetWaitText(entry, mode) {
  const items = Array.isArray(entry.budget_breaches) ? entry.budget_breaches : [];
  if (entry.kind !== "waiting" || entry.reason !== "budget_cut_approval" || !items.length) return "";
  const budgets = new Map();
  for (const item of items) {
    const reason = budgetReason(item);
    if (!reason) return "";
    const name = budgetName(item, mode), key = item.budget_id + " " + name;
    if (!budgets.has(key)) budgets.set(key, { name, reasons: [] });
    budgets.get(key).reasons.push(reason);
  }
  const lines = [...budgets.values()].map(({ name, reasons }) => t("thread.budget.line", { budget: name, reasons: reasons.join("; ") }));
  if (entry.decision) {
    lines.push(t("thread.budget.covers"));
    if (items.some((item) => item.reason === "past_cost_unknown")) lines.push(t("thread.budget.covers_earlier"));
  }
  return lines.join(" ");
}

export function threadEntryText(entry) {
  const held = budgetWaitText(entry, "advanced");
  if (held) return held;
  if (entry.kind === "launched" && typeof entry.workflow_id === "string" && entry.text === "Started " + entry.workflow_id) {
    return t("thread.event.started", { workflow_id: entry.workflow_id });
  }
  if (entry.kind === "step" && typeof entry.step_id === "string" && entry.text === entry.step_id + " completed") {
    return t("thread.event.step_completed", { step_id: entry.step_id });
  }
  if (entry.kind === "message_consumed" && entry.text === "Message read") return t("thread.event.message_read");
  if (entry.kind === "waiting" && WAITING_TEXT_KEYS[entry.reason] && entry.text === "Waiting: " + entry.reason) {
    return t(WAITING_TEXT_KEYS[entry.reason]);
  }
  if (entry.kind === "final" && FINAL_TEXT_KEYS[entry.status] && entry.text === "Run " + entry.status) {
    return t(FINAL_TEXT_KEYS[entry.status]);
  }
  return entry.text || "";
}

// A declared description is already a sentence: its final period is dropped so the simple text does not end in "..".
const sentence = (text) => String(text || "").trim().replace(/\.+$/, "");

export function simpleEntryText(entry) {
  if (entry.kind === "launched") return t("thread.simple.started", { title: sentence(conversationTitle(entry)) });
  const stepTitle = entry.kind === "step" ? sentence(entry.step_title) : "";
  if (entry.kind === "step") return stepTitle
    ? t("thread.simple.step_named", { title: stepTitle }) : t("thread.simple.step_completed");
  if (entry.kind === "waiting") return budgetWaitText(entry, "simple") || (WAITING_TEXT_KEYS[entry.reason]
    ? t(WAITING_TEXT_KEYS[entry.reason]) : t("thread.simple.waiting"));
  return threadEntryText(entry);
}

// UX-T10: who speaks in simple mode (advanced mode labels the event instead). Mock's fake model (provider "fake", model
// "fixture", model_router.py) is «Test model»; another model goes by its visible name, as new-session.js shows it; a model step
// with no model is «Model». Never an id in parentheses.
const TEST_PROVIDERS = ["fake", "mock"];
const visibleModel = (id) => id === "local_default" ? t("new_session.local_default_model") : String(id);

// OFA-T19A: a text an app wrote is signed by its area and the app, never by the person who pressed the button.
export function speakerName(entry, coordinator) {
  if (entry.kind === "user_message") return t("thread.speaker.you");
  if (entry.kind !== "step") return coordinator;
  const executor = entry.executor || {};
  if (appIdOf(executor)) return signature(entry.area_title, appIdOf(executor));
  if (executor.kind === "human") return t("thread.speaker.you");
  if (executor.kind === "model" || executor.model) {
    const provider = String(executor.provider || "").toLowerCase();
    if (TEST_PROVIDERS.includes(provider)) return t("thread.speaker.test_model");
    if (provider.includes("copilot")) return t("thread.speaker.copilot");
    // the engine logs a local model with the provider "ollama" (bootstrap.py)
    if (provider === "ollama" || provider.includes("local")) {
      return t("thread.speaker.local_model", { model: executor.model || entry.actor_label || t("thread.speaker.model") });
    }
    return executor.model ? visibleModel(executor.model) : t("thread.speaker.model");
  }
  return entry.area_title || coordinator;
}

// openLong: the final result shows long text in the open; review outputs and plans keep it folded.
export function ReadableValue({ node, openLong = false }) {   // CHT-T06: also used by plan-thread.js and plans.js
  if (node.kind === "long" && openLong) return html`<p class="thread-final-text">${node.text}</p>`;
  if (node.kind === "long") return html`<details class="thread-long"><summary ...${helpFor("thread.output")}>${t("thread.value.long")}</summary>
    <pre class="thread-readable-text">${node.text}</pre></details>`;
  if (node.kind === "prose") return html`<div class="thread-final-prose">${node.items.map(({ label, value }, index) =>
    value.kind === "text" || value.kind === "long" && openLong
      ? html`<p key=${index}>${label && html`<strong>${label}</strong> `}${value.kind === "long" ? value.text :
        html`<${ReadableValue} node=${value} openLong=${openLong} />`}</p>`
      : html`<div key=${index} class="thread-prose-item">${label && html`<strong>${label}</strong>`}
          <${ReadableValue} node=${value} openLong=${openLong} /></div>`)}</div>`;
  if (node.kind === "fields") return html`<dl class="thread-fields">${node.fields.map(({ name, value }) => html`
    <dt key=${name + "-name"}>${name}</dt><dd key=${name}><${ReadableValue} node=${value} openLong=${openLong} /></dd>`)}</dl>`;
  if (node.kind === "table") return html`<div class="usage-table-wrap" role="region" aria-label=${t("thread.value.table")} tabindex="0">
    <table><thead><tr>${node.columns.map((name) => html`<th key=${name} scope="col">${name}</th>`)}</tr></thead>
      <tbody>${node.rows.map((row, index) => html`<tr key=${index}>${row.map((cell, column) => html`
        <td key=${column}><${ReadableValue} node=${cell} openLong=${openLong} /></td>`)}</tr>`)}</tbody></table></div>`;
  if (node.kind === "list") return html`<ol class="thread-value-list">${node.items.map((item, index) => html`
    <li key=${index}><${ReadableValue} node=${item} openLong=${openLong} /></li>`)}</ol>`;
  return html`<span>${node.text}</span>`;
}

function ReviewOutput({ entry, view, runId, token, mode }) {
  const [earlier, setEarlier] = useState(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState(false);
  const request = useRef(0);
  useEffect(() => {
    request.current += 1;
    setEarlier(null); setLoading(false); setLoadError(false);
    return () => { request.current += 1; };
  }, [runId, entry.step_id, entry.attempt]);
  const artifact = reviewArtifact(view, entry);
  const steps = previousStepIds(view, entry);
  async function showEarlier() {
    if (loading) return;
    const ticket = ++request.current;
    setLoading(true); setLoadError(false);
    try {
      const pages = await Promise.all(steps.map((stepId) => apiGet(
        runPath(runId, "steps/" + encodeURIComponent(stepId) + "/attempts"), token)));
      if (ticket === request.current) setEarlier(steps.map((stepId, index) => ({ stepId, attempts: pages[index].attempts || [] })));
    } catch (_) { if (ticket === request.current) setLoadError(true); }
    finally { if (ticket === request.current) setLoading(false); }
  }
  return html`<${ReviewBody} artifact=${artifact} steps=${steps} earlier=${earlier} loading=${loading}
    loadError=${loadError} showEarlier=${showEarlier} mode=${mode} />`;
}

// The readable result leads in both modes. The complete JSON stays behind a closed disclosure and earlier attempts load, in
// advanced mode only (UX-T10: simple mode has no «Full JSON»).
export function ReviewBody({ artifact, steps, earlier, loading, loadError, showEarlier, mode = "advanced" }) {
  const raw = showRawOutput(mode);
  return html`<section class="thread-review" aria-label=${t("thread.review.title")}>
    <h4>${t("thread.review.title")}</h4><${Help} topic="thread.output" compact=${true} />
    ${artifact ? html`<${ReadableValue} node=${raw ? readable(artifact.data) : simpleReadable(artifact.data)} />
      ${raw && html`<details class="thread-json"><summary ...${helpFor("thread.json")}>${t("thread.json.full")}</summary>
        <${Help} topic="thread.json" compact=${true} /><pre class="thread-readable-text">${fmtJson(artifact.data)}</pre></details>`}`
      : html`<p class="muted">${t("thread.review.output_missing")}</p>`}
    ${raw && steps.length > 0 && html`<button type="button" class="btn secondary" disabled=${loading}
      ...${helpFor("thread.previous")} onClick=${showEarlier}>${t(loading ? "thread.previous.loading" : "thread.previous.button")}</button>`}
    ${raw && steps.length > 0 && html`<${Help} topic="thread.previous" compact=${true} />`}
    ${raw && loadError && html`<p class="message error" role="alert">${t("thread.previous.error")}</p>`}
    ${raw && earlier && html`<div class="thread-earlier">${earlier.map(({ stepId, attempts }) => html`<section key=${stepId}>
      <h5>${t("thread.previous.step", { step_id: stepId })}</h5>${attempts.length ? attempts.map((attempt) => html`<details key=${attempt.attempt}>
        <summary ...${helpFor("thread.previous")}>${t("runs.attempt.option", { count: attempt.attempt })}</summary><${ReadableValue} node=${readable(attempt.output)} />
        <details class="thread-json"><summary ...${helpFor("thread.json")}>${t("thread.json.full")}</summary>
          <${Help} topic="thread.json" compact=${true} /><pre class="thread-readable-text">${fmtJson(attempt.output)}</pre></details>
      </details>`) : html`<p class="muted">${t("thread.previous.empty")}</p>`}</section>`)}</div>`}
  </section>`;
}

const PREVIEW_REASONS = {
  no_pending_approval: "thread.preview.no_pending_approval",
  permission_request_mismatch: "thread.preview.permission_request_mismatch",
  file_tools_disabled: "thread.preview.file_tools_disabled",
  file_write_unavailable: "thread.preview.file_write_unavailable",
  run_inputs_unavailable: "thread.preview.run_inputs_unavailable",
  declaration_unavailable: "thread.preview.declaration_unavailable",
  arguments_unavailable: "thread.preview.arguments_unavailable",
  arguments_mismatch: "thread.preview.arguments_mismatch",
};

export function ToolApprovalPreview({ runId, token, permissionRequestId }) {
  const [preview, setPreview] = useState(null);
  const [error, setError] = useState("");
  const request = useRef(0);
  useEffect(() => {
    const ticket = ++request.current;
    setPreview(null); setError("");
    const path = runPath(runId, "tool-approval/preview") + "?permission_request_id=" +
      encodeURIComponent(permissionRequestId || "");
    apiGet(path, token)
      .then((result) => { if (ticket === request.current) setPreview(result); })
      .catch((failure) => { if (ticket === request.current) setError(errorText(failure)); });
    return () => { request.current += 1; };
  }, [runId, token, permissionRequestId]);
  if (preview && !preview.available && preview.reason === "unsupported_tool") return null;
  return html`<section class="tool-approval-preview" aria-label=${t("thread.preview.title")}>
    <h4>${t("thread.preview.title")}</h4><${Help} topic="human.tool_preview" compact=${true} />
    ${error && html`<p class="message error" role="alert">${error}</p>`}
    ${!error && !preview && html`<p class="muted" aria-busy="true">${t("thread.preview.loading")}</p>`}
    ${preview && !preview.available && html`<p class="message info" role="status">${PREVIEW_REASONS[preview.reason] ? t(PREVIEW_REASONS[preview.reason]) : preview.message}</p>`}
    ${preview && preview.available && html`<div>
      <p><strong>${t("thread.preview.path")}</strong> ${preview.path}</p>
      ${preview.removed_lines > 0 && html`<p class="notice" role="alert">${t("thread.preview.removed_lines", { count: preview.removed_lines,
        label: t(preview.removed_lines === 1 ? "thread.preview.line.one" : "thread.preview.line.many") })}</p>`}
      ${preview.exists
        ? html`<h5>${t("thread.preview.content")}</h5><pre class="thread-readable-text">${preview.content}</pre>
          <h5>${t("thread.preview.diff")}</h5>
          ${preview.diff ? html`<pre class="thread-readable-text">${preview.diff}</pre>`
            : html`<p class="muted">${t("thread.preview.same_content")}</p>`}`
        : html`<h5>${t("thread.preview.new_file")}</h5>
          <pre class="thread-readable-text">${preview.diff || preview.content}</pre>`}
    </div>`}
  </section>`;
}

// EJC-T01: the text the person selected in the page, as long as it is not inside a form field.
function useSelectedText() {
  const [text, setText] = useState("");
  useEffect(() => {
    const read = () => {
      const selection = window.getSelection();
      const node = selection && selection.anchorNode ? (selection.anchorNode.parentElement || null) : null;
      const inField = Boolean(node && node.closest("textarea, input, select"));
      setText(selection && !inField ? selection.toString().trim() : "");
    };
    document.addEventListener("selectionchange", read);
    return () => document.removeEventListener("selectionchange", read);
  }, []);
  return text;
}

// «Citar»: hands the selected output text to the message box as plain text; it never runs anything.
export function QuoteButton({ onQuote, busy }) {
  const selected = useSelectedText();
  return html`<button type="button" class="btn secondary thread-quote" disabled=${busy || !selected} ...${helpFor("thread.quote")}
    onMouseDown=${(event) => event.preventDefault()} onClick=${() => onQuote(selected)}>${t("thread.quote")}</button>
    <${Help} topic="thread.quote" compact=${true} />`;
}

// GUI5-T33: what the held call is, where it acts and whether it is destructive; everything arrives already clean.
export function ToolCallDetail({ tool, mode }) {
  if (!tool || !tool.tool_id) return null;
  const impacts = Array.isArray(tool.impacts) ? tool.impacts : [];
  const shown = (Array.isArray(tool.actions) ? tool.actions : []).filter((action) => action && action.target);
  const all = Array.isArray(tool.actions) ? tool.actions.length : 0;
  const more = Math.max(0, (Number(tool.actions_total) || 0) - all);
  return html`<section class="tool-call-detail" aria-label=${t("thread.tool.title")}>
    <p><strong>${t("thread.tool.name", { tool_id: tool.tool_id })}</strong></p>
    <p>${tool.summary ? t("thread.tool.summary", { summary: tool.summary }) : t("thread.tool.no_summary")}</p>
    ${shown.map((action, index) => html`<p key=${index + ":" + action.target}>${t("thread.tool.target", { target: action.target })}</p>`)}
    ${more > 0 && html`<p class="muted">${t("thread.tool.more", { count: more })}</p>`}
    ${tool.maybe_done && html`<p class="notice">${t("runs.human.tool.maybe_done")}</p>`}
    ${impacts.includes("destructive") && html`<p class="notice">${t("thread.tool.destructive")}</p>`}
    ${impacts.includes("external") && html`<p class="notice">${t("thread.tool.external")}</p>`}
    ${showRawOutput(mode) && impacts.length > 0 && html`<p class="muted">${t("thread.tool.effects", { effects: impacts.join(", ") })}</p>`}
  </section>`;
}

function Decision({ entry, busy, onAction, runId, token, mode }) {
  const [pending, setPending] = useState("");
  const [feedback, setFeedback] = useState("");
  const [comments, setComments] = useState([]);
  const [error, setError] = useState("");
  const actions = actionsFor(entry, "waiting_human");
  if (!actions.length) return null;
  const tool = entry.decision.type === "tool_approval";
  const toolCall = tool ? { permission_request_id: entry.decision.permission_request_id } : {};   // for a rejection too (ORQ-T85)
  const structured = showRawOutput(mode);   // structured comments are for advanced mode; free text is the main road
  const addComment = () => setComments([...comments, { target: "general", kind: "fix", text: "", quote: "" }]);
  const patchComment = (index, patch) => setComments(comments.map((item, i) => i === index ? { ...item, ...patch } : item));
  const send = () => {
    let body = pending === "approve" ? toolCall : { ...toolCall, feedback: feedback.trim() };
    if (pending === "changes") {
      const built = changesBody(feedback, comments, { structured });
      if (built.error) {
        setError(t(built.error === "required" ? "thread.decision.change_required" : "thread.decision.comment_required")); return;
      }
      body = built.body;
    }
    body = { ...body, ...decidedWait({ ...entry.decision, reason: entry.decision.type }) };
    onAction(pending, body);
  };
  return html`<div class="thread-decision">
    <p class="muted">${mode === "simple" ? (REASONS[entry.reason] ? t(REASONS[entry.reason]) : t("thread.reason.stopped"))
      : (REASONS[entry.reason] ? t(REASONS[entry.reason]) : entry.reason || t("thread.reason.stopped")) + " · " +
        t("thread.reason.step", { step_id: entry.step_id || t("common.value.unspecified") })}${entry.attempt && showRawOutput(mode) ? " · " + t("thread.reason.attempt", { count: entry.attempt }) : ""}</p>
    ${entry.reason === "function_review" && html`<p class="muted">${t("thread.function.approve_once")}</p>`}
    ${tool && entry.decision.tool && html`<${ToolCallDetail} tool=${entry.decision.tool} mode=${mode} />`}
    ${tool && html`<${ToolApprovalPreview} runId=${runId} token=${token}
      permissionRequestId=${entry.decision.permission_request_id} />`}
    ${!pending && html`<div class="thread-actions">
      ${actions.includes("approve") && html`<button type="button" class="btn" disabled=${busy || (tool && !entry.decision.permission_request_id)}
        ...${helpFor("thread.approve")} onClick=${() => setPending("approve")}>${t("thread.action.approve")}</button>`}
      ${actions.includes("changes") && html`<button type="button" class="btn secondary" disabled=${busy}
        ...${helpFor("thread.changes")} onClick=${() => setPending("changes")}>${t("thread.action.changes")}</button>`}
      ${actions.includes("reject") && html`<button type="button" class="btn secondary" disabled=${busy}
        ...${helpFor("thread.reject")} onClick=${() => setPending("reject")}>${t("thread.action.reject")}</button>`}
      <${Help} topic="thread.approve" compact=${true} /><${Help} topic="thread.changes" compact=${true} />
      <${Help} topic="thread.reject" compact=${true} />
    </div>`}
    ${pending && html`<div class="thread-confirm" role="group" aria-label=${t("thread.decision.confirm")}>
      <p><strong>${t("thread.decision.confirm_question", {
        action: t(pending === "approve" ? "thread.action.approve" : pending === "changes" ? "thread.action.changes" : "thread.action.reject"),
      })}</strong></p>
      ${(pending === "changes" || pending === "reject") && html`<label>${t("thread.decision.reason")} ${pending === "reject" ? t("runs.human.optional") : t("thread.decision.guidance")}
        <textarea rows="3" maxlength="4000" value=${feedback} disabled=${busy} ...${helpFor("thread.feedback")}
          onInput=${(event) => { setFeedback(event.target.value); setError(""); }}></textarea></label>
        <${Help} topic="thread.feedback" compact=${true} />`}
      ${pending === "changes" && html`<${QuoteButton} busy=${busy} onQuote=${(text) => { setFeedback(quoteInto(feedback, text)); setError(""); }} />`}
      ${pending === "changes" && structured && html`<div class="thread-comments">
        ${comments.map((item, index) => html`<fieldset key=${index}><legend>${t("runs.human.comment.legend", { count: index + 1 })}</legend>
          <label>${t("runs.human.comment.part")}<input maxlength="200" value=${item.target} disabled=${busy} ...${helpFor("thread.comment")}
            onInput=${(event) => patchComment(index, { target: event.target.value })} /></label>
          <label>${t("runs.human.comment.type")}<select value=${item.kind} disabled=${busy} ...${helpFor("thread.comment")}
            onChange=${(event) => patchComment(index, { kind: event.target.value })}>
            ${Object.entries(KIND_LABELS).map(([kind, key]) => html`<option key=${kind} value=${kind}>${t(key)}</option>`)}
          </select></label>
          <label>${t("runs.human.comment.text")}<textarea rows="2" maxlength="2000" value=${item.text} disabled=${busy} ...${helpFor("thread.comment")}
            onInput=${(event) => patchComment(index, { text: event.target.value })}></textarea></label>
          <label>${t("runs.human.comment.quote_optional")}<textarea rows="2" maxlength="2000" value=${item.quote} disabled=${busy}
            ...${helpFor("thread.comment")} onInput=${(event) => patchComment(index, { quote: event.target.value })}></textarea></label>
          <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("thread.comment")}
            onClick=${() => setComments(comments.filter((_, i) => i !== index))}>${t("runs.human.comment.remove")}</button>
        </fieldset>`)}
        <button type="button" class="btn secondary" disabled=${busy || comments.length >= 20} ...${helpFor("thread.comment")}
          onClick=${addComment}>${t("runs.human.comment.add")}</button><${Help} topic="thread.comment" compact=${true} />
      </div>`}
      ${error && html`<p class="message error" role="alert">${error}</p>`}
      <div class="thread-actions"><button type="button" class=${pending === "reject" ? "btn danger" : "btn"} disabled=${busy}
        ...${helpFor("thread.confirm")} onClick=${send}>${t("thread.decision.confirm_button", {
          action: t(pending === "approve" ? "thread.action.approve_infinitive" : pending === "changes" ? "thread.action.changes_infinitive" : "thread.action.reject_infinitive"),
        })}</button>
        <button type="button" class="btn secondary" disabled=${busy} ...${helpFor("thread.confirm")}
          onClick=${() => { setPending(""); setError(""); }}>${t("thread.inbox.back")}</button><${Help} topic="thread.confirm" compact=${true} /></div>
    </div>`}
  </div>`;
}

// The inputs and the outputs a function is about to read, drawn as text before the person approves it. Simple mode reads the
// values only (UX-T10: no «Full JSON» fold); advanced mode reads every field, as before.
const filled = (value) => value != null && typeof value === "object" && Object.keys(value).length > 0;
function FunctionContext({ entry, mode }) {
  const raw = showRawOutput(mode);
  return html`<div class="thread-function">
    ${filled(entry.inputs) && html`<section><h5>${t("thread.function.inputs")}</h5>
      <${ReadableValue} node=${raw ? readable(entry.inputs) : simpleReadable(entry.inputs, entry.input_labels)} /></section>`}
    ${filled(entry.prior_outputs) && html`<section><h5>${t("thread.function.outputs")}</h5>
      <${ReadableValue} node=${raw ? readable(entry.prior_outputs) : simpleReadable(entry.prior_outputs)} /></section>`}</div>`;
}

export function ThreadCard({ entry, status, runId, token, reviewView, busy, onAction, limit = null, mode = "advanced", showDocument = false, example = false, coordinator = "" }) {
  const links = threadLinksFor(entry, mode);
  const details = detailHref(runId);
  const raw = showRawOutput(mode);
  if (!raw && entry.kind === "launched" && entry.has_request) return null;
  // A serialized object is read as fields and a JSON string literal as its text in simple mode; any other text keeps its
  // backslashes (a Windows path). The original output stays behind its own disclosure.
  let finalValue = entry.output;
  if (entry.kind === "final" && typeof finalValue === "string" && /^\s*[\[{"]/.test(finalValue)) {
    try { finalValue = JSON.parse(finalValue); } catch (_) { /* Keep plain text. */ }
  }
  const objectOutput = entry.kind === "final" && !entry.error && finalValue != null && typeof finalValue === "object";
  const output = entry.kind === "final" ? entry.error || (entry.output == null ? "" :
    typeof entry.output === "string" ? entry.output : raw ? JSON.stringify(entry.output, null, 2) : "") : "";
  const finalText = entry.kind === "final" && !entry.error && typeof finalValue === "string" ? finalValue : output;
  const duplicatePlainFinal = !objectOutput && !entry.error && typeof entry.output === "string" && Boolean(finalText) && entry.output === finalText;
  const notice = entry.kind === "final" ? modelLimitNotice(limit) : null;   // EJC-T01: only what the run detail sent
  const failed = entry.kind === "final" && entry.status === "failed";
  const rawUserInputs = raw && entry.kind === "user_message" && filled(entry.inputs);
  const voice = entry.kind === "user_message" ? " thread-msg-user" : " thread-msg-agent";
  return html`<li class=${"thread-card thread-msg thread-" + entry.kind + voice + (failed ? " thread-failure" : "")}>
    <div class="thread-card-head"><strong>${raw ? t(LABELS[entry.kind] || "thread.card.event") : speakerName(entry, coordinator || t("thread.speaker.coordinator"))}</strong>
      ${example && html`<span class="badge mock office-step-example">${t("thread.office.example")}</span>`}
      ${links.detail && html`<a href=${details} ...${helpFor("thread.detail")}>${t("thread.detail")}</a><${Help} topic="thread.detail" compact=${true} />`}</div>
    ${!raw && entry.kind === "user_message" && entry.message_kind === "initial" && filled(entry.inputs) &&
      Object.keys(entry.inputs).length > 1
      ? html`<${ReadableValue} node=${simpleReadable(entry.inputs, entry.input_labels, 0, true)} openLong=${true} />`
      : rawUserInputs
      ? html`<${ReadableValue} node=${readable(entry.inputs)} openLong=${true} />`
      : html`<p>${(failed && !threadEntryText(entry)) ? t("thread.failed") : raw ? threadEntryText(entry) : simpleEntryText(entry)}</p>`}
    ${raw && entry.kind === "launched" && html`<p class="muted">${entry.workflow_id} · ${entry.project_name || t("common.value.no_project")}
      ${entry.execution_mode ? " · " + entry.execution_mode : ""}${entry.operating_mode ? " · " + entry.operating_mode : ""}</p>`}
    ${raw && entry.kind === "launched" && entry.task_id && html`<p>${t("thread.related.task", { task_id: entry.task_id })}
      ${links.related && entry.task_href && html` · <a href=${entry.task_href} ...${helpFor("thread.related")}>${t("thread.related.plan")}</a>`}</p>`}
    ${raw && entry.kind === "launched" && entry.team && html`<p>${t("thread.related.team", { team_id: entry.team.team_id || entry.team.bundle || t("thread.related.linked") })}
      ${links.related && entry.team_href && html` · <a href=${entry.team_href} ...${helpFor("thread.related")}>${t("thread.related.team_link")}</a>`}</p>`}
    ${entry.kind === "launched" && links.related && html`<${Help} topic="thread.related" compact=${true} />`}
    ${raw && entry.kind === "step" && html`<p class="muted">${entry.step_id}${appIdOf(entry.executor)
      ? " · " + [signature(entry.area_title, appIdOf(entry.executor)), entry.executor.model].filter(Boolean).join(" · ")
      : entry.executor ? " · " + (entry.executor.model || entry.executor.function || entry.executor.provider || entry.executor.kind || "") : ""}</p>`}
    ${notice && html`<p class="thread-limit">${t(notice.context_cost ? "thread.model_limit" : notice.suggested_model ? "thread.model_limit_switch" : "thread.model_limit_only", notice)}</p>`}
    ${entry.kind === "waiting" && entry.reason === "function_review" && html`<${FunctionContext} entry=${entry} mode=${mode} />`}
    ${entry.kind === "waiting" && entry.reason === "function_failure" && !raw && html`<p class="thread-function-failure">${t(
      entry.code === "function_failed" ? "thread.function.simple_failed" :
      entry.code === "function_output_invalid" ? "thread.function.simple_output_invalid" : "thread.function.simple_other")}</p>`}
    ${entry.kind === "waiting" && entry.reason === "function_failure" && raw && (entry.code || entry.detail) && html`<div class="thread-function-failure">
      ${entry.code && html`<p class="muted">${t("thread.function.code", { code: entry.code })}</p>`}
      ${entry.detail && html`<pre class="thread-output">${entry.detail}</pre>`}</div>`}
    ${entry.kind === "waiting" && status === "waiting_human" && entry.decision &&
      ["review", "content_review", "budget_exhausted"].includes(entry.reason) && reviewView && html`
        <${ReviewOutput} entry=${entry} view=${reviewView} runId=${runId} token=${token} mode=${mode} />`}
    ${entry.kind === "waiting" && status === "waiting_human" && entry.decision && html`<${Decision} entry=${entry} busy=${busy}
      onAction=${onAction} runId=${runId} token=${token} mode=${mode} />`}
    ${!raw && objectOutput && html`<div class="thread-final-readable"><${ReadableValue} node=${simpleReadable(finalValue)} openLong=${true} /></div>`}
    ${!raw && !objectOutput && finalText && html`<p class="thread-final-text">${finalText}</p>`}
    ${!raw && entry.kind === "final" && entry.output != null && !duplicatePlainFinal && html`<details class="thread-json">
      <summary ...${helpFor("thread.output_full")}>${t("thread.output.full")}</summary>
      <${Help} topic="thread.output_full" compact=${true} /><pre class="thread-readable-text">${fmtJson(entry.output)}</pre></details>`}
    ${raw && output && html`<pre class="thread-output">${output}</pre>`}
    ${entry.kind === "final" && status === "completed" && showDocument && html`<${DocumentCard} token=${token} runId=${runId} />`}
  </li>`;
}

// ACP-T04: one block of a Codex ACP conversation. Everything in `view` came from the agent: it is drawn as text only (no HTML, no
// link that opens, no command that runs). A path is shown whole, as text.
function AcpDiff({ diff }) {
  return html`<div class="acp-diff">
    <p class="acp-path"><code>${diff.path}</code></p>
    ${diff.oldText && html`<div class="acp-before"><pre class="acp-pre" aria-label=${t("thread.acp.diff.before")}>${diff.oldText}</pre></div>`}
    ${diff.newText && html`<div class="acp-after"><pre class="acp-pre" aria-label=${t("thread.acp.diff.after")}>${diff.newText}</pre></div>`}
  </div>`;
}

export function AcpCard({ item, agentLabel = "" }) {   // EXA-T06: agentLabel names an own agent; empty keeps Codex
  const view = item.view;
  const label = agentLabel && view.kind === "message" ? agentLabel : t("thread.acp.kind." + view.kind);
  const paths = view.paths.map((path) => html`<li key=${path}><code>${path}</code></li>`);
  if (view.kind === "thought") {
    return html`<li class="thread-card acp-card acp-thought"><details>
      <summary>${label}</summary><p class="acp-text">${view.text}</p></details></li>`;
  }
  // ACP-T05: what the person wrote (`prompt`) is drawn like their message in the run thread, once, whether the conversation is live or saved.
  return html`<li class=${"thread-card acp-card acp-" + view.kind + (view.kind === "prompt" ? " thread-msg-user" : "")}>
    <p class="acp-head"><strong>${label}</strong>${view.status ? html` <span class=${"acp-status acp-status-" + view.status}>${t("thread.acp.tool_status." + view.status)}</span>` : ""}</p>
    ${view.title && html`<p class="acp-text">${view.title}</p>`}
    ${view.kind === "end_turn" && html`<p class="acp-text">${view.stop ? t("thread.acp.end_turn", { reason: view.stop }) : t("thread.acp.end_turn_plain")}</p>`}
    ${view.text && html`<p class=${"acp-text" + (view.kind === "error" ? " message error" : "")} role=${view.kind === "error" ? "alert" : undefined}>${view.text}</p>`}
    ${view.kind === "error" && !view.text && html`<p class="message error acp-text" role="alert">${t("thread.acp.error_plain")}</p>`}
    ${paths.length > 0 && html`<ul class="acp-paths">${paths}</ul>`}
    ${view.diffs.map((diff, index) => html`<${AcpDiff} key=${index} diff=${diff} />`)}
    ${view.rows.length > 0 && html`<ul class="acp-plan">${view.rows.map((row, index) => html`<li key=${index}>${row.status ? "[" + row.status + "] " : ""}${row.text}</li>`)}</ul>`}
    ${view.kind === "usage" && html`<p class="acp-text">${t("thread.acp.usage", {
      used: view.used === null ? "?" : String(view.used), size: view.size === null ? "?" : String(view.size) })}${view.cost
      ? " · " + t("thread.acp.usage_cost", { amount: String(view.cost.amount), currency: view.cost.currency }) : ""}</p>`}
  </li>`;
}
