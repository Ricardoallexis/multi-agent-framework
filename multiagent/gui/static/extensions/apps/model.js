// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Pure view-model for «Apps y agentes» (#apps): transforms /gui/api/connections and /gui/api/setup/status without DOM or network.
import "./i18n.js";
import { modeKey } from "../../js/gui-mode.js";
import { t } from "../../js/i18n.js";
import { fmtDate } from "../../js/text.js";
import { formatQuotaLines, percentText } from "../../js/quota-text.js";
import { APP_NAMES, appName } from "../../js/app-names.js";   // GUI5-T31c
import { EXECUTOR_IDS as DRAFT_APP_IDS } from "../../js/model-picker-model.js";   // UX-T37: the apps of «Who prepares it?»
import { limitReachedText, quotaWarningText } from "../../js/new-session-model.js";
import { EXECUTOR_NAMES, activationView, executorName, manualEnableText } from "./activation-model.js";   // EJE-T02
import { ACP_ID, acpView } from "./acp-model.js";   // ACP-T04
import { isUnsearched, wasNotMeasured } from "./discovery-model.js";   // EXA-T05
import { agentBoxes, namesOfRows } from "./agent-box-model.js";   // AGE-T01

export const EXECUTOR_IDS = ["claude_cli", "codex_cli", "codex_acp", "copilot_cli", "antigravity_cli"];
export const MODEL_IDS = ["gemini", "openai", "ollama"];

// The composer snapshot tells Apps which models still have an unchecked level. The plan route
// remains authoritative for the selected model and may narrow this list further.
export function effortCheckModels(item, composerOptionsPayload) {
  if (item?.kind !== "executor" || item.activation?.state !== "active"
      || !["codex_cli", "copilot_cli"].includes(item.id)) return [];
  const options = Array.isArray(composerOptionsPayload?.options) ? composerOptionsPayload.options : [];
  const option = options.find((entry) => entry.id === item.id);
  if (!option || !Object.values(option.effort_states || {}).includes("unverified")) return [];
  return Array.isArray(option.models) ? option.models.filter((name) => typeof name === "string" && name) : [];
}

export function effortCheckQuota(plan) {
  const windows = Array.isArray(plan?.quota?.windows) ? plan.quota.windows : [];
  const used = windows.map((item) => item?.used_percent)
    .filter((value) => typeof value === "number" && Number.isFinite(value))
    .map((value) => Math.min(100, Math.max(0, value)));
  if (!used.length) return t("ext.apps.effort_check.quota_unknown");
  const percent = Math.max(...used);
  const number = quotaNumber;
  return t("ext.apps.effort_check.quota", { used: number(percent), left: number(100 - percent) });
}

const LABELS = {
  claude_cli: "Claude Code",
  codex_cli: "Codex CLI",
  codex_acp: "Codex ACP",
  copilot_cli: "GitHub Copilot CLI",
  antigravity_cli: "Antigravity (agy)",
  gemini: APP_NAMES.gemini,
  openai: APP_NAMES.openai,
  ollama: APP_NAMES.ollama,
};
// USO-T19: simple mode calls an app by its short name, as every other screen does; advanced keeps the name of the installed program.
// AGE-T01: a row this page does not know yet keeps the name the server gives it.
const appLabel = (id, mode, row = null) => (mode === "simple" && EXECUTOR_NAMES[id] ? executorName(id, mode)
  : LABELS[id] || (typeof row?.label === "string" && row.label) || id);
const isKnown = (id) => EXECUTOR_IDS.includes(id) || MODEL_IDS.includes(id);

const REASONS = {
  not_installed: "ext.apps.reason.not_installed",
  disabled: "ext.apps.reason.disabled",
  notice_not_accepted: "ext.apps.reason.notice_not_accepted",
  session_missing: "ext.apps.reason.session_missing",
  key_missing: "ext.apps.reason.key_missing",
  key_invalid: "ext.apps.reason.key_invalid",
  no_access: "ext.apps.reason.no_access",
  limit_reached: "ext.apps.reason.limit_reached",
  status_unknown: "ext.apps.reason.status_unknown",
  detection_timed_out: "ext.apps.reason.detection_timed_out",   // GUI5-T54b
  version_check_failed: "ext.apps.reason.version_check_failed",
  session_unverifiable: "ext.apps.reason.session_unverifiable",
  reachability_unknown: "ext.apps.reason.reachability_unknown",
  unreachable: "ext.apps.reason.unreachable",
  tls_certificate: "ext.apps.reason.tls_certificate",
  quota_paused: "ext.apps.reason.quota_paused",
  quota_below_pause_floor: "ext.apps.reason.quota_below_pause_floor",
  quota_below_launch_floor: "ext.apps.reason.quota_below_launch_floor",
  usage_unavailable: "ext.apps.reason.usage_unavailable",
  acp_probe_required: "ext.apps.reason.acp_probe_required",
  consent_required: "ext.apps.reason.consent_required",   // EXA-T05: nobody searched for the app yet
};
// GUI5-T31c: in simple mode the technical reasons say what to do, and a code nobody knows says «Not available right now.».
const SIMPLE_REASONS = Object.fromEntries([
  "notice_not_accepted", "session_unverifiable", "reachability_unknown", "tls_certificate",
  "version_check_failed", "status_unknown", "detection_timed_out", "quota_below_pause_floor", "quota_below_launch_floor",
].map((reason) => [reason, "ext.apps.reason_simple." + reason]));
const simpleReasonText = (reason) => t(REASONS[reason] && !SIMPLE_REASONS[reason] ? REASONS[reason] : SIMPLE_REASONS[reason] || "ext.apps.reason_simple.unknown");
const reasonText = (reason) => REASONS[reason] ? t(REASONS[reason]) : t("ext.apps.reason.unavailable");

export const agyNotice = (mode) => t(modeKey("ext.apps.agy_notice", mode));

// EJE-T02: the person turns an executor on with «Activar» (one by one, after the fixed note of the server).
export const executorEnableNotice = () => t("ext.apps.executor_enable_notice");

const VERSION_FAILURES = {
  timed_out: "ext.apps.version_failure.timed_out",
  probe_failed: "ext.apps.version_failure.probe_failed",
  uninterpretable: "ext.apps.version_failure.uninterpretable",
};

// The text around the figure has its own «%», so only the number is kept; Spanish writes it with a decimal comma.
function quotaNumber(value) { return percentText(value).replace(/\s*%$/, ""); }

export function simpleQuota(quota) {
  const values = (Array.isArray(quota?.windows) ? quota.windows : [])
    .map((window) => window?.used_percent)
    .filter((value) => typeof value === "number" && Number.isFinite(value));
  if (!values.length) return "";
  const used = Math.min(100, Math.max(0, Math.max(...values)));
  const number = quotaNumber;
  return t("ext.apps.effort_check.quota", { used: number(used), left: number(100 - used) });
}

function isAgyNoticePending(row, activation = null) {
  if (!row || row.id !== "antigravity_cli" || row.installed === false || row.available === true) return false;
  if (row.session === "signed_out") return false;
  if (activation && activation.state !== "active") return false;
  const noticePending = row.reason === "notice_not_accepted" || row.notice_accepted === false;
  if (!noticePending) return false;
  return row.session === "signed_in" || activation?.state === "active" || row.enabled === true;
}

// One word for the closed card and the step that follows it. A row that is not available never reads «Ready»: with no other
// known cause it needs a session or a key, and its console step sits in «Details».
function simpleKind(row, activation, limited, acpProbing, serverActivation = activation) {
  if (limited) return "limit";
  if (activation?.state === "paused") return "paused";
  // GUI5-T54b: an app that did not answer in time is neither «not installed» nor «sign in»: nothing is known, so «Retry».
  if (row.detection_timed_out === true) return "timed_out";
  if (row.installed === false || activation?.state === "not_installed") return "install";
  if (acpProbing) return "probe";
  if (isAgyNoticePending(row, serverActivation)) return "notice";
  if (activation?.state === "no_session") return "signin";
  if (activation?.state === "ready") return "activate";
  // A model (local or cloud) that is not available has no session to sign in to: its Details say what is missing.
  if (row.available === false) return row.kind === "model" ? "check" : "signin";
  return "ready";
}

export function simpleState(row, activation, limited, acpProbing = false, serverActivation = activation) {
  return t(`ext.apps.state.${simpleKind(row, activation, limited, acpProbing, serverActivation)}`);
}

export function simpleStep(row, activation, limited, acpProbing = false, serverActivation = activation) {
  return stepOf(simpleKind(row, activation, limited, acpProbing, serverActivation), activation);
}

function stepOf(kind, activation) {
  if (kind === "paused") return activation.actions?.includes("review") ? "resume" : "";
  if (kind === "activate") return activation.actions?.includes("activate") ? "activate" : "";
  return ["install", "notice", "probe", "signin", "check"].includes(kind) ? kind : "";   // «timed_out»: the card's «Retry» button is the step
}

export function defaultModelEffort(item, payload) {
  const option = (Array.isArray(payload?.options) ? payload.options : []).find((entry) => entry.id === item.id);
  if (!option) return "";
  const model = option.default_model || option.models?.[0] || "";
  const effort = option.default_effort || "";
  return model || effort ? t("ext.apps.default_model_effort", { value: [model, effort].filter(Boolean).join(" · ") }) : "";
}

export function quotaLines(quota) {
  return formatQuotaLines(quota, { emptyWhenMissing: true });
}

function installedLabel(row, kind) {
  if (kind === "model") return row.id === "ollama" ? t("ext.apps.installed.local") : t("ext.apps.installed.not_applicable");
  if (row.installed === true) {
    if (row.detection_context === "packaged_process" && row.windows_package_path === true) {
      return t("ext.apps.installed.packaged");
    }
    return t("ext.apps.yes");
  }
  if (row.installed === false) return t("ext.apps.no");
  return t("ext.apps.unknown");
}

function sessionLabel(row, kind, mode = "advanced") {
  if (kind === "model") {
    if (row.id === "ollama") {
      if (row.reachable === true) return t("ext.apps.session.reachable");
      if (row.reachable === false) return t("ext.apps.session.unreachable");
      return t("ext.apps.unknown");
    }
    if (mode === "simple") return t(row.key_configured ? "ext.apps.session.key_configured_simple" : "ext.apps.session.key_missing_simple");
    const setting = row.key_setting || (row.id === "gemini" ? "GEMINI_API_KEY" : "OPENAI_API_KEY");
    const file = row.key_file || ".local/.env";
    return row.key_configured
      ? t("ext.apps.session.key_configured", { setting, file })
      : t("ext.apps.session.key_missing", { setting, file });
  }
  if (row.session === "signed_in") return row.id === "antigravity_cli" ? t("ext.apps.session.signed_in_usage") : t("ext.apps.session.signed_in");
  if (row.session === "signed_out") return t("ext.apps.session.signed_out");
  if (row.id === "copilot_cli") return t("ext.apps.session.unverifiable");
  if (row.id === "antigravity_cli") return t("ext.apps.session.unknown_usage");
  return t("ext.apps.session.unknown");
}

function enabledLabel(row) {
  if (row.id === "antigravity_cli") {
    if (row.enabled && row.notice_accepted) return t("ext.apps.enabled.notice_accepted");
    if (row.enabled && !row.notice_accepted) return t("ext.apps.enabled.notice_missing");
    return t("ext.apps.disabled");
  }
  return row.enabled ? t("ext.apps.enabled") : t("ext.apps.disabled");
}

export function permissionSummary(id, perm, kind) {
  if (kind === "model") return t("ext.apps.not_applicable");
  if (!perm) return t("ext.apps.permissions.unknown");
  if (perm.mode === "template") {
    if (perm.active) {
      return t("ext.apps.permissions.active", { path: perm.active_path }) +
        (perm.local_present ? t("ext.apps.permissions.local", { path: perm.local_path }) : "");
    }
    return t("ext.apps.permissions.inactive", { path: perm.template_path, guide: perm.guide });
  }
  if (perm.mode === "per_run") return t("ext.apps.permissions.per_run", { guide: perm.guide });
  if (perm.mode === "supervised_modes") return t("ext.apps.permissions.supervised", { guide: perm.guide });
  return t("ext.apps.no_data");
}

function consoleAction(row, step, title, detail, setupStatus, { optional = false } = {}) {
  const plan = setupStatus?.plans?.[row.id]?.[step] || null;
  const commandText = Array.isArray(plan?.command) && plan.command.length ? plan.command.join(" ") : null;
  return {
    kind: "console",
    step,
    optional,
    title,
    detail,
    commandText,
    source: plan?.source || null,
    sourceDate: plan?.source_date || null,
  };
}

// SIM-T03: simple mode never shows a line to paste or a command to copy. File steps stay advanced, except provider keys,
// which the person can now save through the GUI. Console steps work via «Do it for me» in both modes; technical details live in Details.
export const advancedStepText = () => t("ext.apps.advanced_step");
// EJE-T02: «Activar» is not a file edit, so an executor keeps its button in both modes.
const ADVANCED_STEP_KINDS = ["enable_model"];

export function missingAction(row, kind, setupStatus, mode = "advanced", activation = null) {
  const action = advancedAction(row, kind, setupStatus, mode, activation);
  if (mode !== "simple" || !action) return action;
  if (action.kind === "acp_install") return { kind: "advanced_only", title: action.title, text: t("ext.apps.acp.install.advanced_only") };
  if (ADVANCED_STEP_KINDS.includes(action.kind)) return { kind: "advanced_only", title: action.title, text: advancedStepText() };
  if (action.kind === "key") return {
    kind: "key",
    title: action.title,
    detail: t(row.reason === "key_invalid" ? "ext.apps.key_invalid.simple_detail" : "ext.apps.key_missing.simple_detail",
      { provider: row.id === "openai" ? "OpenAI" : "Gemini" }),
  };
  if (row.reason === "tls_certificate") return { ...action, detail: t("ext.apps.tls_certificate.simple_detail") };
  if (action.kind === "console") {
    const { commandText, ...rest } = action;
    return rest;
  }
  if (action.kind === "enable_executor") {
    const { manualText, ...rest } = action;
    return rest;
  }
  return action;
}

function advancedAction(row, kind, setupStatus, mode, activation) {
  if (row.available === true) return null;
  const step = row.missing_step;
  if (row.id === ACP_ID && (step === "install" || step === "probe")) {   // ACP-T04: install runs fixed console command; probe stays in acp.js
    const name = executorName(ACP_ID, mode);
    return step === "install"
      ? consoleAction(row, "install", t("ext.apps.acp.install.title", { name }), t("ext.apps.acp.install.detail", { name }), setupStatus)
      : { kind: "acp_probe", title: t("ext.apps.acp.probe.title"), detail: t("ext.apps.acp.probe.detail") };
  }
  if (isAgyNoticePending(row, activation)) {
    return consoleAction(row, "notice", t("ext.apps.notice.agy.title"), t("ext.apps.notice.agy.detail"), setupStatus);
  }
  if (step === "install") {
    if (row.id === "ollama") return { kind: "guide", title: t("ext.apps.install.title"), detail: t("ext.apps.guide.install.2_ollama") };
    return consoleAction(
      row,
      "install",
      t("ext.apps.install.title"),
      t("ext.apps.install.detail"),
      setupStatus,
    );
  }
  if (step === "enable") {
    if (kind === "executor") {
      const isAgy = row.id === "antigravity_cli";
      // EJE-T02: no line to paste and no «Copiar»; the button «Activar» (activation.js) does it. The manual way is a sentence.
      return {
        kind: "enable_executor",
        title: t("ext.apps.activation.state.ready"),
        notice: isAgy ? agyNotice(mode) : executorEnableNotice(),
        manualText: manualEnableText(),
      };
    }
    return {
      kind: "enable_model",
      title: t("ext.apps.enable_model.title"),
      detail: t("ext.apps.enable_model.detail"),
      file: ".local/.env",
      line: "OPENAI_ENABLED=true",
      copyText: "OPENAI_ENABLED=true",
    };
  }
  if (step === "session") {
    return consoleAction(
      row,
      "login",
      t("ext.apps.login.title"),
      t("ext.apps.login.detail"),
      setupStatus,
    );
  }
  if (step === "key") {
    const setting = row.key_setting || (row.id === "gemini" ? "GEMINI_API_KEY" : "OPENAI_API_KEY");
    const file = row.key_file || ".local/.env";
    return {
      kind: "key",
      title: t("ext.apps.key_missing.title"),
      setting,
      file,
      detail: t("ext.apps.key_missing.detail", { setting, file }),
    };
  }
  if (row.id === "copilot_cli" && row.reason === "session_unverifiable") {
    return consoleAction(
      row,
      "login",
      t("ext.apps.login.unverified.title"),
      t("ext.apps.login.unverified.detail"),
      setupStatus,
      { optional: true },
    );
  }
  if (row.reason === "reachability_unknown") {
    return {
      kind: "info",
      title: t("ext.apps.reachability_unknown.title"),
      detail: t("ext.apps.reachability_unknown.detail"),
    };
  }
  if (row.reason === "tls_certificate") {
    return {
      kind: "info",
      title: t(REASONS.tls_certificate),
      detail: t("ext.apps.tls_certificate.detail"),
    };
  }
  if (row.reason === "unreachable") {
    return {
      kind: "info",
      title: t(REASONS.unreachable),
      detail: t("ext.apps.unreachable.detail"),
    };
  }
  if (row.reason === "key_invalid") {
    const setting = row.key_setting || (row.id === "gemini" ? "GEMINI_API_KEY" : "OPENAI_API_KEY");
    const file = row.key_file || ".local/.env";
    return {
      kind: "key",
      title: t(REASONS.key_invalid),
      setting,
      file,
      detail: t("ext.apps.key_invalid.detail", { setting, file }),
    };
  }
  if (row.reason === "no_access") {
    return {
      kind: "info",
      title: t(REASONS.no_access),
      detail: t("ext.apps.no_access.detail"),
    };
  }
  if (row.limit || row.reason === "limit_reached" || row.reason === "quota_paused") {
    const limitText = limitReachedText(row.limit || row.resets_at || row.paused_until);
    return {
      kind: "info",
      title: t(REASONS.limit_reached),
      detail: t("ext.apps.limit_reached.detail", { limit: limitText }),
    };
  }
  return {
    kind: "info",
    title: reasonText(row.reason),
    detail: row.paused_until
      ? t("ext.apps.paused_until", { when: fmtDate(row.paused_until) })
      : t("ext.apps.recheck_detail"),
  };
}

// EJE-T02: the chip of an executor card is the state of «Activar» (the five states of activationView).
const ACTIVATION_CHIPS = {
  not_installed: "not_installed",
  no_session: "no_session",
  ready: "ready",
  active: "active",
  paused: "paused",
};

function statusChipFor(row, view = null) {
  if (isUnsearched(row)) return { status: "unsearched", label: t("ext.apps.discovery.chip") };   // EXA-T05
  if (row.id === "gemini") {
    if (row.available === true) {
      return row.verification === "verified"
        ? { status: "connected", label: t("ext.apps.status.connected") }
        : { status: "unverified", label: t("ext.apps.status.unverified") };
    }
    if (row.reason === "key_invalid") return { status: "key_invalid", label: t("ext.apps.status.key_invalid") };
    if (row.reason === "no_access") return { status: "no_access", label: t("ext.apps.status.no_access") };
    if (row.reason === "limit_reached") return { status: "limit_reached", label: t("ext.apps.status.limit_reached") };
  }
  if (row.available !== true && (row.limit || row.reason === "limit_reached" || row.reason === "quota_paused")) {
    return { status: "limit_reached", label: t("ext.apps.status.limit_reached") };
  }
  if (view?.state === "conflict") {
    return { status: "conflict", label: t("ext.apps.status.conflict") };
  }
  if (view && ACTIVATION_CHIPS[view.state]) {
    return { status: ACTIVATION_CHIPS[view.state], label: view.label };
  }
  if (row.available === true) return { status: "ok", label: t("ext.apps.status.ready") };
  if (row.missing_step) return { status: "waiting", label: t("ext.apps.status.missing_step") };
  if (row.reason === "session_unverifiable" || row.reason === "reachability_unknown") {
    return { status: "unknown", label: t("ext.apps.status.unknown") };
  }
  return { status: "error", label: t("ext.apps.reason.unavailable") };
}

export function isPendingStep(row) {
  return Boolean(row && row.available !== true && row.missing_step);
}

export function missingSummaryLine(row, action, chip, reasonText) {
  if (!row || row.available === true) return null;
  if (action && action.title && action.title !== chip.label) return action.title;
  if (reasonText && reasonText !== chip.label) return reasonText;
  return null;
}

// EXA-T05 / UX-T30: the «sign in yourself» line depends on the step that was launched, never on a missing exit code
// or a recheck that already confirms the app is ready or still uninstalled.
export function showSignInAfterConsole(ranStep, result) {
  if (ranStep !== "install" || !result) return false;
  if (result.recheckRow && (result.recheckRow.available === true || result.recheckRow.installed === false)) return false;
  return typeof result.console_exit_code === "number" && Number.isFinite(result.console_exit_code) && result.console_exit_code === 0;
}

// UX-T30: after the visible console closes, only the recheck decides whether the app is ready (never a raw or missing exit code).
export function consoleOutcome(ranStep, state, updatedRow, label = "", activation = null) {
  if (!state) return null;
  const name = label || updatedRow?.id || t("ext.apps.activation.executor");
  const hasExitCode = typeof state.console_exit_code === "number" && Number.isFinite(state.console_exit_code);
  const detailsText = hasExitCode
    ? t("ext.apps.console.exit_code_detail", { code: state.console_exit_code })
    : t("ext.apps.console.exit_code_missing");
  if (state.state && state.state !== "closed") {
    return { tone: "error", text: t("ext.apps.console.poll_failed"), detailsText };
  }
  if (!updatedRow || typeof updatedRow !== "object") {
    return { tone: "error", text: t("ext.apps.console.recheck_failed", { name }), detailsText };
  }
  if (updatedRow.available === true) {
    return { tone: "ok", text: t("ext.apps.console.outcome.ready", { name }), detailsText };
  }
  if (updatedRow.reason === "consent_required") {
    return { tone: "notice", text: t("ext.apps.console.outcome.consent_required", { name }), detailsText };
  }
  if (updatedRow.detection_timed_out === true || updatedRow.reason === "detection_timed_out") {
    return { tone: "error", text: t("ext.apps.console.outcome.timed_out", { name }), detailsText };
  }
  if (updatedRow.installed === false || updatedRow.missing_step === "install") {
    return { tone: "error", text: t("ext.apps.console.outcome.install", { name }), detailsText };
  }
  if (updatedRow.id === ACP_ID && updatedRow.missing_step === "probe") {
    return { tone: ranStep === "install" ? "notice" : "error", text: t("ext.apps.console.outcome.probe", { name }), detailsText };
  }
  if (isAgyNoticePending(updatedRow, activation) || ((!activation || activation.state === "active") && updatedRow.id === "antigravity_cli" && updatedRow.installed !== false && updatedRow.reason === "notice_not_accepted")) {
    return { tone: ranStep === "install" ? "notice" : "error", text: t("ext.apps.console.outcome.notice", { name }), detailsText };
  }
  if (updatedRow.missing_step === "session" || updatedRow.session === "signed_out") {
    return { tone: ranStep === "install" ? "notice" : "error", text: t("ext.apps.console.outcome.session", { name }), detailsText };
  }
  if (updatedRow.missing_step === "enable" || updatedRow.reason === "disabled") {
    return { tone: "notice", text: t("ext.apps.console.outcome.enable", { name }), detailsText };
  }
  if (updatedRow.reason === "session_unverifiable") {
    return { tone: "notice", text: t("ext.apps.console.outcome.session_unverifiable", { name }), detailsText };
  }
  const reason = REASONS[updatedRow.reason] ? t(REASONS[updatedRow.reason]) : t("ext.apps.reason.unavailable");
  return { tone: "error", text: t("ext.apps.console.outcome.other", { name, reason }), detailsText };
}

export function canShowAllReady(item) {
  return item.available === true && !item.action && (!item.activation || item.activation.state === "active");
}

// UX-T28: «Who prepares the drafts». The server says which models there are, which one is in use and why one cannot be chosen.
export function draftReasonText(reason) {
  if (reason === "model_not_set") return t("ext.apps.draft_model.model_not_set");
  return Object.hasOwn(REASONS, reason) ? t(REASONS[reason]) : t("ext.apps.reason.unavailable");
}

const NO_NAME = "configure-me";       // the name in the catalog of a model that nobody configured

// The catalog has entries with the same model of the same provider: one row for each model, and the entry in use, or the configured
// one, or one that can be used, stands for it.
function draftModels(payload) {
  const best = new Map();
  const rank = (row) => (row.id === payload.model ? 3 : row.id === payload.configured ? 2 : row.available === true ? 1 : 0);
  for (const row of Array.isArray(payload?.models) ? payload.models : []) {
    const key = JSON.stringify([row.provider, row.name || row.id]);
    if (!best.has(key) || rank(row) > rank(best.get(key))) best.set(key, row);
  }
  return [...best.values()];
}

// UX-T37: the active apps, in the order of the chooser. One without quota stays: a limit ends by itself. The app that is marked is always
// in view, also when it is off or gone, with what it needs; the other ones that are off have their own box above. `executors` are the
// rows of buildAppsView().
function draftApps(executors, marked) {
  return DRAFT_APP_IDS.map((id) => {
    const item = executors.find((row) => row.id === id);
    const usable = (item?.activation || item?.serverActivation)?.state === "active";
    return { id, usable, checked: id === marked, name: appName(id), origin: t(usable ? "ext.apps.draft_model.app" : "ext.apps.draft_model.app_off"), place: "",
      reasonText: !item ? t("ext.apps.reason.unavailable") : usable ? item.limitText || item.reasonText || "" : item.simpleState };
  }).filter((row) => row.usable || row.checked);
}

// UX-T37: the section in the order of what can be used: { apps, models, off }, with one mark in all of them. `off` is folded: the models
// that cannot be used now, except the one the person chose. `restText` names the model that keeps the rest while an app is marked, or
// that is in use and cannot answer; `clear` says what can be taken off: "app", "model" or "".
export function draftModelView(payload, executors = []) {
  const found = draftModels(payload);
  const marked = DRAFT_APP_IDS.includes(payload?.app) ? payload.app : "";
  const apps = draftApps(executors, marked);
  if (!payload || found.length + apps.length === 0) return null;
  const chosen = payload.source === "gui";
  const rows = found.map((row) => ({
    id: row.id,
    name: row.name && row.name !== NO_NAME ? row.name : APP_NAMES[row.provider] || row.id,
    // the id is the name the question of a cloud model uses
    origin: [APP_NAMES[row.provider] || row.provider, row.id, row.id === payload.configured && t("ext.apps.draft_model.configured")].filter(Boolean).join(" · "),
    place: [t(row.tier === "local" ? "ext.apps.draft_model.local" : "ext.apps.draft_model.cloud"),
      t(row.may_cost ? "ext.apps.draft_model.may_cost" : "ext.apps.draft_model.no_cost")].join(" · "),
    checked: !marked && row.id === payload.model,
    usable: row.available === true,
    reasonText: row.available === true ? "" : draftReasonText(row.reason),
  }));
  const current = rows.find((row) => row.id === payload.model);
  const inView = (row) => row.usable || (chosen && row === current);
  const off = rows.filter((row) => !inView(row));
  const rest = !current ? "" : marked ? (current.usable ? "rest" : "rest_off") : inView(current) ? "" : "in_use_off";
  return {
    apps, models: rows.filter(inView), off,
    offLabel: t("ext.apps.draft_model.off", { count: off.length }),
    restText: rest && t("ext.apps.draft_model." + rest, { model: current.name, reason: current.reasonText }),
    clear: marked ? "app" : chosen ? "model" : "",
    ignoredText: payload.ignored
      ? t("ext.apps.draft_model.ignored", { model: payload.ignored, current: current ? current.name : payload.model }) : "",
  };
}

// Changes when a provider was measured again, so the block asks the server only then.
export function draftModelKey(connectionsPayload) {
  const rows = Array.isArray(connectionsPayload?.connections) ? connectionsPayload.connections : [];
  return rows.filter((row) => MODEL_IDS.includes(row.id)).map((row) => [row.id, row.reason, row.checked_at].join(":")).join("|");
}

export function groupModelsByType(models, composerOptionsPayload = null) {
  const optionKinds = new Map((Array.isArray(composerOptionsPayload?.options) ? composerOptionsPayload.options : [])
    .filter((option) => option && typeof option.id === "string")
    .map((option) => [option.id, option.kind]));
  const modelKind = (item) => {
    const kind = optionKinds.get(item.id);
    if (kind === "local" || kind === "cloud") return kind;
    return item.id === "ollama" ? "local" : "cloud";
  };
  return {
    localModels: models.filter((item) => modelKind(item) === "local"),
    cloudModels: models.filter((item) => modelKind(item) === "cloud"),
  };
}

// EXA-T17: «Choose file…» on the five CLI cards. The person picks the program in the native dialog of the server; the page
// never sends a path. The chosen path comes back from the server and is drawn as text.
export function executableView(row) {
  if (!row || !EXECUTOR_IDS.includes(row.id)) return null;
  const saved = row.chosen_executable;
  const chosen = saved && typeof saved === "object" && typeof saved.path === "string" && saved.path ? saved : null;
  const version = chosen && typeof chosen.version === "string" && chosen.version ? chosen.version : null;
  const line = !chosen ? t("ext.apps.executable.auto")
    : version ? t("ext.apps.executable.chosen_version", { path: chosen.path, version })
      : t("ext.apps.executable.chosen", { path: chosen.path });
  const buttons = [{ id: "choose", label: t("ext.apps.executable.choose") }];
  if (chosen) buttons.push({ id: "clear", label: t("ext.apps.executable.clear") });
  return { chosen: Boolean(chosen), path: chosen ? chosen.path : null, version, line, buttons };
}

const EXECUTABLE_ERRORS = {
  version_check_failed: "ext.apps.executable.error.version_check_failed",
  executable_name_mismatch: "ext.apps.executable.error.executable_name_mismatch",
  executable_in_forbidden_folder: "ext.apps.executable.error.executable_in_forbidden_folder",
  executable_not_absolute: "ext.apps.executable.error.executable_not_absolute",
  executable_not_found: "ext.apps.executable.error.executable_not_found",
  dialog_already_open: "ext.apps.executable.error.dialog_already_open",
  desktop_dialog_unavailable: "ext.apps.executable.error.desktop_dialog_unavailable",
  person_required: "ext.apps.executable.error.person_required",
};

// «a, b or c» in the language of the page.
function namesText(names) {
  const list = names.filter((name) => typeof name === "string" && name);
  if (list.length < 2) return list.join("");
  return `${list.slice(0, -1).join(", ")} ${t("ext.apps.executable.or")} ${list[list.length - 1]}`;
}

// A refusal of «Choose file…» in plain words, or null for a reason this module does not know (the caller shows the generic text).
export function executableErrorText(error, label) {
  const details = error && typeof error === "object" && error.details && typeof error.details === "object" ? error.details : {};
  const key = typeof details.reason === "string" ? EXECUTABLE_ERRORS[details.reason] : null;
  if (!key) return null;
  return t(key, { name: label, files: namesText(Array.isArray(details.expected) ? details.expected : []) });
}

// The answer of «Choose file…» or «Remove chosen path» as one line: {ok, text}.
export function executableOutcome(answer, label) {
  if (!answer || typeof answer !== "object") return null;
  if (answer.cancelled === true) return { ok: true, text: t("ext.apps.executable.cancelled") };
  const paused = answer.activation_paused === true ? " " + t("ext.apps.executable.paused") : "";
  if (answer.executable && typeof answer.executable === "object") {
    return { ok: true, text: t("ext.apps.executable.saved", { name: label, version: answer.executable.version || "" }) + paused };
  }
  if (answer.cleared === true) return { ok: true, text: t("ext.apps.executable.cleared", { name: label }) + paused };
  if (answer.cleared === false) return { ok: true, text: t("ext.apps.executable.nothing_to_clear") };
  return null;
}

// ARR3-T07: the server decides when a card may offer the certificate button; here it is only read.
function tlsButton(button) {
  if (!button || typeof button.trust !== "string" || typeof button.label !== "string" || !button.label) return null;
  return { trust: button.trust, label: button.label };
}

// GUI5-T54b: how long ago an ISO time was, as «{n} min», «{n} h» or «{n} d»; "" when it cannot be read.
export function ageText(iso, nowMs = Date.now()) {
  const then = Date.parse(iso);
  if (Number.isNaN(then)) return "";
  const minutes = Math.max(1, Math.floor((nowMs - then) / 60000));
  if (minutes < 60) return t("ext.apps.age.minutes", { n: minutes });
  if (minutes < 1440) return t("ext.apps.age.hours", { n: Math.floor(minutes / 60) });
  return t("ext.apps.age.days", { n: Math.floor(minutes / 1440) });
}

// Which rows the page measures after painting the snapshot: unmeasured rows and checks at least 60 seconds old.
// A person pressing Refresh forces every row. Same order as the payload.
export function rowsToCheck(payload, openedAt, force = false) {
  const rows = Array.isArray(payload?.connections) ? payload.connections : [];
  const opened = Date.parse(openedAt);
  return rows.filter((row) => row && (isKnown(row.id) || isOtherRow(row))).filter((row) => {
    if (row.measured === false || row.saved === true) return true;   // GUI5-T54b: a saved result is drawn at once, then measured again
    const checked = Date.parse(row.checked_at);
    return force || Number.isNaN(checked) || Number.isNaN(opened) || opened - checked >= 60000;
  }).map((row) => row.id);
}

// AGE-T01: a row with an id this page does not know: it is an app unless it says it is a model, and it is drawn like the others.
const isOtherRow = (row) => Boolean(row) && typeof row.id === "string" && row.id !== "" && !isKnown(row.id);

// Runs `checkOne(id)` for every id, at most `limit` at a time (the server answers each one on its own thread). Each row leaves the
// «checking» state by itself: `onDone(row, id)` when it answers, `onFail(id, error)` when it does not, and then `onEnd(id)`. Resolves with the counts.
export async function runRowChecks(ids, checkOne, { limit = 4, onDone = () => {}, onFail = () => {}, onEnd = () => {} } = {}) {
  const queue = [...ids];
  const counts = { ok: 0, failed: 0 };
  async function worker() {
    while (queue.length > 0) {
      const id = queue.shift();
      try {
        const row = await checkOne(id);
        counts.ok += 1;
        onDone(row, id);
      } catch (failure) {
        counts.failed += 1;
        onFail(id, failure);
      }
      onEnd(id);
    }
  }
  await Promise.all(Array.from({ length: Math.max(1, Math.min(limit, queue.length)) }, worker));
  return counts;
}

// UX-T23: what the page waits for. `total` 0 is a wait with nothing to count (the list, or the states of the activations).
export const newChecks = (total) => ({ total, done: 0, active: [] });
export const checkStarted = (checks, id, at) => checks && { ...checks, active: [...checks.active, { id, at }] };
// One more answer, good or not: a check that failed is over too.
export const checkAnswered = (checks, id) => checks && { ...checks, done: Math.min(checks.total, checks.done + 1),
  active: checks.active.filter((item) => item.id !== id) };

// The props of `Wait`: the slow notice names the app that has been checked for the longest time.
export function checksWait(checks, hasRows = true) {
  const hint = t("common.wait.hint");
  if (!checks.total) return { label: t(hasRows ? "ext.apps.wait.activations" : "ext.apps.loading"), total: null, hint };
  const name = (item) => (EXECUTOR_NAMES[item.id] ? executorName(item.id) : LABELS[item.id] || item.id);
  const oldest = checks.active[0];
  return {
    label: t("ext.apps.wait.checking"),
    detail: checks.active.length ? t("common.wait.now", { names: checks.active.map(name).join(", ") }) : "",
    done: checks.done,
    total: checks.total,
    hint,
    slowText: oldest ? t("common.wait.slow_named", { name: name(oldest) }) : null,
    since: oldest ? oldest.at : null,
  };
}

// UX-T23: the one main action of a card, "" when it has none. The buttons of the other actions are drawn as secondary ones.
function primaryAction({ action, view, acp, tlsFix, simple, setupStatus }) {
  const canOpen = !setupStatus || Boolean(setupStatus.allow_launch) && Boolean(setupStatus.console_supported);
  const canActivate = Boolean(view?.actions.some((name) => name === "activate" || name === "review"));
  if (action?.kind === "console" && (simple || view?.state !== "active") && !(action.optional && canActivate)) return canOpen ? "console" : "guide";
  if (action?.kind === "guide") return "guide";
  if (canActivate) return "activate";
  if (acp && action?.kind === "acp_probe") return "probe";
  if (tlsFix) return "tls";
  return action?.kind === "key" ? "key" : "";
}

// Marks the rows `ids` of a payload as being measured (`"checking"`) or as not measurable (`"failed"`) with `ui_state`; `null` clears
// the mark. The answer of the server replaces the whole row, so a row that was checked never keeps its mark.
export function markRows(payload, ids, state) {
  if (!payload || !Array.isArray(payload.connections)) return payload;
  const wanted = new Set(ids);
  return { ...payload, connections: payload.connections.map((row) => {
    if (!wanted.has(row.id)) return row;
    const { ui_state: _old, ...rest } = row;
    return state ? { ...rest, ui_state: state } : rest;
  }) };
}

function buildEntry(row, kind, setupStatus, mode, activation = null, activationsLoaded = true) {
  const checking = row.ui_state === "checking";
  const checkFailed = row.ui_state === "failed";
  const blank = row.measured === false;   // GUI5-T35: nothing is known about this row yet, so nothing of it is drawn
  const blankText = () => (checking ? t("ext.apps.checking") : t("ext.apps.unknown"));
  const perm = setupStatus?.permissions?.[row.id] || null;
  const activationRow = kind === "executor" ? activation : null;
  const unsearched = isUnsearched(row);   // EXA-T05: «Not searched yet» says nothing about the app: no activation state is drawn
  const notMeasured = wasNotMeasured(row) && kind === "executor";
  const activationPending = kind === "executor" && !activationsLoaded && !unsearched;
  const activationViewModel = kind === "executor" && activationsLoaded && !unsearched && !blank ? activationView(row, activationRow) : null;
  const conflict = activationViewModel?.state === "ready" &&
    (row.installed === false || ["probe_failed", "timed_out", "uninterpretable"].includes(row.version_result));
  // UX-T23: a result saved by an earlier start is not a measurement: «Activate» waits for the check of this row.
  const saved = row.saved === true;
  const heldBack = saved && Boolean(activationViewModel?.actions.some((name) => name === "activate" || name === "review"));
  const view = conflict
    ? { ...activationViewModel, state: "conflict", label: t("ext.apps.status.conflict"), actions: [] }
    : heldBack ? { ...activationViewModel, actions: [] } : activationViewModel;
  // Without the answer of the server the chip stays what it was: an executor enabled by hand is «Listo», not «Listo para activar».
  // ACP-T04: an adapter that is installed but not probed is waiting for «Comprobar», not «Listo para activar».
  const acpProbing = row.id === ACP_ID && view?.state === "ready" && (row.missing_step === "probe" || activationRow?.probe_required === true);
  // GUI5-T54b: a saved result shows its age while it is measured again, and an app that timed out says so, even before the
  // states of the activations arrive.
  const savedWhileChecking = checking && !blank && saved;
  const chip = activationPending && !savedWhileChecking && row.detection_timed_out !== true
    ? { status: "checking", label: t("ext.apps.checking") }
    : checking
    ? (blank || row.detection_timed_out === true ? { status: "checking", label: t("ext.apps.checking") }   // a retry of a timed-out app is «Checking…»
      : { status: "updating", label: row.saved && ageText(row.checked_at) ? t("ext.apps.updating_age", { age: ageText(row.checked_at) }) : t("ext.apps.updating") })
    : row.detection_timed_out === true
      ? { status: "timed_out", label: t("ext.apps.status.timed_out") }   // GUI5-T54b: the app did not answer in time; «Retry»
    : checkFailed && blank
      ? { status: "unknown", label: t("ext.apps.status.unknown") }
      : statusChipFor(row, activationRow && !acpProbing ? view : null);
  const limited = row.available !== true && (Boolean(row.limit) || row.reason === "limit_reached" || row.reason === "quota_paused");
  const reasonText = row.available || unsearched || blank
    ? null
    : limited
      ? limitReachedText(row.limit || row.resets_at || row.paused_until)
      : mode === "simple" ? simpleReasonText(row.reason)
      : (REASONS[row.reason] ? t(REASONS[row.reason]) : row.reason || t("ext.apps.reason.unavailable") + ".");
  const missing = unsearched || blank || activationPending || savedWhileChecking ? null : missingAction(row, kind, setupStatus, mode, activationRow);
  const action = heldBack && missing?.kind === "enable_executor" ? null : missing;
  const acp = row.id === ACP_ID && !blank ? acpView(row, activationRow) : null;
  const tlsFix = tlsButton(row.tls_fix);
  const plan = action?.kind === "console" ? setupStatus?.plans?.[row.id]?.[action.step] || null : null;
  // AGE-T01: this row as one way of use in the box of its app. The limit belongs to the whole app, so here the way says its own state.
  const waiting = activationPending || unsearched || blank || savedWhileChecking || checking && row.detection_timed_out === true;
  const wayKind = acp?.step === "probe" && view?.state === "active" ? "recheck"   // a restart asks for the check again; the activation stays
    : view?.state === "conflict" ? "conflict"
    : simpleKind(limited ? { ...row, available: true } : row, view, false, acpProbing, activationRow);
  const technicalCommand = Array.isArray(plan?.command) && plan.command.length ? plan.command.join(" ") : (action?.commandText || null);
  return {
    unsearched,
    checking,
    checkFailed,
    timedOut: row.detection_timed_out === true,
    activationPending,
    id: row.id,
    kind,
    label: appLabel(row.id, mode, row),
    available: row.available === true,
    defaultOpen: mode === "simple" ? false : isPendingStep(row),
    // GUI5-T54b: an app nothing is known of yet (no fact, check running) is never «Install needed» or «Sign in needed»:
    // it is «Checking…» while it is measured, and «Did not respond in time · Retry» after the time limit.
    // EXA-T05: before the person allows the search nothing was measured: no «Sign in needed» and no step.
    simpleState: activationPending ? t("ext.apps.checking")
      : unsearched ? t("ext.apps.discovery.unsearched")
      : blank ? blankText()
      : checking && row.detection_timed_out === true ? t("ext.apps.checking")
      : savedWhileChecking ? chip.label
      : simpleState(row, view, limited, acpProbing, activationRow),
    simpleStep: waiting ? ""
      : simpleStep(row, view, limited, acpProbing, activationRow) || (heldBack ? "check" : ""),   // Details has «Check again»
    simpleQuota: simpleQuota(row.quota),
    missingLine: activationPending ? null : missingSummaryLine(row, action, chip, reasonText),
    chip,
    installed: blank ? blankText() : notMeasured ? t("ext.apps.discovery.unsearched") : installedLabel(row, kind),
    version: blank ? blankText() : notMeasured ? t("ext.apps.discovery.unsearched") : row.version || (kind === "model" && row.id !== "ollama"
      ? t("ext.apps.not_applicable")
      : ["probe_failed", "timed_out", "uninterpretable"].includes(row.version_result)
        ? t("ext.apps.version_unchecked", { reason: t(VERSION_FAILURES[row.version_result]) })
        : t("ext.apps.version.no_data")),
    session: blank ? blankText() : notMeasured ? t("ext.apps.discovery.unsearched") : sessionLabel(row, kind, mode),
    enabled: blank ? blankText() : enabledLabel(row),
    permissions: permissionSummary(row.id, perm, kind),
    limited,
    limitText: limited ? limitReachedText(row.limit || row.resets_at || row.paused_until) : "",
    way: { waiting, kind: wayKind, step: waiting ? "" : wayKind === "recheck" ? "probe" : stepOf(wayKind, view) || (heldBack ? "check" : "") },
    quotaDetail: Array.isArray(row.quota?.windows) && row.quota.windows.length > 0 ? formatQuotaLines(row.quota, { remaining: true }) : [],
    linePrimary: wayKind === "timed_out" ? "retry" : primaryAction({ action, view, acp, tlsFix, simple: true, setupStatus }),
    quota: row.id === "gemini" ? [t("ext.apps.gemini.no_quota")] : quotaLines(row.quota),
    warning: quotaWarningText(row.warning),
    canProbe: kind === "model",
    acp,
    activation: view,
    serverActivation: activationRow,
    tlsFix,
    tlsRevert: tlsButton(row.tls_revert),
    executable: kind === "executor" && !blank ? executableView(row) : null,   // EXA-T17
    reasonText,
    primary: primaryAction({ action, view, acp, tlsFix, simple: mode === "simple", setupStatus }) || (kind === "model" && row.id !== "ollama" ? "key" : ""),
    checkedAt: row.detection_observed_at || row.checked_at || null,
    action,
    technicalCommand,
    technicalSource: plan?.source || action?.source || null,
    technicalSourceDate: plan?.source_date || action?.sourceDate || null,
    helpUrl: helpUrlFor(row.id, setupStatus),
  };
}

export function safeHttpsUrl(value) {
  return typeof value === "string" && /^https:\/\/[^\s]+$/i.test(value) ? value : "";
}

export function helpUrlFor(id, setupStatus = null) {
  return safeHttpsUrl(setupStatus?.help_links?.[id]);
}

// Plain 2-3 sentence confirmation summary before opening the fixed-command console.
export function doItForMeSummary(id, step, label = LABELS[id] || id) {
  if (id === "antigravity_cli" && step === "install") return t("ext.apps.do_it.summary.agy_install");
  if (id === "antigravity_cli" && step === "notice") return t("ext.apps.do_it.summary.agy_notice");
  if (id === "antigravity_cli" && step === "login") return t("ext.apps.do_it.summary.agy_login");
  if (id === "codex_acp" && step === "install") return t("ext.apps.do_it.summary.codex_acp_install", { name: label });
  if (step === "install") return t("ext.apps.do_it.summary.install", { name: label });
  return t("ext.apps.do_it.summary.login", { name: label });
}

// Guided wizard steps (3-4 short one-sentence steps) plus official help URL ("Where to ask").
export function guideMeView(item, setupStatus = null) {
  const id = item?.id || "";
  const step = item?.action?.step || (item?.simpleStep === "notice" ? "notice" : item?.simpleStep === "signin" ? "login" : "install");
  const name = item?.label || LABELS[id] || id;
  let steps;
  if (step === "notice") {
    steps = [
      t("ext.apps.guide.notice.1"),
      t("ext.apps.guide.notice.2"),
      t("ext.apps.guide.notice.3"),
    ];
  } else if (step === "login") {
    const pageKey = id === "copilot_cli" ? "ext.apps.guide.login.2_github"
      : id === "antigravity_cli" ? "ext.apps.guide.login.2_google"
      : id === "codex_cli" ? "ext.apps.guide.login.2_chatgpt"
      : "ext.apps.guide.login.2_account";
    steps = [
      t("ext.apps.guide.login.1", { name }),
      t(pageKey),
      t("ext.apps.guide.login.3"),
    ];
  } else {
    const howKey = id === "antigravity_cli" ? "ext.apps.guide.install.2_agy"
      : id === "ollama" ? "ext.apps.guide.install.2_ollama"
      : id === "codex_acp" ? "ext.apps.guide.install.2_acp"
      : "ext.apps.guide.install.2_default";
    steps = [
      t("ext.apps.guide.install.1"),
      t(howKey, { name }),
      t("ext.apps.guide.install.3"),
      t("ext.apps.guide.install.4"),
    ];
  }
  return { step, steps: steps.slice(0, 4), helpUrl: helpUrlFor(id, setupStatus) };
}

const DEFAULT_CATALOG = [
  { id: "claude_cli", kind: "executor", price: "paid", account: "claude" },
  { id: "antigravity_cli", kind: "executor", price: "free_plan", account: "google" },
  { id: "copilot_cli", kind: "executor", price: "free_plan", account: "github" },
  { id: "codex_cli", kind: "executor", price: "free_plan", account: "chatgpt" },
  { id: "ollama", kind: "model", price: "free_plan", account: "none" },
];

export function installCatalogView(connectionsPayload, setupStatus = null, mode = "advanced") {
  if (!connectionsPayload || !Array.isArray(connectionsPayload.connections)) return [];
  const rows = connectionsPayload.connections;
  if (rows.length > 0 && rows.every((row) => row.measured === false || row.ui_state === "checking")) return [];
  const byId = new Map(rows.map((row) => [row.id, row]));
  const items = [];
  for (const spec of DEFAULT_CATALOG) {
    const row = byId.get(spec.id);
    const missing = rows.length === 0
      || !row
      || (row.detection_timed_out !== true && row.measured !== false && !isUnsearched(row)
        && (row.installed === false || (spec.id === "ollama" && row.reachable === false && row.reason === "unreachable")));
    if (!missing) continue;
    const description = t(`ext.apps.catalog.desc.${spec.id}`);
    const priceLabel = t(`ext.apps.catalog.price.${spec.price}`);
    const accountLabel = t(`ext.apps.catalog.account.${spec.account}`);
    const summaryLine = [description, priceLabel, accountLabel].join(" · ");
    const targetRow = row || { id: spec.id, kind: spec.kind, installed: false, available: false, missing_step: "install" };
    const action = spec.id === "ollama"
      ? { kind: "guide", step: "install", title: t("ext.apps.install.title"), detail: t("ext.apps.guide.install.2_ollama") }
      : consoleAction(targetRow, "install", t("ext.apps.install.title"), description, setupStatus);
    const plan = setupStatus?.plans?.[spec.id]?.install || null;
    items.push({
      id: spec.id,
      kind: spec.kind,
      label: appLabel(spec.id, mode),
      description,
      priceLabel,
      accountLabel,
      summaryLine,
      action,
      primary: primaryAction({ action, simple: true, setupStatus }),
      technicalCommand: Array.isArray(plan?.command) && plan.command.length ? plan.command.join(" ") : (action.commandText || null),
      technicalSource: plan?.source || action.source || null,
      technicalSourceDate: plan?.source_date || action.sourceDate || null,
      helpUrl: helpUrlFor(spec.id, setupStatus),
    });
  }
  return items;
}

export function buildAppsView(connectionsPayload, setupStatus = null, mode = "advanced", activationsPayload = null, activationsLoaded = true) {
  const rows = Array.isArray(connectionsPayload?.connections) ? connectionsPayload.connections : [];
  const byId = new Map(rows.map((row) => [row.id, row]));
  const activationRows = Array.isArray(activationsPayload?.executors) ? activationsPayload.executors : [];
  const activationById = new Map(activationRows.map((item) => [item.id, item]));
  // AGE-T01: the rows this page knows, in their order, and after them any other one the server sends: no app is left out.
  const names = namesOfRows(connectionsPayload?.agents);
  const others = rows.filter(isOtherRow).map((row) => (row.label || !names.get(row.id) ? row : { ...row, label: names.get(row.id) }));
  const executors = [...EXECUTOR_IDS.map((id) => byId.get(id)).filter(Boolean), ...others.filter((row) => row.kind !== "model")]
    .map((row) => buildEntry(row, "executor", setupStatus, mode, activationById.get(row.id) || null, activationsLoaded));
  const models = [...MODEL_IDS.map((id) => byId.get(id)).filter(Boolean), ...others.filter((row) => row.kind === "model")].map((row) => buildEntry(row, "model", setupStatus, mode));
  const modelGroups = groupModelsByType(models);
  const installCatalog = installCatalogView(connectionsPayload, setupStatus, mode);
  const agents = agentBoxes(connectionsPayload?.agents, [...executors, ...models]);
  const boxed = new Set(agents.flatMap((box) => box.items.map((item) => item.id)));
  return {
    executors,
    agents,   // AGE-T01: one box per app; without the table of the server there is none and every row keeps its own card
    loose: executors.filter((item) => !boxed.has(item.id)),
    models,
    ...modelGroups,
    installCatalog,
    allowLaunch: setupStatus ? Boolean(setupStatus.allow_launch) : true,
    consoleSupported: setupStatus ? Boolean(setupStatus.console_supported) : true,
    empty: executors.length === 0 && models.length === 0,
    canStopAll: activationRows.length > 0,
  };
}
