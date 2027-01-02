// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Texts of the runs screen. The server sends codes and facts; the wording lives in the dictionaries.

import { appName } from "./app-names.js";
import { currentLanguage, t } from "./i18n.js";
import { labelEntry, labelSet, legacyInfo } from "./ui/labels.js";

export const MODE_LABELS = {
  auto: "",
  local: "",
  cloud: "",
  human_guided: "",
};
for (const mode of Object.keys(MODE_LABELS)) {
  Object.defineProperty(MODE_LABELS, mode, { enumerable: true, get: () => t("common.mode." + mode) });
}

// The words of every status live in ui/labels.js (the single label map); these are its {label, tone, help} views.
export const statusInfo = (status) => legacyInfo("run", status);

export const stepStateLabel = (state) => labelEntry(labelSet("step"), state).text;

// SEC-T19: the causes of a failed run that an adapter names with a fixed code (executors/contract.py): the kind of the failure,
// or the first note of the attempt when the kind alone does not tell it. Any other code answers "".
const NOTED_FAILURES = ["app_outdated", "outside_folder"];
export function notedFailure(attempt) {
  const codes = (attempt?.notes || []).map((note) => /^failure:\s*([a-z_]+)$/.exec(String(note))?.[1]);
  return [...codes, attempt?.failure_kind].find((code) => NOTED_FAILURES.includes(code)) || "";
}

export function skipReason(skip) {
  const condition = skip && skip.condition;
  if (condition === "requires_web") return t("common.skip.requires_web");
  if (condition === "not_requires_web") return t("common.skip.not_requires_web");
  if (condition) return t("common.skip.condition", { condition });
  return t("common.skip.unrecorded");
}

// OFA-T19A: the app that wrote a step of an office; "" when it was not an app. The server records it as a person's submission whose
// provider is "app:<executor id>".
const appOf = ({ provider }) => String(provider || "").startsWith("app:") ? appName(provider.slice(4)) : "";

// The same with its model.
export function appSignature(producer) {
  if (producer?.kind !== "human" || !appOf(producer)) return "";
  return [appOf(producer), producer.model].filter(Boolean).join(" · ");
}

export function executorText(executor) {
  if (!executor || !executor.kind) return "";
  if (appSignature(executor)) return appSignature(executor);
  if (executor.kind === "human") {
    return t("common.executor.human", {
      provider: executor.provider || t("common.value.unspecified"),
      model: executor.model ? t("common.executor.model_suffix", { model: executor.model }) : "",
    });
  }
  const parts = [executor.model, executor.provider].filter(Boolean);
  return t("common.executor.model", { model: parts.join(" · ") || t("common.value.unknown") });
}

export function waitingText(waiting) {
  if (!waiting) return "";
  const step = waiting.step_id
    ? t("common.waiting.step", { step_id: waiting.step_id, attempt: waiting.attempt ? t("common.waiting.attempt", { attempt: waiting.attempt }) : "" })
    : t("common.waiting.run");
  switch (waiting.reason) {
    case "review": return t("common.waiting.review", { step });
    case "budget_exhausted": return t("common.waiting.budget", { step });
    case "execute_step": return t("common.waiting.execute_step", { step });
    case "research": return t("common.waiting.research", { step });
    default: return t("common.waiting.default", { step });
  }
}

export function cursorText(view) {
  if (!view.definition_available) return t("common.cursor.definition_missing");
  if (view.status === "completed") return "";   // the summary above already says all steps are done
  if (view.cursor.finished) return t("common.cursor.all_done");
  if (view.terminal) return t("common.cursor.terminal");
  return t("common.cursor.at_step", { current: view.cursor.index + 1, total: view.cursor.total });
}

export function historyText(entry) {
  const step = entry.step_id
    ? t("common.history.step", { step_id: entry.step_id, attempt: entry.attempt ? t("common.history.attempt", { attempt: entry.attempt }) : "" })
    : "";
  const withStep = (connector) => step ? t("common.history." + connector) + step : "";
  switch (entry.kind) {
    case "prompt_delivered": return t("common.history.prompt_delivered", { step: withStep("step_prompt") });
    case "response_submitted":
      if (appOf(entry)) return t("common.history.app_delivered", { app: appOf(entry), step: withStep("step_response") });
      return t("common.history.response_submitted", {
        step: withStep("step_response"),
        provider: entry.provider || t("common.value.unspecified"),
        model: entry.model ? t("common.history.model_suffix", { model: entry.model }) : t("common.history.no_model"),
      });
    case "response_rejected": return t("common.history.response_rejected", { step: withStep("step_rejected") });
    case "approved": return t("common.history.approved", { step: withStep("step_approved") });
    case "changes_requested": return t("common.history.changes_requested", { step: withStep("step_changes") });
    case "regenerated": return t("common.history.regenerated", { step: withStep("step_regenerated") });
    case "rejected": return t("common.history.rejected");
    case "cancel_requested": return t("common.history.cancel_requested");
    case "cancelled": return entry.forced ? t("common.history.cancelled_forced") : t("common.history.cancelled");
    default: return entry.kind;
  }
}

export function actorText(entry) {
  if (appOf(entry)) return appOf(entry);
  if (entry.actor === "system") return t("common.actor.system");
  if (entry.actor === "declared") return t("common.actor.declared");
  if (entry.actor === "unknown") return t("common.actor.unknown");
  // An approval shows who its event says gave it and the door it came through; the text is declared, not verified.
  if (entry.actor && entry.actor !== "operator" && entry.actor !== "user:operator") {
    return entry.actor + (entry.channel ? " · " + entry.channel : "");
  }
  return entry.channel ? t("common.actor.operator_channel", { channel: entry.channel }) : t("common.actor.operator");
}

// Example shown as placeholder text; a choice field has no free text, so it shows none.
export function exampleText(item) {
  return item.example && item.type !== "choice" ? t("common.example", { example: item.example }) : null;
}

// Where the form's inputs come from, in one sentence.
export function inputsNote(spec) {
  const derived = spec.inputs.filter((item) => item.source !== "declared").length;
  if (spec.inputs.length === 0) return t("common.inputs.none");
  if (derived === 0) return t("common.inputs.declared");
  const rule = t("common.inputs.derived_rule");
  if (derived === spec.inputs.length) return t("common.inputs.all_derived", { rule });
  return t("common.inputs.some_derived", { rule });
}

export function inputHelp(item) {
  const parts = [];
  if (item.skipped_only) {
    const steps = item.used_in.join("», «");
    parts.push(t(item.used_in.length > 1 ? "common.input_help.skipped_many" : "common.input_help.skipped_one", { steps }));
  } else if (item.used_in.length) {
    parts.push(t("common.input_help.used_in", { steps: item.used_in.join(", ") }));
  }
  // A declared input explains itself (description and example); the prompt line is for the ones that do not.
  if (item.source !== "declared" && item.prompt_line) parts.push(t("common.input_help.prompt", { prompt_line: item.prompt_line }));
  return parts.join(" ");
}

export function fmtDate(value) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString(currentLanguage());
}

export function fmtJson(value) {
  try { return JSON.stringify(value, null, 2); } catch (_) { return String(value); }
}

const CLICK_TEXT = { missing_or_invalid_session: "no_session", approval_session_unavailable: "no_session",
  invalid_or_expired_code: "expired", request_changed: "changed", approval_not_valid: "not_valid" };

// One failure in two parts: `text` is the sentence for the person, and `detail` what the server said, with its code, for the closed
// «Details» (OFA-T19). `joined` is both in one line, for the places that have only one.
function describeError(error, refused) {
  const plain = (text) => ({ text, detail: "", joined: text });
  const details = error?.details || {};
  const executor = ({ codex_cli: "Codex", claude_cli: "Claude", copilot_cli: "Copilot",
    antigravity_cli: "Antigravity" })[details.executor_id] || details.executor_id || t("new_session.executor");
  if (error?.code === "executable_not_found" || (details.reason === "executor_unavailable" && details.code === "executable_not_found")) {
    return plain(t("new_session.executor_not_found", { executor }));
  }
  if (error?.code === "executor_paused_changed" || details.reason === "executor_paused_changed") {
    const fields = (Array.isArray(details.changes) ? details.changes : [])
      .map((change) => change?.field).filter((field) => ["path", "major", "account"].includes(field))
      .map((field) => t("new_session.executor_change." + field));
    return plain(t("new_session.executor_changed", { changes: fields.join(", ") || t("new_session.executor_change.settings") }));
  }
  if (error?.code === "executor_unavailable" || details.reason === "executor_unavailable") {
    return plain(t("new_session.executor_unavailable", { executor }));
  }
  if (details.reason === "executor_stopped_by_person") return plain(t("new_session.executor_stopped"));
  const failure = details.failure_kind;
  if (typeof failure === "string") {
    const limit = ["quota", "rate_limited", "plan_limit", "credits_exhausted", "limit_unknown"].includes(failure);
    const key = limit ? "quota" : failure;
    if (["quota", "blocked_open_session", "authentication", "permission_denied", "other", ...NOTED_FAILURES].includes(key)) {
      return plain(t("new_session.executor_failure_" + key));
    }
    if (error?.code === "executor_failure") return plain(t("new_session.executor_failure_other"));   // a kind nobody knows
  }
  if (details.missing_inputs && details.missing_inputs.length) {
    return plain(t("common.error.missing_inputs", { names: details.missing_inputs.join(", ") }));
  }
  // SEC-T06: why the person's click on the run's card did not go through.
  const click = details.reason === "approval_session_unavailable" ? "approval_session_unavailable"
    : details.reason === "user_click_required" ? details.cause : "";
  if (typeof click === "string" && Object.prototype.hasOwnProperty.call(CLICK_TEXT, click)) {
    return plain(t("runs.click." + CLICK_TEXT[click]));
  }
  if (details.reason === "secret_in_change") return plain(t("thread.office.reason.secret_in_change"));
  // USO-T22: a budget stopped a call with no run behind it, so there is nothing to approve: the text says what helps.
  if (details.reason === "budget_cut" || details.reason === "budget_unknown_cost") return plain(t("common.error." + details.reason));
  switch (error?.code) {
    case "unauthorized":
      return plain(t("common.error.unauthorized"));
    case "network_error": return plain(t("common.error.network"));
    case "invalid_state":
    case "invalid_operation": return plain(t("new_session.error_invalid_state"));
    case "budget_exceeded": return plain(t("new_session.error_budget_exceeded"));
    case "human_submission_invalid": return plain(t("new_session.error_invalid_submission"));
    case "human_step_unavailable": return plain(t("common.error.human_step_unavailable"));
    case "not_found": return plain(t("new_session.error_not_found"));
    case "idempotency_conflict": return plain(t("common.error.idempotency_conflict"));
    case "database_busy": return plain(t("common.error.database_busy"));
    default: {
      const issues = [];
      for (const item of details.errors || []) if (item && item.msg) issues.push(item.msg);
      for (const issue of details.issues || []) if (issue && issue.message) issues.push(issue.message);
      const suffix = issues.length ? t("common.error.issue_suffix", { issues: issues.join("; ") }) : "";
      if (error?.code === "invalid_request") {   // OFA-T14: a sentence first, then the server's own reason (always as text)
        const reason = error.message && error.message !== error.code ? error.message : "";
        const detail = reason || suffix ? t("common.error.unknown", { message: reason, issues: suffix, code: error.code }) : "";
        return { text: t(refused), detail, joined: t(refused) + (detail ? " " + t("common.error.details", { details: detail }) : "") };
      }
      const joined = t("new_session.error_unexpected", { code: error?.code || "unknown" }) + suffix;
      return { text: t(refused), detail: joined, joined };
    }
  }
}

export function errorText(error, { refused = "common.error.invalid_request" } = {}) {
  return describeError(error, refused).joined;
}

export function errorParts(error, { refused = "common.error.invalid_request" } = {}) {
  const { text, detail } = describeError(error, refused);
  return { text, detail };
}

// A task result owns each report reference. The API validates the path again before reading it.
export function reportArtifactUrl(path, taskId) {
  if (typeof taskId !== "string" || !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/.test(taskId) || typeof path !== "string") return null;
  const report = /^report:\/\/[A-Za-z0-9][A-Za-z0-9._-]{0,99}$/.test(path);
  const parts = path.split("/");
  const relative = path.length <= 300 && !path.includes(":") && !path.includes("\\") &&
    !path.startsWith("/") && !/[\x00-\x1f\x7f]/.test(path) && parts.every((part) => part && part !== "." && part !== "..");
  if (!report && !relative) return null;
  return "/api/v1/artifacts?ref=" + encodeURIComponent(path) + "&task_id=" + encodeURIComponent(taskId) + "&offset=0&length=1048576";
}
